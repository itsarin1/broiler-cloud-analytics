"""Append-only CSV/JSON history for live and simulated ML-2 predictions."""

import argparse
import csv
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

from ml2.config import ROOT

PREDICTION_COLUMNS = (
    "prediction_id",
    "timestamp",
    "source",
    "age_start_days",
    "age_target_days",
    "sex",
    "weight_input_g",
    "weight_predicted_g",
    "feed_predicted_g_per_bird",
    "interval_days",
    "weight_gain_g",
    "adg_predicted_g_per_day",
    "fcr_period_predicted",
    "model_version",
    "inference_status",
    "publication_status",
    "warnings",
)
EXECUTION_COLUMNS = (
    "timestamp",
    "execution_mode",
    "execution_status",
    "error_code",
    "error_message",
)
INTEGRATION_TEST_COLUMNS = (
    "integration_test_id",
    "timestamp",
    "age_input_days",
    "weight_input_g",
    "sex_input",
    "age_target_days",
    "weight_predicted_g",
    "feed_predicted_g_per_bird",
    "interval_days",
    "weight_gain_g",
    "adg_predicted_g_per_day",
    "fcr_period_predicted",
    "model_version",
    "execution_status",
    "publication_status",
    "error_code",
    "error_message",
)


class StorageError(RuntimeError):
    """Raised when history cannot be safely read or written."""


def prediction_id(record):
    identity = {
        "source": record["source"],
        "age_start_days": record["age_start_days"],
        "sex": record["sex"],
        "weight_input_g": record["weight_input_g"],
        "model_version": record["model_version"],
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _ensure_csv(path, columns):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.stat().st_size == 0:
        with path.open("w", newline="", encoding="utf-8") as file:
            csv.writer(file).writerow(columns)
        return
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.reader(file)
        header = next(reader, None)
    if tuple(header or ()) != tuple(columns):
        raise StorageError(f"CSV schema mismatch: {path.name}")


def _append_row(path, columns, row):
    _ensure_csv(path, columns)
    with path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="raise")
        writer.writerow({key: row.get(key, "") for key in columns})


def _read_rows(path, columns):
    if not path.exists():
        return []
    _ensure_csv(path, columns)
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def _atomic_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            json.dump(payload, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _latest_is_newer(existing, incoming):
    try:
        return datetime.fromisoformat(incoming["timestamp"]) >= datetime.fromisoformat(
            existing["timestamp"]
        )
    except (KeyError, TypeError, ValueError):
        return True


def record_prediction(record, directory):
    """Append once per stable prediction ID and refresh the source-local latest JSON."""
    directory = Path(directory)
    path = directory / "predictions.csv"
    latest_path = directory / "latest_prediction.json"
    enriched = dict(record)
    enriched["prediction_id"] = enriched.get("prediction_id") or prediction_id(enriched)
    enriched["warnings"] = json.dumps(
        enriched.get("warnings", []), ensure_ascii=False, separators=(",", ":")
    )

    rows = _read_rows(path, PREDICTION_COLUMNS)
    inserted = not any(
        row.get("prediction_id") == enriched["prediction_id"] for row in rows
    )
    if inserted:
        _append_row(path, PREDICTION_COLUMNS, enriched)

    existing = {}
    if latest_path.exists():
        try:
            existing = json.loads(latest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StorageError("latest_prediction.json is not valid JSON") from exc
    payload = dict(enriched)
    payload["warnings"] = record.get("warnings", [])
    if not existing or _latest_is_newer(existing, payload):
        _atomic_json(latest_path, payload)
    return enriched["prediction_id"], inserted


def sanitize_error(message):
    text = str(message).replace("\r", " ").replace("\n", " ").strip()
    token = os.environ.get("BLYNK_TOKEN")
    if token:
        text = text.replace(token, "[REDACTED]")
    text = re.sub(r"https?://\S+", "[URL REDACTED]", text)
    return text[:300]


def append_execution_log(record, directory):
    safe_record = dict(record)
    safe_record["error_message"] = sanitize_error(
        safe_record.get("error_message", "")
    )
    _append_row(Path(directory) / "execution_log.csv", EXECUTION_COLUMNS, safe_record)


def record_integration_result(record, directory):
    """Append a prototype integration attempt to its isolated CSV/JSON history."""
    directory = Path(directory)
    safe_record = dict(record)
    safe_record["error_message"] = sanitize_error(
        safe_record.get("error_message", "")
    )
    _append_row(
        directory / "integration_test_results.csv",
        INTEGRATION_TEST_COLUMNS,
        safe_record,
    )
    _atomic_json(directory / "latest_integration_test.json", safe_record)


def merge_live_artifact(source_directory, target_directory=None):
    """Idempotently merge only live records from a downloaded Actions artifact."""
    source_directory = Path(source_directory)
    target_directory = Path(target_directory or ROOT / "data" / "ml2")
    predictions = source_directory / "predictions.csv"
    if not predictions.exists():
        predictions = source_directory / "data" / "ml2" / "predictions.csv"
    source_rows = _read_rows(predictions, PREDICTION_COLUMNS)
    destination = target_directory / "predictions.csv"
    existing_ids = {
        row.get("prediction_id")
        for row in _read_rows(destination, PREDICTION_COLUMNS)
    }
    merged = 0
    for row in source_rows:
        if row.get("source") == "live" and row.get("prediction_id") not in existing_ids:
            _append_row(destination, PREDICTION_COLUMNS, row)
            existing_ids.add(row.get("prediction_id"))
            merged += 1

    source_latest = predictions.parent / "latest_prediction.json"
    target_latest = target_directory / "latest_prediction.json"
    if source_latest.exists():
        try:
            payload = json.loads(source_latest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StorageError("Artifact latest_prediction.json is invalid") from exc
        if payload.get("source") == "live":
            current = {}
            if target_latest.exists():
                current = json.loads(target_latest.read_text(encoding="utf-8"))
            if not current or _latest_is_newer(current, payload):
                _atomic_json(target_latest, payload)

    source_log = predictions.parent / "execution_log.csv"
    target_log = target_directory / "execution_log.csv"
    known_logs = {
        tuple(row.get(key, "") for key in EXECUTION_COLUMNS)
        for row in _read_rows(target_log, EXECUTION_COLUMNS)
    }
    for row in _read_rows(source_log, EXECUTION_COLUMNS):
        if row.get("execution_mode") != "live":
            continue
        key = tuple(row.get(column, "") for column in EXECUTION_COLUMNS)
        if key not in known_logs:
            _append_row(target_log, EXECUTION_COLUMNS, row)
            known_logs.add(key)
    return merged


def main(argv=None):
    parser = argparse.ArgumentParser(description="Merge live ML-2 history from an artifact")
    parser.add_argument("--merge-live", metavar="ARTIFACT_DIRECTORY", required=True)
    parser.add_argument("--target", default=str(ROOT / "data" / "ml2"))
    args = parser.parse_args(argv)
    count = merge_live_artifact(args.merge_live, args.target)
    print(f"Merged {count} new live prediction(s).")


if __name__ == "__main__":
    main()
