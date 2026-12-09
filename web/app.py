"""The browser UI's web app: static pages + a JSON API, for this machine only.

Health data, so the server is strict even though it only listens on 127.0.0.1:
- the Host header must be 127.0.0.1/localhost — a page on another site can't reach the API by
  pointing its own domain at 127.0.0.1 (DNS rebinding);
- every /api request carries the session token printed at start-up, so another local process
  or browser tab without it gets 403;
- GET only, except POST /api/v1/shown (the person recording that they showed confirmed values
  to a doctor — not a new medical fact, and never inferred);
- a strict Content-Security-Policy, no external scripts, fonts or requests.
"""
from __future__ import annotations

import contextlib
import functools
import hmac
import json
import tomllib
from datetime import date, datetime
from decimal import Decimal
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from core import queries as q
from core.db import engine
from core.emergency import build as read_emergency
from core.shown import mark_shown_to_doctor
from web.food import food_page
from web.labs import lab_index, lab_marker
from web.observation import observation as read_observation
from web.overview import overview as read_overview
from web.record import diagnoses as read_diagnoses
from web.record import habits as read_habits
from web.record import medications as read_medications
from web.record import timeline as read_timeline
from web.report import parse_since
from web.report import report as read_report
from web.review import review_queue
from web.vitals import vitals as read_vitals
from web.zones import parse_tz

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
TOKEN_HEADER = "x-health-os-token"
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
SECURITY_HEADERS = {
    "content-security-policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"),
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    # other sites can't load our files as subresources (and so can't tell the UI is running)
    "cross-origin-resource-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin",
}


class SecurityHeaders:
    """Adds SECURITY_HEADERS to every response. API responses are never cached; pages and static
    files are revalidated on every load (ETag → 304), so an edited or updated file is never served
    stale from the browser cache — there is no build step to give them hashed names."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                extra = dict(SECURITY_HEADERS)
                extra["cache-control"] = ("no-store" if scope["path"].startswith("/api/")
                                          else "no-cache")
                headers += [(k.encode(), v.encode()) for k, v in extra.items()]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RequireToken:
    """/api/* answers 403 unless the request carries the session token."""

    def __init__(self, app, token: str):
        self.app, self.token = app, token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/api/"):
            sent = dict(scope.get("headers", [])).get(TOKEN_HEADER.encode(), b"")
            if not hmac.compare_digest(sent, self.token):
                return await JSONResponse({"error": "missing or wrong session token"},
                                          status_code=403)(scope, receive, send)
        await self.app(scope, receive, send)


@functools.cache
def _version() -> str:
    # pyproject.toml first: the UI runs from a checkout (the wheel doesn't package web/), where
    # installed metadata is stale until the next `uv sync` and the Docker image has none at all
    try:
        with open(ROOT / "pyproject.toml", "rb") as f:
            return tomllib.load(f)["project"]["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        pass
    try:
        return version("health-os")
    except PackageNotFoundError:
        return "dev"


async def index(request):
    return FileResponse(STATIC / "index.html")


async def health(request):
    return JSONResponse({"ok": True, "version": _version()})


def _plain(value):
    """What the driver returns but JSON has no type for."""
    if isinstance(value, Decimal):
        return float(value) if value.is_finite() else None
    if isinstance(value, date | datetime):
        return value.isoformat()  # keeps the offset, so the date part is what the summary prints
    raise TypeError(f"not JSON serialisable: {type(value).__name__}")


class ApiResponse(JSONResponse):
    def render(self, content) -> bytes:
        return json.dumps(content, default=_plain, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode()


@contextlib.contextmanager
def read_only_snapshot():
    """One consistent view of the database that Postgres refuses to write through. On the main
    login, like get_health_summary: the profile and the critical thresholds are base tables, which
    the read-only login can't read."""
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        yield conn


@contextlib.contextmanager
def write_connection():
    """The one write the UI is allowed: recording that confirmed values were shown to a doctor."""
    with engine.begin() as conn:
        yield conn


def _read(request, build):
    """Run build(conn, lang) on a read-only snapshot; None from it is a 404. The handlers that
    call this are not async: Starlette runs them in a thread, so a query can't block others."""
    lang = request.query_params.get("lang", "en")
    try:
        with read_only_snapshot() as conn:
            data = build(conn, lang)
    except OperationalError:
        return JSONResponse({"error": "database unreachable"}, status_code=503)
    if data is None:
        return JSONResponse({"error": "no such marker"}, status_code=404)
    return ApiResponse(data)


def overview(request):
    """?tz= the browser's zone: the home blood pressure is read in it, as on the Vitals page. A
    zone this server doesn't know is no error here: the page that shows critical values must
    always answer, so the database's zone is used instead and the page says so."""
    asked = request.query_params.get("tz")
    try:
        tz = parse_tz(asked)
    except ValueError:
        tz = None
    unknown = asked if asked and tz is None else None
    return _read(request, lambda conn, lang: read_overview(conn, lang, tz, unknown))


def labs(request):
    return _read(request, lab_index)


def lab(request):
    return _read(request, lambda conn, lang: lab_marker(conn, request.path_params["code"], lang))


def review(request):
    return _read(request, review_queue)


# the medical-record pages (#57)
def timeline(request):
    return _read(request, read_timeline)


def medications(request):
    return _read(request, read_medications)


def diagnoses(request):
    return _read(request, read_diagnoses)


def habits(request):
    return _read(request, read_habits)


def report(request):
    """The doctor-visit report (#60), in the report's language; ?since=YYYY-MM-DD for "what
    changed" (default: the last visit on record, else six months); ?tz= the browser's zone."""
    try:
        since = parse_since(request.query_params.get("since"))
    except ValueError:
        return JSONResponse({"error": "since must be a date, YYYY-MM-DD"}, status_code=400)
    try:
        tz = parse_tz(request.query_params.get("tz"))
    except ValueError:
        return JSONResponse({"error": "tz must be a time zone name, e.g. Europe/Madrid"},
                            status_code=400)
    return _read(request, lambda conn, lang: read_report(conn, lang, since, tz))


def vitals(request):
    """?days= the window; ?tz= the browser's zone, in which days and morning/evening are read."""
    days = request.query_params.get("days")
    try:
        tz = parse_tz(request.query_params.get("tz"))
    except ValueError:
        return JSONResponse({"error": "tz must be a time zone name, e.g. Europe/Madrid"},
                            status_code=400)
    return _read(request, lambda conn, lang: read_vitals(conn, lang, days, tz))


def food(request):
    return _read(request, lambda conn, lang: food_page(conn, lang,
                                                      request.query_params.get("days")))


# the emergency packet (#74)
def emergency(request):
    """Both layouts, in the packet's language; ?tz= the browser's zone for "as of"."""
    try:
        tz = parse_tz(request.query_params.get("tz"))
    except ValueError:
        return JSONResponse({"error": "tz must be a time zone name, e.g. Europe/Madrid"},
                            status_code=400)
    return _read(request, lambda conn, lang: read_emergency(conn, lang, tz))


# where a value comes from: the drawer (#64 and round 2)
def observation(request):
    return _read(request, lambda conn, lang: read_observation(
        conn, request.path_params["id"], lang))


async def shown(request):
    """POST /api/v1/shown: the person says they showed these confirmed values to a doctor.
    Body: {observation_ids, shown_on?, visit_id?}."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "JSON body required"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"error": "JSON object required"}, status_code=400)
    try:
        with write_connection() as conn:
            uid = q.user_id(conn)
            if not uid:
                return JSONResponse({"error": "no user"}, status_code=400)
            out = mark_shown_to_doctor(
                conn, uid, body.get("observation_ids"),
                shown_on=body.get("shown_on"), visit_id=body.get("visit_id"))
    except OperationalError:
        return JSONResponse({"error": "database unreachable"}, status_code=503)
    if "error" in out:
        return JSONResponse(out, status_code=400)
    return ApiResponse(out)


def create_app(token: str) -> Starlette:
    if not token:
        raise ValueError("a session token is required")
    routes = [
        Route("/", index, methods=["GET"]),
        Route("/api/v1/health", health, methods=["GET"]),
        Route("/api/v1/overview", overview, methods=["GET"]),
        Route("/api/v1/labs", labs, methods=["GET"]),
        Route("/api/v1/labs/{code}", lab, methods=["GET"]),
        Route("/api/v1/review", review, methods=["GET"]),
        Route("/api/v1/food", food, methods=["GET"]),
        Route("/api/v1/vitals", vitals, methods=["GET"]),
        # the medical-record pages (#57)
        Route("/api/v1/timeline", timeline, methods=["GET"]),
        Route("/api/v1/medications", medications, methods=["GET"]),
        Route("/api/v1/diagnoses", diagnoses, methods=["GET"]),
        Route("/api/v1/habits", habits, methods=["GET"]),
        Route("/api/v1/report", report, methods=["GET"]),
        Route("/api/v1/emergency", emergency, methods=["GET"]),  # the emergency packet (#74)
        # where a value comes from: the drawer
        Route("/api/v1/observations/{id}", observation, methods=["GET"]),
        Route("/api/v1/shown", shown, methods=["POST"]),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ]
    return Starlette(routes=routes, middleware=[
        Middleware(SecurityHeaders),  # outermost, so the Host check's 400 gets the headers too
        Middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS, www_redirect=False),
        Middleware(RequireToken, token=token),
    ])
