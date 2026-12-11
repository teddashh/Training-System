#!/usr/bin/env python3
"""Validate a Training IBM i ZIP locally. Standard library; never connects to a DB.

Usage: python3 validate_package.py all-exams.zip [--extract NEW_DIRECTORY]
Errors identify a file/row/column, never print participant records.
"""
import argparse
import csv
import hashlib
import io
import json
import re
import unicodedata
import uuid
import zipfile
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


SUPPORT_FILES = {"README.md", "source-schema.md", "schema.json", "staging.sql", "import.cl", "merge.sql", "validate_package.py"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def timestamp(value):
    require(bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z", value)), "Invalid UTC timestamp")
    datetime.fromisoformat(value.replace("Z", "+00:00"))


def integer(value, minimum=0, maximum=2147483647):
    require(bool(re.fullmatch(r"\d+", value)), "Invalid integer")
    require(minimum <= int(value) <= maximum, "Integer outside allowed range")


def validate(archive_path, source_system=None):
    schema = json.loads(Path(__file__).with_name("schema.json").read_text(encoding="utf-8"))
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        expected = set(schema["files"]) | SUPPORT_FILES | {"manifest.json"}
        require(len(names) == len(set(names)) and set(names) == expected, "Unexpected or duplicate ZIP members")
        # This package format contains small text assets and tabular data only.
        require(all(info.file_size <= 512 * 1024 * 1024 for info in archive.infolist()), "Member exceeds 512 MiB validation limit")
        data = {name: archive.read(name) for name in names}
    manifest = json.loads(data["manifest.json"])
    require(manifest["schema_version"] == schema["schema_version"], "Unsupported schema version")
    require(bool(re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,31}", manifest["source_system"])), "Invalid source namespace")
    if source_system is not None:
        require(manifest["source_system"] == source_system, "Unexpected source namespace")
    require(set(manifest["files"]) == set(schema["files"]), "Manifest file set mismatch")
    require(set(manifest["support_files"]) == SUPPORT_FILES, "Support file set mismatch")
    timestamp(manifest["exported_at_utc"])
    for name, info in {**manifest["files"], **manifest["support_files"]}.items():
        require(hashlib.sha256(data[name]).hexdigest() == info["sha256"], f"Checksum mismatch: {name}")
    rows = {}
    for name, spec in schema["files"].items():
        body = data[name]
        require(not body.startswith(b"\xef\xbb\xbf"), f"Unexpected BOM: {name}")
        require(body.endswith(b"\r\n"), f"Missing CRLF terminator: {name}")
        require(b"\n" not in body.replace(b"\r\n", b"") and b"\r" not in body.replace(b"\r\n", b""), f"Embedded physical newline: {name}")
        reader = csv.DictReader(io.StringIO(body.decode("utf-8"), newline=""), strict=True)
        columns = [column["name"] for column in spec["columns"]]
        require(reader.fieldnames == columns == manifest["files"][name]["columns"], f"Header/order mismatch: {name}")
        rows[name] = list(reader)
        require(len(rows[name]) == manifest["files"][name]["rows"], f"Row count mismatch: {name}")
        keys = set()
        for number, row in enumerate(rows[name], 2):
            try:
                require(None not in row and all(value is not None for value in row.values()), "Wrong field count")
                require(row["source_system"] == manifest["source_system"], "Source namespace mismatch")
                key = tuple(row[column] for column in spec["key"])
                require(all(key) and key not in keys, "Empty or duplicate row key")
                keys.add(key)
                for column in spec["columns"]:
                    value = row[column["name"]]
                    require(len(value.encode("utf-8")) <= column["max_bytes"], "Field exceeds staging UTF-8 byte capacity: " + column["name"])
                    require(not any(unicodedata.category(char) == "Cc" for char in value), "Unexpected control character")
                    if value and column["name"].endswith("_at_utc"):
                        timestamp(value)
                for prefix, code in (("source_exam_id", "exam_id"), ("source_training_id", "training_id")):
                    if prefix in row:
                        integer(row[prefix], 1, 9223372036854775807)
                        expected_id = ("EXAM-" if prefix == "source_exam_id" else "TRN-") + f"{int(row[prefix]):06d}"
                        require(row[code] == expected_id, "Readable/source ID mismatch")
                if "attempt_uuid" in row:
                    require(str(uuid.UUID(row["attempt_uuid"])) == row["attempt_uuid"], "Noncanonical attempt UUID")
                for column in ("version", "exam_version", "current_version", "attempt_number", "grading_revision", "reopen_count"):
                    if row.get(column):
                        integer(row[column], 0 if column in ("grading_revision", "reopen_count") else 1)
                if "version_state" in row:
                    require(row["version_state"] in ("recorded", "baseline", "legacy_unknown"), "Unknown version state")
                    number_value = row.get("exam_version", row.get("version", row.get("current_version")))
                    require(bool(number_value) == (row["version_state"] != "legacy_unknown"), "Version/state mismatch")
                if row.get("pass_score"):
                    integer(row["pass_score"], 0, 100)
                if "row_revision" in row:
                    payload = {key: value for key, value in row.items() if key not in ("row_revision", "exported_at_utc")}
                    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
                    require(row["row_revision"] == digest, "Content revision mismatch")
                    require(row["exported_at_utc"] == manifest["exported_at_utc"], "Mixed snapshot times")
                if name == "results.csv":
                    require(row["status"] in ("graded", "pending_review"), "Result is not submitted")
                    require(bool(row["submitted_at_utc"]), "Missing submission time")
                    require(row["identity_key_type"] in ("employee_id", "email"), "Unknown identity key type")
                    employee_id, email = row["employee_id"], row["employee_email"]
                    require(employee_id == employee_id.strip(), "Invalid employee ID")
                    require(not any(unicodedata.category(char).startswith("C") for char in employee_id + email), "Invalid identity key control")
                    if email:
                        require(email == email.strip() and len(email) <= 254 and "@" in email, "Invalid stored email")
                    if row["identity_key_type"] == "employee_id":
                        require(bool(employee_id) and row["identity_key"] == employee_id, "Employee key mismatch")
                    else:
                        require(not employee_id and bool(email) and row["identity_key"] == email, "Email fallback key mismatch")
                    if row["status"] == "graded":
                        score = Decimal(row["score"])
                        require(score.is_finite() and Decimal(0) <= score <= Decimal(100), "Invalid final score")
                        require(score == score.quantize(Decimal("0.01")), "Score would lose precision in DECIMAL(5,2)")
                        require(row["passed"] in ("0", "1"), "Missing final pass flag")
                    else:
                        require(row["score"] == row["passed"] == "", "Pending score must be empty")
                elif name == "withdrawn_results.csv":
                    require(row["status"] == "withdrawn" and int(row["reopen_count"]) > 0, "Invalid withdrawal")
                elif name == "identity_rejects.csv":
                    require(row["reason"] in ("missing_employee_id_and_email", "external_identity", "invalid_employee_id"), "Unknown identity rejection")
            except (ValueError, InvalidOperation) as exc:
                raise ValueError(f"Invalid data: {name}, row {number}: {exc}") from None
    exam_keys = {(row["source_system"], row["source_exam_id"]) for row in rows["exam_catalog.csv"]}
    training_keys = {(row["source_system"], row["source_training_id"]) for row in rows["training_catalog.csv"]}
    version_keys = {(row["source_system"], row["source_exam_id"], row["version"]) for row in rows["exam_versions.csv"]}
    attempt_keys = set()
    for name, records in rows.items():
        for row in records:
            if "source_exam_id" in row:
                require((row["source_system"], row["source_exam_id"]) in exam_keys, f"Exam missing from catalog: {name}")
            if "source_training_id" in row:
                require((row["source_system"], row["source_training_id"]) in training_keys, f"Training missing from catalog: {name}")
            if row.get("exam_version"):
                require((row["source_system"], row["source_exam_id"], row["exam_version"]) in version_keys, "Result version missing from history")
            if "attempt_uuid" in row:
                key = (row["source_system"], row["attempt_uuid"])
                require(key not in attempt_keys, "Attempt appears in more than one result/reject/withdrawal file")
                attempt_keys.add(key)
    return manifest, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--source-system", help="Require the deployment namespace agreed with the IBM i owner")
    parser.add_argument("--extract", type=Path, help="Extract only validated members into a new private directory")
    args = parser.parse_args()
    try:
        manifest, data = validate(args.archive, args.source_system)
        if args.extract:
            args.extract.mkdir(mode=0o700, parents=False, exist_ok=False)
            for name, body in data.items():
                target = args.extract / name
                with target.open("xb") as output:
                    target.chmod(0o600)
                    output.write(body)
        print(json.dumps({"valid": True, "schema_version": manifest["schema_version"],
                          "rows": {name: info["rows"] for name, info in manifest["files"].items()}}))
    except (ValueError, KeyError, OSError, csv.Error, zipfile.BadZipFile) as exc:
        # Never print input content or records, including parser error payloads.
        parser.exit(1, "Package validation failed (" + type(exc).__name__ + "). Check file integrity and schema before import.\n")


if __name__ == "__main__":
    main()
