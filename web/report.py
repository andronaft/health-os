"""The doctor-visit report's data (#60): one printable page for the doctor, in the report's own
language (the `lang` asked for, independent of the UI's).

Approved values only: every number comes from v_observations. Pending values are counted (the
report says they are left out) but never shown. The out-of-range list is q.open_results, the same
rows prepare_doctor_visit sends as still_out_of_range. "What changed" compares the latest value of
each lab marker measured since a date with its latest value before it; a change between the two is
called larger than lab noise only for the markers analytics.rcv has a cited number for.
Plain data, no model output. The user's own records (diagnosis and medication names, allergens,
reactions) are sent as entered AND as a `*_label` in the report's language: web.report_terms puts
a term it knows for certain into that language and leaves the rest as entered, marked
`translated: False`, for the sheet to print in quotes. A refuted diagnosis is no diagnosis: it is
never sent.

Where each value comes from (design PR 4, "Джерело"): every lab value on the sheet carries the
lab, the form's date and the document it was read from. Home blood pressure is the Vitals page's
own ESH diary summary (web.vitals), never a second computation of it.

Days. "Today" is the user's day: in the browser's time zone (`tz`, an IANA name), else this
machine's (the server runs on the user's own computer). The since date is INCLUDED: a result dated
on the day of the last visit counts as new, since a blood test drawn that day was rarely back in
time to be discussed at that visit; better a result shown twice than one never shown. A result's
day is the date part of its stored time in UTC, the day the UI prints for it (a lab panel has a
date and no time, stored as UTC midnight): shifting it into a local zone would move a panel to the
day before for anyone west of Greenwich.
"""
from __future__ import annotations

import math
from datetime import date, timedelta, tzinfo
from zoneinfo import ZoneInfo

from sqlalchemy import text

from analytics import rcv
from core import queries as q
from core.health_summary import read_facts
from safety.critical_values import LANGUAGES
from web import report_terms as terms
from web import vitals
from web.zones import parse_tz  # noqa: F401  (re-exported for callers of this module)

DEFAULT_SINCE_DAYS = 182      # no visit on record: the last six months
TREND_CHARTS = 4
TREND_MIN_POINTS = 3
TREND_YEARS = 5
PENDING_DAYS = 3              # the ◌ line names the newest few days with unconfirmed values
OUT_OF_RANGE = q.OUT_OF_RANGE


def _number(value) -> float | None:
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def parse_since(value: str | None) -> date | None:
    """The `since` query parameter: an ISO date or nothing. ValueError for anything else."""
    if not value:
        return None
    return date.fromisoformat(value)




def _value(r) -> dict:
    return {"value": _number(r["value_numeric"]), "comparator": r["comparator"],
            "text": r["value_text"], "unit": r["unit"], "ref_min": _number(r["ref_min"]),
            "ref_max": _number(r["ref_max"]), "status": r["status"], "at": r["effective_at"]}


def _since(conn, uid, today: date, chosen: date | None) -> dict:
    last_visit = conn.execute(
        text("""SELECT max(visit_date) FROM doctor_visits
                WHERE user_id=:u AND deleted_at IS NULL AND visit_date <= :t"""),
        {"u": uid, "t": today}).scalar()
    if chosen:
        return {"date": chosen, "source": "chosen", "last_visit": last_visit}
    if last_visit:
        return {"date": last_visit, "source": "visit", "last_visit": last_visit}
    return {"date": today - timedelta(days=DEFAULT_SINCE_DAYS), "source": "default",
            "last_visit": None}


def _moved(before: str | None, after: str | None) -> str | None:
    """'into_range' / 'out_of_range' when the status crossed the range; None otherwise."""
    if before is None or after is None:
        return None
    if before in OUT_OF_RANGE and after == "normal":
        return "into_range"
    if before == "normal" and after in OUT_OF_RANGE:
        return "out_of_range"
    return None


def _comparable(r) -> float | None:
    """A value a change can be computed from: numeric, canonical, not a limit (">600")."""
    return None if r["comparator"] is not None else _number(r["value_canonical"])


def _new_results(conn, uid, since: date, names: dict) -> list[dict]:
    rows = conn.execute(
        text("""WITH after AS (
                    SELECT DISTINCT ON (type_code) *, count(*) OVER (PARTITION BY type_code) AS n
                    FROM v_observations
                    WHERE user_id=:u AND category='lab'
                      AND (effective_at AT TIME ZONE 'UTC')::date >= :s
                    ORDER BY type_code, effective_at DESC, id),
                before AS (
                    SELECT DISTINCT ON (type_code) *
                    FROM v_observations
                    WHERE user_id=:u AND category='lab'
                      AND (effective_at AT TIME ZONE 'UTC')::date < :s
                    ORDER BY type_code, effective_at DESC, id)
                SELECT a.id, a.type_code, a.n,
                       a.effective_at, a.value_numeric, a.comparator, a.value_text, a.unit,
                       a.value_canonical, a.ref_min, a.ref_max, a.status,
                       b.effective_at AS b_effective_at, b.value_numeric AS b_value_numeric,
                       b.comparator AS b_comparator, b.value_text AS b_value_text,
                       b.unit AS b_unit, b.value_canonical AS b_value_canonical,
                       b.ref_min AS b_ref_min, b.ref_max AS b_ref_max, b.status AS b_status
                FROM after a LEFT JOIN before b USING (type_code)"""),
        {"u": uid, "s": since}).mappings().all()
    out = []
    for r in rows:
        code = r["type_code"]
        before = None
        if r["b_effective_at"] is not None:
            before = _value({k[2:]: r[k] for k in r.keys() if k.startswith("b_")})
        change = None
        if before is not None:
            change = rcv.compare(code, _comparable({k[2:]: r[k] for k in r.keys()
                                                     if k.startswith("b_")}), _comparable(r))
        out.append({"id": r["id"], "code": code, "name": names.get(code, code), "n": r["n"],
                    **_value(r),
                    "before": before, "moved": _moved(before and before["status"], r["status"]),
                    "change": change})
    # what crossed its range first, then out of range, then by name
    return sorted(out, key=lambda x: (x["moved"] is None, x["status"] not in OUT_OF_RANGE,
                                      x["name"].lower()))


def _medication(r, lang: str = "en", reasons: dict | None = None) -> dict:
    """`reasons`: the diagnoses on record by name; a "for: …" naming one of them is printed with
    that diagnosis' label."""
    reason = r["prescribed_for"]
    matched = (reasons or {}).get(terms.key(reason)) if reason else None
    return {"name": r["medication_name"], "label": terms.medication(r["medication_name"], lang),
            "product_type": r["product_type"],
            "dose_amount": _number(r["dose_amount"]), "dose_unit": r["dose_unit"],
            "times_per_day": _number(r["times_per_day"]), "start_date": r["start_date"],
            "end_date": r.get("end_date"), "prescribed_for": reason,
            "prescribed_for_label": matched["label"] if matched else terms.as_entered(reason),
            # the diagnosis it names keeps its status: "in question" or "past" stays said
            "prescribed_for_status": {"clinical_status": matched["clinical_status"],
                                      "verification_status": matched["verification_status"]}
            if matched else None}


def _medication_changes(conn, uid, since: date, lang: str = "en",
                        reasons: dict | None = None) -> dict:
    rows = conn.execute(
        text("""SELECT medication_name, product_type, dose_amount, dose_unit, times_per_day,
                       start_date, end_date, prescribed_for, status
                FROM medications
                WHERE user_id=:u AND deleted_at IS NULL
                  AND (start_date >= :s
                       OR (status <> 'taking' AND (end_date >= :s OR end_date IS NULL)))
                ORDER BY start_date DESC, medication_name"""),
        {"u": uid, "s": since}).mappings().all()
    stopped = [r for r in rows if r["status"] != "taking"]
    # a medication not taken any more with no end date is on neither the current list nor a
    # dated one: it goes with the stopped ones, said to be without a date
    def med(r):
        return _medication(r, lang, reasons)
    return {"started": [med(r) for r in rows if r["start_date"] >= since],
            "stopped": [med(r) for r in stopped if r["end_date"] is not None],
            "stopped_undated": [med(r) for r in stopped if r["end_date"] is None]}


def _diagnosis(r, lang: str = "en") -> dict:
    return {"name": r["diagnosis_name"],
            "label": terms.diagnosis(r["diagnosis_name"], r["icd10_code"], lang),
            "icd10": r["icd10_code"],
            "clinical_status": r["clinical_status"],
            "verification_status": r["verification_status"], "at": r["diagnosed_at"]}


def _sources(conn, uid, ids: list) -> dict:
    """Where each of these approved lab values came from: the lab, the form's date, the document,
    and the channel it came in by. Keyed by the observation's id, so two forms of the same day (or
    a second import) never lend one value the other's lab."""
    if not ids:
        return {}
    rows = conn.execute(
        text("""SELECT v.id, v.facility, p.panel_date, d.title AS document, s.channel
                FROM v_observations v
                JOIN observations o ON o.id = v.id
                JOIN ingestion_sources s ON s.id = o.source_id
                LEFT JOIN panels p ON p.id = v.panel_id AND p.user_id = v.user_id
                LEFT JOIN documents d ON d.id = COALESCE(p.document_id, s.document_id)
                                     AND d.user_id = v.user_id AND d.deleted_at IS NULL
                WHERE v.user_id=:u AND v.id = ANY(:ids)"""),
        {"u": uid, "ids": list(ids)}).mappings().all()
    return {r["id"]: dict(r) for r in rows}


def _source(sources: dict, obs_id) -> dict | None:
    s = sources.get(obs_id)
    if s is None:
        return None
    return {"facility": s["facility"], "date": s["panel_date"], "document": s["document"],
            "channel": s["channel"]}


def _pending_days(conn, uid) -> dict:
    """The newest days that have values still waiting for the user's review (◌): not on the sheet,
    and the sheet says so with these dates; `more` when older days have some too."""
    # the day in the zone the database writes days in, as web.vitals reads it: a form dated
    # 15 Sep, stored at that midnight, stays 15 Sep
    zone = vitals._db_zone(conn).key
    days = [r[0] for r in conn.execute(
        text("""SELECT DISTINCT (effective_at AT TIME ZONE :z)::date AS day
                FROM observations
                WHERE user_id=:u AND review_status='pending' AND deleted_at IS NULL
                ORDER BY day DESC LIMIT :n"""),
        {"u": uid, "z": zone, "n": PENDING_DAYS + 1}).all()]
    return {"days": days[:PENDING_DAYS], "more": len(days) > PENDING_DAYS}


def _blood_pressure(conn, uid, today: date, tz: tzinfo | None) -> dict:
    """The latest home diary as the Vitals page summarises it (ESH protocol), and the threshold."""
    day_zone = vitals._db_zone(conn)
    zone = tz if isinstance(tz, ZoneInfo) else day_zone
    bp = vitals._blood_pressure(conn, uid, today, "day", zone, day_zone)
    diary = bp["diaries"][0] if bp["diaries"] else None
    mean = diary and diary["mean"]
    above = None
    if mean and mean["systolic"] is not None and mean["diastolic"] is not None:
        limit = vitals.BP_THRESHOLD
        above = mean["systolic"] >= limit["systolic"] or mean["diastolic"] >= limit["diastolic"]
    return {"unit": bp["unit"], "readings": bp["readings"], "pending_values": bp["pending_values"],
            "diary": diary, "above_threshold": above,
            "threshold": vitals.BP_THRESHOLD, "min_days": vitals.DIARY_MIN_DAYS,
            "source": vitals.BP_SOURCE}


def _trends(conn, uid, markers: list[dict], first: list[str], names: dict) -> list[dict]:
    """Up to TREND_CHARTS lab markers with ≥ TREND_MIN_POINTS comparable values: the ones still
    out of range first, then the most measured."""
    labs = {m["type_code"]: m for m in markers if m["category"] == "lab"}
    order = [c for c in first if c in labs]
    order += [c for c in sorted(labs, key=lambda c: (-labs[c]["n"], c)) if c not in order]
    out = []
    for code in order:
        if len(out) == TREND_CHARTS:
            break
        rows = [p for p in q.series(conn, uid, code, days=365 * TREND_YEARS)["points"]
                if _comparable(p) is not None]
        if len(rows) < TREND_MIN_POINTS:
            continue
        last = rows[-1]
        unit = last["canonical_unit"]
        # the band is the latest form's range, and only when it is in the plotted unit
        same_unit = (last["unit"] or "").strip().lower() == (unit or "").strip().lower()
        out.append({"code": code, "name": names.get(code, code), "unit": unit,
                    "ref_min": _number(last["ref_min"]) if same_unit else None,
                    "ref_max": _number(last["ref_max"]) if same_unit else None,
                    "points": [{"at": p["effective_at"], "value": _comparable(p),
                                "status": p["status"]} for p in rows],
                    "change": rcv.compare(code, _comparable(rows[-2]), _comparable(last))})
    return out


def report(conn, lang: str = "en", since: date | None = None, tz: tzinfo | None = None) -> dict:
    lang = lang if lang in LANGUAGES else "en"
    uid = q.user_id(conn)
    # the user's day, not UTC's: the browser's zone, else this machine's
    now = conn.execute(text("SELECT now()")).scalar().astimezone(tz)
    today = now.date()
    counts = conn.execute(
        text("""SELECT (SELECT count(*) FROM v_observations WHERE user_id=:u) AS approved,
                       (SELECT count(*) FROM observations WHERE user_id=:u
                          AND review_status='pending' AND deleted_at IS NULL) AS pending"""),
        {"u": uid}).mappings().one() if uid else {"approved": 0, "pending": 0}
    base = {"lang": lang, "generated_at": now, "approved_values": counts["approved"],
            "pending_values": counts["pending"]}
    if uid is None:
        return {**base, "empty": True}

    names = q.marker_names(conn, lang)
    facts = read_facts(conn, uid)
    prof = facts["profile"]
    window = _since(conn, uid, today, since)
    markers = q.markers(conn, uid)
    still = q.open_results(conn, uid)
    medications = q.view_rows(conn, uid, "medications")
    diagnoses = q.view_rows(conn, uid, "diagnoses")
    known = [d for d in diagnoses["rows"] if d["verification_status"] != "refuted"]
    s = window["date"]
    # a medication's "for: …" that names a diagnosis on record reads as that diagnosis
    reasons = {terms.key(d["diagnosis_name"]): {
                   "label": terms.diagnosis(d["diagnosis_name"], d["icd10_code"], lang),
                   "clinical_status": d["clinical_status"],
                   "verification_status": d["verification_status"]} for d in known}
    new_results = _new_results(conn, uid, s, names)
    sources = _sources(conn, uid, [r["id"] for r in still["open"]] + [r["id"] for r in new_results])

    return {
        **base,
        "empty": False,
        "profile": {
            "age": facts["age"],
            "date_of_birth": prof["date_of_birth"] if prof else None,
            "sex": prof["sex"] if prof else None,
            "blood_type": prof["blood_type"] if prof else None,
            "rh_factor": prof["rh_factor"] if prof else None,
            "height_cm": _number(prof["height_cm"]) if prof else None,
        },
        "allergies": [{"allergen": a["allergen"], "allergen_label": terms.allergen(a["allergen"], lang),
                       "reaction": a["reaction"], "reaction_label": terms.reaction(a["reaction"], lang),
                       "severity": a["severity"], "verified": bool(a["verified"])}
                      for a in facts["allergies"]],
        "medications": [_medication(m, lang, reasons) for m in medications["rows"]],
        "diagnoses": [_diagnosis(d, lang) for d in known],
        # a list cut at q.MAX_ROWS says so instead of passing for the whole list
        "truncated": {"medications": medications["truncated"],
                      "diagnoses": diagnoses["truncated"], "limit": q.MAX_ROWS},
        "out_of_range": {
            "lab_markers_seen": still["lab_markers_seen"],
            "rows": [{"code": r["type_code"], "name": names.get(r["type_code"], r["type_code"]),
                      **_value({**r, "effective_at": r["at"]}),
                      "since": r["since"], "streak": r["streak"],
                      "source": _source(sources, r["id"]),
                      "newer_pending": bool(r["newer_pending"])} for r in still["open"]],
        },
        "pending_days": _pending_days(conn, uid),
        "blood_pressure": _blood_pressure(conn, uid, today, tz),
        "trends": _trends(conn, uid, markers, [r["type_code"] for r in still["open"]], names),
        "changes": {
            "since": s,
            "since_source": window["source"],
            "last_visit": window["last_visit"],
            # the observation's id only finds its source: it is not part of the sheet
            "results": [{**{k: v for k, v in r.items() if k != "id"},
                         "source": _source(sources, r["id"])} for r in new_results],
            "medications": _medication_changes(conn, uid, s, lang, reasons),
            "diagnoses": [_diagnosis(d, lang) for d in known if d["diagnosed_at"] >= s],
        },
        "rcv": {"z": rcv.Z_95, "cva_share": rcv.CVA_SHARE,
                "markers": [{"code": c, "name": names.get(c, c), "cvi": cvi,
                             "rcv": round(rcv.rcv_percent(cvi), 1), "source": src}
                            for c, (cvi, src) in rcv.WITHIN_SUBJECT_CV.items()]},
    }
