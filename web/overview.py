"""The Overview page's data (#54): what needs attention, and only that (DESIGN.md, "Today: less").

Everything get_health_summary says comes from core.health_summary.read_facts, the rows it renders,
so the page and the summary can't disagree. Only approved values reach the numbers and the tiles
(q.markers and q.series read v_observations); a pending value appears only in the pending list,
or in the critical list when it can't wait for its review. Home blood pressure is the Vitals
page's own number (web.vitals.latest_diary): the newest diary by the ESH protocol, never a plain
mean, so the two pages can't disagree. Plain data, no model output.
"""
from __future__ import annotations

import math
from datetime import timedelta, tzinfo

from sqlalchemy import text

from analytics.screening import DUE, OVERDUE
from analytics.screening import for_user as screening_for_user
from core import queries as q
from core.health_summary import STALE_MONTHS, STALE_WATCH, UNVERIFIABLE_SQL, is_alarming, read_facts
from safety.critical_values import LANGUAGES, load_thresholds, message_for
from safety.policy import DISCLAIMER
from web.review import review_queue
from web.vitals import latest_diary

WINDOW_DAYS = 30


def _number(value) -> float | None:
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _marker_row(m: dict, names: dict) -> dict:
    return {"id": m["id"], "code": m["type_code"],
            "name": names.get(m["type_code"], m["type_code"]), "category": m["category"],
            "value": _number(m["value_numeric"]), "comparator": m["comparator"],
            "text": m["value_text"], "unit": m["unit"], "ref_min": _number(m["ref_min"]),
            "ref_max": _number(m["ref_max"]), "status": m["status"], "at": m["effective_at"]}


def _out_row(m: dict, names: dict, still_open: dict | None, visits: list) -> dict:
    """An out-of-range marker, and for a lab one since when it has been out of range in a row and
    whether a newer value of it waits for review (q.open_results). `visit_after` / `visit_id`: the
    first doctor visit on the timeline after the value, a question for the user (did they show
    it?), not a fact that a doctor saw it. Values already marked shown are left off Today."""
    # by date: a visit has a day, not an hour, and a date-only value sits at its local midnight
    after = [v for v in visits if v["date"] > m["effective_at"].date()]
    first = min(after, key=lambda v: v["date"]) if after else None
    return {**_marker_row(m, names),
            "since": still_open["since"] if still_open else None,
            "streak": still_open["streak"] if still_open else None,
            "newer_pending": bool(still_open and still_open["newer_pending"]),
            "visit_after": first["date"] if first else None,
            "visit_id": first["id"] if first else None}


def _pending_row(p, names: dict) -> dict:
    return {"id": p["id"], "code": p["code"],
            "name": names.get(p["code"]) or p["raw_name"] or p["code"],
            "raw_name": p["raw_name"], "value": _number(p["value_numeric"]),
            "comparator": p["comparator"], "text": p["value_text"], "unit": p["unit"],
            "at": p["effective_at"], "critical": p["status"] == "critical",
            "unverifiable": bool(p["unverifiable"]), "unmapped": bool(p["unmapped"]),
            "limit": bool(p["limit_only"])}


def _critical(markers: list[dict], pending, names: dict, lang: str, conn,
              unverifiable: list[dict] = ()) -> list[dict]:
    """Critical values first (approved or not), with the escalation text from safety/. An
    approved value the critical check couldn't settle (a limit, an unconverted unit) is here
    too: approving it was no check."""
    wanted = [m for m in markers if m["status"] == "critical"]
    alarming = [p for p in pending if is_alarming(p)]
    if not wanted and not alarming and not unverifiable:
        return []
    message_uk = {t.type_code: t.message_uk for t in load_thresholds(conn)}
    rows = [{**_marker_row(m, names), "pending": False, "unverifiable": False,
             "message": message_for(m["type_code"], message_uk.get(m["type_code"]), lang)}
            for m in wanted]
    rows += [{"id": u["observation_id"], "code": u["code"],
              "name": names.get(u["code"], u["code"]), "category": "lab",
              "value": u["value"], "comparator": u["comparator"], "text": None,
              "unit": u["unit"], "at": u["effective_at"], "pending": False,
              "unverifiable": True, "limit": u["comparator"] is not None, "message": None}
             for u in unverifiable]
    for p in alarming:
        critical = p["status"] == "critical"
        rows.append({**_pending_row(p, names), "pending": True,
                     "message": (message_for(p["code"], message_uk.get(p["code"]), lang)
                                 if critical else None)})
    return rows


def _screening(conn, uid) -> dict:
    calendar = screening_for_user(conn, uid)
    if "error" in calendar:
        return {"available": False, "overdue": [], "no_record": []}
    rows = [{"code": r["code"], "label": r["label"], "status": r["status"],
             "last_done": r["last_done"]} for r in calendar["recommendations"]]
    return {"available": True,
            "overdue": [r for r in rows if r["status"] == OVERDUE],
            "no_record": [r for r in rows if r["status"] == DUE]}


def _pencil(conn, lang: str) -> dict:
    """Values awaiting review, one line per staging they came in (the review queue's own grouping):
    where from, which date, how many. Their numbers stay on the review page: they are not facts."""
    queue = review_queue(conn, lang)
    return {"total": queue["total"],
            "sources": [{key: source[key] for key in (
                "source_id", "channel", "staged_at", "panel_date", "facility", "document",
                "total", "alarming", "unmapped")} for source in queue["sources"]]}


def _receipt(conn, uid, since) -> dict:
    """What the critical-values rule-engine checked in the window: values of a marker that has a
    critical threshold, entered with a number it could compare (approved or awaiting review: the
    check runs before review), and how many of them it flagged. Only lab markers have thresholds."""
    row = conn.execute(text(
        f"""SELECT count(*) AS checked, count(DISTINCT o.panel_id) AS panels,
                   count(*) FILTER (WHERE o.status = 'critical') AS fired
            FROM observations o
            WHERE o.user_id = :u AND o.deleted_at IS NULL AND o.effective_at >= :since
              AND o.review_status IN ('approved', 'pending') AND o.value_numeric IS NOT NULL
              AND EXISTS (SELECT 1 FROM critical_thresholds ct WHERE ct.type_id = o.type_id)
              AND NOT {UNVERIFIABLE_SQL}"""), {"u": uid, "since": since}).mappings().one()
    return {"since": since, **row}


def overview(conn, lang: str = "en", tz: tzinfo | None = None,
             unknown_tz: str | None = None) -> dict:
    """`tz`: the browser's zone, in which a diary's days and its mornings and evenings are read,
    as on the Vitals page; None is the database's. `unknown_tz`: a zone the browser asked for that
    this server doesn't know; the database's is used instead, and the answer says so."""
    lang = lang if lang in LANGUAGES else "en"
    uid = q.user_id(conn)
    now = conn.execute(text("SELECT now()")).scalar()
    since = now - timedelta(days=WINDOW_DAYS)
    names = q.marker_names(conn, lang)
    facts = read_facts(conn, uid)
    markers = q.markers(conn, uid)

    prof = facts["profile"]
    out_of_range = [m for m in markers if m["status"] in ("low", "high")]
    still_open = {r["type_code"]: r for r in q.open_results(conn, uid)["open"]}
    # the count is among the markers whose own form gives a range: a critical value with no range
    # on its form is in the critical block, not in "N of M with a range"
    ranged = [m for m in markers if m["ref_min"] is not None or m["ref_max"] is not None]
    visits = [{"id": str(r["id"]), "date": r["visit_date"]} for r in conn.execute(text(
        """SELECT id, visit_date FROM doctor_visits
           WHERE user_id = :u AND deleted_at IS NULL AND visit_date <= current_date
           ORDER BY visit_date"""), {"u": uid}).mappings()]
    shown = {str(oid) for (oid,) in conn.execute(text(
        "SELECT observation_id FROM observation_shown WHERE user_id = :u"), {"u": uid})}
    bp = latest_diary(conn, uid, tz)
    bp["unknown_tz"] = unknown_tz

    return {
        "window": {"days": WINDOW_DAYS, "from": since, "to": now},
        "profile": {
            "age": facts["age"],
            "sex": prof["sex"] if prof else None,
            "missing": [f for f in ("date_of_birth", "sex") if not (prof and prof[f])],
        },
        "allergies": [dict(a) for a in facts["allergies"]],
        "coverage": {
            "recorded": len(markers),
            "with_range": len(ranged),
            "in_range": sum(m["status"] == "normal" for m in ranged),
            "out_of_range": sum(m["status"] in q.OUT_OF_RANGE for m in ranged),
            "no_range": len(markers) - len(ranged),
            "last_panel": facts["last_panel"],
        },
        "attention": {
            "critical": _critical(markers, facts["pending"], names, lang, conn,
                                  facts["unverifiable_approved"]),
            "disclaimer": DISCLAIMER,
            "pending": _pencil(conn, lang),
            "out_of_range": [_out_row(m, names, still_open.get(m["type_code"]), visits)
                             for m in out_of_range if str(m["id"]) not in shown],
            "screening": _screening(conn, uid),
            "not_checked": {
                "months": STALE_MONTHS,
                "watched": len(STALE_WATCH),
                "rows": [{"code": s["code"], "name": names.get(s["code"], s["label"]),
                          "last": s["last"], "months": s["months"] and round(s["months"])}
                         for s in facts["stale"]],
            },
        },
        "blood_pressure": bp,
        "receipt": _receipt(conn, uid, since),
    }
