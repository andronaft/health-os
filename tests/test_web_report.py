"""GET /api/v1/report (#60): the doctor-visit report's data, in the report's language, from approved
values only, with "what changed" since a date. The endpoint runs on the test's own connection, so
everything stays in its rolled-back transaction. Made-up values and the fictional demo patient only."""
import contextlib
import json
from datetime import date, timedelta

import pytest
from sqlalchemy import text
from starlette.testclient import TestClient

import web.app
import web.report
import web.vitals
from analytics import rcv
from core import queries as q
from core.services import (
    add_diagnosis,
    add_medication,
    approve_staged,
    stage_panel,
    stop_medication,
)
from seed.demo import load_demo
from web import report_terms
from web.report import DEFAULT_SINCE_DAYS, TREND_CHARTS, TREND_MIN_POINTS

HEADERS = {"X-Health-OS-Token": "t"}


@pytest.fixture()
def client(conn, monkeypatch):
    @contextlib.contextmanager
    def on_the_test_connection():
        yield conn

    monkeypatch.setattr(web.app, "read_only_snapshot", on_the_test_connection)
    return TestClient(web.app.create_app("t"), base_url="http://127.0.0.1:8765")


@pytest.fixture()
def get(client):
    def fetch(query=""):
        r = client.get(f"/api/v1/report{query}", headers=HEADERS)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        return r.json()

    return fetch


def _today(conn) -> date:
    return conn.execute(text("SELECT now()::date")).scalar()


def _panel(conn, uid, day: date, rows: list[tuple]):
    staged = stage_panel(conn, uid, day, [{"raw_name": n, "value": v, "unit": u, "ref_min": lo,
                                          "ref_max": hi} for n, v, u, lo, hi in rows])
    approve_staged(conn, uid, staged["source_id"])


# ------------------------------------------------------------------ the demo patient


def test_the_demo_patient_in_spanish(conn, get):
    load_demo(conn, today=date.today())
    data = get("?lang=es")
    assert data["lang"] == "es" and data["empty"] is False
    assert data["profile"]["sex"] == "female" and data["profile"]["blood_type"] == "A"
    assert data["allergies"] == [{
        "allergen": "penicillin", "allergen_label": {"text": "Penicilina", "translated": True},
        "reaction": "rash", "reaction_label": {"text": "exantema", "translated": True},
        "severity": "moderate", "verified": True}]
    # current medications only, newest first: the finished iron course is not listed
    assert [m["name"] for m in data["medications"]] == ["Vitamin D3", "Paracetamol", "Cetirizine"]
    # the sheet's words for them: by active substance; "for: …" as the diagnosis it names
    assert [m["label"]["text"] for m in data["medications"]] == [
        "Colecalciferol (vitamina D3)", "Paracetamol", "Cetirizina"]
    cetirizine = data["medications"][2]
    assert cetirizine["prescribed_for_label"] == {"text": "Rinitis alérgica debida a polen",
                                                  "translated": True}
    diagnoses = {d["icd10"]: d for d in data["diagnoses"]}
    assert set(diagnoses) == {"E78.0", "G44.2", "D50.9", "J30.1"}  # the refuted E03.9 is never sent
    assert diagnoses["E78.0"]["verification_status"] == "suspected"
    # a diagnosis is named by its ICD-10 code, in the sheet's language
    assert diagnoses["E78.0"]["label"] == {"text": "Hipercolesterolemia pura", "translated": True}
    assert diagnoses["E78.0"]["name"] == "Hypercholesterolemia"  # the record itself, as entered
    # marker names in the report's language, not the UI's
    out = {r["code"]: r for r in data["out_of_range"]["rows"]}
    assert out["ldl"]["name"] == "Colesterol LDL"
    assert {"ldl", "cholesterol_total", "vitamin_d"} <= set(out)


def test_the_out_of_range_list_is_what_prepare_doctor_visit_calls_still_out_of_range(conn, get):
    # prepare_doctor_visit's still_out_of_range is q.open_results; the tool opens its own
    # connection, which can't see this test's transaction, so compare with the query itself
    uid = load_demo(conn, today=date.today())
    data = get()
    assert ({r["code"] for r in data["out_of_range"]["rows"]}
            == {r["type_code"] for r in q.open_results(conn, uid)["open"]})
    assert data["out_of_range"]["lab_markers_seen"] >= len(data["out_of_range"]["rows"])


def test_pending_values_are_counted_but_never_shown(conn, get):
    uid = load_demo(conn, today=date.today())
    data = get()
    approved = conn.execute(text("SELECT count(*) FROM v_observations WHERE user_id=:u"),
                            {"u": uid}).scalar()
    assert data["approved_values"] == approved
    assert data["pending_values"] == 2  # the demo's unapproved panel: vitamin D 27, ferritin 35
    # the newer vitamin D is pending: the report says so, but shows the approved 22
    vitamin_d = next(r for r in data["out_of_range"]["rows"] if r["code"] == "vitamin_d")
    assert vitamin_d["newer_pending"] is True and vitamin_d["value"] == 22
    body = json.dumps(data)
    assert "ferritin" not in body
    assert all(r["code"] != "vitamin_d" for r in data["changes"]["results"])  # 27 is not a result


def test_the_demo_patient_has_no_untranslated_word_in_spanish_or_ukrainian(conn, get):
    load_demo(conn, today=date.today())
    for lang in ("es", "uk"):
        data = get(f"?lang={lang}")
        labels = [a[k] for a in data["allergies"] for k in ("allergen_label", "reaction_label")]
        labels += [m[k] for m in data["medications"] for k in ("label", "prescribed_for_label")]
        labels += [d["label"] for d in data["diagnoses"]]
        assert all(label["translated"] for label in labels if label), lang


def test_every_out_of_range_value_says_where_it_came_from(conn, get):
    load_demo(conn, today=date.today())
    rows = get("?lang=es")["out_of_range"]["rows"]
    assert rows and all(r["source"]["facility"] == "Demo Lab" for r in rows)
    ldl = next(r for r in rows if r["code"] == "ldl")
    assert ldl["source"]["date"] == ldl["at"][:10]  # the form's date: the panel the value is on
    assert ldl["source"]["channel"] == "mcp"


def test_a_new_result_says_where_it_came_from(conn, user_id, get):
    today = _today(conn)
    _panel(conn, user_id, today - timedelta(days=5), [("LDL", 3.4, "mmol/L", 0, 3.0)])
    (result,) = get(f"?since={(today - timedelta(days=30)).isoformat()}")["changes"]["results"]
    assert result["source"]["date"] == (today - timedelta(days=5)).isoformat()
    assert result["source"]["channel"] == "mcp"


def test_two_forms_of_one_day_never_swap_their_labs(conn, user_id, get):
    """Two labs measured LDL on the same day (values entered per day sit at the same midnight):
    the value printed carries its own lab, never the other form's."""
    day = _today(conn) - timedelta(days=5)
    for facility, value in (("Lab A", 3.4), ("Lab B", 4.1)):
        staged = stage_panel(conn, user_id, day, [{"raw_name": "LDL", "value": value,
                                                   "unit": "mmol/L", "ref_min": 0, "ref_max": 3.0}],
                             facility=facility)
        approve_staged(conn, user_id, staged["source_id"])
    lab_of = dict(conn.execute(text(
        """SELECT value_numeric::float, facility FROM v_observations
           WHERE user_id=:u AND type_code='ldl'"""), {"u": user_id}).all())
    data = get(f"?since={(day - timedelta(days=30)).isoformat()}")
    (row,) = [r for r in data["out_of_range"]["rows"] if r["code"] == "ldl"]
    assert row["source"]["facility"] == lab_of[row["value"]]
    (result,) = [r for r in data["changes"]["results"] if r["code"] == "ldl"]
    assert result["source"]["facility"] == lab_of[result["value"]]


def test_the_unconfirmed_days_are_the_databases_days_not_utcs(conn, user_id, get):
    """A form dated 15 Sep sits at that midnight in the database's zone: east of UTC that is the
    14th in UTC, and the sheet still says the 15th."""
    conn.execute(text("SET LOCAL TimeZone = 'Europe/Kyiv'"))
    day = _today(conn) - timedelta(days=3)
    stage_panel(conn, user_id, day, [{"raw_name": "LDL", "value": 3.4, "unit": "mmol/L"}])
    assert get()["pending_days"]["days"] == [day.isoformat()]


def test_a_reason_naming_a_diagnosis_in_question_keeps_its_status(conn, user_id, get):
    today = _today(conn)
    add_diagnosis(conn, user_id, "Hypertension", icd10_code="I10", diagnosed_at=today,
                  verification_status="suspected")
    add_medication(conn, user_id, "Made-up tablet", start_date=today,
                   prescribed_for="  hypertension ")
    (med,) = get("?lang=es")["medications"]
    assert med["prescribed_for_label"] == {"text": "Hipertensión esencial (primaria)",
                                           "translated": True}
    assert med["prescribed_for_status"] == {"clinical_status": "active",
                                            "verification_status": "suspected"}


def test_the_sheet_names_the_days_of_values_still_unconfirmed(conn, get):
    load_demo(conn, today=date.today())
    data = get()
    assert data["pending_values"] == 2
    assert len(data["pending_days"]["days"]) == 1 and data["pending_days"]["more"] is False


def test_blood_pressure_is_the_vitals_pages_own_esh_diary(conn, get):
    load_demo(conn, today=date.today())
    bp = web.report.report(conn, "es")["blood_pressure"]
    assert bp["diary"] == web.vitals.vitals(conn)["blood_pressure"]["diaries"][0]
    assert bp["diary"]["followed"] is True and bp["diary"]["mean"]["n"] > 0
    mean = bp["diary"]["mean"]
    assert bp["above_threshold"] is (mean["systolic"] >= 135 or mean["diastolic"] >= 85)
    assert bp["threshold"] == {"systolic": 135, "diastolic": 85}


def test_without_a_diary_there_is_no_blood_pressure_number(conn, user_id, get):
    bp = get()["blood_pressure"]
    assert bp["diary"] is None and bp["above_threshold"] is None


def test_terms_are_translated_only_when_the_dictionary_knows_them():
    assert report_terms.medication("  CETIRIZINE ", "uk") == {"text": "Цетиризин", "translated": True}
    assert report_terms.medication("Парацетамол", "es") == {"text": "Paracetamol", "translated": True}
    assert report_terms.allergen("Penicillin", "es")["text"] == "Penicilina"
    assert report_terms.reaction("hives", "es")["text"] == "urticaria"
    assert report_terms.diagnosis("Hay  FEVER", "j30.1", "uk")["text"].startswith("Алергічний")
    # a code whose title says something else than the name entered: the user's words, not the code's
    assert report_terms.diagnosis("Migraine", "I10", "es") == {"text": "Migraine", "translated": False}
    assert report_terms.key("Tension’type   Headache ") == report_terms.key("tension'type headache")
    # unknown: as entered, never a guess; nothing: nothing
    assert report_terms.medication("Made-up tablet", "es") == {"text": "Made-up tablet",
                                                              "translated": False}
    assert report_terms.diagnosis("Made-up condition", "Z99.9", "es") == {
        "text": "Made-up condition", "translated": False}
    assert report_terms.reaction(None, "es") is None


def test_every_dictionary_entry_has_all_three_languages():
    tables = [report_terms.MEDICATIONS, report_terms.ALLERGENS, report_terms.REACTIONS]
    for names in [n for table in tables for n, _ in table] + list(report_terms.DIAGNOSES.values()):
        assert set(names) == {"en", "uk", "es"} and all(names.values()), names


def test_trend_charts_are_few_and_out_of_range_markers_come_first(conn, get):
    load_demo(conn, today=date.today())
    trends = get()["trends"]
    assert 0 < len(trends) <= TREND_CHARTS
    assert all(len(t["points"]) >= TREND_MIN_POINTS for t in trends)
    assert trends[0]["code"] in {"ldl", "cholesterol_total"}
    dates = [p["at"] for p in trends[0]["points"]]
    assert dates == sorted(dates)  # oldest first
    ldl = next(t for t in trends if t["code"] == "ldl")
    assert ldl["ref_max"] == 3.0 and ldl["unit"] == "mmol/L"
    assert ldl["change"]["rcv"] == 22.9 and ldl["change"]["significant"] is False


# ------------------------------------------------------------------ the since date


def test_since_defaults_to_six_months_without_a_visit(conn, user_id, get):
    changes = get()["changes"]
    assert changes["since_source"] == "default" and changes["last_visit"] is None
    assert changes["since"] == (_today(conn) - timedelta(days=DEFAULT_SINCE_DAYS)).isoformat()


def test_since_defaults_to_the_last_visit_on_record(conn, user_id, get):
    today = _today(conn)
    for days_ago in (200, 40):
        conn.execute(text("INSERT INTO doctor_visits (user_id, visit_date) VALUES (:u, :d)"),
                     {"u": user_id, "d": today - timedelta(days=days_ago)})
    # a visit booked for later is not the last visit
    conn.execute(text("INSERT INTO doctor_visits (user_id, visit_date) VALUES (:u, :d)"),
                 {"u": user_id, "d": today + timedelta(days=10)})
    changes = get()["changes"]
    assert changes["since_source"] == "visit"
    assert changes["since"] == changes["last_visit"] == (today - timedelta(days=40)).isoformat()


def test_a_chosen_since_date_wins(conn, user_id, get):
    changes = get("?since=2026-01-15")["changes"]
    assert changes["since"] == "2026-01-15" and changes["since_source"] == "chosen"


@pytest.mark.parametrize("since", ["yesterday", "2026-13-01", "15.01.2026"])
def test_a_since_that_is_no_date_is_refused(conn, client, since):
    r = client.get(f"/api/v1/report?since={since}", headers=HEADERS)
    assert r.status_code == 400


def test_what_changed_since_a_date(conn, user_id, get):
    today = _today(conn)
    since = today - timedelta(days=30)
    _panel(conn, user_id, today - timedelta(days=90), [
        ("LDL", 2.8, "mmol/L", 0, 3.0),            # in range → out of range
        ("Vitamin D", 18, "ng/mL", 30, 100),       # out of range → back in range
        ("Glucose", 4.4, "mmol/L", 3.9, 5.6),      # in range → in range, +27 %: past the RCV
    ])
    _panel(conn, user_id, today - timedelta(days=5), [
        ("LDL", 3.4, "mmol/L", 0, 3.0),
        ("Vitamin D", 41, "ng/mL", 30, 100),
        ("Glucose", 5.6, "mmol/L", 3.9, 5.6),
        ("TSH", 2.0, "mIU/L", 0.4, 4.0),           # first measurement
    ])
    old = add_medication(conn, user_id, "Made-up statin", start_date=today - timedelta(days=400))
    stop_medication(conn, user_id, old, end_date=today - timedelta(days=10))
    add_medication(conn, user_id, "Made-up supplement", start_date=today - timedelta(days=3),
                   product_type="supplement")
    add_medication(conn, user_id, "Long-standing tablet", start_date=today - timedelta(days=900))
    add_diagnosis(conn, user_id, "Made-up condition", diagnosed_at=today - timedelta(days=2))
    add_diagnosis(conn, user_id, "Old condition", diagnosed_at=today - timedelta(days=700))

    changes = get(f"?since={since.isoformat()}")["changes"]
    by_code = {r["code"]: r for r in changes["results"]}
    assert set(by_code) == {"ldl", "vitamin_d", "glucose", "tsh"}
    assert by_code["ldl"]["moved"] == "out_of_range"
    assert by_code["ldl"]["before"]["value"] == 2.8 and by_code["ldl"]["value"] == 3.4
    assert by_code["vitamin_d"]["moved"] == "into_range"
    assert by_code["tsh"]["before"] is None and by_code["tsh"]["moved"] is None
    # what crossed its range comes first
    assert {r["code"] for r in changes["results"][:2]} == {"ldl", "vitamin_d"}
    # a change is judged only where a CVi is cited
    assert by_code["glucose"]["change"]["significant"] is True
    assert by_code["ldl"]["change"]["significant"] is False  # +21.4 %, under the RCV of 22.9 %
    assert by_code["vitamin_d"]["change"] is None and by_code["tsh"]["change"] is None

    meds = changes["medications"]
    assert [m["name"] for m in meds["started"]] == ["Made-up supplement"]
    assert [m["name"] for m in meds["stopped"]] == ["Made-up statin"]
    assert meds["stopped"][0]["end_date"] == (today - timedelta(days=10)).isoformat()
    assert [d["name"] for d in changes["diagnoses"]] == ["Made-up condition"]


def test_a_refuted_diagnosis_is_in_no_list(conn, user_id, get):
    today = _today(conn)
    add_diagnosis(conn, user_id, "Ruled-out condition", diagnosed_at=today - timedelta(days=2),
                  verification_status="refuted")
    add_diagnosis(conn, user_id, "Kept condition", diagnosed_at=today - timedelta(days=2))
    data = get()
    assert [d["name"] for d in data["diagnoses"]] == ["Kept condition"]
    assert [d["name"] for d in data["changes"]["diagnoses"]] == ["Kept condition"]
    assert "Ruled-out" not in json.dumps(data)


def test_the_since_day_itself_is_included(conn, user_id, get):
    since = _today(conn) - timedelta(days=30)
    _panel(conn, user_id, since - timedelta(days=1), [("HDL", 1.4, "mmol/L", 1.2, None)])
    _panel(conn, user_id, since, [("LDL", 2.5, "mmol/L", 0, 3.0)])
    results = get(f"?since={since.isoformat()}")["changes"]["results"]
    assert [r["code"] for r in results] == ["ldl"]  # the day before is not new; the day is


def test_today_is_the_users_day_not_utcs(conn, user_id, client):
    utc_now = conn.execute(text("SELECT now()")).scalar()
    for zone, hours in (("Pacific/Kiritimati", 14), ("Pacific/Pago_Pago", -11)):
        r = client.get(f"/api/v1/report?tz={zone}", headers=HEADERS)
        assert r.status_code == 200, r.text
        local_today = (utc_now + timedelta(hours=hours)).date()
        data = r.json()
        assert data["generated_at"][:10] == local_today.isoformat()
        assert data["changes"]["since"] == (local_today
                                            - timedelta(days=DEFAULT_SINCE_DAYS)).isoformat()


@pytest.mark.parametrize("tz", ["Mars/Olympus", "../etc", "UTC+1"])
def test_a_tz_that_is_no_zone_is_refused(conn, client, tz):
    assert client.get(f"/api/v1/report?tz={tz}", headers=HEADERS).status_code == 400


def test_a_medication_stopped_without_a_date_is_listed_as_such(conn, user_id, get):
    add_medication(conn, user_id, "Undated stop", start_date=_today(conn) - timedelta(days=900),
                   status="stopped")
    data = get()
    assert all(m["name"] != "Undated stop" for m in data["medications"])
    meds = data["changes"]["medications"]
    assert [m["name"] for m in meds["stopped_undated"]] == ["Undated stop"]
    assert meds["stopped"] == []


def test_a_cut_list_says_it_is_cut(conn, user_id, get, monkeypatch):
    today = _today(conn)
    for i in range(3):
        add_medication(conn, user_id, f"Tablet {i}", start_date=today - timedelta(days=i))
    monkeypatch.setattr(q, "MAX_ROWS", 2)
    monkeypatch.setattr(q.view_rows, "__defaults__", (2,))
    data = get()
    assert len(data["medications"]) == 2
    assert data["truncated"] == {"medications": True, "diagnoses": False, "limit": 2}


def test_values_before_the_since_date_are_not_new_results(conn, user_id, get):
    today = _today(conn)
    _panel(conn, user_id, today - timedelta(days=90), [("HDL", 1.4, "mmol/L", 1.2, None)])
    changes = get(f"?since={(today - timedelta(days=30)).isoformat()}")["changes"]
    assert changes["results"] == []


def test_a_database_without_a_user_is_an_empty_report(conn, get, monkeypatch):
    monkeypatch.setattr(web.report.q, "user_id", lambda conn: None)
    data = get()
    assert data["empty"] is True and data["approved_values"] == 0


# ------------------------------------------------------------------ the reference change value


def test_rcv_from_the_cited_within_subject_cv():
    # √2 · 1.96 · √(7.4² + 3.7²) = 22.9 %
    assert round(rcv.rcv_percent(7.4), 1) == 22.9
    assert round(rcv.rcv_percent(5.3), 1) == 16.4
    assert round(rcv.rcv_percent(4.6, cva=0), 1) == round(2 ** 0.5 * 1.96 * 4.6, 1)


def test_a_change_is_judged_only_with_a_cited_number():
    assert rcv.compare("ldl", 3.5, 3.8)["significant"] is False      # +8.6 %
    assert rcv.compare("ldl", 3.0, 3.8)["significant"] is True       # +26.7 %
    assert rcv.compare("ldl", 3.8, 3.0)["percent"] == -21.1
    assert rcv.compare("ferritin", 30, 90) is None                   # no cited CVi: no verdict
    assert rcv.compare("ldl", None, 3.8) is None
    assert rcv.compare("ldl", 0, 3.8) is None
    for code, (cvi, source) in rcv.WITHIN_SUBJECT_CV.items():
        assert 0 < cvi < 50 and "EFLM" in source, code
