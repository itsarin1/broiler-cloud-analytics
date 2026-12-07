import csv
import io
import json
import logging
import threading
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError

from campus_server.config import CATEGORY_FILES, PIN_METADATA
from campus_server.data_logger import (
    BlynkAPIError,
    BlynkClient,
    CampusDataLogger,
    SnapshotStore,
    build_snapshot,
    normalize_base_url,
    run_logger,
)


class FakeResponse:
    def __init__(self, body, status=200):
        self.body = body.encode("utf-8")
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return self.body


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class ClientTests(unittest.TestCase):
    def test_reads_all_datastreams_in_one_getall_request(self):
        opener = FakeOpener([FakeResponse('{"v0":25,"v31":"M","a0":2}')])
        client = BlynkClient(
            "secret-token", "https://sgp1.blynk.cloud", opener=opener, retries=0
        )

        values = client.get_all_datastreams()

        self.assertEqual(values, {"v0": 25, "v31": "M", "a0": 2})
        self.assertEqual(len(opener.requests), 1)
        request, timeout = opener.requests[0]
        self.assertEqual(
            request.full_url.split("/external/api/")[1].split("?")[0], "getAll"
        )
        self.assertIn("token=secret-token", request.full_url)
        self.assertEqual(timeout, 10)

    def test_reads_device_status_with_separate_read_only_endpoint(self):
        opener = FakeOpener([FakeResponse("true")])
        client = BlynkClient("token", "blynk.cloud", opener=opener, retries=0)

        self.assertTrue(client.is_hardware_connected())
        self.assertEqual(len(opener.requests), 1)
        self.assertIn("/external/api/isHardwareConnected?", opener.requests[0][0].full_url)

    def test_client_rejects_all_write_endpoints(self):
        opener = FakeOpener([])
        client = BlynkClient("token", "blynk.cloud", opener=opener, retries=0)

        with self.assertRaises(ValueError):
            client._request("update")
        self.assertEqual(opener.requests, [])

    def test_rejects_non_blynk_or_non_https_hosts(self):
        for value in (
            "http://blynk.cloud",
            "https://example.com",
            "https://user:pass@blynk.cloud",
            "https://blynk.cloud/path",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_base_url(value)

    def test_retries_network_failure_with_exponential_backoff(self):
        opener = FakeOpener(
            [URLError("failure"), URLError("failure"), FakeResponse('{"v0":1}')]
        )
        delays = []
        client = BlynkClient(
            "token",
            "blynk.cloud",
            opener=opener,
            retries=2,
            sleeper=delays.append,
        )

        self.assertEqual(client.get_all_datastreams(), {"v0": 1})
        self.assertEqual(delays, [1.0, 2.0])

    def test_failure_does_not_expose_token_or_url(self):
        secret = "never-log-this-token"
        opener = FakeOpener([URLError("connection failed"), URLError("failed again")])
        client = BlynkClient(
            secret, "https://sgp1.blynk.cloud", opener=opener, retries=1
        )

        with self.assertRaises(BlynkAPIError) as caught:
            client.get_all_datastreams()
        self.assertEqual(str(caught.exception), "NETWORK_ERROR")
        self.assertNotIn(secret, str(caught.exception))
        self.assertNotIn(secret, repr(caught.exception))

        logger = logging.getLogger("test-secret-redaction")
        logger.handlers.clear()
        logger.setLevel(logging.ERROR)
        captured = io.StringIO()
        logger.addHandler(logging.StreamHandler(captured))
        with tempfile.TemporaryDirectory() as temp_dir:
            logging_client = BlynkClient(
                secret,
                "https://sgp1.blynk.cloud",
                opener=FakeOpener(
                    [URLError(f"failed https://sgp1.blynk.cloud?token={secret}")] * 2
                ),
                retries=1,
                sleeper=lambda _: None,
            )
            worker = CampusDataLogger(
                logging_client,
                SnapshotStore(temp_dir),
                logger=logger,
                clock=lambda: datetime(2026, 12, 7, tzinfo=timezone.utc),
            )
            worker.poll_once()
        logger.handlers.clear()
        self.assertNotIn(secret, captured.getvalue())

    def test_rejects_invalid_json_and_non_object_response(self):
        for body in (
            "not json",
            "[]",
            "true",
            '{"error":{"message":"secret"}}',
            '{"v0":NaN}',
        ):
            client = BlynkClient(
                "token",
                "blynk.cloud",
                opener=FakeOpener([FakeResponse(body)]),
                retries=0,
            )
            with self.subTest(body=body), self.assertRaises(BlynkAPIError):
                client.get_all_datastreams()


class SnapshotAndStorageTests(unittest.TestCase):
    def test_snapshot_preserves_nulls_pin_metadata_and_distinct_times(self):
        now = datetime(2026, 12, 7, 6, 30, tzinfo=timezone.utc)
        snapshot = build_snapshot(
            {"v0": 25.5, "v2": 1830, "v99": "future-pin"},
            now,
            api_status="OK",
            device_connected=False,
        )

        self.assertEqual(
            snapshot["polling_timestamp_utc"], "2026-12-07T06:30:00+00:00"
        )
        self.assertEqual(
            snapshot["polling_timestamp_jakarta"], "2026-12-07T13:30:00+07:00"
        )
        self.assertIsNone(snapshot["measurement_timestamp_utc"])
        self.assertEqual(
            snapshot["measurement_timestamp_status"], "UNAVAILABLE_FROM_GETALL"
        )
        self.assertEqual(snapshot["source"], "blynk_cloud_read_only")
        self.assertEqual(snapshot["execution_mode"], "campus-read-only")
        self.assertIsNone(snapshot["datastreams"]["v1"]["value"])
        self.assertEqual(snapshot["datastreams"]["v2"]["units"], "ADC count")
        self.assertEqual(snapshot["datastreams"]["v99"]["category"], None)
        self.assertEqual(snapshot["datastreams"]["v99"]["value"], "future-pin")
        self.assertFalse(snapshot["device_connected"])

    def test_snapshot_store_writes_jsonl_and_categorized_csv_with_null(self):
        now = datetime(2026, 12, 7, 6, 30, tzinfo=timezone.utc)
        snapshot = build_snapshot(
            {"v0": 25, "v1": None, "v20": 850, "v26": "PEAK"},
            now,
            api_status="OK",
            device_connected=True,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            store = SnapshotStore(temp_dir)
            store.append(snapshot)
            store.append(snapshot)
            root = Path(temp_dir)

            json_lines = (
                (root / "snapshots.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            )
            self.assertEqual(len(json_lines), 2)
            parsed = json.loads(json_lines[0])
            self.assertIsNone(parsed["datastreams"]["v1"]["value"])
            self.assertEqual(parsed["datastreams"]["v20"]["value"], 850)
            self.assertEqual(
                set(CATEGORY_FILES.values())
                - {path.name for path in root.glob("*.csv")},
                set(),
            )

            with (root / "sensor_history.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                sensors = list(csv.DictReader(source))
            self.assertEqual(len(sensors), 16)
            self.assertEqual(
                next(row for row in sensors if row["pin"] == "v1")["value"],
                "null",
            )

            with (root / "ml1_history.csv").open(encoding="utf-8", newline="") as source:
                ml1 = list(csv.DictReader(source))
            self.assertEqual(next(row for row in ml1 if row["pin"] == "v26")["value"], '"PEAK"')

    def test_all_existing_42_virtual_pins_are_categorized(self):
        self.assertEqual(set(PIN_METADATA), {f"v{index}" for index in range(42)})
        self.assertEqual(
            {metadata["category"] for metadata in PIN_METADATA.values()},
            {"sensor", "actuator", "ml1", "ml2", "analytics"},
        )

    def test_api_error_is_recorded_as_null_values(self):
        class Client:
            def get_all_datastreams(self):
                raise BlynkAPIError("HTTP_503")

            def is_hardware_connected(self):
                self.fail("device status must not trigger extra request after getAll failure")

        with tempfile.TemporaryDirectory() as temp_dir:
            logger = logging.getLogger("test-camp-data-logger")
            logger.disabled = True
            worker = CampusDataLogger(
                Client(),
                SnapshotStore(temp_dir),
                logger=logger,
                clock=lambda: datetime(2026, 12, 7, tzinfo=timezone.utc),
            )
            snapshot = worker.poll_once()
            self.assertEqual(snapshot["api_status"], "ERROR")
            self.assertEqual(snapshot["api_error"], "HTTP_503")
            self.assertIsNone(snapshot["device_connected"])
            self.assertIsNone(snapshot["datastreams"]["v0"]["value"])
            with (Path(temp_dir) / "sensor_history.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                row = next(row for row in csv.DictReader(source) if row["pin"] == "v0")
            self.assertEqual(row["api_error_code"], '"HTTP_503"')
            self.assertEqual(row["device_status_error_code"], "null")

    def test_device_status_failure_does_not_discard_datastream_values(self):
        class Client:
            def get_all_datastreams(self):
                return {"v0": 25}

            def is_hardware_connected(self):
                raise BlynkAPIError("NETWORK_ERROR")

        logger = logging.getLogger("test-device-status")
        logger.disabled = True
        with tempfile.TemporaryDirectory() as temp_dir:
            snapshot = CampusDataLogger(
                Client(),
                SnapshotStore(temp_dir),
                logger=logger,
                clock=lambda: datetime(2026, 12, 7, tzinfo=timezone.utc),
            ).poll_once()
            self.assertEqual(snapshot["api_status"], "OK")
            self.assertIsNone(snapshot["device_connected"])
            self.assertEqual(snapshot["device_status_error"], "NETWORK_ERROR")
            self.assertEqual(snapshot["datastreams"]["v0"]["value"], 25)


class LoggerLoopTests(unittest.TestCase):
    def test_run_once_does_not_sleep(self):
        class FakeLogger:
            def __init__(self):
                self.calls = 0
                self.logger = logging.getLogger("test-loop")
                self.logger.disabled = True

            def poll_once(self):
                self.calls += 1
                return {
                    "snapshot_id": "id",
                    "api_status": "OK",
                    "device_connected": True,
                }

        data_logger = FakeLogger()
        event = threading.Event()
        run_logger(data_logger, 60, event, run_once=True)
        self.assertEqual(data_logger.calls, 1)


if __name__ == "__main__":
    unittest.main()
