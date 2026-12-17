"""Salt and potassium next to home blood pressure (analytics/salt_bp.py)."""
import json
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

from analytics import salt_bp
from core.services import add_food_log, get_or_create_channel_source

UTCZ = ZoneInfo("UTC")


# ---- pure ----------------------------------------------------------------------------------

def test_molar_ratio_and_the_who_line():
    # 2000 mg sodium / 3510 mg potassium is WHO's pair of limits: a ratio of about 1
    assert salt_bp.WHO_RATIO == 0.97
    assert salt_bp.molar_ratio(2000, 3510) == 0.97
    assert salt_bp.molar_ratio(4600, 1955) == 4.0
    assert salt_bp.molar_ratio(None, 3000) is None
    assert salt_bp.molar_ratio(2000, 0) is None


def test_spearman_handles_ties_and_flat_sides():
    assert salt_bp.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert salt_bp.spearman([1, 2, 3, 4], [40, 30, 20, 10]) == -1.0
    assert salt_bp.spearman([1, 2, 2, 3], [1, 2, 2, 3]) == 1.0
    assert salt_bp.spearman([1, 2, 3], [5, 5, 5]) is None   # no spread: no correlation
    assert salt_bp.spearman([1, 2], [1, 2]) is None          # too short


def test_strength_words_are_about_size_only():
    assert salt_bp.strength(None) is None
    assert salt_bp.strength(0.05) == "none"
    assert salt_bp.strength(-0.2) == "weak"
    assert salt_bp.strength(0.4) == "moderate"
    assert salt_bp.strength(-0.8) == "strong"


# ---- from the database --------------------------------------------------------------------

def _bp(conn, uid, at, systolic, diastolic):
    source = get_or_create_channel_source(conn, uid, "manual")
    for code, value in (("systolic_bp", systolic), ("diastolic_bp", diastolic)):
        conn.execute(text(
            """INSERT INTO observations (user_id, type_id, effective_at, time_precision,
                   value_numeric, value_canonical, review_status, source_id)
               SELECT :u, id, :at, 'datetime', :v, :v, 'approved', :s
               FROM observation_types WHERE code = :c"""),
            {"u": uid, "at": at, "v": value, "c": code, "s": source})


def _day(conn, uid, day, sodium, potassium=3000, meals=2):
    for k in range(meals):
        add_food_log(conn, uid, f"meal {k}", eaten_at=datetime.combine(day, time(12 + k * 6)),
                     nutrients={"sodium": sodium / meals, "potassium": potassium / meals})


def test_too_few_paired_days_compare_nothing(conn, user_id):
    today = conn.execute(text("SELECT current_date")).scalar()
    base = today - timedelta(days=20)
    for i in range(3):
        day = base + timedelta(days=i)
        _day(conn, user_id, day, 2000 + 500 * i)
        _bp(conn, user_id, datetime.combine(day + timedelta(days=1), time(8), UTC), 120 + i, 80)
    out = salt_bp.build(conn, user_id, 90, UTCZ)
    assert out["status"] == "too_few_paired_days"
    assert out["comparison"] is None
    assert out["paired_days"] >= 3
    assert "ASSOCIATION" in out["note"]


def test_pairs_intake_with_the_next_days_readings(conn, user_id):
    today = conn.execute(text("SELECT current_date")).scalar()
    base = today - timedelta(days=40)
    for i in range(12):
        day = base + timedelta(days=i)
        _day(conn, user_id, day, 1500 + 300 * i, potassium=3000)
        nxt = datetime.combine(day + timedelta(days=1), time(8), UTC)
        _bp(conn, user_id, nxt, 118 + i, 76 + i // 2)
        _bp(conn, user_id, nxt + timedelta(minutes=2), 120 + i, 78 + i // 2)
    # a day with one snack logged is not a day's intake, whatever its salt
    lone = base + timedelta(days=13)
    _day(conn, user_id, lone, 9000, meals=1)
    _bp(conn, user_id, datetime.combine(lone + timedelta(days=1), time(8), UTC), 150, 95)

    out = salt_bp.build(conn, user_id, 90, UTCZ)
    mine = {p["day"]: p for p in out["pairs"] if base <= p["day"] <= lone}
    assert lone not in mine and len(mine) == 12
    first = mine[base]
    assert first["sodium_mg"] == 1500 and first["potassium_mg"] == 3000
    assert first["next_day_bp"] == {"systolic": 119.0, "diastolic": 77.0, "readings": 2}
    assert first["na_k_ratio"] == salt_bp.molar_ratio(1500, 3000)

    assert out["paired_days"] == 12   # only this test's days are in the window
    c = out["comparison"]
    assert out["status"] == "compared"
    assert c["higher_sodium_days"] == 6 and c["lower_sodium_days"] == 6
    assert c["systolic"]["spearman_rho"] == 1.0 and c["systolic"]["strength"] == "strong"
    assert c["systolic"]["mean_after_higher_sodium"] > c["systolic"]["mean_after_lower_sodium"]
    assert out["intake"]["potassium_mg_per_day"] == 3000


def test_incomplete_readings_are_not_averaged(conn, user_id):
    today = conn.execute(text("SELECT current_date")).scalar()
    day = today - timedelta(days=5)
    source = get_or_create_channel_source(conn, user_id, "manual")
    conn.execute(text(
        """INSERT INTO observations (user_id, type_id, effective_at, time_precision,
               value_numeric, value_canonical, review_status, source_id)
           SELECT :u, id, :at, 'datetime', 170, 170, 'approved', :s
           FROM observation_types WHERE code = 'systolic_bp'"""),
        {"u": user_id, "at": datetime.combine(day, time(9), UTC), "s": source})
    assert day not in salt_bp.bp_days(conn, user_id, 30, UTCZ)


def test_mcp_tool_answers_json_with_the_note(monkeypatch, conn, user_id):
    from mcp_server import tools

    class Ctx:
        def connect(self):
            return self

        def __enter__(self):
            return conn

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(tools, "engine", Ctx())
    out = json.loads(tools.salt_and_blood_pressure(30))
    assert out["period_days"] == 30
    assert out["intake"]["reference"]["na_k_molar_ratio_about"] == 0.97
    assert "not cause and effect" in out["note"]


def test_mcp_tool_rejects_a_bad_zone(monkeypatch):
    from core.config import settings
    from mcp_server import tools

    monkeypatch.setattr(settings, "health_os_tz", "Mars/Olympus")
    assert "not a time zone" in json.loads(tools.salt_and_blood_pressure(30))["error"]
