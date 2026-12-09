"""POST /api/v1/shown: the person records that they showed confirmed values to a doctor."""
import contextlib
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from starlette.testclient import TestClient

import web.app
from core.services import ingest_observation

HEADERS = {"X-Health-OS-Token": "t"}


@pytest.fixture()
def client(conn, monkeypatch):
    @contextlib.contextmanager
    def on_the_test_connection():
        yield conn

    monkeypatch.setattr(web.app, "read_only_snapshot", on_the_test_connection)
    monkeypatch.setattr(web.app, "write_connection", on_the_test_connection)
    return TestClient(web.app.create_app("t"), base_url="http://127.0.0.1:8765")


def _post(client, body, status=200):
    r = client.post("/api/v1/shown", headers=HEADERS, json=body)
    assert r.status_code == status, r.text
    return r.json()


def test_post_without_the_token_is_403(client):
    r = client.post("/api/v1/shown", json={"observation_ids": []})
    assert r.status_code == 403


def test_get_shown_is_405(client):
    assert client.get("/api/v1/shown", headers=HEADERS).status_code == 405


def test_marks_a_value_and_it_leaves_today(conn, user_id, client):
    oid = str(ingest_observation(
        conn, user_id, "ldl", 4.1, "mmol/L", ref_max=3.0,
        effective_at=datetime.now(UTC) - timedelta(days=20)).observation_id)
    visit_id = conn.execute(
        text("INSERT INTO doctor_visits (user_id, visit_date) VALUES (:u, :d) RETURNING id"),
        {"u": user_id, "d": date.today() - timedelta(days=5)},
    ).scalar()
    overview = client.get("/api/v1/overview", headers=HEADERS).json()
    [row] = [r for r in overview["attention"]["out_of_range"] if r["code"] == "ldl"]
    assert row["id"] == oid and row["visit_id"] == str(visit_id)

    out = _post(client, {"observation_ids": [oid], "visit_id": str(visit_id),
                         "shown_on": str(date.today() - timedelta(days=5))})
    assert out["ok"] is True and out["shown"] == 1

    after = client.get("/api/v1/overview", headers=HEADERS).json()
    assert "ldl" not in {r["code"] for r in after["attention"]["out_of_range"]}
    drawer = client.get(f"/api/v1/observations/{oid}", headers=HEADERS).json()
    assert drawer["shown_on"] == str(date.today() - timedelta(days=5))


def test_refuses_a_pending_value(conn, user_id, client):
    oid = str(ingest_observation(
        conn, user_id, "ldl", 4.1, "mmol/L", ref_max=3.0,
        review_status="pending").observation_id)
    body = _post(client, {"observation_ids": [oid]}, status=400)
    assert "not confirmed" in body["error"]
