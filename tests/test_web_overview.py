"""GET /api/v1/overview (#54): matches get_health_summary, says only what's there, and is read-only.

The endpoint runs on the test's own connection, so everything stays in its rolled-back transaction.
Made-up values and the fictional demo patient only."""
import contextlib
import json
import re
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError
from starlette.testclient import TestClient

import web.app
import web.vitals
from analytics.screening import for_user
from core.health_summary import build
from core.services import (
    approve_staged,
    ingest_observation,
    stage_panel,
    upsert_profile,
)
from safety.critical_values import GENERIC, MESSAGES
from safety.policy import DISCLAIMER
from seed.demo import load_demo
from web.vitals import vitals as read_vitals

HEADERS = {"X-Health-OS-Token": "t"}


@pytest.fixture()
def get(conn, monkeypatch):
    @contextlib.contextmanager
    def on_the_test_connection():
        yield conn

    monkeypatch.setattr(web.app, "read_only_snapshot", on_the_test_connection)
    client = TestClient(web.app.create_app("t"), base_url="http://127.0.0.1:8765")

    def fetch(query=""):
        r = client.get(f"/api/v1/overview{query}", headers=HEADERS)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        return r.json()

    return fetch


@pytest.fixture()
def demo(conn):
    return load_demo(conn, today=date.today())


def _days_ago(n: int, hour: int = 8) -> datetime:
    day = datetime.now(UTC) - timedelta(days=n)
    return day.replace(hour=hour, minute=0, second=0, microsecond=0)


def _wearable(conn, uid, code: str, value: float, at: datetime, *, ref_max=None, status=None):
    """A daily value as scripts/import_garmin.py writes it: straight in, approved."""
    source = conn.execute(text(
        """INSERT INTO ingestion_sources (user_id, channel, extracted_by, review_status)
           VALUES (:u, 'device', 'test', 'approved') RETURNING id"""), {"u": uid}).scalar()
    conn.execute(text(
        """INSERT INTO observations (user_id, type_id, effective_at, time_precision, value_numeric,
               value_canonical, ref_max, status, review_status, source_id)
           SELECT :u, id, :at, 'date', :v, :v, :max, :st, 'approved', :s
           FROM observation_types WHERE code = :c"""),
        {"u": uid, "c": code, "at": at, "v": value, "max": ref_max, "st": status, "s": source})


def _by_code(rows):
    return {row["code"]: row for row in rows}


# ---- the demo patient matches get_health_summary ------------------------------------------------

def test_profile_matches_the_summary(conn, demo, get):
    profile = get()["profile"]
    assert f"**Profile:** {profile['sex']}, {profile['age']} yr" in build(conn, demo).text
    assert profile["missing"] == []


def test_allergies_match_the_summary(conn, demo, get):
    data = get()
    summary = build(conn, demo)
    assert summary.valid, summary.issues
    assert summary.counts["allergies"] == len(data["allergies"])
    assert f"**{data['allergies'][0]['allergen']}** — {data['allergies'][0]['reaction']}" in summary.text
    # the rest of the record lives on its own pages now, not on Today
    assert not {"diagnoses", "medications", "habits", "tiles", "events"} & set(data)


def test_pending_and_recency_match_the_summary(conn, demo, get):
    data = get()
    text_out = build(conn, demo).text
    pending = data["attention"]["pending"]
    assert f"Awaiting review ({pending['total']} values, not yet facts)" in text_out
    assert data["attention"]["critical"] == []
    assert f"Last lab panel: {data['coverage']['last_panel']}" in text_out
    assert "Not checked in a long time" not in text_out
    assert data["attention"]["not_checked"]["rows"] == []


def test_screening_matches_the_calendar(conn, demo, get):
    screening = get()["attention"]["screening"]
    calendar = {r["code"]: r["status"] for r in for_user(conn, demo)["recommendations"]}
    assert screening["available"] is True
    assert screening["overdue"] == []
    assert {r["code"] for r in screening["no_record"]} == {
        code for code, status in calendar.items() if status == "due"}
    assert "bp" not in {r["code"] for r in screening["no_record"]}  # the demo has measured it


def test_the_demo_markers_add_up(demo, get):
    data = get()
    # 9 lab markers: LDL, total cholesterol high, vitamin D low, 6 in range; BP, weight and the
    # watch's 12 daily measures have no range
    assert data["coverage"] == {"recorded": 24, "with_range": 9, "in_range": 6, "out_of_range": 3,
                                "no_range": 15, "last_panel": data["coverage"]["last_panel"]}
    rows = _by_code(data["attention"]["out_of_range"])
    assert {code: row["status"] for code, row in rows.items()} == {
        "ldl": "high", "cholesterol_total": "high", "vitamin_d": "low"}
    assert rows["ldl"]["value"] == 3.8 and rows["ldl"]["unit"] == "mmol/L"
    assert rows["ldl"]["ref_max"] == 3.0
    assert rows["ldl"]["name"] == "LDL cholesterol"  # the English name, not name_uk
    assert rows["ldl"]["category"] == "lab"  # the page links it to its Labs page
    # out of range since when, and whether a newer value waits (q.open_results)
    assert rows["ldl"]["streak"] >= 1 and rows["ldl"]["since"] is not None
    assert rows["ldl"]["newer_pending"] is False
    assert rows["vitamin_d"]["newer_pending"] is True  # the demo's newer vitamin D is pending
    # the demo's check-up visit came after the cholesterol results: Today asks if they were shown
    assert rows["ldl"]["visit_after"] is not None and rows["ldl"]["visit_after"] > rows["ldl"]["at"]
    assert rows["ldl"]["visit_id"]


# ---- pending values never look like facts --------------------------------------------------------

def test_a_pending_value_reaches_only_the_pending_list(demo, get):
    data = get()
    pending = data["attention"]["pending"]
    # one line for the form they came in, without their numbers: those wait on the review page
    assert pending["total"] == 2
    [source] = pending["sources"]
    assert source["total"] == 2 and source["facility"] == "Demo Lab" and source["alarming"] == 0
    assert "rows" not in source
    # vitamin D stays at its latest approved value, and ferritin, only ever pending, isn't counted
    assert _by_code(data["attention"]["out_of_range"])["vitamin_d"]["value"] == 22
    assert "ferritin" not in _by_code(data["attention"]["out_of_range"])
    assert data["coverage"]["recorded"] == 24


def test_a_pending_blood_pressure_stays_out_of_the_figure(conn, user_id, get):
    ingest_observation(conn, user_id, "Systolic", 200, "mmHg", effective_at=_days_ago(1),
                       review_status="pending")
    bp = get()["blood_pressure"]
    assert bp["readings"] == 0 and bp["diary"] is None and bp["pending_values"] == 1


def test_a_panel_under_review_is_one_pencil_line_with_its_date(conn, user_id, get):
    today = date.today()
    rows = [{"raw_name": "HDL", "value": 1.3, "unit": "mmol/L", "ref_min": 1.2, "ref_max": None}]
    approved = stage_panel(conn, user_id, today - timedelta(days=40), rows)
    approve_staged(conn, user_id, approved["source_id"])
    stage_panel(conn, user_id, today - timedelta(days=2), rows)
    [source] = get()["attention"]["pending"]["sources"]
    assert source["panel_date"] == str(today - timedelta(days=2)) and source["total"] == 1


# ---- critical values come with the escalation text ----------------------------------------------

@pytest.fixture()
def critical_panel(conn, user_id):
    rows = [{"raw_name": "Potassium", "value": 6.9, "unit": "mmol/L", "ref_min": 3.5, "ref_max": 5.1}]
    return stage_panel(conn, user_id, date.today() - timedelta(days=1), rows)


def test_a_pending_critical_value_shows_with_its_message(conn, user_id, critical_panel, get):
    data = get()
    [row] = data["attention"]["critical"]
    assert row["code"] == "potassium" and row["value"] == 6.9 and row["pending"] is True
    assert row["message"] == MESSAGES["potassium"]["en"]
    assert data["attention"]["disclaimer"] == DISCLAIMER
    assert "CRITICAL value" in build(conn, user_id).text  # the summary says it too
    assert data["attention"]["pending"]["sources"][0]["alarming"] == 1
    assert data["coverage"]["recorded"] == 0  # still not a fact
    # the rule engine checked it before review, and said so in the receipt
    assert data["receipt"] | {"since": None} == {"since": None, "checked": 1, "panels": 1, "fired": 1}


def test_an_approved_critical_value_stays_out_of_the_plain_list(conn, user_id, critical_panel, get):
    approve_staged(conn, user_id, critical_panel["source_id"])
    data = get()
    [row] = data["attention"]["critical"]
    assert row["pending"] is False and row["status"] == "critical"
    assert data["attention"]["out_of_range"] == []
    assert data["coverage"]["out_of_range"] == 1 and data["coverage"]["recorded"] == 1


@pytest.mark.parametrize("lang, needle", [("uk", "Критичний калій"), ("es", "Potasio crítico"),
                                          ("en", "Critical potassium"), ("xx", "Critical potassium")])
def test_the_escalation_text_and_names_follow_the_language(critical_panel, get, lang, needle):
    data = get(f"?lang={lang}")
    assert needle in data["attention"]["critical"][0]["message"]
    expected = {"uk": "Калій", "es": "Potasio"}.get(lang, "Potassium")
    assert expected in data["attention"]["critical"][0]["name"]


def test_a_critical_marker_without_its_own_text_gets_the_generic_one(conn, user_id, get):
    _wearable(conn, user_id, "hdl", 9.9, _days_ago(1), status="critical")
    assert get()["attention"]["critical"][0]["message"] == GENERIC["en"]


def test_a_unit_it_cannot_read_is_alarming_too(conn, user_id, get):
    rows = [{"raw_name": "Калій", "value": 6.8, "unit": "mmol per liter"}]
    stage_panel(conn, user_id, date.today() - timedelta(days=1), rows)
    [row] = get()["attention"]["critical"]
    assert row["unverifiable"] is True and row["pending"] is True and row["message"] is None
    assert "critical check impossible" in build(conn, user_id).text


def test_a_marker_it_does_not_recognize_is_counted_on_its_line(conn, user_id, get):
    ingest_observation(conn, user_id, "Sample marker XYZ", 1.5, "u", effective_at=_days_ago(1),
                       review_status="pending")
    [source] = get()["attention"]["pending"]["sources"]
    assert source["unmapped"] == 1 and source["total"] == 1


# ---- home blood pressure is the Vitals page's number ---------------------------------------------

def _json(value):
    """As the API sends it: dates as ISO strings."""
    return json.loads(web.app.ApiResponse(value).body)


def _vitals_diary(conn, tz=None):
    return read_vitals(conn, "en", 30, tz)["blood_pressure"]["diaries"][0]


def test_home_blood_pressure_is_the_vitals_figure_by_the_protocol(conn, demo, get):
    bp = get()["blood_pressure"]
    assert bp["unit"] == "mmHg" and bp["threshold"] == {"systolic": 135, "diastolic": 85}
    diary = bp["diary"]
    # the very diary the Vitals page shows first: same days, same check, same mean
    assert diary == _json(_vitals_diary(conn))
    assert diary["followed"] is True
    # ESH: day one of the diary is left out of the mean, and only morning and evening count
    assert diary["mean"]["from_day"] > diary["first_day"]
    assert diary["mean"]["n"] == diary["counted_days"] * 4


def test_the_diary_is_read_in_the_browsers_zone(conn, demo, get):
    zone = "Pacific/Kiritimati"  # UTC+14: the demo's days and sessions move there
    assert get(f"?tz={zone}")["blood_pressure"]["diary"] == _json(
        _vitals_diary(conn, web.app.parse_tz(zone)))


@pytest.mark.parametrize("zone", ["Etc/Unknown", "Not/AZone", "../etc"])
def test_an_unknown_zone_never_hides_the_page(conn, user_id, critical_panel, get, zone):
    """Chrome can send Etc/Unknown, or a zone newer than this server's tzdata: the page that shows
    critical values must answer anyway, in the database's zone, and say so."""
    data = get(f"?tz={zone}")
    assert data["attention"]["critical"][0]["code"] == "potassium"
    bp = data["blood_pressure"]
    assert bp["unknown_tz"] == zone and bp["tz"] == web.vitals._db_zone(conn).key
    assert get()["blood_pressure"]["unknown_tz"] is None


def test_a_critical_value_without_a_range_is_not_in_the_ranged_count(conn, user_id, get):
    _wearable(conn, user_id, "hdl", 9.9, _days_ago(1), status="critical")  # no range on its form
    data = get()
    assert data["attention"]["critical"][0]["code"] == "hdl"
    assert data["coverage"] | {"last_panel": None} == {
        "recorded": 1, "with_range": 0, "in_range": 0, "out_of_range": 0, "no_range": 1,
        "last_panel": None}


@pytest.mark.parametrize("db_zone", ["Europe/Madrid", "UTC", "America/New_York"])
def test_a_visit_on_the_day_of_the_draw_is_not_after_it(conn, user_id, get, db_zone):
    """A visit has a day; a date-only lab value sits at its local midnight. Compared by date, so the
    same day is never "after", whatever the database's zone."""
    conn.execute(text(f"SET LOCAL TimeZone = '{db_zone}'"))
    drawn = date.today() - timedelta(days=20)
    rows = [{"raw_name": "LDL", "value": 4.1, "unit": "mmol/L", "ref_min": None, "ref_max": 3.0}]
    approve_staged(conn, user_id, stage_panel(conn, user_id, drawn, rows)["source_id"])
    conn.execute(text("INSERT INTO doctor_visits (user_id, visit_date) VALUES (:u, :d)"),
                 {"u": user_id, "d": drawn})
    assert _by_code(get()["attention"]["out_of_range"])["ldl"]["visit_after"] is None
    conn.execute(text("INSERT INTO doctor_visits (user_id, visit_date) VALUES (:u, :d)"),
                 {"u": user_id, "d": drawn + timedelta(days=1)})
    assert _by_code(get()["attention"]["out_of_range"])["ldl"]["visit_after"] == str(
        drawn + timedelta(days=1))


def test_a_week_of_single_readings_has_no_figure(conn, user_id, get):
    for days_ago in range(6):
        ingest_observation(conn, user_id, "Systolic", 130, "mmHg", effective_at=_days_ago(days_ago))
        ingest_observation(conn, user_id, "Diastolic", 80, "mmHg", effective_at=_days_ago(days_ago))
    bp = get()["blood_pressure"]
    # one reading a day is no protocol: no mean that would pass for its number
    assert bp["readings"] == 6 and bp["diary"]["followed"] is False and bp["diary"]["mean"] is None


# ---- the receipt ----------------------------------------------------------------------------------

def test_the_receipt_counts_only_values_with_a_threshold_in_the_window(conn, user_id, get):
    rows = [{"raw_name": "Potassium", "value": 4.4, "unit": "mmol/L", "ref_min": 3.5, "ref_max": 5.1},
            {"raw_name": "HDL", "value": 1.3, "unit": "mmol/L", "ref_min": 1.2, "ref_max": None}]
    stage_panel(conn, user_id, date.today() - timedelta(days=3), rows)
    stage_panel(conn, user_id, date.today() - timedelta(days=60), rows[:1])  # before the window
    receipt = get()["receipt"]
    assert (receipt["checked"], receipt["panels"], receipt["fired"]) == (1, 1, 0)


def test_the_demo_receipt_says_nothing_was_checked_this_month(demo, get):
    receipt = get()["receipt"]
    # the demo's last approved panel is two months old; the pending one has no critical markers
    assert (receipt["checked"], receipt["fired"]) == (0, 0)


# ---- what's missing is said -----------------------------------------------------------------------

def test_no_profile_says_what_is_missing(user_id, get):
    data = get()
    assert data["profile"]["missing"] == ["date_of_birth", "sex"]
    assert data["profile"]["age"] is None
    assert data["attention"]["screening"] == {"available": False, "overdue": [], "no_record": []}
    assert data["coverage"]["recorded"] == 0
    # "never" is a fact too, and with nothing measured it holds for everything the check watches
    rows = data["attention"]["not_checked"]["rows"]
    assert len(rows) == data["attention"]["not_checked"]["watched"]
    assert all(row["last"] is None for row in rows)


def test_no_user_yet_still_answers(monkeypatch, get):
    monkeypatch.setattr("core.queries.user_id", lambda conn: None)
    data = get()
    assert data["profile"]["missing"] == ["date_of_birth", "sex"]
    assert data["coverage"]["recorded"] == 0 and data["attention"]["pending"]["total"] == 0
    assert data["blood_pressure"]["diary"] is None and data["receipt"]["checked"] == 0


def test_an_overdue_screening_is_listed(conn, user_id, get):
    upsert_profile(conn, user_id, date_of_birth=date(1985, 1, 1), sex="female")
    ingest_observation(conn, user_id, "Systolic", 120, "mmHg", effective_at=_days_ago(800))
    screening = get()["attention"]["screening"]
    assert [r["code"] for r in screening["overdue"]] == ["bp"]
    assert screening["overdue"][0]["last_done"] == str(_days_ago(800).date())


def test_an_old_check_is_listed_like_in_the_summary(conn, user_id, get):
    ingest_observation(conn, user_id, "Glucose", 5.0, "mmol/L", effective_at=_days_ago(500))
    rows = _by_code(get()["attention"]["not_checked"]["rows"])
    assert rows["glucose"]["months"] == 16
    assert rows["glucose"]["name"] == "Glucose"
    assert "Glucose: last ~16 mo. ago" in build(conn, user_id).text


# ---- a read-only API ------------------------------------------------------------------------------

def test_overview_needs_the_session_token():
    client = TestClient(web.app.create_app("t"), base_url="http://127.0.0.1:8765")
    assert client.get("/api/v1/overview").status_code == 403
    assert client.post("/api/v1/overview", headers=HEADERS).status_code == 405


@pytest.mark.integration
def test_the_snapshot_refuses_writes():
    with web.app.read_only_snapshot() as conn:
        with pytest.raises(DBAPIError, match="read-only transaction"):
            conn.execute(text("INSERT INTO users DEFAULT VALUES"))


@pytest.mark.integration
def test_overview_runs_on_a_real_snapshot():
    client = TestClient(web.app.create_app("t"), base_url="http://127.0.0.1:8765")
    r = client.get("/api/v1/overview", headers=HEADERS)
    assert r.status_code == 200 and r.json()["window"]["days"] == 30


def test_an_unreachable_database_is_a_503_that_says_so(monkeypatch):
    class Down:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(web.app, "engine", Down())
    client = TestClient(web.app.create_app("t"), base_url="http://127.0.0.1:8765")
    r = client.get("/api/v1/overview", headers=HEADERS)
    assert r.status_code == 503 and r.json() == {"error": "database unreachable"}
    assert "connection refused" not in r.text


def test_nothing_in_the_answer_reassures(demo, get):
    assert not re.search(r"everything is normal|all normal|all good|no problems",
                         str(get()).lower())


def test_an_approved_limit_value_stays_in_the_critical_section(conn, user_id, get):
    """Approving ">5" potassium is no critical check: it stays at the top of the page."""
    from datetime import date

    from core.services import approve_staged, stage_panel

    staged = stage_panel(conn, user_id, date(2026, 11, 1),
                         [{"raw_name": "Potassium", "value": ">5", "unit": "mmol/L",
                           "ref_min": 3.5, "ref_max": 5.1}], alerter=lambda *a: None)
    approve_staged(conn, user_id, staged["source_id"])
    rows = get()["attention"]["critical"]
    assert [(r["code"], r["comparator"], r["pending"], r["unverifiable"], r["limit"])
            for r in rows] == [("potassium", ">", False, True, True)]
