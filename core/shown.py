"""The person records that they showed confirmed values to a doctor.

This is the closed loop: a memory nobody acts on is an archive. The stamp is "shown to a
doctor", never "seen by" — they know they showed it, not what the doctor made of it. Only the
person sets it; nothing infers it from a visit existing. Pending values cannot be marked: they
are not facts yet.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import bindparam, text

MAX_IDS = 40


def _ids(raw) -> tuple[list[str], str | None]:
    if not isinstance(raw, list | tuple) or not raw:
        return [], "no observations named"
    if len(raw) > MAX_IDS:
        return [], f"at most {MAX_IDS} values at a time"
    out, seen = [], set()
    for value in raw:
        try:
            oid = str(uuid.UUID(str(value).strip()))
        except (ValueError, AttributeError):
            return [], f"“{value}” is not an observation id"
        if oid not in seen:
            seen.add(oid)
            out.append(oid)
    return out, None


def _day(value, *, field: str) -> tuple[date | None, str | None]:
    if value is None or value == "":
        return None, None
    if isinstance(value, datetime):
        return value.date(), None
    if isinstance(value, date):
        return value, None
    try:
        return date.fromisoformat(str(value).strip()[:10]), None
    except ValueError:
        return None, f"{field} {value} is not a date (YYYY-MM-DD)"


def mark_shown_to_doctor(conn, uid: str, observation_ids, *,
                         shown_on=None, visit_id: str | None = None) -> dict:
    """Record that the person showed these approved values to a doctor. The caller names the
    values; this never picks them. Returns {ok, shown, shown_on} or {error, ...}."""
    ids, err = _ids(observation_ids)
    if err:
        return {"error": err}

    visit_uuid = None
    visit_date = None
    if visit_id not in (None, ""):
        try:
            visit_uuid = str(uuid.UUID(str(visit_id).strip()))
        except ValueError:
            return {"error": "visit_id is not an id"}
        row = conn.execute(
            text("""SELECT visit_date FROM doctor_visits
                    WHERE id=:v AND user_id=:u AND deleted_at IS NULL"""),
            {"v": visit_uuid, "u": uid},
        ).first()
        if row is None:
            return {"error": "no such visit"}
        visit_date = row[0]
        if visit_date > date.today():
            return {"error": "that visit is in the future"}

    day, err = _day(shown_on, field="shown_on")
    if err:
        return {"error": err}
    if day is None:
        day = visit_date or date.today()
    if day > date.today():
        return {"error": "shown_on is in the future"}

    found = conn.execute(
        text("""SELECT id::text AS id, review_status FROM observations
                WHERE user_id=:u AND deleted_at IS NULL AND id IN :ids""")
        .bindparams(bindparam("ids", expanding=True)),
        {"u": uid, "ids": ids},
    ).mappings().all()
    by_id = {r["id"]: r for r in found}
    missing = [i for i in ids if i not in by_id]
    if missing:
        return {"error": "unknown observation", "ids": missing}
    pending = [i for i, r in by_id.items() if r["review_status"] != "approved"]
    if pending:
        return {"error": "not confirmed yet — only confirmed values can be marked shown",
                "ids": pending}

    for oid in ids:
        conn.execute(
            text("""INSERT INTO observation_shown (observation_id, user_id, visit_id, shown_on)
                    VALUES (:id, :u, :v, :d)
                    ON CONFLICT (observation_id) DO UPDATE
                      SET visit_id = EXCLUDED.visit_id, shown_on = EXCLUDED.shown_on"""),
            {"id": oid, "u": uid, "v": visit_uuid, "d": day},
        )
    return {"ok": True, "shown": len(ids), "shown_on": day.isoformat()}
