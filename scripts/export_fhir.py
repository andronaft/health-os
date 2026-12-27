"""Export one local record as a FHIR R4 collection: python -m scripts.export_fhir --out record.json."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

_TERMS = "http://terminology.hl7.org/CodeSystem/"
_RESULT_STATUSES = {"registered", "preliminary", "final", "amended", "corrected", "cancelled",
                    "entered-in-error", "unknown"}
_UCUM = {unit: unit for unit in (
    "%", "10*12/L", "10*9/L", "Cel", "cm", "fL", "g/L", "g/dL", "h", "kcal", "kg", "mg",
    "mg/L", "mg/dL", "min", "mm/h", "mmol/L", "ms", "ng/mL", "pg", "pg/mL", "pmol/L",
    "U/L", "umol/L",
)} | {
    "mmHg": "mm[Hg]", "bpm": "/min", "brpm": "/min", "steps": "{steps}", "score": "{score}",
    "mL/kg/min": "mL/(kg.min)", "IU": "[IU]", "IU/mL": "[IU]/mL", "mIU/L": "m[IU]/L",
    "mIU/mL": "m[IU]/mL", "µmol/L": "umol/L", "μmol/L": "umol/L", "°C": "Cel",
}


def _coding(system, code):
    return {"coding": [{"system": system, "code": code}]} if code else {}


def _quantity(value, unit):
    # Unknown printed units are display text, not necessarily valid UCUM codes.
    code = _UCUM.get(unit)
    return {"value": float(value), **({"unit": unit} if unit else {}),
            **({"system": "http://unitsofmeasure.org", "code": code} if code else {})}


def _observation(row):
    when = row["effective_at"]
    if row["time_precision"] == "date":
        when = when.date()
    unit = row["unit"]
    if row["value_numeric"] is not None:
        limit = {"comparator": row["comparator"]} if row["comparator"] else {}
        value = {"valueQuantity": {**_quantity(row["value_numeric"], unit), **limit}}
    else:
        printed = (row["value_text"] or "").strip()
        value = {"valueString": printed} if printed else {}
    status = row["result_status"]
    # The form's bounds belong with its printed value, not value_canonical.
    bounds = {key: _quantity(row[field], unit) for key, field in (("low", "ref_min"),
                                                                 ("high", "ref_max"))
              if row[field] is not None}
    return {
        "resourceType": "Observation", "status": status if status in _RESULT_STATUSES else "unknown",
        "code": {"text": row["type_code"], **_coding("http://loinc.org", row["loinc_code"])},
        "effectiveDateTime": when.isoformat(), **value,
        **({"referenceRange": [bounds]} if bounds else {}),
    }


def _condition(row):
    verification = (row["verification_status"] or "").strip().lower()
    if verification not in ("confirmed", "provisional", "differential", "refuted", "entered-in-error"):
        verification = "unconfirmed"
    clinical = (row["clinical_status"] or "").strip().lower()
    if verification == "entered-in-error" or clinical not in (
        "active", "recurrence", "relapse", "inactive", "remission", "resolved"
    ):
        clinical = None
    return {
        "resourceType": "Condition",
        "code": {"text": row["diagnosis_name"],
                 **_coding("http://hl7.org/fhir/sid/icd-10", row["icd10_code"])},
        "recordedDate": row["diagnosed_at"].isoformat(),
        "verificationStatus": _coding(_TERMS + "condition-ver-status", verification),
        **({"clinicalStatus": _coding(_TERMS + "condition-clinical", clinical)} if clinical else {}),
    }


def _medication(row):
    amount = row["dose_amount"]
    pattern, times = row["dosing_pattern"], row["times_per_day"]
    schedule = ", ".join(part for part in (pattern, f"{times}/day" if times else None) if part)
    dosage = {
        **({"text": schedule} if schedule else {}),
        **({"asNeededBoolean": True} if pattern == "as_needed" else {}),
        **({"route": {"text": row["route"]}} if row["route"] else {}),
        **({"doseAndRate": [{"doseQuantity": _quantity(amount, row["dose_unit"])}]}
           if amount is not None else {}),
    }
    return {
        "resourceType": "MedicationStatement", "status": "active",
        "medicationCodeableConcept": {"text": row["medication_name"],
                                      **_coding("http://www.whocc.no/atc", row["atc_code"])},
        "effectivePeriod": {"start": row["start_date"].isoformat()},
        **({"dosage": [dosage]} if dosage else {}),
    }


def _allergy(row):
    verified = "confirmed" if row["verified"] else "unconfirmed"
    manifestation = (row["reaction"] or "").strip()
    severity = (row["severity"] or "").strip()
    graded = manifestation and severity.lower() in ("mild", "moderate", "severe")
    reaction = {"manifestation": [{"text": manifestation}],
                **({"severity": severity.lower()} if graded else {})}
    # R4 requires a manifestation on each reaction. Keep a standalone grade as a note.
    note = {"note": [{"text": f"Severity: {severity}"}]} if severity and not graded else {}
    return {
        "resourceType": "AllergyIntolerance", "code": {"text": row["allergen"]},
        "clinicalStatus": _coding(_TERMS + "allergyintolerance-clinical", "active"),
        "verificationStatus": _coding(_TERMS + "allergyintolerance-verification", verified),
        **({"reaction": [reaction]} if manifestation else {}), **note,
    }


def _entry(identifier, resource):
    return {"fullUrl": f"urn:uuid:{identifier}", "resource": {"id": str(identifier), **resource}}


def build_bundle(uid, *, observations=(), diagnoses=(), medications=(), allergies=()) -> dict:
    patient = _entry(uid, {"resourceType": "Patient"})
    reference = {"reference": patient["fullUrl"]}
    groups = ((observations, _observation, "subject"), (diagnoses, _condition, "subject"),
              (medications, _medication, "subject"), (allergies, _allergy, "patient"))
    entries = [_entry(row["id"], {**convert(row), field: reference})
               for rows, convert, field in groups for row in rows]
    return {"resourceType": "Bundle", "type": "collection", "entry": [patient, *entries]}


def read_record(conn) -> tuple[dict, int]:
    from sqlalchemy import text

    # The read-only role can see the user ID, not the private profile.
    ids = conn.execute(text("SELECT id FROM users LIMIT 2")).scalars().all()
    if len(ids) != 1:
        raise ValueError("Expected exactly one patient.")
    params = {"uid": ids[0]}
    pending = conn.execute(text("""SELECT count(*) FROM v_observations_pending
        WHERE user_id = :uid AND review_status = 'pending'"""), params).scalar_one()

    def rows(sql):
        return conn.execute(text(sql), params).mappings()

    return build_bundle(
        ids[0],
        observations=rows("""SELECT id, type_code, loinc_code, result_status, effective_at,
            time_precision, value_numeric, value_text, unit, comparator, ref_min, ref_max
            FROM v_observations WHERE user_id = :uid ORDER BY effective_at, id"""),
        diagnoses=rows("""SELECT id, diagnosis_name, icd10_code, diagnosed_at, clinical_status,
            verification_status FROM v_diagnoses WHERE user_id = :uid ORDER BY id"""),
        medications=rows("""SELECT id, medication_name, atc_code, start_date, dose_amount,
            dose_unit, route, times_per_day, dosing_pattern
            FROM v_medications_current WHERE user_id = :uid ORDER BY id"""),
        allergies=rows("""SELECT id, allergen, verified, reaction, severity
            FROM v_allergies WHERE user_id = :uid ORDER BY id"""),
    ), pending


def write_bundle(path: Path, bundle: dict) -> None:
    # Link only the finished file. Unlike replace(), link() refuses an existing destination.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent) as out:
        os.fchmod(out.fileno(), 0o600)
        json.dump(bundle, out, ensure_ascii=False, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
        os.link(out.name, path, follow_symlinks=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export a clear-text FHIR R4 Bundle (0600).")
    parser.add_argument("--out", required=True, type=Path, help="new JSON file, never overwritten")
    args = parser.parse_args()
    if args.out.exists() or args.out.is_symlink():
        parser.error("Output already exists. Choose a new file.")

    from sqlalchemy.exc import SQLAlchemyError

    from core.db import readonly_engine

    try:
        with readonly_engine.begin() as conn:
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            bundle, pending = read_record(conn)
        write_bundle(args.out, bundle)
    except FileExistsError:
        parser.error("Output already exists. Choose a new file.")
    except SQLAlchemyError:
        parser.error("Could not read the record. Check the database and read-only role.")
    except OSError:
        parser.error("Could not create a private file. Check the directory and filesystem.")
    except ValueError:
        parser.error("Export requires exactly one patient and valid JSON values.")
    print(f"Wrote clear-text medical data (0600). Pending observations omitted: {pending}.")


if __name__ == "__main__":
    main()
