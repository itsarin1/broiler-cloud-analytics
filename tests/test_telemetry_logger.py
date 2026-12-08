import csv
import io
import json
import logging
import multiprocessing
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError

from telemetry_logger import (
    PIN_METADATA,
    BlynkReadOnlyClient,
    TelemetryAPIError,
    TelemetryStore,
    _aggregate_daily,
    build_snapshot,
    collect_once,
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


NOW = datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc)


def _persist_concurrent_snapshot(data_dir, start_event, results):
    start_event.wait(10)
    snapshot = build_snapshot(
        {"v0": 25},
        NOW,
        device_connected=True,
        run_id="multiprocess-concurrent-run",
    )
    results.put(TelemetryStore(data_dir).persist(snapshot))


class BlynkClientTests(unittest.TestCase):
    def test_fetches_all_datastream_values_in_a_single_getall_request(self):
        opener = FakeOpener(
            [FakeResponse('{"v0":25.5,"v2":1840,"v31":"M","v26":"PEAK"}')]
        )
        client = BlynkReadOnlyClient(
            "private-token", "https://sgp1.blynk.cloud", opener=opener, retries=0
        )

        values = client.get_all()

        self.assertEqual(values["v0"], 25.5)
        self.assertEqual(values["v26"], "PEAK")
        self.assertEqual(values["v31"], "M")
        self.assertEqual(len(opener.requests), 1)
        request, timeout = opener.requests[0]
        self.assertIn("/external/api/getAll?", request.full_url)
        self.assertIn("token=private-token", request.full_url)
        self.assertEqual(timeout, 10)

    def test_getall_keeps_future_datastreams_without_assigning_a_mapping(self):
        client = BlynkReadOnlyClient(
            "token",
            "blynk.cloud",
            opener=FakeOpener([FakeResponse('{"v42":"future","a0":1}')]),
            retries=0,
        )
        self.assertEqual(client.get_all(), {"v42": "future", "a0": 1})

    def test_device_offline_is_available_without_changing_read_only_behavior(self):
        opener = FakeOpener([FakeResponse("false")])
        client = BlynkReadOnlyClient("token", "blynk.cloud", opener=opener, retries=0)
        self.assertFalse(client.is_hardware_connected())
        self.assertIn("/external/api/isHardwareConnected?", opener.requests[0][0].full_url)

    def test_transient_api_failure_retries_without_leaking_credentials(self):
        token = "do-not-log-this"
        opener = FakeOpener(
            [URLError(f"failed https://blynk.cloud/?token={token}")] * 2
        )
        delays = []
        client = BlynkReadOnlyClient(
            token, "blynk.cloud", opener=opener, retries=1, sleeper=delays.append
        )
        with self.assertRaises(TelemetryAPIError) as caught:
            client.get_all()
        self.assertEqual(caught.exception.code, "NETWORK_ERROR")
        self.assertNotIn(token, str(caught.exception))
        self.assertEqual(delays, [1.0])

    def test_api_error_logging_never_emits_token_or_authenticated_url(self):
        token = "secret-token-for-logger-test"
        client = BlynkReadOnlyClient(
            token,
            "blynk.cloud",
            opener=FakeOpener(
                [URLError(f"failed https://blynk.cloud/?token={token}")]
            ),
            retries=0,
        )
        logger = logging.getLogger("test-telemetry-secret-redaction")
        logger.handlers.clear()
        logger.setLevel(logging.ERROR)
        capture = io.StringIO()
        logger.addHandler(logging.StreamHandler(capture))
        with tempfile.TemporaryDirectory() as temp_dir:
            collect_once(
                client,
                TelemetryStore(temp_dir),
                run_id="redaction",
                now=NOW,
                logger=logger,
            )
        logger.handlers.clear()
        self.assertNotIn(token, capture.getvalue())
        self.assertNotIn("https://", capture.getvalue())
        self.assertIn("NETWORK_ERROR", capture.getvalue())

    def test_rejects_bad_response_and_unsafe_hosts(self):
        for body in ("not json", "[]", '{"error":{"message":"secret"}}', '{"v0":NaN}'):
            client = BlynkReadOnlyClient(
                "token",
                "blynk.cloud",
                opener=FakeOpener([FakeResponse(body)]),
                retries=0,
            )
            with self.subTest(body=body), self.assertRaises(TelemetryAPIError):
                client.get_all()
        for host in (
            "http://blynk.cloud",
            "https://attacker.example",
            "https://user:pass@blynk.cloud",
            "https://blynk.cloud/path",
        ):
            with self.subTest(host=host), self.assertRaises(ValueError):
                BlynkReadOnlyClient("token", host)

    def test_client_exposes_no_datastream_write_operation(self):
        self.assertFalse(hasattr(BlynkReadOnlyClient, "update"))
        self.assertFalse(hasattr(BlynkReadOnlyClient, "update_datastream"))


class SnapshotTests(unittest.TestCase):
    def test_mapping_matches_audited_sensor_analytics_ml1_ml2_and_actuator_pins(self):
        self.assertEqual(
            {pin for pin, item in PIN_METADATA.items() if item["category"] == "sensor"},
            {"v0", "v1", "v2", "v3", "v4", "v12", "v22", "v23"},
        )
        self.assertEqual(
            {pin for pin, item in PIN_METADATA.items() if item["category"] == "analytics"},
            {"v10", "v11", "v13", "v14", "v15", "v16", "v17", "v21", "v24", "v25"},
        )
        self.assertEqual(
            {pin for pin, item in PIN_METADATA.items() if item["category"] == "ml1"},
            {"v26", "v28", "v29", "v30", "v38", "v39", "v40", "v41"},
        )
        self.assertEqual(
            {pin for pin, item in PIN_METADATA.items() if item["category"] == "ml2"},
            {"v20", "v27", "v31", "v32", "v33", "v34", "v35", "v36", "v37"},
        )
        self.assertEqual(
            {pin for pin, item in PIN_METADATA.items() if item["category"] == "actuator"},
            {"v5", "v6", "v7", "v8", "v9", "v18"},
        )
        self.assertEqual(
            {pin for pin, item in PIN_METADATA.items() if item["category"] == "configuration"},
            {"v19"},
        )
        self.assertEqual(PIN_METADATA["v2"]["units"], "ADC count")
        self.assertNotIn("ppm", PIN_METADATA["v2"]["units"])

    def test_missing_values_are_null_and_timestamps_not_misrepresented(self):
        record = build_snapshot(
            {"v0": 25, "v2": 2000},
            NOW,
            device_connected=True,
            run_id="run-1",
        )
        temp = next(row for row in record["datastreams"] if row["pin"] == "v0")
        missing = next(row for row in record["datastreams"] if row["pin"] == "v1")
        self.assertEqual(record["collection_timestamp_jakarta"], "2026-12-08T10:00:00+07:00")
        self.assertIsNone(record["source_measurement_timestamp_utc"])
        self.assertEqual(record["freshness_status"], "UNKNOWN")
        self.assertEqual(record["data_classification"], "UNKNOWN")
        self.assertEqual(temp["record_status"], "UNKNOWN_FRESHNESS")
        self.assertEqual(temp["value_json"], "25")
        self.assertEqual(missing["value_json"], "null")
        self.assertEqual(missing["value_status"], "MISSING")

    def test_invalid_sensor_values_and_offline_status_are_explicit(self):
        record = build_snapshot(
            {"v0": 0, "v1": 120, "v2": 5000, "v31": "X"},
            NOW,
            device_connected=False,
            run_id="offline",
        )
        values = {row["pin"]: row for row in record["datastreams"]}
        self.assertEqual(record["device_status"], "OFFLINE")
        self.assertEqual(values["v0"]["value_status"], "INVALID")
        self.assertEqual(values["v1"]["value_status"], "INVALID")
        self.assertEqual(values["v2"]["value_status"], "INVALID")
        self.assertEqual(values["v31"]["value_status"], "INVALID")
        self.assertEqual(values["v3"]["value_status"], "MISSING")
        self.assertEqual(values["v3"]["record_status"], "MISSING")
        summary = _aggregate_daily(record["datastreams"])
        temp_summary = next(row for row in summary if row["pin"] == "v0")
        self.assertEqual(temp_summary["offline_count"], 1)
        self.assertEqual(temp_summary["invalid_count"], 1)

    def test_mortality_requires_valid_population_and_cannot_exceed_it(self):
        valid = build_snapshot(
            {"v12": 8, "v23": 10},
            NOW,
            device_connected=True,
            run_id="mortality-valid",
        )
        impossible = build_snapshot(
            {"v12": 11, "v23": 10},
            NOW,
            device_connected=True,
            run_id="mortality-too-high",
        )
        unknown_population = build_snapshot(
            {"v12": 8},
            NOW,
            device_connected=True,
            run_id="mortality-no-population",
        )

        def mortality_row(record):
            return next(row for row in record["datastreams"] if row["pin"] == "v12")

        self.assertEqual(mortality_row(valid)["value_status"], "VALID")
        self.assertEqual(mortality_row(valid)["record_status"], "UNKNOWN_FRESHNESS")
        self.assertEqual(mortality_row(impossible)["value_status"], "INVALID")
        self.assertEqual(mortality_row(impossible)["record_status"], "INVALID")
        self.assertEqual(mortality_row(unknown_population)["value_status"], "UNVERIFIED")
        self.assertEqual(mortality_row(unknown_population)["record_status"], "UNVERIFIED")
        summary = _aggregate_daily(unknown_population["datastreams"])
        mortality_summary = next(row for row in summary if row["pin"] == "v12")
        self.assertEqual(mortality_summary["observed_poll_mean_json"], "")

    def test_source_measurement_timestamp_classifies_fresh_stale_and_future(self):
        source_times = {
            "v0": (NOW - timedelta(minutes=2)).isoformat(),
            "v1": (NOW - timedelta(minutes=11)).isoformat(),
            "v2": (NOW + timedelta(minutes=1)).isoformat(),
        }
        record = build_snapshot(
            {"v0": 25, "v1": 60, "v2": 2048},
            NOW,
            device_connected=True,
            run_id="timestamps",
            source_measurement_timestamps=source_times,
        )
        values = {row["pin"]: row for row in record["datastreams"]}
        self.assertEqual(values["v0"]["freshness_status"], "FRESH")
        self.assertEqual(values["v0"]["record_status"], "UNKNOWN_SOURCE")
        self.assertEqual(values["v1"]["freshness_status"], "STALE")
        self.assertEqual(values["v1"]["record_status"], "STALE")
        self.assertEqual(values["v2"]["freshness_status"], "INVALID")
        self.assertEqual(values["v2"]["record_status"], "INVALID_TIMESTAMP")

    def test_naive_and_malformed_source_timestamps_are_invalid(self):
        record = build_snapshot(
            {"v0": 25, "v1": 60},
            NOW,
            device_connected=True,
            source_measurement_timestamps={
                "v0": "2026-12-08T02:58:00",
                "v1": "not-a-timestamp",
            },
        )
        values = {row["pin"]: row for row in record["datastreams"]}
        for pin in ("v0", "v1"):
            self.assertEqual(values[pin]["freshness_status"], "INVALID")
            self.assertEqual(values[pin]["record_status"], "INVALID_TIMESTAMP")

    def test_naive_collection_timestamp_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "must include a timezone"):
            build_snapshot(
                {"v0": 25},
                datetime(2026, 12, 8, 3, 0),
                device_connected=True,
            )

    def test_uppercase_source_timestamp_mapping_is_normalized(self):
        source_timestamp = (
            NOW - timedelta(minutes=2)
        ).astimezone(timezone(timedelta(hours=7))).isoformat()
        record = build_snapshot(
            {"V0": 25},
            NOW,
            device_connected=True,
            source_measurement_timestamps={"V0": source_timestamp},
        )
        temp = next(row for row in record["datastreams"] if row["pin"] == "v0")
        self.assertEqual(temp["freshness_status"], "FRESH")
        self.assertEqual(
            temp["source_measurement_timestamp_utc"],
            (NOW - timedelta(minutes=2)).isoformat(),
        )

    def test_ml2_publication_time_is_not_a_source_measurement_timestamp(self):
        record = build_snapshot(
            {"v20": 900, "v27": 1200, "v32": 100, "v33": 1.2,
             "v34": 28, "v35": "SUCCESS", "v36": 7, "v37": NOW.isoformat()},
            NOW,
            device_connected=True,
            source_measurement_timestamps={"V20": NOW.isoformat()},
        )
        prediction = next(
            row for row in record["datastreams"] if row["pin"] == "v20"
        )
        self.assertEqual(prediction["freshness_status"], "FRESH")
        self.assertEqual(prediction["source_measurement_timestamp_utc"], "")

    def test_simulation_and_prototype_statuses_are_not_validated(self):
        simulated = build_snapshot(
            {"v0": 25, "v20": 800, "v35": "SIMULATION / DEMO"},
            NOW,
            device_connected=True,
            run_id="simulated",
        )
        prototype = build_snapshot(
            {"v0": 25, "v20": 800, "v35": "PROTOTYPE / TEST"},
            NOW,
            device_connected=True,
            run_id="prototype",
        )
        sim_temp = next(row for row in simulated["datastreams"] if row["pin"] == "v0")
        sim_prediction = next(row for row in simulated["datastreams"] if row["pin"] == "v20")
        proto_temp = next(row for row in prototype["datastreams"] if row["pin"] == "v0")
        proto_prediction = next(row for row in prototype["datastreams"] if row["pin"] == "v20")
        self.assertEqual(simulated["data_classification"], "UNKNOWN")
        self.assertEqual(sim_temp["record_status"], "UNKNOWN_FRESHNESS")
        self.assertEqual(sim_prediction["record_status"], "SIMULATED")
        self.assertEqual(proto_temp["record_status"], "UNKNOWN_FRESHNESS")
        self.assertEqual(proto_prediction["record_status"], "PROTOTYPE")

    def test_api_error_is_a_persistable_snapshot_with_no_fabricated_values(self):
        class Client:
            def get_all(self):
                raise TelemetryAPIError("HTTP_503")

            def is_hardware_connected(self):
                self.fail("connection endpoint should not run after getAll error")

        with tempfile.TemporaryDirectory() as temp_dir:
            record, stored = collect_once(
                Client(),
                TelemetryStore(temp_dir),
                run_id="api-error",
                now=NOW,
            )
            self.assertTrue(stored)
            self.assertEqual(record["api_status"], "ERROR")
            self.assertEqual(record["api_error_code"], "HTTP_503")
            self.assertEqual(record["device_status"], "UNKNOWN")
            self.assertTrue(
                all(row["value_json"] == "null" for row in record["datastreams"])
            )

    def test_unverified_ml1_and_invalid_actuator_values_are_archived(self):
        record = build_snapshot(
            {"v26": "PEAK", "v5": "ON", "v42": 7},
            NOW,
            device_connected=True,
        )
        values = {row["pin"]: row for row in record["datastreams"]}
        self.assertEqual(values["v26"]["category"], "ml1")
        self.assertEqual(values["v26"]["value_status"], "UNVERIFIED")
        self.assertEqual(values["v5"]["category"], "actuator")
        self.assertEqual(values["v5"]["value_status"], "INVALID")
        self.assertEqual(values["v42"]["category"], "unmapped")

    def test_duplicate_run_is_idempotent_and_daily_summary_rebuilt(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TelemetryStore(temp_dir)
            first = build_snapshot(
                {"v0": 25},
                NOW,
                device_connected=True,
                run_id="same-run",
            )
            self.assertTrue(store.persist(first))
            self.assertFalse(store.persist(first))
            with (Path(temp_dir) / "history_v1.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                rows = list(csv.DictReader(source))
            self.assertEqual(len(rows), len(first["datastreams"]))
            v0 = next(row for row in rows if row["pin"] == "v0")
            self.assertEqual(v0["value_json"], "25")
            with (Path(temp_dir) / "daily_summary_v1.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                summaries = list(csv.DictReader(source))
            self.assertEqual(len(summaries), len(first["datastreams"]))
            temp_summary = next(row for row in summaries if row["pin"] == "v0")
            self.assertEqual(temp_summary["unknown_freshness_count"], "1")
            self.assertEqual(temp_summary["validated_fresh_count"], "0")
            self.assertEqual(temp_summary["validated_mean_json"], "")
            self.assertEqual(temp_summary["observed_poll_mean_json"], "25.0")

    def test_conflicting_snapshot_reusing_record_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TelemetryStore(temp_dir)
            first = build_snapshot(
                {"v0": 25},
                NOW,
                device_connected=True,
                run_id="reused-run",
            )
            conflict = build_snapshot(
                {"v0": 28},
                NOW.replace(minute=5),
                device_connected=True,
                run_id="reused-run",
            )
            self.assertTrue(store.persist(first))
            with self.assertRaisesRegex(ValueError, "Conflicting telemetry snapshot"):
                store.persist(conflict)
            with (Path(temp_dir) / "history_v1.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                rows = list(csv.DictReader(source))
            self.assertEqual(len(rows), len(first["datastreams"]))
            value = next(row["value_json"] for row in rows if row["pin"] == "v0")
            self.assertEqual(value, "25")

    def test_retry_rebuilds_summary_after_history_append_succeeded(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TelemetryStore(temp_dir)
            snapshot = build_snapshot(
                {"v0": 25},
                NOW,
                device_connected=True,
                run_id="summary-recovery",
            )
            original_write_daily = store._write_daily
            calls = 0

            def fail_once(rows):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise OSError("simulated summary write interruption")
                original_write_daily(rows)

            store._write_daily = fail_once
            with self.assertRaises(OSError):
                store.persist(snapshot)
            self.assertTrue((Path(temp_dir) / "history_v1.csv").exists())
            self.assertFalse((Path(temp_dir) / "daily_summary_v1.csv").exists())

            store._write_daily = original_write_daily
            self.assertFalse(store.persist(snapshot))
            with (Path(temp_dir) / "daily_summary_v1.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                summaries = list(csv.DictReader(source))
            self.assertEqual(len(summaries), len(snapshot["datastreams"]))

    def test_retry_completes_snapshot_after_interrupted_row_append(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TelemetryStore(temp_dir)
            snapshot = build_snapshot(
                {"v0": 25},
                NOW,
                device_connected=True,
                run_id="partial-append-recovery",
            )
            original_append = store._append_history

            def append_partial_then_fail(rows):
                original_append(rows[:3])
                raise OSError("simulated history append interruption")

            store._append_history = append_partial_then_fail
            with self.assertRaises(OSError):
                store.persist(snapshot)

            store._append_history = original_append
            self.assertTrue(store.persist(snapshot))
            with (Path(temp_dir) / "history_v1.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                history = list(csv.DictReader(source))
            with (Path(temp_dir) / "daily_summary_v1.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                summaries = list(csv.DictReader(source))
            self.assertEqual(len(history), len(snapshot["datastreams"]))
            self.assertEqual(len(summaries), len(snapshot["datastreams"]))

    def test_concurrent_duplicate_writes_do_not_duplicate_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TelemetryStore(temp_dir)
            snapshot = build_snapshot(
                {"v0": 25},
                NOW,
                device_connected=True,
                run_id="concurrent-run",
            )
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: store.persist(snapshot), range(4)))
            self.assertEqual(results.count(True), 1)
            self.assertEqual(results.count(False), 3)
            with (Path(temp_dir) / "history_v1.csv").open(
                encoding="utf-8", newline=""
            ) as source:
                rows = list(csv.DictReader(source))
            self.assertEqual(len(rows), len(snapshot["datastreams"]))

    def test_cross_process_duplicate_writes_are_serialized(self):
        context = multiprocessing.get_context("spawn")
        with tempfile.TemporaryDirectory() as temp_dir:
            start_event = context.Event()
            results = context.Queue()
            processes = [
                context.Process(
                    target=_persist_concurrent_snapshot,
                    args=(temp_dir, start_event, results),
                )
                for _ in range(3)
            ]
            try:
                for process in processes:
                    process.start()
                start_event.set()
                outcomes = [results.get(timeout=30) for _ in processes]
                for process in processes:
                    process.join(timeout=30)
                    self.assertEqual(process.exitcode, 0)
                self.assertEqual(outcomes.count(True), 1)
                self.assertEqual(outcomes.count(False), 2)
            finally:
                for process in processes:
                    if process.is_alive():
                        process.terminate()
                        process.join()
                results.close()

    def test_file_lock_is_released_when_persistence_fails(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = TelemetryStore(temp_dir)
            snapshot = build_snapshot(
                {"v0": 25},
                NOW,
                device_connected=True,
                run_id="lock-release",
            )
            read_history = store._read_history

            def fail_read():
                raise OSError("read failed")

            store._read_history = fail_read
            with self.assertRaises(OSError):
                store.persist(snapshot)

            store._read_history = read_history
            self.assertTrue(store.persist(snapshot))

    def test_daily_summary_rolls_over_at_asia_jakarta_midnight(self):
        before_midnight = build_snapshot(
            {"v0": 24},
            datetime(2026, 12, 7, 16, 59, tzinfo=timezone.utc),
            device_connected=True,
            run_id="before",
        )
        after_midnight = build_snapshot(
            {"v0": 26},
            datetime(2026, 12, 7, 17, 1, tzinfo=timezone.utc),
            device_connected=True,
            run_id="after",
        )
        rows = before_midnight["datastreams"] + after_midnight["datastreams"]
        summary = _aggregate_daily(rows)
        v0_days = [row["date_jakarta"] for row in summary if row["pin"] == "v0"]
        self.assertEqual(v0_days, ["2026-12-07", "2026-12-08"])

    def test_stale_simulated_and_prototype_records_never_enter_validated_means(self):
        stale = build_snapshot(
            {
                "v20": 850,
                "v35": "SUCCESS",
                "v37": "2026-12-08T02:00:00+00:00",
            },
            NOW,
            device_connected=True,
            run_id="stale",
        )["datastreams"]
        simulated = build_snapshot(
            {"v20": 27, "v35": "SIMULATION / DEMO"},
            NOW,
            device_connected=True,
            run_id="simulated",
        )["datastreams"]
        prototype = build_snapshot(
            {"v20": 29, "v35": "PROTOTYPE / TEST"},
            NOW,
            device_connected=True,
            run_id="prototype",
        )["datastreams"]
        candidates = [
            row
            for record in (stale, simulated, prototype)
            for row in record
            if row["pin"] == "v20"
        ]
        result = _aggregate_daily(candidates)[0]
        self.assertEqual(result["validated_fresh_count"], 0)
        self.assertEqual(result["validated_mean_json"], "")
        self.assertEqual(result["stale_count"], 1)
        self.assertEqual(result["simulated_count"], 1)
        self.assertEqual(result["prototype_count"], 1)
        self.assertEqual(result["observed_poll_mean_json"], "")

    def test_stale_count_tracks_freshness_independent_of_value_and_provenance(self):
        stale_publication = (NOW - timedelta(minutes=11)).isoformat()
        cases = (
            (
                {"v20": 850, "v37": stale_publication},
                {},
                True,
            ),
            (
                {"v20": 10001, "v35": "SUCCESS", "v37": stale_publication,
                 "v27": 1000, "v32": 50, "v33": 2, "v34": 28, "v36": 7},
                {},
                True,
            ),
            (
                {"v20": None, "v35": "SUCCESS", "v37": stale_publication,
                 "v27": 1000, "v32": 50, "v33": 2, "v34": 28, "v36": 7},
                {},
                True,
            ),
            (
                {"v20": 850, "v35": "SIMULATION / DEMO", "v37": stale_publication},
                {},
                True,
            ),
            (
                {"v20": 850, "v35": "PROTOTYPE / TEST", "v37": stale_publication},
                {},
                False,
            ),
            (
                {"v20": 850, "v35": "SUCCESS", "v37": stale_publication,
                 "v27": 1000, "v32": 50, "v33": 2, "v34": 28, "v36": 7},
                {},
                False,
            ),
        )
        candidates = []
        for index, (values, timestamps, connected) in enumerate(cases):
            candidates.extend(
                row
                for row in build_snapshot(
                    values,
                    NOW,
                    device_connected=connected,
                    run_id=f"stale-quality-{index}",
                    source_measurement_timestamps=timestamps,
                )["datastreams"]
                if row["pin"] == "v20"
            )
        unknown = next(
            row
            for row in build_snapshot(
                {"v20": 850},
                NOW,
                device_connected=True,
                run_id="unknown-freshness",
            )["datastreams"]
            if row["pin"] == "v20"
        )
        candidates.append(unknown)

        result = _aggregate_daily(candidates)[0]

        self.assertEqual(result["stale_count"], 4)
        self.assertEqual(result["unknown_freshness_count"], 1)
        self.assertEqual(result["invalid_count"], 1)
        self.assertEqual(result["missing_count"], 1)
        self.assertEqual(result["offline_count"], 2)
        self.assertEqual(result["simulated_count"], 1)
        self.assertEqual(result["prototype_count"], 1)
        self.assertEqual(result["validated_fresh_count"], 0)
        self.assertEqual(result["validated_mean_json"], "")
        self.assertEqual(result["observed_poll_mean_json"], "")

    def test_ml2_metrics_require_complete_success_and_fresh_publication_marker(self):
        common = {
            "v20": 900,
            "v27": 1200,
            "v32": 100,
            "v33": 1.2,
            "v34": 28,
            "v36": 7,
            "v35": "SUCCESS",
            "v37": NOW.isoformat(),
        }

        def rows(values, connected=True):
            return {
                row["pin"]: row
                for row in build_snapshot(
                    values, NOW, device_connected=connected
                )["datastreams"]
            }

        complete = rows(common)
        for pin in ("v20", "v27", "v32", "v33", "v34", "v36"):
            self.assertEqual(complete[pin]["value_status"], "VALID")
            self.assertEqual(complete[pin]["freshness_status"], "FRESH")
            self.assertEqual(complete[pin]["record_status"], "UNKNOWN_SOURCE")
        complete_summary = _aggregate_daily(
            [complete["v20"], complete["v27"]]
        )
        self.assertTrue(
            all(item["validated_fresh_count"] == 0 for item in complete_summary)
        )

        rejected_statuses = (
            "RUNNING",
            "PARTIAL UPDATE",
            "API ERROR",
            "MODEL ERROR",
            "INVALID AGE",
            "SUCCESS | UNRECOGNIZED",
        )
        for status in rejected_statuses:
            with self.subTest(status=status):
                rejected = rows({**common, "v35": status})
                self.assertEqual(rejected["v20"]["value_status"], "VALID")
                self.assertEqual(rejected["v20"]["record_status"], "UNVERIFIED")

        missing_marker = rows({key: value for key, value in common.items() if key != "v37"})
        self.assertEqual(missing_marker["v20"]["value_status"], "VALID")
        self.assertEqual(missing_marker["v20"]["record_status"], "UNVERIFIED")
        missing_status = rows({key: value for key, value in common.items() if key != "v35"})
        self.assertEqual(missing_status["v20"]["value_status"], "VALID")
        self.assertEqual(missing_status["v20"]["record_status"], "UNVERIFIED")
        stale_marker = rows(
            {**common, "v37": (NOW - timedelta(minutes=11)).isoformat()}
        )
        self.assertEqual(stale_marker["v20"]["value_status"], "VALID")
        self.assertEqual(stale_marker["v20"]["record_status"], "UNVERIFIED")
        self.assertEqual(stale_marker["v20"]["freshness_status"], "STALE")
        future_marker = rows(
            {**common, "v37": (NOW + timedelta(minutes=1)).isoformat()}
        )
        self.assertEqual(future_marker["v20"]["value_status"], "VALID")
        self.assertEqual(future_marker["v20"]["record_status"], "UNVERIFIED")
        self.assertEqual(future_marker["v20"]["freshness_status"], "INVALID")
        incomplete = rows({key: value for key, value in common.items() if key != "v27"})
        self.assertEqual(incomplete["v20"]["value_status"], "VALID")
        self.assertEqual(incomplete["v20"]["record_status"], "UNVERIFIED")
        offline = rows(common, connected=False)
        self.assertEqual(offline["v20"]["value_status"], "VALID")
        self.assertEqual(offline["v20"]["device_status"], "OFFLINE")
        self.assertEqual(offline["v20"]["record_status"], "OFFLINE")
        self.assertEqual(offline["v20"]["freshness_status"], "FRESH")

    def test_ml2_unavailable_metrics_are_not_current_prediction_values(self):
        common = {
            "v20": 900,
            "v27": 1200,
            "v32": 100,
            "v33": 1.2,
            "v34": 28,
            "v36": 7,
            "v37": NOW.isoformat(),
        }
        negative_gain = {
            **common,
            "v35": "SUCCESS | NEGATIVE GAIN; V32/V33 UNCHANGED (FCR N/A)",
        }
        rows = {
            row["pin"]: row
            for row in build_snapshot(negative_gain, NOW, device_connected=True)["datastreams"]
        }
        self.assertEqual(rows["v20"]["value_status"], "VALID")
        self.assertEqual(rows["v27"]["value_status"], "VALID")
        self.assertEqual(rows["v32"]["value_status"], "VALID")
        self.assertEqual(rows["v32"]["record_status"], "UNVERIFIED")
        self.assertEqual(rows["v33"]["value_status"], "VALID")
        self.assertEqual(rows["v33"]["record_status"], "UNVERIFIED")

        fcr_unavailable = {
            **common,
            "v33": 1.2,
            "v35": "SUCCESS | FCR NOT AVAILABLE; V33 UNCHANGED",
        }
        rows = {
            row["pin"]: row
            for row in build_snapshot(fcr_unavailable, NOW, device_connected=True)["datastreams"]
        }
        self.assertEqual(rows["v32"]["value_status"], "VALID")
        self.assertEqual(rows["v33"]["value_status"], "VALID")
        self.assertEqual(rows["v33"]["record_status"], "UNVERIFIED")

class DatastreamContractTests(unittest.TestCase):

    def test_updated_datastream_numeric_contract(self):
        from telemetry_logger import _value_status

        for value in (0, 1, 21):
            self.assertEqual(_value_status("v22", value), "VALID")

        for value in (-1, 1.5):
            self.assertEqual(_value_status("v22", value), "INVALID")

        self.assertEqual(_value_status("v22", None), "MISSING")

        for pin in (
            "v5", "v6", "v7", "v8", "v9", "v18",
            "v28", "v31", "v38", "v39"
        ):
            for value in (0, 1):
                self.assertEqual(_value_status(pin, value), "VALID")

            for value in (-1, 2, 0.5, "ON"):
                self.assertEqual(_value_status(pin, value), "INVALID")

            self.assertEqual(_value_status(pin, None), "MISSING")

        self.assertEqual(_value_status("v41", -1), "UNVERIFIED")
        for value in (0, 1, 2, 3):
            self.assertEqual(_value_status("v41", value), "VALID")

        for value in (-2, 4, 1.5):
            self.assertEqual(_value_status("v41", value), "INVALID")

        self.assertEqual(_value_status("v41", None), "MISSING")
        self.assertEqual(_value_status("v35", "x" * 120), "VALID")
        self.assertEqual(_value_status("v35", "x" * 121), "INVALID")
        self.assertEqual(
            _value_status("v37", "2026-12-08T03:00:00+00:00"), "VALID"
        )
        self.assertEqual(_value_status("v37", "2026-12-08T03:00:00"), "INVALID")

    def test_all_42_datastreams_are_registered(self):
        self.assertEqual(
            set(PIN_METADATA),
            {f"v{i}" for i in range(42)}
        )


class PinNormalizationTests(unittest.TestCase):

    def test_uppercase_pins_are_normalized(self):
        record = build_snapshot(
            {"V0": 27.2, "V1": 60.9},
            NOW,
            device_connected=True,
        )

        rows = {
            row["pin"]: row
            for row in record["datastreams"]
        }

        self.assertEqual(len(record["datastreams"]), 42)
        self.assertEqual(rows["v0"]["value_json"], "27.2")
        self.assertEqual(rows["v1"]["value_json"], "60.9")
        self.assertNotIn("V0", rows)

    def test_identical_duplicate_pins_are_collapsed(self):
        record = build_snapshot(
            {"V0": 25, "v0": 25},
            NOW,
            device_connected=True,
        )

        self.assertEqual(len(record["datastreams"]), 42)

    def test_conflicting_duplicate_pins_are_rejected(self):
        with self.assertRaises(ValueError):
            build_snapshot(
                {"V0": 25, "v0": 30},
                NOW,
                device_connected=True,
            )

    def test_duplicate_pin_values_compare_boolean_and_numeric_types_safely(self):
        record = build_snapshot(
            {"V0": 25, "v0": 25.0},
            NOW,
            device_connected=True,
        )
        self.assertEqual(len(record["datastreams"]), 42)
        with self.assertRaises(ValueError):
            build_snapshot(
                {"V0": True, "v0": 1},
                NOW,
                device_connected=True,
            )

    def test_daily_summary_normalizes_legacy_uppercase_pin_names(self):
        record = build_snapshot(
            {"v0": 25},
            NOW,
            device_connected=True,
        )["datastreams"]
        row = next(item for item in record if item["pin"] == "v0")
        row["pin"] = "V0"

        summary = _aggregate_daily([row])

        self.assertEqual(summary[0]["pin"], "v0")
        self.assertEqual(summary[0]["snapshot_count"], 1)

    def test_uppercase_ml2_status_is_classified(self):
        record = build_snapshot(
            {
                "V35": "SIMULATION / DEMO",
                "V20": 800,
            },
            NOW,
            device_connected=True,
        )

        rows = {
            row["pin"]: row
            for row in record["datastreams"]
        }

        self.assertEqual(
            rows["v20"]["record_status"],
            "SIMULATED"
        )


if __name__ == "__main__":
    unittest.main()