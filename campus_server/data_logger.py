#!/usr/bin/env python3
"""Read-only Blynk snapshot logger using only the Python standard library."""

import argparse
import csv
import json
import logging
import math
import re
import signal
import threading
import time
import uuid
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

if __package__:
    from .config import (
        CATEGORY_FILES,
        DEFAULT_BACKOFF_SECONDS,
        MAX_BACKOFF_SECONDS,
        PIN_METADATA,
        load_settings,
    )
else:
    from config import (
        CATEGORY_FILES,
        DEFAULT_BACKOFF_SECONDS,
        MAX_BACKOFF_SECONDS,
        PIN_METADATA,
        load_settings,
    )

UTC = timezone.utc
JAKARTA = ZoneInfo("Asia/Jakarta")
PIN_PATTERN = re.compile(r"^[A-Za-z][0-9]+$")
CSV_FIELDS = (
    "polling_timestamp_utc",
    "polling_timestamp_jakarta",
    "measurement_timestamp_utc",
    "measurement_timestamp_status",
    "pin",
    "datastream_name",
    "value",
    "units",
    "category",
    "device_connected",
    "device_status_error_code",
    "api_status",
    "api_error_code",
)


class BlynkAPIError(Exception):
    """Sanitized API failure; never includes request URLs or response bodies."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


def normalize_base_url(value):
    base = value.strip()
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
        raise ValueError("BLYNK_BASE_URL must be an HTTPS Blynk Cloud host")
    return urlunsplit(("https", parsed.netloc, "", "", "")).rstrip("/")


class BlynkClient:
    """Small read-only client for getAll and the device connection status API."""

    def __init__(
        self,
        token,
        base_url,
        timeout=10,
        retries=3,
        opener=None,
        sleeper=time.sleep,
    ):
        if not token or not token.strip():
            raise ValueError("BLYNK_TOKEN is required")
        self._token = token.strip()
        self.base_url = normalize_base_url(base_url)
        self.timeout = float(timeout)
        self.retries = int(retries)
        self._opener = opener or build_opener(_NoRedirect())
        self._sleep = sleeper
        if self.timeout < 1:
            raise ValueError("timeout must be at least one second")
        if self.retries < 0:
            raise ValueError("retries cannot be negative")

    def _request(self, endpoint):
        if endpoint not in ("getAll", "isHardwareConnected"):
            raise ValueError("Unsupported Blynk endpoint")
        query = urlencode({"token": self._token})
        url = f"{self.base_url}/external/api/{endpoint}?{query}"
        request = Request(url, headers={"Accept": "application/json"})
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
                raise BlynkAPIError("INVALID_RESPONSE") from None
            except (TimeoutError, URLError, OSError, HTTPException):
                code = "NETWORK_ERROR"
                retryable = True
            if not retryable or attempt >= self.retries:
                raise BlynkAPIError(code) from None
            delay = min(
                MAX_BACKOFF_SECONDS,
                DEFAULT_BACKOFF_SECONDS * (2**attempt),
            )
            self._sleep(delay)
        raise BlynkAPIError("REQUEST_FAILED")

    def get_all_datastreams(self):
        body = self._request("getAll")
        try:
            values = json.loads(body, parse_constant=_reject_json_constant)
        except (TypeError, ValueError):
            raise BlynkAPIError("INVALID_RESPONSE") from None
        if not isinstance(values, dict):
            raise BlynkAPIError("INVALID_RESPONSE")
        if "error" in values:
            raise BlynkAPIError("API_REJECTED")
        return {
            key: value
            for key, value in values.items()
            if isinstance(key, str) and PIN_PATTERN.fullmatch(key)
        }

    def is_hardware_connected(self):
        body = self._request("isHardwareConnected").strip().lower()
        if body == "true":
            return True
        if body == "false":
            return False
        raise BlynkAPIError("INVALID_DEVICE_STATUS")


def _timestamp_pair(now):
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Polling clock must return a timezone-aware timestamp")
    utc = now.astimezone(UTC)
    return utc.isoformat(), utc.astimezone(JAKARTA).isoformat()


def _reject_json_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def build_snapshot(
    datastream_values,
    polling_time,
    api_status,
    api_error=None,
    device_connected=None,
    device_status_error=None,
):
    polling_utc, polling_jakarta = _timestamp_pair(polling_time)
    pins = dict.fromkeys(PIN_METADATA, None)
    pins.update(datastream_values or {})
    datastreams = {}
    for pin, value in pins.items():
        metadata = PIN_METADATA.get(pin)
        if metadata is None:
            datastreams[pin] = {
                "name": f"unmapped_datastream_{pin}",
                "value": value,
                "units": None,
                "category": None,
            }
        else:
            datastreams[pin] = {
                **metadata,
                "value": value,
            }
    return {
        "snapshot_id": str(uuid.uuid4()),
        "source": "blynk_cloud_read_only",
        "execution_mode": "campus-read-only",
        "polling_timestamp_utc": polling_utc,
        "polling_timestamp_jakarta": polling_jakarta,
        "measurement_timestamp_utc": None,
        "measurement_timestamp_status": "UNAVAILABLE_FROM_GETALL",
        "api_status": api_status,
        "api_error": api_error,
        "device_connected": device_connected,
        "device_status_error": device_status_error,
        "datastreams": datastreams,
    }


class SnapshotStore:
    """Append immutable snapshots and one categorized CSV row per known pin."""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def append(self, snapshot):
        with self._lock:
            with (self.data_dir / "snapshots.jsonl").open(
                "a", encoding="utf-8"
            ) as output:
                output.write(
                    json.dumps(snapshot, ensure_ascii=False, allow_nan=False) + "\n"
                )
            for pin, datastream in snapshot["datastreams"].items():
                category = datastream["category"]
                filename = CATEGORY_FILES.get(category)
                if filename is None:
                    continue
                path = self.data_dir / filename
                write_header = not path.exists() or path.stat().st_size == 0
                row = {
                    "polling_timestamp_utc": snapshot["polling_timestamp_utc"],
                    "polling_timestamp_jakarta": snapshot[
                        "polling_timestamp_jakarta"
                    ],
                    "measurement_timestamp_utc": "null",
                    "measurement_timestamp_status": snapshot[
                        "measurement_timestamp_status"
                    ],
                    "pin": pin,
                    "datastream_name": datastream["name"],
                    "value": json.dumps(
                        datastream["value"], ensure_ascii=False, allow_nan=False
                    ),
                    "units": datastream["units"] or "null",
                    "category": category,
                    "device_connected": json.dumps(snapshot["device_connected"]),
                    "device_status_error_code": json.dumps(
                        snapshot["device_status_error"]
                    ),
                    "api_status": snapshot["api_status"],
                    "api_error_code": json.dumps(snapshot["api_error"]),
                }
                with path.open("a", encoding="utf-8", newline="") as output:
                    writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
                    if write_header:
                        writer.writeheader()
                    writer.writerow(row)


class CampusDataLogger:
    def __init__(self, client, store, logger=None, clock=None):
        self.client = client
        self.store = store
        self.logger = logger or logging.getLogger("campus_data_logger")
        self.clock = clock or (lambda: datetime.now(UTC))

    def poll_once(self):
        polling_time = self.clock()
        try:
            datastreams = self.client.get_all_datastreams()
        except BlynkAPIError as exc:
            snapshot = build_snapshot(
                {},
                polling_time,
                api_status="ERROR",
                api_error=exc.code,
            )
            self.logger.error("Blynk datastream poll failed: %s", exc.code)
        else:
            connected = None
            device_status_error = None
            try:
                connected = self.client.is_hardware_connected()
            except BlynkAPIError as exc:
                device_status_error = exc.code
                self.logger.warning("Blynk device status unavailable: %s", exc.code)
            snapshot = build_snapshot(
                datastreams,
                polling_time,
                api_status="OK",
                device_connected=connected,
                device_status_error=device_status_error,
            )
        self.store.append(snapshot)
        return snapshot


def configure_logging(log_dir):
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("campus_data_logger")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    file_handler = logging.FileHandler(log_path / "logger.log", encoding="utf-8")
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger


def run_logger(data_logger, interval_seconds, stop_event, run_once=False):
    if not math.isfinite(interval_seconds) or interval_seconds < 1:
        raise ValueError("Polling interval must be at least one second")
    while not stop_event.is_set():
        snapshot = data_logger.poll_once()
        data_logger.logger.info(
            "snapshot=%s api_status=%s device_connected=%s",
            snapshot["snapshot_id"],
            snapshot["api_status"],
            snapshot["device_connected"],
        )
        if run_once or stop_event.wait(interval_seconds):
            return


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--once",
        action="store_true",
        help="poll once and exit (useful for manual connectivity testing)",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
    except ValueError as exc:
        parser.error(str(exc))
    logger = configure_logging(settings["log_dir"])
    try:
        client = BlynkClient(
            token=settings["token"],
            base_url=settings["base_url"],
            timeout=settings["request_timeout_seconds"],
            retries=settings["max_retries"],
        )
    except ValueError as exc:
        logger.error("Invalid logger configuration: %s", exc)
        return 2
    store = SnapshotStore(settings["data_dir"])
    data_logger = CampusDataLogger(client, store, logger=logger)
    stop_event = threading.Event()

    def request_shutdown(signum, frame):
        del signum, frame
        logger.info("Shutdown requested; finishing current poll.")
        stop_event.set()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)
    logger.info(
        "Campus Blynk logger started: poll_interval_seconds=%s",
        settings["poll_interval_seconds"],
    )
    try:
        run_logger(
            data_logger,
            settings["poll_interval_seconds"],
            stop_event,
            run_once=args.once,
        )
    except KeyboardInterrupt:
        logger.info("Shutdown requested.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
