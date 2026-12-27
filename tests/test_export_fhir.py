import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from scripts.export_fhir import build_bundle, read_record, write_bundle


class TestExport(TestCase):
    def test_form_units_limits_and_date_precision(self):
        row = dict(id=uuid4(), type_code="tsh", loinc_code="3016-3", result_status="final",
                   effective_at=datetime(2026, 1, 1, tzinfo=UTC), time_precision="date",
                   value_numeric=Decimal("0.1"), comparator="<", unit="mIU/L",
                   ref_min=0, ref_max=Decimal("4.5"), value_canonical=99)
        entries = build_bundle(uuid4(), observations=[row])["entry"]
        obs = entries[1]["resource"]
        assert obs["subject"]["reference"] == entries[0]["fullUrl"]
        assert obs["effectiveDateTime"] == "2026-01-01"
        assert obs["code"]["coding"] == [{"system": "http://loinc.org", "code": "3016-3"}]
        assert obs["valueQuantity"] == {"value": 0.1, "comparator": "<", "unit": "mIU/L",
                                         "system": "http://unitsofmeasure.org", "code": "m[IU]/L"}
        bounds = obs["referenceRange"][0]
        assert bounds["low"]["value"] == 0
        assert bounds["high"]["value"] == 4.5
        assert bounds["high"]["code"] == "m[IU]/L"
        assert "comparator" not in bounds["low"]

    def test_text_and_unknown_unit_are_not_assigned_invented_codes(self):
        base = dict(type_code="example", loinc_code=None, result_status="final",
                    effective_at=datetime(2026, 1, 1, 13, tzinfo=UTC), time_precision="datetime",
                    ref_min=None, ref_max=None, comparator=None)
        rows = [dict(base, id=uuid4(), value_numeric=None, value_text="negative", unit=None),
                dict(base, id=uuid4(), value_numeric=0, unit="custom")]
        _, text, number = build_bundle(uuid4(), observations=rows)["entry"]
        assert text["resource"]["valueString"] == "negative"
        assert text["resource"]["code"] == {"text": "example"}
        assert text["resource"]["effectiveDateTime"] == "2026-01-01T13:00:00+00:00"
        assert "referenceRange" not in text["resource"]
        assert number["resource"]["valueQuantity"] == {"value": 0, "unit": "custom"}

    def test_resources_reference_the_same_patient_without_confirming_suspicions(self):
        condition = dict(id=uuid4(), diagnosis_name="Example", clinical_status="active",
                         verification_status="suspected", diagnosed_at=date(2025, 2, 3),
                         icd10_code=None)
        medication = dict(id=uuid4(), medication_name="Example", start_date=date(2026, 1, 1),
                          route="oral", dose_amount=Decimal("10"), dose_unit="mg",
                          times_per_day=1, dosing_pattern="as_needed", atc_code=None)
        allergy = dict(id=uuid4(), allergen="Example", verified=False, reaction="rash",
                       severity="Moderate")
        bundle = build_bundle(uuid4(), diagnoses=[condition], medications=[medication],
                              allergies=[allergy])
        assert bundle["type"] == "collection"
        patient, diagnosis, drug, reaction = bundle["entry"]
        assert patient["resource"]["resourceType"] == "Patient"
        assert patient["fullUrl"] == "urn:uuid:" + patient["resource"]["id"]
        for entry in (diagnosis, drug, reaction):
            resource = entry["resource"]
            assert resource.get("subject", resource.get("patient")) == {"reference": patient["fullUrl"]}
        for entry in (diagnosis, reaction):
            assert entry["resource"]["verificationStatus"]["coding"][0]["code"] == "unconfirmed"
        assert drug["resource"]["dosage"][0]["asNeededBoolean"] is True
        assert reaction["resource"]["reaction"][0]["severity"] == "moderate"

    def test_severity_without_a_manifestation_is_not_lost(self):
        allergy = dict(id=uuid4(), allergen="Synthetic", verified=True, reaction=None,
                       severity="severe")
        resource = build_bundle(uuid4(), allergies=[allergy])["entry"][1]["resource"]
        assert "reaction" not in resource
        assert resource["note"] == [{"text": "Severity: severe"}]

    def test_empty_qualitative_value_does_not_emit_an_empty_fhir_string(self):
        row = dict(id=uuid4(), type_code="example", loinc_code=None, result_status="unmapped",
                   effective_at=datetime(2026, 1, 1, tzinfo=UTC), time_precision="date",
                   value_numeric=None, value_text="  ", unit=None, ref_min=None, ref_max=None)
        resource = build_bundle(uuid4(), observations=[row])["entry"][1]["resource"]
        assert resource["status"] == "unknown"
        assert "valueString" not in resource

    def test_file_is_private_and_never_overwrites_even_through_symlink(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "record.json"
            bundle = build_bundle(uuid4())
            write_bundle(path, bundle)
            assert S_IMODE(path.stat().st_mode) == 0o600
            alias = path.with_name("alias")
            alias.symlink_to(path)
            for existing in (path, alias):
                with self.assertRaises(FileExistsError):
                    write_bundle(existing, {})
            assert json.loads(path.read_text(encoding="utf-8")) == bundle

    def test_failed_serialization_leaves_no_partial_record(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "record.json"
            with self.assertRaises(ValueError):
                write_bundle(path, {"bad": float("nan")})
            assert not list(path.parent.iterdir())


def test_demo_only_exports_approved_observations(conn):
    from sqlalchemy import text

    from seed.demo import load_demo

    load_demo(conn, today=date(2026, 1, 15))
    bundle, pending = read_record(conn)
    assert pending == 2
    resources = [entry["resource"] for entry in bundle["entry"]]
    assert {r["resourceType"] for r in resources} == {
        "Patient", "Observation", "MedicationStatement", "Condition", "AllergyIntolerance"}
    approved = conn.execute(text("SELECT id FROM v_observations")).scalars()
    assert {r["id"] for r in resources if r["resourceType"] == "Observation"} == {
        str(oid) for oid in approved}
    assert sum(r["resourceType"] == "MedicationStatement" for r in resources) == 3
