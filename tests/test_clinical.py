"""Shared clinical-status rules: one cut for the record page and check_data_quality."""
from datetime import date, timedelta

from core.clinical import REVIEW_AFTER_DAYS, is_current, is_stale_active
from web.record import needs_review

TODAY = date(2026, 12, 10)


def _row(**fields):
    d = {"clinical_status": "active", "verification_status": "confirmed",
         "resolved_at": None, "diagnosed_at": TODAY - timedelta(days=REVIEW_AFTER_DAYS)}
    d.update(fields)
    return d


def test_a_recurrence_is_current_the_same_as_active():
    assert is_current("recurrence", "confirmed")
    assert is_current("relapse", "provisional")
    assert not is_current("resolved", "confirmed")
    assert not is_current("active", "refuted")
    assert not is_current(None, "confirmed")


def test_stale_means_two_years_with_no_change_recorded():
    assert is_stale_active(**_row(), today=TODAY)
    assert not is_stale_active(**_row(diagnosed_at=TODAY - timedelta(days=729)), today=TODAY)
    assert not is_stale_active(**_row(resolved_at=TODAY), today=TODAY)
    assert not is_stale_active(**_row(clinical_status="recurrence", verification_status="refuted"),
                               today=TODAY)
    assert is_stale_active(**_row(clinical_status="relapse"), today=TODAY)


def test_the_record_page_uses_that_same_cut():
    d = _row()
    assert needs_review(d, TODAY) == is_stale_active(
        clinical_status=d["clinical_status"], verification_status=d["verification_status"],
        resolved_at=d["resolved_at"], diagnosed_at=d["diagnosed_at"], today=TODAY)
