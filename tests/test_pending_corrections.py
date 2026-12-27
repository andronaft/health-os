"""Correcting or rejecting a value awaiting review (#115): only pending rows, always traceable."""
from datetime import date

import pytest
from sqlalchemy import text

from analytics.weekly_report import build as weekly
from core.health_summary import build as build_summary
from core.services import (
    approve_staged,
    correct_pending_observation,
    reject_pending_observation,
    stage_panel,
)

DAY = date(2026, 9, 15)
POTASSIUM = {"raw_name": "Potassium", "value": 4.4, "unit": "mmol/L", "ref_min": 3.5, "ref_max": 5.1}
GLUCOSE = {"raw_name": "Glucose", "value": 5.1, "unit": "mmol/L", "ref_min": 3.9, "ref_max": 6.1}


def _stage(conn, user_id, *rows):
    out = stage_panel(conn, user_id, DAY, list(rows))
    assert all(r["stored"] for r in out["rows"]), out
    return out["source_id"], [r["observation_id"] for r in out["rows"]]


def _row(conn, oid):
    return conn.execute(text("SELECT * FROM observations WHERE id = :i"), {"i": oid}).mappings().one()


def test_misread_value_is_corrected_checked_again_and_stays_pending(conn, user_id):
    sid, [oid] = _stage(conn, user_id, {**POTASSIUM, "value": 44})
    assert _row(conn, oid)["status"] == "critical"
    out = correct_pending_observation(conn, user_id, oid, {"value": "4,4"})
    assert out["corrected"] == {"value": {"from": "44", "to": "4.4"}} and not out["critical"]
    row = _row(conn, oid)
    assert (float(row["value_numeric"]), float(row["value_canonical"])) == (4.4, 4.4)
    assert row["status"] == "normal" and row["review_status"] == "pending"
    assert "value 44 → 4.4" in row["notes"]
    assert approve_staged(conn, user_id, sid)["approved_observations"] == 1


def test_every_correction_is_traceable_to_the_first_reading(conn, user_id):
    sid, [oid] = _stage(conn, user_id, {**GLUCOSE, "value": 51})
    correct_pending_observation(conn, user_id, oid, {"value": 15})
    correct_pending_observation(conn, user_id, oid, {"value": 5.1, "ref_max": 6.0})
    old = conn.execute(text("SELECT old_row->>'value_numeric' AS v, changed_by, reason FROM "
                            "observation_history WHERE observation_id = :i ORDER BY id"),
                       {"i": oid}).all()
    assert [tuple(r) for r in old] == [("51", "user", "correct_pending"),
                                       ("15", "user", "correct_pending")]
    audit = conn.execute(text("SELECT action, diff FROM audit_log WHERE row_id = :i ORDER BY id"),
                         {"i": oid}).all()
    assert [a.action for a in audit] == ["correct", "correct"]
    fields = conn.execute(text("SELECT corrected_fields FROM ingestion_sources WHERE id = :s"),
                          {"s": sid}).scalar()
    assert fields[oid] == {"value": {"from": "51", "to": "5.1"},
                           "ref_max": {"from": "6.1", "to": "6"}}


def test_a_correction_to_a_critical_value_alerts(conn, user_id):
    _, [oid] = _stage(conn, user_id, POTASSIUM)
    sent = []
    out = correct_pending_observation(conn, user_id, oid, {"value": 6.9},
                                      alerter=lambda *a: sent.append(a))
    assert out["critical"] and _row(conn, oid)["status"] == "critical" and len(sent) == 1
    # a limit past which a critical value may lie is not settled either
    out = correct_pending_observation(conn, user_id, oid, {"value": ">5"},
                                      alerter=lambda *a: sent.append(a))
    assert out["critical_unverified"] and "IMPOSSIBLE" in out["note"] and len(sent) == 2
    assert _row(conn, oid)["comparator"] == ">"


def test_number_and_text_replace_each_other(conn, user_id):
    _, [oid] = _stage(conn, user_id, GLUCOSE)
    assert "error" not in correct_pending_observation(conn, user_id, oid, {"value": "negative"})
    row = _row(conn, oid)
    assert row["value_numeric"] is None and row["value_canonical"] is None
    assert row["value_text"] == "negative"
    correct_pending_observation(conn, user_id, oid, {"value": 5.3})
    row = _row(conn, oid)
    assert float(row["value_numeric"]) == 5.3 and row["value_text"] is None


def test_the_right_unit_maps_a_row_its_misread_unit_kept_unmapped(conn, user_id):
    _, [oid] = _stage(conn, user_id, {**POTASSIUM, "unit": "%"})
    assert _row(conn, oid)["type_id"] is None
    assert "IMPOSSIBLE" in _row(conn, oid)["notes"]
    # still the wrong kind of unit: the flag must survive a correction of the value alone
    out = correct_pending_observation(conn, user_id, oid, {"value": 6.9})
    assert out["unmapped"] and out["critical_unverified"]
    assert "CRITICAL CHECK IMPOSSIBLE" in _row(conn, oid)["notes"]
    out = correct_pending_observation(conn, user_id, oid, {"unit": "mmol/L"})
    assert out["type_code"] == "potassium" and out["critical"]
    assert "IMPOSSIBLE" not in _row(conn, oid)["notes"]


def test_a_unit_of_another_kind_is_refused(conn, user_id):
    _, [oid] = _stage(conn, user_id, GLUCOSE)
    assert "can't belong" in correct_pending_observation(conn, user_id, oid, {"unit": "%"})["error"]
    assert _row(conn, oid)["unit"] == "mmol/L"


def test_the_forms_date_moves_the_whole_form(conn, user_id):
    _, [a, b] = _stage(conn, user_id, POTASSIUM, GLUCOSE)
    out = correct_pending_observation(conn, user_id, a, {"effective_at": "2026-08-15"})
    assert out["corrected"]["effective_at"] == {"from": "2026-09-15", "to": "2026-08-15"}
    assert out["date_moved_for_rows"] == 2
    days = conn.execute(text("SELECT DISTINCT CAST(o.effective_at AS date), p.panel_date FROM "
                             "observations o JOIN panels p ON p.id = o.panel_id "
                             "WHERE o.id IN (:a, :b)"), {"a": a, "b": b}).all()
    assert [tuple(d) for d in days] == [(date(2026, 8, 15), date(2026, 8, 15))]


def test_the_date_of_a_partly_approved_form_is_kept_and_nothing_else_changes(conn, user_id):
    sid, [_, unknown] = _stage(conn, user_id, POTASSIUM,
                               {"raw_name": "Zzyx marker", "value": 1, "unit": "mmol/L"})
    approve_staged(conn, user_id, sid)
    out = correct_pending_observation(conn, user_id, unknown,
                                      {"value": 2, "effective_at": "2026-08-15"})
    assert "already approved" in out["error"]
    assert float(_row(conn, unknown)["value_numeric"]) == 1


@pytest.mark.parametrize("changes, message", [
    ({}, "nothing to change"),
    ({"value": 4.4}, "already reads"),
    ({"value": float("nan")}, "finite"),
    ({"value": "  "}, "empty"),
    ({"ref_min": 9}, "above ref_max"),
    ({"effective_at": "15.08.2026"}, "not a date"),
    ({"effective_at": "2999-01-01"}, "in the future"),
    ({"effective_at": "2026-08-15 10:00"}, "YYYY-MM-DD"),
    ({"review_status": "approved"}, "can't change"),
])
def test_bad_corrections_write_nothing(conn, user_id, changes, message):
    _, [oid] = _stage(conn, user_id, POTASSIUM)
    before = dict(_row(conn, oid))
    assert message in correct_pending_observation(conn, user_id, oid, changes)["error"]
    assert dict(_row(conn, oid)) == before
    assert not conn.execute(text("SELECT count(*) FROM audit_log WHERE row_id = :i"),
                            {"i": oid}).scalar()


def test_approved_values_cannot_be_touched(conn, user_id):
    sid, [oid] = _stage(conn, user_id, POTASSIUM)
    approve_staged(conn, user_id, sid)
    before = dict(_row(conn, oid))
    assert "approved" in correct_pending_observation(conn, user_id, oid, {"value": 5})["error"]
    assert "approved" in reject_pending_observation(conn, user_id, oid, "duplicate")["error"]
    assert dict(_row(conn, oid)) == before


def test_another_users_value_cannot_be_touched(conn, user_id):
    _, [oid] = _stage(conn, user_id, POTASSIUM)
    stranger = "00000000-0000-0000-0000-000000000009"
    assert "error" in correct_pending_observation(conn, stranger, oid, {"value": 5})
    assert "error" in reject_pending_observation(conn, stranger, oid, "duplicate")


def test_rejecting_hides_the_row_keeps_the_reason_and_frees_the_slot(conn, user_id):
    sid, [a, b] = _stage(conn, user_id, {**POTASSIUM, "value": 6.9}, GLUCOSE)
    assert "error" in reject_pending_observation(conn, user_id, a, " ")
    out = reject_pending_observation(conn, user_id, a, "not on the form")
    assert out["rejected"] and out["left_pending_in_source"] == 1
    row = _row(conn, a)
    assert row["deleted_at"] is not None and "not on the form" in row["notes"]
    assert "CRITICAL value" not in build_summary(conn, user_id).text
    assert "error" in reject_pending_observation(conn, user_id, a, "again")
    # the rest of the form is approved without it
    assert approve_staged(conn, user_id, sid)["approved_observations"] == 1
    assert _row(conn, a)["review_status"] == "pending"


def _source_status(conn, sid):
    return conn.execute(text("SELECT review_status FROM ingestion_sources WHERE id = :s"),
                        {"s": sid}).scalar()


def test_a_source_leaves_the_queue_with_its_last_pending_row(conn, user_id):
    sid, [oid] = _stage(conn, user_id, POTASSIUM)
    reject_pending_observation(conn, user_id, oid, "second copy")
    assert _source_status(conn, sid) == "rejected"
    sid, [_, unknown] = _stage(conn, user_id, POTASSIUM,
                               {"raw_name": "Zzyx marker", "value": 1, "unit": "mmol/L"})
    approve_staged(conn, user_id, sid)
    reject_pending_observation(conn, user_id, unknown, "not on the form")
    assert _source_status(conn, sid) == "approved"


def test_corrected_ratio_counts_reviewed_sources_only(conn, user_id):
    def ratio():
        return weekly(conn, user_id)["system_health"]["corrected_ratio"]
    conn.execute(text("UPDATE ingestion_sources SET review_status = 'ignored' WHERE user_id = :u"),
                 {"u": user_id})
    sid, [oid] = _stage(conn, user_id, {**POTASSIUM, "value": 44})
    correct_pending_observation(conn, user_id, oid, {"value": 4.4})
    assert ratio() == 0  # corrected, but its review isn't finished
    approve_staged(conn, user_id, sid)
    assert ratio() == 1
    sid, _ = _stage(conn, user_id, GLUCOSE)
    approve_staged(conn, user_id, sid)
    assert ratio() == 0.5
