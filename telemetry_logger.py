#!/usr/bin/env python3
"""Read-only, provenance-aware Blynk history collector for GitHub Actions."""

import argparse
import csv
import hashlib
import json
import logging
import math
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo
import portalocker


UTC = timezone.utc
JAKARTA = ZoneInfo("Asia/Jakarta")
DEFAULT_BLYNK_BASE_URL = "https://blynk.cloud"
DEFAULT_TIMEOUT_SECONDS = 10
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 30.0
MAX_MEASUREMENT_AGE = timedelta(minutes=10)
PIN_PATTERN = re.compile(r"^[A-Za-z][0-9]+$")
SCHEMA_VERSION = "1"

PIN_METADATA = {}


def _register(category, pins):
    for pin, name, units in pins:
        PIN_METADATA[f"v{pin}"] = {
            "category": category,
            "name": name,
            "units": units,
        }


_register(
    "sensor",
    [
        (0, "temperature", "degC"),
        (1, "relative_humidity", "%"),
        (2, "mq2_raw_adc", "ADC count"),
        (3, "chicken_scale_weight", "g"),
        (4, "feed_inventory_weight", "g"),
        (12, "mortality_count", "bird"),
        (22, "chicken_age", "day"),
        (23, "initial_population", "bird"),
    ],
)
_register(
    "actuator",
    [
        (pin, f"actuator_v{pin}_unverified_semantics", "unknown")
        for pin in (*range(5, 10), 18)
    ],
)
_register(
    "configuration",
    [
        (19, "cloud_configuration", "unknown"),
    ],
)
_register(
    "analytics",
    [
        (10, "representative_average_chicken_weight", "g"),
        (11, "estimated_daily_feed_disappearance", "g/flock/day"),
        (13, "actual_adg", "g/day"),
        (14, "actual_cumulative_fcr", "dimensionless"),
        (15, "performance_index", "dimensionless"),
        (16, "thi", "index"),
        (17, "temperature_forecast_plus_30_minutes", "degC"),
        (21, "daily_feed_requirement", "g/flock/day"),
        (24, "feed_requirement_fulfillment", "%"),
        (25, "remaining_feed_requirement", "g"),
    ],
)
_register(
    "ml1",
    [
        (pin, f"ml1_v{pin}_unverified_semantics", "unknown")
        for pin in (*range(26, 31), *range(38, 42))
    ],
)
_register(
    "ml2",
    [
        (20, "predicted_weight", "g"),
        (27, "predicted_feed_per_bird_per_interval", "g/interval/bird"),
        (31, "sex", "category"),
        (32, "predicted_adg", "g/day"),
        (33, "predicted_period_fcr", "dimensionless"),
        (34, "target_age", "day"),
        (35, "status", "status"),
        (36, "prediction_interval", "day"),
        (37, "prediction_published_at", "ISO 8601 timestamp"),
    ],
)

# Limits only come from repository-documented input/output contracts. Pins
# with undocumented semantics are archived but are not assigned guessed limits.
NUMERIC_LIMITS = {
    "v0": (5.0, 55.0),
    "v1": (1.0, 100.0),
    "v2": (0.0, 4095.0),
    "v3": (0.0, 10000.0),
    "v4": (0.0, 1000000.0),
    "v10": (0.0, 10000.0),
    "v11": (0.0, 100000000.0),
    "v12": (0.0, 100000.0),
    "v13": (0.0, 10000.0),
    "v14": (0.0, 1000.0),
    "v15": (0.0, 100000.0),
    "v16": (0.0, 200.0),
    "v17": (0.0, 60.0),
    "v20": (0.0, 10000.0),
    "v21": (0.0, 100000000.0),
    "v22": (0.0, 100.0),
    "v23": (1.0, 100000.0),
    "v24": (0.0, 100000.0),
    "v25": (-100000000.0, 100000000.0),
    "v27": (0.0, 10000.0),
    "v32": (0.0, 500.0),
    "v33": (0.0, 10.0),
    "v34": (0.0, 40.0),
    "v36": (0.0, 7.0),
    "v5": (0.0, 1.0),
    "v6": (0.0, 1.0),
    "v7": (0.0, 1.0),
    "v8": (0.0, 1.0),
    "v9": (0.0, 1.0),
    "v18": (0.0, 1.0),
    "v28": (0.0, 1.0),
    "v31": (0.0, 1.0),
    "v38": (0.0, 1.0),
    "v39": (0.0, 1.0),
    "v41": (-1.0, 3.0),
}
INTEGER_PINS = frozenset((
    "v2",
    "v5", "v6", "v7", "v8", "v9",
    "v12", "v18",
    "v22", "v23",
    "v28", "v31", "v34", "v36",
    "v38", "v39", "v41",
))
BINARY_PINS = frozenset(
    ("v5", "v6", "v7", "v8", "v9", "v18", "v28", "v38", "v39")
)
CSV_FIELDS = (
    "schema_version",
    "record_id",
    "run_id",
    "collection_timestamp_utc",
    "collection_timestamp_jakarta",
    "source_measurement_timestamp_utc",
    "freshness_status",
    "device_status",
    "data_classification",
    "api_status",
    "api_error_code",
    "pin",
    "datastream_name",
    "category",
    "value_json",
    "units",
    "value_status",
    "record_status",
)
SUMMARY_FIELDS = (
    "schema_version",
    "date_jakarta",
    "pin",
    "datastream_name",
    "category",
    "units",
    "snapshot_count",
    "value_valid_count",
    "validated_fresh_count",
    "unknown_freshness_count",
    "stale_count",
    "invalid_count",
    "missing_count",
    "offline_count",
    "simulated_count",
    "prototype_count",
    "api_error_count",
    "first_collection_timestamp_utc",
    "last_collection_timestamp_utc",
    "observed_poll_mean_json",
    "observed_poll_min_json",
    "observed_poll_max_json",
    "validated_mean_json",
    "validated_min_json",
    "validated_max_json",
)


class TelemetryAPIError(Exception):
    """Sanitized API failure code; never contains a URL, token or response body."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


def normalize_base_url(value):
    base = (value or DEFAULT_BLYNK_BASE_URL).strip()
    if "://" not in base:
        base = "https://" + base
    try:
        parsed = urlsplit(base)
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError as exc:
        raise ValueError("BLYNK_BASE_URL is invalid") from exc
    if (
        parsed.scheme.lower() != "https"
        or not (hostname == "blynk.cloud" or hostname.endswith(".blynk.cloud"))
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or port not in (None, 443)
    ):
        raise ValueError("BLYNK_BASE_URL must be an HTTPS Blynk Cloud hostname")
    return urlunsplit(("https", parsed.netloc, "", "", "")).rstrip("/")


class BlynkReadOnlyClient:
    def __init__(
        self,
        token,
        base_url=DEFAULT_BLYNK_BASE_URL,
        timeout=DEFAULT_TIMEOUT_SECONDS,
        retries=DEFAULT_RETRIES,
        opener=None,
        sleeper=time.sleep,
    ):
        if not token or not token.strip():
            raise ValueError("BLYNK_TOKEN is required")
        self._token = token.strip()
        self.base_url = normalize_base_url(base_url)
        self.timeout = float(timeout)
        self.retries = int(retries)
        if not math.isfinite(self.timeout) or self.timeout < 1:
            raise ValueError("BLYNK_TIMEOUT_SECONDS must be at least one")
        if self.retries < 0 or self.retries > 10:
            raise ValueError("BLYNK_MAX_RETRIES must be between zero and ten")
        self._opener = opener or build_opener(_NoRedirect())
        self._sleep = sleeper

    def _request(self, endpoint):
        if endpoint not in ("getAll", "isHardwareConnected"):
            raise ValueError("Unsupported read-only Blynk endpoint")
        query = urlencode({"token": self._token})
        request = Request(
            f"{self.base_url}/external/api/{endpoint}?{query}",
            headers={"Accept": "application/json"},
        )
        for attempt in range(self.retries + 1):
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    body = response.read().decode("utf-8")
                    status = getattr(response, "status", 200)
                if 200 <= status < 300:
                    return body
                code = f"HTTP_{status}"
                retryable = status == 429 or status >= 500
            except HTTPError as exc:
                code = f"HTTP_{exc.code}"
                retryable = exc.code == 429 or exc.code >= 500
            except UnicodeError:
                raise TelemetryAPIError("INVALID_RESPONSE") from None
            except (TimeoutError, URLError, OSError, HTTPException):
                code = "NETWORK_ERROR"
                retryable = True
            if not retryable or attempt >= self.retries:
                raise TelemetryAPIError(code) from None
            self._sleep(min(MAX_BACKOFF_SECONDS, DEFAULT_BACKOFF_SECONDS * 2**attempt))
        raise TelemetryAPIError("REQUEST_FAILED")

    @staticmethod
    def _reject_json_constant(value):
        raise ValueError(f"Non-standard JSON number: {value}")

    def get_all(self):
        body = self._request("getAll")
        try:
            result = json.loads(body, parse_constant=self._reject_json_constant)
        except (TypeError, ValueError):
            raise TelemetryAPIError("INVALID_RESPONSE") from None
        if not isinstance(result, dict) or "error" in result:
            raise TelemetryAPIError("API_REJECTED")
        return {
            key: value
            for key, value in result.items()
            if isinstance(key, str) and PIN_PATTERN.fullmatch(key)
        }

    def is_hardware_connected(self):
        result = self._request("isHardwareConnected").strip().lower()
        if result == "true":
            return True
        if result == "false":
            return False
        raise TelemetryAPIError("INVALID_DEVICE_STATUS")


def _parse_aware_timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _pin_key(pin):
    return pin.lower()


def _same_datastream_value(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return type(left) is type(right) and left == right


def _value_status(pin, value, snapshot_values=None):
    key = _pin_key(pin)
    if key not in PIN_METADATA:
        return "UNVERIFIED"
    if value is None:
        return "MISSING"
    if key in NUMERIC_LIMITS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "INVALID"
        if not math.isfinite(value):
            return "INVALID"
        low, high = NUMERIC_LIMITS[key]
        if not low <= value <= high:
            return "INVALID"
        if key in INTEGER_PINS and not float(value).is_integer():
            return "INVALID"
        if key in BINARY_PINS and value not in (0, 1):
            return "INVALID"
        if key == "v41" and value == -1:
            return "UNVERIFIED"
        if key == "v3" and value <= 0:
            return "INVALID"
        if key == "v12":
            population = (snapshot_values or {}).get("v23")
            if _value_status("v23", population) != "VALID":
                return "UNVERIFIED"
            if value > population:
                return "INVALID"
        return "VALID"
    if key == "v35":
        return (
            "VALID"
            if isinstance(value, str)
            and bool(value.strip())
            and len(value) <= 120
            else "INVALID"
        )

    if key == "v37":
        return (
            "VALID"
            if isinstance(value, str)
            and len(value) <= 64
            and _parse_aware_timestamp(value) is not None
            else "INVALID"
        )
    return "UNVERIFIED"

def _ml2_metric_status(pin, snapshot_values, collection_time, device_connected):
    unavailable_metrics = {
        "SUCCESS | NEGATIVE GAIN; V32/V33 UNCHANGED (FCR N/A)": {"v32", "v33"},
        "SUCCESS | FCR NOT AVAILABLE; V33 UNCHANGED": {"v33"},
    }
    prediction_pins = {"v20", "v27", "v32", "v33", "v34", "v36"}
    if pin not in prediction_pins:
        return None

    status = (snapshot_values or {}).get("v35")
    if not isinstance(status, str) or not status.strip():
        return "UNVERIFIED"
    normalized = status.strip().upper()
    if normalized not in ("SUCCESS", *unavailable_metrics):
        return "UNVERIFIED"
    if device_connected is not True:
        return "UNVERIFIED"

    published_at = _parse_aware_timestamp((snapshot_values or {}).get("v37"))
    if published_at is None:
        return "UNVERIFIED"
    now = collection_time.astimezone(UTC)
    if published_at > now or now - published_at > MAX_MEASUREMENT_AGE:
        return "UNVERIFIED"

    unavailable = unavailable_metrics.get(normalized, set())
    required = {"v20", "v27", "v34", "v36"}
    required.update(prediction_pins - {"v20", "v27", "v34", "v36"} - unavailable)
    if any(
        _value_status(required_pin, (snapshot_values or {}).get(required_pin))
        != "VALID"
        for required_pin in required
    ):
        return "UNVERIFIED"
    if pin in unavailable:
        return "UNVERIFIED"
    return None


def _classify_data(values):
    status_text = values.get("v35")
    if isinstance(status_text, str):
        normalized = status_text.strip().upper()
        if normalized.startswith("SIMULATION / DEMO"):
            return "SIMULATED"
        if normalized.startswith("PROTOTYPE / TEST"):
            return "PROTOTYPE"
    return "UNKNOWN"


def _freshness_status(source_timestamp, collection_time):
    if source_timestamp is None:
        return "UNKNOWN"
    parsed = _parse_aware_timestamp(source_timestamp)
    if parsed is None:
        return "INVALID"
    now = collection_time.astimezone(UTC)
    if parsed > now:
        return "INVALID"
    if now - parsed > MAX_MEASUREMENT_AGE:
        return "STALE"
    return "FRESH"


def _record_status(
    api_status,
    device_connected,
    data_classification,
    value_status,
    freshness_status,
    prediction_status=None,
):
    if api_status != "OK":
        return "API_ERROR"
    if value_status == "MISSING":
        return "MISSING"
    if value_status == "INVALID":
        return "INVALID"
    if device_connected is False:
        return "OFFLINE"
    if data_classification == "SIMULATED":
        return "SIMULATED"
    if data_classification == "PROTOTYPE":
        return "PROTOTYPE"
    if value_status == "UNVERIFIED" or prediction_status == "UNVERIFIED":
        return "UNVERIFIED"
    if freshness_status == "STALE":
        return "STALE"
    if freshness_status == "INVALID":
        return "INVALID_TIMESTAMP"
    if freshness_status == "UNKNOWN":
        return "UNKNOWN_FRESHNESS"
    return "UNKNOWN_SOURCE"


def build_snapshot(
    values,
    collection_time,
    device_connected=None,
    run_id=None,
    api_status="OK",
    api_error_code=None,
    source_measurement_timestamps=None,
):
    if collection_time.tzinfo is None or collection_time.utcoffset() is None:
        raise ValueError("Collection timestamp must include a timezone")
    collection_utc = collection_time.astimezone(UTC)
    collection_jakarta = collection_utc.astimezone(JAKARTA)
    canonical_values = {}

    for pin, value in sorted((values or {}).items()):
        key = _pin_key(pin)

        if key in canonical_values and not _same_datastream_value(
            canonical_values[key], value
        ):
            raise ValueError(f"Conflicting values for datastream {key}")

        canonical_values[key] = value

    snapshot_values = canonical_values.copy()
    ml2_classification = _classify_data(canonical_values)
    identity = (
        f"run:{run_id}"
        if run_id is not None
        else collection_utc.isoformat() + ":" + json.dumps(
            canonical_values, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    )
    record_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    pins = dict.fromkeys(PIN_METADATA, None)
    pins.update(canonical_values)
    measurement_timestamps = {
        _pin_key(pin): timestamp
        for pin, timestamp in (source_measurement_timestamps or {}).items()
    }
    records = []
    for pin, value in sorted(pins.items(), key=lambda item: item[0].lower()):
        key = _pin_key(pin)
        metadata = PIN_METADATA.get(key)
        row_classification = (
            ml2_classification
            if metadata and metadata["category"] == "ml2"
            else "UNKNOWN"
        )
        value_status = _value_status(pin, value, snapshot_values)
        prediction_status = _ml2_metric_status(
            key, snapshot_values, collection_utc, device_connected
        )
        if metadata and metadata["category"] == "ml2":
            freshness_timestamp = snapshot_values.get("v37")
            source_timestamp = None
        else:
            source_timestamp = measurement_timestamps.get(key)
            freshness_timestamp = source_timestamp
        parsed_source_timestamp = _parse_aware_timestamp(source_timestamp)
        stored_source_timestamp = (
            parsed_source_timestamp.isoformat()
            if parsed_source_timestamp is not None
            else str(source_timestamp or "")
        )
        freshness_status = _freshness_status(freshness_timestamp, collection_utc)
        records.append(
            {
                "schema_version": SCHEMA_VERSION,
                "record_id": record_id,
                "run_id": str(run_id) if run_id is not None else "",
                "collection_timestamp_utc": collection_utc.isoformat(),
                "collection_timestamp_jakarta": collection_jakarta.isoformat(),
                "source_measurement_timestamp_utc": stored_source_timestamp,
                "freshness_status": freshness_status,
                "device_status": (
                    "ONLINE"
                    if device_connected is True
                    else "OFFLINE"
                    if device_connected is False
                    else "UNKNOWN"
                ),
                "data_classification": row_classification,
                "api_status": api_status,
                "api_error_code": api_error_code or "",
                "pin": pin,
                "datastream_name": (
                    metadata["name"] if metadata else f"unmapped_{pin}"
                ),
                "category": metadata["category"] if metadata else "unmapped",
                "value_json": json.dumps(
                    value, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                ),
                "units": metadata["units"] if metadata else "unknown",
                "value_status": value_status,
                "record_status": _record_status(
                    api_status,
                    device_connected,
                    row_classification,
                    value_status,
                    freshness_status,
                    prediction_status,
                ),
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "record_id": record_id,
        "run_id": str(run_id) if run_id is not None else None,
        "collection_timestamp_utc": collection_utc.isoformat(),
        "collection_timestamp_jakarta": collection_jakarta.isoformat(),
        "source_measurement_timestamp_utc": None,
        "freshness_status": "UNKNOWN",
        "device_status": (
            "ONLINE"
            if device_connected is True
            else "OFFLINE"
            if device_connected is False
            else "UNKNOWN"
        ),
        "data_classification": "UNKNOWN",
        "ml2_data_classification": ml2_classification,
        "api_status": api_status,
        "api_error_code": api_error_code,
        "datastreams": records,
    }


def _numeric_value(row):
    try:
        value = json.loads(row["value_json"])
    except (TypeError, ValueError, KeyError):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def _aggregate_daily(history_rows):
    grouped = {}
    for row in history_rows:
        parsed = _parse_aware_timestamp(row["collection_timestamp_utc"])
        if parsed is None:
            continue
        date_jakarta = parsed.astimezone(JAKARTA).date().isoformat()
        key = (date_jakarta, _pin_key(row["pin"]))
        grouped.setdefault(key, []).append(row)

    summaries = []
    for (date_jakarta, pin), rows in sorted(grouped.items()):
        classifications = [row["data_classification"] for row in rows]
        valid_values = [row for row in rows if row["value_status"] == "VALID"]
        validated = [row for row in rows if row["record_status"] == "VALIDATED"]
        observed_values = [
            value
            for row in rows
            if row["record_status"] == "UNKNOWN_FRESHNESS"
            for value in [_numeric_value(row)]
            if value is not None
        ]
        metadata = PIN_METADATA.get(_pin_key(pin))
        validated_numeric = [
            value
            for row in validated
            for value in [_numeric_value(row)]
            if value is not None
        ]

        def summarize(values, operation):
            if not values:
                return ""
            result = operation(values)
            return json.dumps(round(result, 6), allow_nan=False)

        summaries.append(
            {
                "schema_version": SCHEMA_VERSION,
                "date_jakarta": date_jakarta,
                "pin": pin,
                "datastream_name": (
                    metadata["name"] if metadata else f"unmapped_{pin}"
                ),
                "category": metadata["category"] if metadata else "unmapped",
                "units": metadata["units"] if metadata else "unknown",
                "snapshot_count": len(rows),
                "value_valid_count": len(valid_values),
                "validated_fresh_count": len(validated),
                "unknown_freshness_count": sum(
                    row["freshness_status"] == "UNKNOWN"
                    and row["value_status"] == "VALID"
                    for row in rows
                ),
                "stale_count": sum(
                    row["freshness_status"] == "STALE"
                    and row["value_status"] == "VALID"
                    for row in rows
                ),
                "invalid_count": sum(
                    row["value_status"] == "INVALID"
                    or row["freshness_status"] == "INVALID"
                    for row in rows
                ),
                "missing_count": sum(row["value_status"] == "MISSING" for row in rows),
                "offline_count": sum(
                    row["device_status"] == "OFFLINE" for row in rows
                ),
                "simulated_count": classifications.count("SIMULATED"),
                "prototype_count": classifications.count("PROTOTYPE"),
                "api_error_count": sum(row["api_status"] != "OK" for row in rows),
                "first_collection_timestamp_utc": min(
                    row["collection_timestamp_utc"] for row in rows
                ),
                "last_collection_timestamp_utc": max(
                    row["collection_timestamp_utc"] for row in rows
                ),
                "observed_poll_mean_json": summarize(
                    observed_values, lambda items: sum(items) / len(items)
                ),
                "observed_poll_min_json": summarize(observed_values, min),
                "observed_poll_max_json": summarize(observed_values, max),
                "validated_mean_json": summarize(
                    validated_numeric, lambda items: sum(items) / len(items)
                ),
                "validated_min_json": summarize(
                    validated_numeric, min
                ),
                "validated_max_json": summarize(
                    validated_numeric, max
                ),
            }
        )
    return summaries


def _csv_record_matches(existing, expected):
    for field in CSV_FIELDS:
        existing_value = existing.get(field)
        expected_value = expected.get(field)
        existing_value = "" if existing_value is None else str(existing_value)
        expected_value = "" if expected_value is None else str(expected_value)
        if field == "pin":
            existing_value = _pin_key(existing_value)
            expected_value = _pin_key(expected_value)
        if existing_value != expected_value:
            return False
    return True


class TelemetryStore:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.history_path = self.data_dir / "history_v1.csv"
        self.daily_path = self.data_dir / "daily_summary_v1.csv"
        self.lock_path = self.data_dir / ".telemetry.lock"

    def _read_history(self):
        if not self.history_path.exists():
            return []
        with self.history_path.open(encoding="utf-8", newline="") as source:
            return list(csv.DictReader(source))

    def _append_history(self, rows):
        if not rows:
            return
        write_header = (
            not self.history_path.exists()
            or self.history_path.stat().st_size == 0
        )
        with self.history_path.open("a", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=CSV_FIELDS)
            if write_header:
                writer.writeheader()
            writer.writerows(rows)

    def persist(self, snapshot):
        with self.lock_path.open("a+", encoding="utf-8") as lock_file:
            portalocker.lock(lock_file, portalocker.LOCK_EX)
            try:
                existing = self._read_history()
                record_id = snapshot["record_id"]
                existing_record = [
                    row for row in existing if row.get("record_id") == record_id
                ]
                if existing_record:
                    expected_by_pin = {
                        _pin_key(row["pin"]): row
                        for row in snapshot["datastreams"]
                    }
                    existing_by_pin = {}
                    for row in existing_record:
                        pin = _pin_key(row.get("pin", ""))
                        expected = expected_by_pin.get(pin)
                        if (
                            expected is None
                            or pin in existing_by_pin
                            or not _csv_record_matches(row, expected)
                        ):
                            raise ValueError(
                                f"Conflicting telemetry snapshot for record_id {record_id}"
                            )
                        existing_by_pin[pin] = row
                    missing = [
                        row
                        for row in snapshot["datastreams"]
                        if _pin_key(row["pin"]) not in existing_by_pin
                    ]
                    if not missing:
                        self._write_daily(existing)
                        return False
                    self._append_history(missing)
                    self._write_daily(existing + missing)
                    return True

                self._append_history(snapshot["datastreams"])
                self._write_daily(existing + snapshot["datastreams"])
                return True
            finally:
                portalocker.unlock(lock_file)

    def _write_daily(self, rows):
        summaries = _aggregate_daily(rows)
        fd, temporary_name = tempfile.mkstemp(
            prefix=".daily-summary-", suffix=".tmp", dir=self.data_dir
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as target:
                writer = csv.DictWriter(target, fieldnames=SUMMARY_FIELDS)
                writer.writeheader()
                writer.writerows(summaries)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary_name, self.daily_path)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)


def collect_once(client, store, run_id=None, now=None, logger=None):
    logger = logger or logging.getLogger("telemetry_logger")
    collection_time = now or datetime.now(UTC)
    api_error_code = None
    api_status = "OK"
    values = {}
    device_connected = None
    try:
        values = client.get_all()
    except TelemetryAPIError as exc:
        api_status = "ERROR"
        api_error_code = exc.code
        logger.error("Blynk getAll failed: %s", exc.code)
    if api_status == "OK":
        try:
            device_connected = client.is_hardware_connected()
        except TelemetryAPIError as exc:
            logger.warning("Blynk device status unavailable: %s", exc.code)
    snapshot = build_snapshot(
        values,
        collection_time,
        device_connected=device_connected,
        run_id=run_id,
        api_status=api_status,
        api_error_code=api_error_code,
    )
    stored = store.persist(snapshot)
    return snapshot, stored


def _configure_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    return logging.getLogger("telemetry_logger")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data/telemetry")
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID"))
    args = parser.parse_args(argv)
    logger = _configure_logging()
    token = os.environ.get("BLYNK_TOKEN", "").strip()
    base_url = os.environ.get("BLYNK_BASE_URL", DEFAULT_BLYNK_BASE_URL)
    try:
        client = BlynkReadOnlyClient(
            token,
            base_url,
            timeout=float(os.environ.get("BLYNK_TIMEOUT_SECONDS", "10")),
            retries=int(os.environ.get("BLYNK_MAX_RETRIES", str(DEFAULT_RETRIES))),
        )
    except ValueError as exc:
        parser.error(str(exc))
    store = TelemetryStore(args.data_dir)
    snapshot, stored = collect_once(
        client,
        store,
        run_id=args.run_id,
        logger=logger,
    )
    logger.info(
        "snapshot=%s stored=%s api_status=%s device_status=%s freshness=%s",
        snapshot["record_id"],
        stored,
        snapshot["api_status"],
        snapshot["device_status"],
        snapshot["freshness_status"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
