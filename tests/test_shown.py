"""Marking confirmed values as shown to a doctor: only the person, never inferred, never pending."""
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import text

from core.services import approve_staged, ingest_observation, stage_panel
from core.shown import MAX_IDS, mark_shown_to_doctor


def _ldl(conn, uid, days_ago=20, pending=False):
    return ingest_observation(
        conn, uid, "ldl", 4.1, "mmol/L", ref_max=3.0,
        effective_at=datetime.now(UTC) - timedelta(days=days_ago),
        review_status="pending" if pending else "approved",
    ).observation_id


def test_marks_an_approved_value(conn, user_id):
    oid = str(_ldl(conn, user_id))
    out = mark_shown_to_doctor(conn, user_id, [oid], shown_on="2026-05-01")
    assert out == {"ok": True, "shown": 1, "shown_on": "2026-05-01"}
    shown = conn.execute(
        text("SELECT shown_on, visit_id FROM observation_shown WHERE observation_id=:id"),
        {"id": oid},
    ).one()
    assert shown[0] == date(2026, 5, 1) and shown[1] is None


def test_refuses_pending_and_unknown_and_future(conn, user_id):
    pending = str(_ldl(conn, user_id, pending=True))
    approved = str(_ldl(conn, user_id, days_ago=5))
    assert mark_shown_to_doctor(conn, user_id, [pending])["error"].startswith("not confirmed")
    assert mark_shown_to_doctor(conn, user_id, [])["error"] == "no observations named"
    missing = mark_shown_to_doctor(conn, user_id, ["00000000-0000-0000-0000-000000000001"])
    assert missing["error"] == "unknown observation"
    assert "shown_on is in the future" in mark_shown_to_doctor(
        conn, user_id, [approved], shown_on=(date.today() + timedelta(days=1)).isoformat())["error"]
    assert mark_shown_to_doctor(conn, user_id, ["not-an-id"])["error"]


def test_ties_to_a_visit_and_is_idempotent(conn, user_id):
    oid = str(_ldl(conn, user_id))
    visit_id = conn.execute(
        text("INSERT INTO doctor_visits (user_id, visit_date) VALUES (:u, :d) RETURNING id"),
        {"u": user_id, "d": date.today() - timedelta(days=3)},
    ).scalar()
    first = mark_shown_to_doctor(conn, user_id, [oid], visit_id=str(visit_id))
    again = mark_shown_to_doctor(conn, user_id, [oid], visit_id=str(visit_id),
                                 shown_on=(date.today() - timedelta(days=3)).isoformat())
    assert first["ok"] and again["ok"]
    n = conn.execute(text("SELECT count(*) FROM observation_shown WHERE observation_id=:id"),
                     {"id": oid}).scalar()
    assert n == 1
    other = conn.execute(
        text("INSERT INTO doctor_visits (user_id, visit_date) VALUES (:u, :d) RETURNING id"),
        {"u": user_id, "d": date.today() - timedelta(days=1)},
    ).scalar()
    mark_shown_to_doctor(conn, user_id, [oid], visit_id=str(other))
    stored = conn.execute(
        text("SELECT visit_id FROM observation_shown WHERE observation_id=:id"), {"id": oid},
    ).scalar()
    assert str(stored) == str(other)


def test_refuses_someone_elses_visit_and_a_future_visit(conn, user_id):
    oid = str(_ldl(conn, user_id))
    future = conn.execute(
        text("INSERT INTO doctor_visits (user_id, visit_date) VALUES (:u, :d) RETURNING id"),
        {"u": user_id, "d": date.today() + timedelta(days=7)},
    ).scalar()
    assert mark_shown_to_doctor(conn, user_id, [oid], visit_id=str(future))["error"]
    assert mark_shown_to_doctor(conn, user_id, [oid], visit_id="00000000-0000-0000-0000-000000000001"
                                )["error"] == "no such visit"


def test_a_newer_approved_value_is_a_new_loop(conn, user_id):
    old = str(_ldl(conn, user_id, days_ago=40))
    mark_shown_to_doctor(conn, user_id, [old], shown_on="2026-04-01")
    new = str(_ldl(conn, user_id, days_ago=2))
    from core import queries as q
    open_rows = {str(r["id"]): r for r in q.open_results(conn, user_id)["open"]}
    assert new in open_rows and old not in open_rows
    assert open_rows[new]["shown_on"] is None


def test_caps_the_batch(conn, user_id):
    assert "at most" in mark_shown_to_doctor(
        conn, user_id, ["00000000-0000-0000-0000-000000000001"] * (MAX_IDS + 1))["error"]


def test_a_staged_panel_cannot_be_marked_until_approved(conn, user_id):
    staged = stage_panel(conn, user_id, date.today() - timedelta(days=2),
                         [{"raw_name": "LDL", "value": 4.4, "unit": "mmol/L", "ref_max": 3.0}])
    oid = str(conn.execute(
        text("SELECT id FROM observations WHERE panel_id=:p"), {"p": staged["panel_id"]}).scalar())
    assert mark_shown_to_doctor(conn, user_id, [oid])["error"].startswith("not confirmed")
    approve_staged(conn, user_id, staged["source_id"])
    assert mark_shown_to_doctor(conn, user_id, [oid])["ok"]
