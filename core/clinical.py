"""Clinical-status rules shared by the record page, the emergency packet and data-quality checks.

A diagnosis is current when its clinical status is still active (or a recurrence / relapse) and
it is not refuted. The record page asks for a look after two years with no change recorded —
there is no tool that updates a diagnosis in place, so the date is when it last changed.
check_data_quality uses the same cut, so the chat and the page cannot disagree.
"""
from __future__ import annotations

from datetime import date, timedelta

ACTIVE_CLINICAL = ("active", "recurrence", "relapse")
REVIEW_AFTER_DAYS = 730


def is_current(clinical_status: str | None, verification_status: str | None) -> bool:
    return clinical_status in ACTIVE_CLINICAL and verification_status != "refuted"


def is_stale_active(*, clinical_status, verification_status, resolved_at, diagnosed_at,
                    today: date) -> bool:
    if not is_current(clinical_status, verification_status):
        return False
    if resolved_at is not None or diagnosed_at is None:
        return False
    return diagnosed_at <= today - timedelta(days=REVIEW_AFTER_DAYS)
