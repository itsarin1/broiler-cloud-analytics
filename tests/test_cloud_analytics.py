import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import cloud_analytics as analytics

UTC = timezone.utc
NOW = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)
FEED_START = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)


def sample_values(**overrides):
    values = {
        "temperature_c": 25,
        "relative_humidity_pct": 60,
        "mq2_raw_adc": 400,
        "weight_g": 750,
        "feed_inventory_g": 1000,
        "mortality_count": 0,
        "age_days": 21,
        "initial_population": 100,
    }
    values.update(overrides)
    return values


def test_thi_formula_and_invalid_inputs():
    assert analytics.calculate_thi(25, 60) == 72.76
    assert analytics.calculate_thi(27.2, 60.9) == 75.96
    assert analytics.calculate_thi(5, 1) == 50.31
    assert analytics.calculate_thi(55, 100) == 131.0
    assert analytics.calculate_thi(0, 0) is None
    assert analytics.calculate_thi(float("nan"), 50) is None


@pytest.mark.parametrize(
    "temperature,humidity",
    [(4.99, 50), (55.01, 50), (25, 0), (25, 100.01), (None, 50), (25, None)],
)
def test_thi_rejects_missing_and_out_of_contract_inputs(temperature, humidity):
    assert analytics.calculate_thi(temperature, humidity) is None


def test_thi_is_withheld_when_one_source_measurement_is_stale(tmp_path):
    store = analytics.HistoryStore(tmp_path, "dry_run", "dry-run")
    values = sample_values()
    values["source_timestamps"] = {
        "temperature_c": (NOW - timedelta(minutes=11)).isoformat(),
        "relative_humidity_pct": (NOW - timedelta(minutes=1)).isoformat(),
    }

    record, outputs, _, _ = analytics.process_snapshot(
        values,
        mode="dry-run",
        store=store,
        processing_timestamp=NOW,
    )

    assert "v16" not in outputs
    assert record["validity"]["temperature_c"] == "STALE"
    assert record["validity"]["thi"] == "INSUFFICIENT DATA"


def test_zero_age_is_valid_input():
    assert analytics.validate_value("age_days", 0) == (0.0, "VALID")


def test_forecast_uses_sorted_recent_samples_and_thirty_minute_horizon():
    samples = [
        {"timestamp": (NOW - timedelta(minutes=10)).isoformat(), "temperature_c": 20},
        {"timestamp": (NOW - timedelta(minutes=5)).isoformat(), "temperature_c": 21},
        {"timestamp": NOW.isoformat(), "temperature_c": 22},
    ]
    assert analytics.predict_temperature(samples, NOW) == (28.0, "VALID")


def test_forecast_handles_out_of_order_and_duplicate_timestamps():
    samples = [
        {"timestamp": NOW.isoformat(), "temperature_c": 22},
        {"timestamp": (NOW - timedelta(minutes=10)).isoformat(), "temperature_c": 20},
        {"timestamp": (NOW - timedelta(minutes=5)).isoformat(), "temperature_c": 21},
        {"timestamp": NOW.isoformat().replace("+00:00", "Z"), "temperature_c": 22.0},
    ]
    assert analytics.predict_temperature(samples, NOW) == (28.0, "VALID")


def test_forecast_rejects_conflicting_values_at_same_timestamp():
    duplicate_time = (NOW - timedelta(minutes=5)).isoformat()
    samples = [
        {"timestamp": (NOW - timedelta(minutes=10)).isoformat(), "temperature_c": 20},
        {"timestamp": duplicate_time, "temperature_c": 21},
        {"timestamp": duplicate_time, "temperature_c": 22},
        {"timestamp": NOW.isoformat(), "temperature_c": 23},
    ]

    assert analytics.predict_temperature(samples, NOW) == (None, "INVALID")


def test_forecast_uses_irregular_elapsed_minutes_not_sample_index():
    samples = [
        {"timestamp": NOW.isoformat(), "temperature_c": 26},
        {"timestamp": (NOW - timedelta(minutes=30)).isoformat(), "temperature_c": 20},
        {"timestamp": (NOW - timedelta(minutes=17)).isoformat(), "temperature_c": 22.6},
    ]

    assert analytics.predict_temperature(samples, NOW) == (32.0, "VALID")


def test_forecast_caps_history_to_latest_eighteen_observations():
    samples = [
        {
            "timestamp": (NOW - timedelta(minutes=76 - index * 4)).isoformat(),
            "temperature_c": value,
        }
        for index, value in enumerate(
            [55, 5]
            + [20 + 0.1 * (8 + index * 4) for index in range(18)]
        )
    ]

    assert analytics.predict_temperature(samples, NOW) == (30.6, "VALID")


@pytest.mark.parametrize(
    "samples,expected",
    [
        ([{"timestamp": NOW.isoformat(), "temperature_c": 20}], "INSUFFICIENT DATA"),
        (
            [
                {"timestamp": (NOW - timedelta(minutes=5)).isoformat(), "temperature_c": 20},
                {"timestamp": NOW.isoformat(), "temperature_c": 21},
            ],
            "INSUFFICIENT DATA",
        ),
        (
            [
                {
                    "timestamp": (NOW - timedelta(minutes=20)).isoformat(),
                    "temperature_c": 20,
                },
                {
                    "timestamp": (NOW - timedelta(minutes=15)).isoformat(),
                    "temperature_c": 21,
                },
                {
                    "timestamp": (NOW - timedelta(minutes=12)).isoformat(),
                    "temperature_c": 22,
                },
            ],
            "STALE",
        ),
        (
            [
                {"timestamp": "2026-12-01T04:50:00", "temperature_c": 20},
                {"timestamp": (NOW - timedelta(minutes=5)).isoformat(), "temperature_c": 21},
                {"timestamp": NOW.isoformat(), "temperature_c": 22},
            ],
            "INSUFFICIENT DATA",
        ),
    ],
)
def test_forecast_reports_insufficient_stale_and_naive_time(samples, expected):
    assert analytics.predict_temperature(samples, NOW)[1] == expected


def test_forecast_rejects_future_and_invalid_temperature_samples():
    samples = [
        {"timestamp": (NOW - timedelta(minutes=10)).isoformat(), "temperature_c": 20},
        {"timestamp": (NOW - timedelta(minutes=5)).isoformat(), "temperature_c": 21},
        {"timestamp": (NOW + timedelta(minutes=1)).isoformat(), "temperature_c": 22},
    ]
    assert analytics.predict_temperature(samples, NOW)[1] == "INSUFFICIENT DATA"


def test_forecast_rejects_latest_valid_observation_older_than_ten_minutes():
    samples = [
        {
            "timestamp": (NOW - timedelta(minutes=age)).isoformat(),
            "temperature_c": 20 + (10 - age) / 5,
        }
        for age in (20, 15, 11)
    ]

    assert analytics.predict_temperature(samples, NOW) == (None, "STALE")


def test_single_weight_never_becomes_representative_without_contract(tmp_path):
    store = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    record, outputs, _, _ = analytics.process_snapshot(
        sample_values(),
        mode="integration-test",
        store=store,
        processing_timestamp=NOW,
        confirm_freshness=True,
    )
    assert "v10" not in outputs
    assert record["validity"]["representative_weight"] == "INSUFFICIENT DATA"


def test_representative_weight_requires_named_protocol_and_confirmation(tmp_path):
    store = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    _, outputs, _, _ = analytics.process_snapshot(
        sample_values(),
        mode="integration-test",
        store=store,
        processing_timestamp=NOW,
        weight_contract_id=analytics.WEIGHT_SAMPLING_CONTRACT_ID,
        confirm_representative_weight=True,
        confirm_freshness=True,
    )
    assert outputs["v10"] == 750


def test_feed_inventory_first_read_noise_refill_and_decrease():
    state = {
        "last_feed_inventory_g": None,
        "daily_disappearance_g": None,
        "cumulative_disappearance_g": None,
    }
    assert analytics._feed_state_update(
        state, 1000, FEED_START
    )["status"] == "INSUFFICIENT DATA"
    assert state["daily_disappearance_g"] is None
    assert analytics._feed_state_update(
        state, 998, FEED_START + timedelta(minutes=5)
    )["status"] == "INSUFFICIENT DATA"
    result = analytics._feed_state_update(
        state, 996, FEED_START + timedelta(minutes=10)
    )
    assert result["status"] == "VALID"
    assert result["daily"] == 4
    refill = analytics._feed_state_update(
        state, 1100, FEED_START + timedelta(minutes=15)
    )
    assert refill["refill_detected"] is True
    assert state["daily_disappearance_g"] == 4
    assert state["cumulative_disappearance_g"] == 4
    missing = analytics._feed_state_update(
        state, None, FEED_START + timedelta(minutes=20)
    )
    assert missing["status"] == "MISSING"
    assert state["daily_disappearance_g"] == 4
    assert state["cumulative_disappearance_g"] == 4


def test_feed_refill_preserves_known_disappearance_and_marks_coverage_incomplete():
    state = {}
    observations = (
        (1000, 0),
        (900, 60),
        (1400, 120),
        (1300, 180),
    )
    results = [
        analytics._feed_state_update(
            state, inventory, FEED_START + timedelta(minutes=offset)
        )
        for inventory, offset in observations
    ]

    assert results[1]["daily"] == 100
    assert results[2]["refill_detected"] is True
    assert results[3]["daily"] == 200
    assert results[3]["cumulative"] == 200
    assert results[3]["status"] == "VALID"
    assert results[3]["daily_coverage_complete"] is False
    assert state["cumulative_coverage_complete"] is False


def test_incomplete_feed_coverage_does_not_publish_daily_consumption_or_fulfillment(
    tmp_path,
):
    store = analytics.HistoryStore(tmp_path, "dry_run", "dry-run")
    outputs_by_inventory = []
    state = None
    for offset, inventory in ((0, 1000), (60, 900), (120, 1400), (180, 1300)):
        _, outputs, state, _ = analytics.process_snapshot(
            sample_values(feed_inventory_g=inventory),
            mode="dry-run",
            store=store,
            processing_timestamp=FEED_START + timedelta(minutes=offset),
            target_per_bird_g=100,
            target_age_days=21,
            target_source="documented test target",
        )
        store.save_state(state)
        outputs_by_inventory.append(outputs)

    assert outputs_by_inventory[1]["v11"] == 100
    assert "v11" not in outputs_by_inventory[2]
    assert "v11" not in outputs_by_inventory[3]
    assert "v24" not in outputs_by_inventory[3]
    assert "v25" not in outputs_by_inventory[3]
    assert state["cumulative_disappearance_g"] == 200


def test_feed_missing_and_invalid_intervals_preserve_only_observed_subtotals():
    state = {}
    analytics._feed_state_update(state, 1000, FEED_START)
    analytics._feed_state_update(state, 900, FEED_START + timedelta(hours=1))
    missing = analytics._feed_state_update(
        state, None, FEED_START + timedelta(hours=2)
    )
    assert missing["cumulative"] == 100
    assert missing["daily_coverage_complete"] is False

    assert analytics._feed_state_update(
        state, 800, FEED_START + timedelta(hours=3)
    )["status"] == "INSUFFICIENT DATA"
    resumed = analytics._feed_state_update(
        state, 700, FEED_START + timedelta(hours=4)
    )
    assert resumed["daily"] == 200
    assert resumed["cumulative"] == 200
    assert resumed["daily_coverage_complete"] is False

    state["daily_disappearance_g"] = 150
    state["cumulative_disappearance_g"] = 500
    state["last_feed_inventory_g"] = 10000
    state["last_feed_observed_inventory_g"] = 10000
    state["last_feed_observation_timestamp"] = (
        FEED_START + timedelta(hours=5)
    ).isoformat()
    state["feed_tracking_valid"] = True
    invalid = analytics._feed_state_update(
        state, 6000, FEED_START + timedelta(hours=6)
    )
    assert invalid["status"] == "INVALID"
    assert invalid["daily"] == 150
    assert invalid["cumulative"] == 500


def test_feed_large_gap_does_not_invent_disappearance():
    state = {}
    analytics._feed_state_update(state, 1000, FEED_START)
    analytics._feed_state_update(state, 900, FEED_START + timedelta(hours=1))

    gap = analytics._feed_state_update(
        state, 800, FEED_START + timedelta(hours=26)
    )
    assert gap["status"] == "INSUFFICIENT DATA"
    assert gap["cumulative"] == 100

    resumed = analytics._feed_state_update(
        state, 700, FEED_START + timedelta(hours=27)
    )
    assert resumed["cumulative"] == 200
    assert resumed["daily_coverage_complete"] is False


def test_feed_jakarta_midnight_rollover_preserves_cycle_subtotal(tmp_path):
    store = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    previous_day = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)
    state = {
        "daily_date": "2026-12-01",
        "last_feed_inventory_g": 900,
        "last_feed_observed_inventory_g": 900,
        "last_feed_observation_timestamp": previous_day.isoformat(),
        "feed_tracking_valid": True,
        "daily_disappearance_g": 100,
        "cumulative_disappearance_g": 300,
        "daily_coverage_complete": True,
        "cumulative_coverage_complete": False,
    }

    analytics._roll_daily_state(
        store,
        state,
        datetime(2026, 12, 2, 0, 5, tzinfo=analytics.TZ_JAKARTA).date(),
        "prototype",
        "integration-test",
        NOW.isoformat(),
    )
    crossing = analytics._feed_state_update(
        state, 800, datetime(2026, 12, 1, 17, 5, tzinfo=UTC)
    )

    assert crossing["status"] == "INSUFFICIENT DATA"
    assert crossing["cumulative"] == 300
    assert state["daily_disappearance_g"] is None
    assert state["cumulative_disappearance_g"] == 300
    with store.daily.open(newline="", encoding="utf-8") as source:
        daily = next(csv.DictReader(source))
    assert daily["daily_feed_disappearance_g"] == "100"


def test_feed_out_of_order_and_duplicate_samples_do_not_change_totals():
    state = {}
    t0 = FEED_START
    analytics._feed_state_update(state, 1000, t0)
    accepted = analytics._feed_state_update(state, 900, t0 + timedelta(hours=1))
    duplicate = analytics._feed_state_update(state, 900, t0 + timedelta(hours=1))
    conflicting = analytics._feed_state_update(
        state, 850, t0 + timedelta(hours=1)
    )
    out_of_order = analytics._feed_state_update(
        state, 800, t0 + timedelta(minutes=30)
    )

    assert accepted["cumulative"] == 100
    assert duplicate["status"] == "DUPLICATE"
    assert conflicting["status"] == "CONFLICTING TIMESTAMP"
    assert out_of_order["status"] == "OUT OF ORDER"
    assert state["cumulative_disappearance_g"] == 100

    analytics._feed_state_update(state, 800, t0 + timedelta(hours=2))
    resumed = analytics._feed_state_update(
        state, 700, t0 + timedelta(hours=3)
    )
    assert resumed["cumulative"] == 200


def test_feed_state_survives_process_restart_without_resetting_known_totals(tmp_path):
    store = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    state = {}
    analytics._feed_state_update(state, 1000, FEED_START)
    analytics._feed_state_update(state, 900, FEED_START + timedelta(hours=1))
    store.save_state(state)

    recovered = store.load_state()
    result = analytics._feed_state_update(
        recovered, 800, FEED_START + timedelta(hours=2)
    )

    assert result["cumulative"] == 200
    assert recovered["daily_disappearance_g"] == 200


def test_valid_inventory_input_does_not_claim_consumption_on_baseline(tmp_path):
    store = analytics.HistoryStore(tmp_path, "dry_run", "dry-run")
    record, outputs, _, _ = analytics.process_snapshot(
        sample_values(),
        mode="dry-run",
        store=store,
        processing_timestamp=NOW,
    )
    assert record["validity"]["feed_inventory_g"] == "VALID"
    assert record["validity"]["daily_feed_disappearance"] == "INSUFFICIENT DATA"
    assert "v11" not in outputs


def test_feed_noise_boundary_and_cross_day_gap_do_not_become_consumption():
    state = {
        "last_feed_inventory_g": 1000,
        "last_feed_observation_timestamp": NOW.isoformat(),
        "daily_disappearance_g": None,
        "cumulative_disappearance_g": None,
    }
    noise = analytics._feed_state_update(
        state, 1003, NOW + timedelta(minutes=5)
    )
    assert noise["status"] == "INSUFFICIENT DATA"
    assert state["daily_disappearance_g"] is None

    next_day = NOW + timedelta(days=1, minutes=5)
    result = analytics._feed_state_update(state, 950, next_day)
    assert result["status"] == "INSUFFICIENT DATA"
    assert state["daily_disappearance_g"] is None
    assert state["last_feed_inventory_g"] == 950


def test_large_feed_change_is_invalid_not_consumption():
    state = {
        "last_feed_inventory_g": 10000,
        "last_feed_observed_inventory_g": 10000,
        "last_feed_observation_timestamp": FEED_START.isoformat(),
        "feed_tracking_valid": True,
        "daily_disappearance_g": 50,
        "cumulative_disappearance_g": 100,
    }
    result = analytics._feed_state_update(
        state, 6000, FEED_START + timedelta(minutes=5)
    )
    assert result["status"] == "INVALID"
    assert state["daily_disappearance_g"] == 50
    assert state["cumulative_disappearance_g"] == 100


@pytest.mark.parametrize(
    "target,source,population,mortality,expected,status",
    [
        (120, "cited target", 100, 10, 10800, "VALID"),
        (None, None, 100, 10, None, "INSUFFICIENT DATA"),
        (120, "cited target", 100, None, None, "MISSING"),
        (120, "cited target", 100, 101, None, "INVALID"),
        (120, "", 100, 0, None, "INSUFFICIENT DATA"),
    ],
)
def test_daily_feed_requirement_validates_provenance_and_flock_counts(
    target, source, population, mortality, expected, status
):
    result, actual_status = analytics.calculate_daily_requirement(
        target,
        source,
        population,
        mortality,
        age_days=21,
        target_age_days=21,
    )
    assert result == expected
    assert actual_status == status


def test_daily_feed_target_must_match_documented_age():
    assert analytics.calculate_daily_requirement(
        120, "cited target", 100, 10, age_days=21, target_age_days=20
    ) == (None, "INSUFFICIENT DATA")


def test_feed_fulfillment_and_remaining_requirement():
    assert analytics.calculate_fulfillment(9000, 10000) == (90.0, 1000.0, "VALID")
    assert analytics.calculate_fulfillment(12500, 10000) == (125.0, -2500.0, "VALID")
    assert analytics.calculate_fulfillment(None, 10000)[2] == "INSUFFICIENT DATA"


def test_adg_fcr_and_performance_index_require_valid_positive_denominators():
    assert analytics.calculate_adg(500, 850, 7) == 50.0
    assert analytics.calculate_adg(850, 850, 7) == 0.0
    assert analytics.calculate_adg(700, 900, 7) == 28.571
    assert analytics.calculate_adg(900, 700, 7) is None
    assert analytics.calculate_adg(700, 900, 0) is None
    assert analytics.calculate_adg(None, 900, 7) is None
    assert analytics.calculate_cumulative_fcr(10000, 9000) == 1.1111
    assert analytics.calculate_cumulative_fcr(700, 350) == 2.0
    assert analytics.calculate_cumulative_fcr(0, 9000) is None
    assert analytics.calculate_performance_index(90, 1500, 35, 1.5) == 257.143
    assert analytics.calculate_performance_index(95, 2000, 35, 1.6) == 339.286
    assert analytics.calculate_performance_index(90, 0, 35, 1.5) is None


def test_actual_performance_pipeline_requires_weight_contract_and_cumulative_feed(tmp_path):
    store = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    outputs = []
    for offset, weight, inventory in (
        (0, 750, 1000),
        (1, 760, 990),
        (2, 770, 980),
    ):
        _, current_outputs, state, _ = analytics.process_snapshot(
            sample_values(weight_g=weight, feed_inventory_g=inventory),
            mode="integration-test",
            store=store,
            processing_timestamp=NOW + timedelta(hours=offset),
            weight_contract_id=analytics.WEIGHT_SAMPLING_CONTRACT_ID,
            confirm_representative_weight=True,
            confirm_freshness=True,
        )
        outputs.append(current_outputs)
        store.save_state(state)
    assert "v10" in outputs[0]
    assert "v14" not in outputs[1]
    assert "v13" in outputs[2]
    assert "v14" in outputs[2]
    assert "v15" not in outputs[2]
    record, _, _, _ = analytics.process_snapshot(
        sample_values(weight_g=780, feed_inventory_g=970),
        mode="integration-test",
        store=store,
        processing_timestamp=NOW + timedelta(hours=3),
        weight_contract_id=analytics.WEIGHT_SAMPLING_CONTRACT_ID,
        confirm_representative_weight=True,
        confirm_freshness=True,
    )
    assert record["validity"]["actual_cumulative_fcr"] == "VALID"
    assert record["validity"]["performance_index"] == "INSUFFICIENT DATA"


def test_zero_gain_is_distinguished_from_missing_performance_data(tmp_path):
    store = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    for offset, inventory in ((0, 1000), (60, 990)):
        record, _, state, _ = analytics.process_snapshot(
            sample_values(weight_g=750, feed_inventory_g=inventory),
            mode="integration-test",
            store=store,
            processing_timestamp=FEED_START + timedelta(minutes=offset),
            weight_contract_id=analytics.WEIGHT_SAMPLING_CONTRACT_ID,
            confirm_representative_weight=True,
            confirm_freshness=True,
        )
        store.save_state(state)

    assert record["validity"]["actual_adg_g_per_day"] == "VALID"
    assert record["outputs"]["v13"] == 0.0
    assert record["validity"]["actual_cumulative_fcr"] == "NO POSITIVE WEIGHT GAIN"
    assert record["validity"]["performance_index"] == "NO POSITIVE WEIGHT GAIN"


def test_missing_invalid_and_inconsistent_inputs_are_not_zero_filled():
    values, statuses = analytics.validate_snapshot(
        sample_values(temperature_c=None, mq2_raw_adc=5000, mortality_count=101)
    )
    assert values["temperature_c"] is None
    assert statuses["temperature_c"] == "MISSING"
    assert statuses["mq2_raw_adc"] == "INVALID"
    assert statuses["mortality_count"] == "INVALID"
    assert statuses["initial_population"] == "INVALID"


def test_measurement_freshness_requires_aware_recent_timestamp():
    assert analytics.validate_freshness(NOW.isoformat(), NOW) == "VALID"
    assert analytics.validate_freshness("2026-12-01T04:00:00+00:00", NOW) == "STALE"
    assert analytics.validate_freshness("2026-12-01T04:59:00", NOW) == "MISSING"


def test_jakarta_daily_rollover_preserves_unknown_as_blank(tmp_path):
    store = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    state = {"daily_date": "2026-11-30", "daily_disappearance_g": None}
    analytics._roll_daily_state(
        store, state, datetime(2026, 12, 1, 0, 5, tzinfo=analytics.TZ_JAKARTA).date(),
        "prototype", "integration-test", NOW.isoformat()
    )
    with store.daily.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    assert rows[0]["date"] == "2026-11-30"
    assert rows[0]["daily_feed_disappearance_g"] == ""
    assert rows[0]["validity_status"] == "INSUFFICIENT DATA"


def test_history_is_source_isolated_and_does_not_import_legacy_zero_rows(tmp_path):
    legacy = tmp_path / "log_5menit.csv"
    legacy.write_text(
        "timestamp,suhu,rh,amonia,thi,bobot_g\n"
        "2026-11-20 00:00:00,0,0,0,46.4,0\n",
        encoding="utf-8",
    )
    store = analytics.HistoryStore(tmp_path / "new", "prototype", "integration-test")
    store.append_observation(
        {
            "record_id": "test1",
            "source": "prototype",
            "execution_mode": "integration-test",
            "measurement_timestamp": None,
            "processing_timestamp": NOW.isoformat(),
            "timestamp_basis": "manual_confirmation_processing_proxy",
            "inputs": sample_values(temperature_c=0),
            "outputs": {},
            "units": {},
            "configuration": {},
            "validity": {"temperature_c": "INVALID"},
            "publication_status": "NO VALID OUTPUTS",
        }
    )
    assert store.temperature_samples(allow_processing_proxy=True) == []
    assert legacy.exists()
    assert not (tmp_path / "new" / "actual").exists()


def test_history_append_is_idempotent_and_state_json_is_atomic(tmp_path):
    store = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    row = {
        "record_id": "same",
        "source": "prototype",
        "execution_mode": "integration-test",
        "measurement_timestamp": None,
        "processing_timestamp": NOW.isoformat(),
        "timestamp_basis": "manual_confirmation_processing_proxy",
        "inputs": {},
        "outputs": {},
        "units": {},
        "configuration": {},
        "validity": {},
        "publication_status": "PUBLISHED",
    }
    assert store.append_observation(row) is True
    assert store.append_observation(row) is False
    store.save_state({"state_updated_at": NOW.isoformat(), "value": 4})
    assert store.load_state()["value"] == 4


def test_mocked_blynk_reads_assigned_pins_and_writes_only_analytics_outputs(monkeypatch):
    seen = []

    class Response:
        status = 200

        def __init__(self, value):
            self.value = value

        def read(self):
            return self.value.encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_open(request, timeout):
        seen.append(request.full_url)
        if "isHardwareConnected" in request.full_url:
            return Response("true")
        return Response("25")

    monkeypatch.setattr(analytics, "urlopen", fake_open)
    client = analytics.BlynkClient(
        token="not-a-real-token", base_url="https://blynk.cloud", sleeper=lambda _: None
    )
    assert client.is_hardware_connected() is True
    assert client.read_input("temperature_c") == 25
    assert client.read_input("relative_humidity_pct") == 25
    client.update_output("v16", 72.76)
    assert client.read_output("v16") == 25
    assert "v0=" in seen[1]
    assert "v1=" in seen[2]
    assert "v16=" in seen[3]
    assert "v16=" in seen[4]
    with pytest.raises(ValueError):
        client.read_output("v3")
    for forbidden in (
        "v3", "v5", "v6", "v7", "v8", "v9", "v18", "v19", "v20",
        "v26", "v28", "v29", "v30", "v32", "v38", "v39", "v40", "v41",
    ):
        with pytest.raises(ValueError):
            client.update_output(forbidden, 1)


@pytest.mark.parametrize(
    "base",
    [
        "http://blynk.cloud",
        "https://evil.example",
        "https://user:pass@blynk.cloud",
        "https://blynk.cloud/path",
    ],
)
def test_blynk_base_url_rejects_untrusted_hosts(base):
    with pytest.raises(analytics.AnalyticsError):
        analytics._safe_host(base)


def test_blynk_errors_never_expose_authenticated_request_url(monkeypatch):
    token = "secret-test-value"

    def fail(request, timeout):
        raise analytics.HTTPError(request.full_url, 401, "no", {}, None)

    monkeypatch.setattr(analytics, "urlopen", fail)
    client = analytics.BlynkClient(token=token, sleeper=lambda _: None)
    with pytest.raises(analytics.BlynkAPIError) as error:
        client.read_input("temperature_c")
    assert token not in str(error.value)
    assert "https://" not in str(error.value)


def test_integration_mode_requires_both_authorizations_before_client_creation(tmp_path):
    def forbidden_client():
        pytest.fail("Blynk client was constructed before authorization")

    with pytest.raises(analytics.AnalyticsError, match="freshness"):
        analytics.execute(
            "integration-test",
            data_root=tmp_path,
            client_factory=forbidden_client,
            authorize_publish=True,
        )
    with pytest.raises(analytics.AnalyticsError, match="authorization"):
        analytics.execute(
            "integration-test",
            data_root=tmp_path,
            client_factory=forbidden_client,
            confirm_freshness=True,
        )


def test_dry_run_never_constructs_blynk_client_and_is_separate(tmp_path):
    def forbidden_client():
        pytest.fail("dry-run must not construct a Blynk client")

    result = analytics.execute(
        "dry-run", data_root=tmp_path, client_factory=forbidden_client, now=NOW
    )
    assert result["execution_status"] == "SIMULATION / DEMO"
    assert result["publication_status"] == "NOT PUBLISHED"
    assert (tmp_path / "dry_run" / "observations.csv").exists()
    latest = json.loads(
        (tmp_path / "dry_run" / "latest_run.json").read_text(encoding="utf-8")
    )
    assert latest["execution_status"] == "SIMULATION / DEMO"
    assert latest["inputs"]["temperature_c"] == 25
    assert latest["publication_status"] == "NOT PUBLISHED"
    assert not (tmp_path / "actual").exists()
    assert result["shadow_early_warning"]["mode"] == "SHADOW ONLY"
    assert result["shadow_early_warning"]["publication"] == "NOT PUBLISHED"


def _forecast_evaluation_row(timestamp, *, temperature, forecast=None):
    return {
        "source": "actual",
        "execution_mode": "live",
        "timestamp_basis": "source_measurement",
        "measurement_timestamp": timestamp.isoformat(),
        "inputs_json": json.dumps({"temperature_c": temperature}),
        "outputs_json": json.dumps(
            {"v17": forecast} if forecast is not None else {}
        ),
        "validity_json": json.dumps(
            {
                "temperature_c": "VALID",
                "measurement_timestamp": "VALID",
                "temperature_forecast": "VALID" if forecast is not None else "MISSING",
            }
        ),
    }


def test_forecast_evaluation_scores_only_verified_horizon_pairs():
    rows = []
    for index in range(20):
        issued_at = NOW + timedelta(hours=index)
        rows.append(
            _forecast_evaluation_row(
                issued_at, temperature=25.0, forecast=28.0
            )
        )
        rows.append(
            _forecast_evaluation_row(
                issued_at + timedelta(minutes=30), temperature=27.0
            )
        )

    result = analytics.evaluate_temperature_forecast_history(rows)

    assert result["paired_observations"] == 20
    assert result["mae_c"] == 1.0
    assert result["status"] == "PASS"
    assert result["horizon_minutes"] == 30


def test_forecast_evaluation_excludes_conflicting_duplicate_timestamps():
    rows = []
    for index in range(20):
        issued_at = NOW + timedelta(hours=index)
        actual_at = issued_at + timedelta(minutes=30)
        rows.extend(
            [
                _forecast_evaluation_row(
                    issued_at, temperature=25.0, forecast=28.0
                ),
                _forecast_evaluation_row(actual_at, temperature=27.0),
            ]
        )
    rows.append(
        _forecast_evaluation_row(
            NOW + timedelta(minutes=30), temperature=29.0
        )
    )

    result = analytics.evaluate_temperature_forecast_history(rows)

    assert result["paired_observations"] == 19
    assert result["status"] == "INSUFFICIENT DATA"
    assert result["mae_c"] is None


def test_forecast_evaluation_excludes_proxy_and_simulation_rows():
    rows = [
        {
            **_forecast_evaluation_row(
                NOW, temperature=25.0, forecast=28.0
            ),
            "source": "environmental_test",
            "execution_mode": "environmental-test",
            "timestamp_basis": "manual_confirmation_processing_proxy",
        },
        {
            **_forecast_evaluation_row(
                NOW + timedelta(minutes=30), temperature=27.0
            ),
            "source": "dry_run",
            "execution_mode": "dry-run",
            "timestamp_basis": "synthetic_fixture",
        },
    ]

    result = analytics.evaluate_temperature_forecast_history(rows)

    assert result["status"] == "INSUFFICIENT DATA"
    assert result["paired_observations"] == 0
    assert result["mae_c"] is None


def test_forecast_evaluation_fails_when_mae_exceeds_initial_target():
    rows = []
    for index in range(20):
        issued_at = NOW + timedelta(hours=index)
        rows.append(
            _forecast_evaluation_row(
                issued_at, temperature=25.0, forecast=30.0
            )
        )
        rows.append(
            _forecast_evaluation_row(
                issued_at + timedelta(minutes=30), temperature=27.0
            )
        )

    result = analytics.evaluate_temperature_forecast_history(rows)

    assert result["mae_c"] == 3.0
    assert result["status"] == "FAIL"


def test_shadow_early_warning_is_trend_only_and_never_publishes():
    rising = analytics.build_shadow_early_warning(
        {"temperature_c": 25},
        {"v17": 26.5},
        {"temperature_forecast": "VALID"},
    )
    insufficient = analytics.build_shadow_early_warning(
        {"temperature_c": 25},
        {},
        {"temperature_forecast": "INSUFFICIENT DATA"},
    )

    assert rising["status"] == "RISING TEMPERATURE TREND"
    assert rising["temperature_change_c"] == 1.5
    assert rising["risk_threshold"] == "NOT CONFIGURED"
    assert rising["publication"] == "NOT PUBLISHED"
    assert insufficient["status"] == "INSUFFICIENT DATA"
    assert insufficient["temperature_change_c"] is None


def test_performance_offline_reference_uses_existing_simulation_pipeline():
    result = analytics.run_performance_offline_reference()

    assert result["source"] == "SIMULATION"
    assert result["execution_status"] == "SIMULATION / DEMO"
    assert result["publication_status"] == "NOT PUBLISHED"
    assert result["status"]["source"] == "SIMULATION"
    fixture_path = (
        Path(analytics.__file__).resolve().parent
        / "performance"
        / "test_data"
        / "integrated_cloud_output_simulation.csv"
    )
    with fixture_path.open(newline="", encoding="utf-8") as fixture_file:
        expected = next(csv.DictReader(fixture_file))

    assert set(result["outputs"]) == set(expected)
    for pin, expected_value in expected.items():
        assert result["outputs"][pin] == pytest.approx(
            float(expected_value), rel=0, abs=1e-6
        ), pin


def test_incomplete_performance_daily_history_does_not_validate_consumption():
    import pandas as pd

    from performance import performance_analytics as performance

    root = Path(analytics.__file__).resolve().parent / "performance"
    test_dir = root / "test_data"
    performance.load_reference_data(
        root / "reference_data" / "cobb500_performance_targets.csv"
    )
    weight_history = pd.read_csv(
        test_dir / "weight_history_simulation.csv", parse_dates=["timestamp"]
    )
    daily_feed = pd.read_csv(
        test_dir / "daily_feed_history_simulation.csv", parse_dates=["timestamp"]
    ).iloc[:-1]
    cumulative_history = pd.read_csv(
        test_dir / "cumulative_feed_history_simulation.csv", parse_dates=["date"]
    )
    daily_validation = performance.validate_daily_history(
        daily_feed,
        expected_day="2026-12-06",
        expected_flock_id="SIAIYAM-DEMO-001",
    )
    cumulative = performance.calculate_cumulative_feed(
        cumulative_history,
        expected_age=21,
        expected_flock_id="SIAIYAM-DEMO-001",
        expected_source="SIMULATION",
        expected_population=10,
    )
    config = {
        "flock_id": "SIAIYAM-DEMO-001",
        "age_days": 21,
        "sex": "male",
        "initial_population": 10,
        "mortality": 0,
        "initial_weight_g": 42.0,
        "cumulative_feed_per_bird_g": cumulative["cumulative_feed_per_bird_g"],
        "cumulative_feed_status": cumulative["status"],
        "cumulative_feed_days": cumulative.get("days_processed"),
        "daily_history_complete": daily_validation["daily_history_complete"],
        "source": "SIMULATION",
    }

    outputs, status = performance.run_cloud_analytics(
        config, weight_history, daily_feed
    )

    assert not daily_validation["daily_history_complete"]
    assert outputs["v11"] is None
    assert outputs["v24"] is None
    assert outputs["v25"] is None
    assert status["fulfillment_status"] == "INSUFFICIENT DATA"
    assert not status["daily_history_complete"]


def test_live_mode_fails_closed_before_any_client_or_request(tmp_path):
    def forbidden_client():
        pytest.fail("live mode must fail before constructing a client")

    with pytest.raises(analytics.AnalyticsError, match="LIVE BLOCKED"):
        analytics.execute("live", data_root=tmp_path, client_factory=forbidden_client)


class MockClient:
    def __init__(self, values):
        self.values = values
        self.writes = []

    def is_hardware_connected(self):
        return True

    def read_input(self, name):
        return self.values.get(name)

    def update_output(self, pin, value):
        self.writes.append((pin, value))


def test_mocked_integration_publication_is_prototype_only_and_pin_limited(tmp_path):
    client = MockClient(sample_values())
    result = analytics.execute(
        "integration-test",
        data_root=tmp_path,
        client_factory=lambda: client,
        now=NOW,
        confirm_freshness=True,
        authorize_publish=True,
    )
    assert result["execution_status"] == "PROTOTYPE / TEST"
    assert result["measurement_timestamp"] is None
    assert result["publication_status"] == "PUBLISHED"
    assert client.writes
    assert {pin for pin, _ in client.writes} == {"v16"}
    assert not (tmp_path / "actual").exists()
    assert (tmp_path / "prototype" / "observations.csv").exists()


def test_integration_does_not_publish_when_all_outputs_are_unavailable(tmp_path):
    client = MockClient(sample_values(temperature_c=None))
    result = analytics.execute(
        "integration-test",
        data_root=tmp_path,
        client_factory=lambda: client,
        now=NOW,
        confirm_freshness=True,
        authorize_publish=True,
    )
    assert result["publication_status"] == "NO VALID OUTPUTS"
    assert client.writes == []
    assert result["validity"]["temperature_c"] == "MISSING"


def test_offline_integration_records_missing_status_without_output_writes(tmp_path):
    class OfflineClient(MockClient):
        def is_hardware_connected(self):
            return False

        def read_input(self, name):
            pytest.fail("offline device should not trigger datastream reads")

    client = OfflineClient({})
    result = analytics.execute(
        "integration-test",
        data_root=tmp_path,
        client_factory=lambda: client,
        now=NOW,
        confirm_freshness=True,
        authorize_publish=True,
    )
    assert result["publication_status"] == "DEVICE OFFLINE / NO DATA"
    assert result["validity"]["device_connection"] == "MISSING"
    assert client.writes == []
    with (tmp_path / "prototype" / "observations.csv").open(
        newline="", encoding="utf-8"
    ) as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == 1
    assert json.loads(rows[0]["validity_json"])["device_connection"] == "MISSING"
    latest = json.loads(
        (tmp_path / "prototype" / "latest_run.json").read_text(encoding="utf-8")
    )
    assert latest["execution_status"] == "PROTOTYPE / TEST"
    assert latest["measurement_timestamp"] is None
    assert latest["publication_status"] == "DEVICE OFFLINE / NO DATA"


def test_prototype_artifact_merge_is_idempotent(tmp_path):
    source_root = tmp_path / "artifact"
    source = analytics.HistoryStore(source_root, "prototype", "integration-test")
    record, _, state, _ = analytics.process_snapshot(
        sample_values(),
        mode="integration-test",
        store=source,
        processing_timestamp=NOW,
        confirm_freshness=True,
    )
    record["publication_status"] = "PUBLISHED"
    source.append_observation(record)
    source.save_state(state)
    assert not source.daily.exists()
    target = tmp_path / "repo"
    assert analytics.merge_prototype_artifact(source_root / "prototype", target) == 1
    assert analytics.merge_prototype_artifact(source_root / "prototype", target) == 0
    target_store = analytics.HistoryStore(target, "prototype", "integration-test")
    with target_store.observations.open(newline="", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 1
    assert target_store.load_state()["last_record_id"] == record["record_id"]


def test_prototype_merge_allows_missing_daily_and_state_and_repeated_merge(tmp_path):
    source = analytics.HistoryStore(tmp_path / "artifact", "prototype", "integration-test")
    source.append_observation(
        {
            "record_id": "recovered-prototype-record",
            "source": "prototype",
            "execution_mode": "integration-test",
            "execution_status": "PROTOTYPE / TEST",
            "measurement_timestamp": "",
            "processing_timestamp": NOW.isoformat(),
            "timestamp_basis": "manual_confirmation_processing_proxy",
            "inputs": sample_values(),
            "outputs": {"v16": 74.5},
            "units": {"v16": "index"},
            "configuration": {},
            "validity": {"thi": "VALID"},
            "publication_status": "PUBLISHED",
        }
    )
    assert not source.daily.exists()
    assert not source.state_path.exists()

    target = tmp_path / "repo"
    assert analytics.merge_prototype_artifact(source.directory, target) == 1
    assert analytics.merge_prototype_artifact(source.directory, target) == 0

    recovered = analytics.HistoryStore(target, "prototype", "integration-test")
    with recovered.observations.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert json.loads(rows[0]["outputs_json"]) == {"v16": 74.5}
    assert rows[0]["publication_status"] == "PUBLISHED"
    assert not recovered.daily.exists()
    assert not recovered.state_path.exists()


def test_workflow_disables_schedule_and_keeps_offline_and_authorized_modes(tmp_path):
    workflow = (
        analytics.Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "analytics_schedule.yml"
    )
    text = workflow.read_text(encoding="utf-8")
    assert "\n  schedule:" not in text
    assert "workflow_dispatch:" in text
    assert "pull_request:" in text
    assert "default: dry-run" in text
    assert "- integration-test" in text
    assert "- environmental-test" in text
    assert "repository_dispatch" not in text
    assert "confirm_environmental_inputs_fresh" in text
    assert "authorize_environmental_publish" in text
    assert "V19" not in text
    assert "BLYNK_TOKEN:" in text
    dry_run_step = text.split("Offline dry-run after validation", 1)[1].split(
        "\n      - name:", 1
    )[0]
    assert "--mode dry-run" in dry_run_step
    assert "BLYNK_TOKEN" not in dry_run_step
    assert "RUNNER_TEMP/cloud-analytics" in dry_run_step
    integration_step = text.split(
        "Run manually authorized prototype integration", 1
    )[1].split("\n      - name:", 1)[0]
    shell_script = integration_step.split("run: |", 1)[1]
    assert "${{ inputs." not in shell_script
    assert "CONFIRM_INPUTS_FRESH" in shell_script
    assert "AUTHORIZE_OUTPUT_PUBLISH" in shell_script
    assert "data/cloud_analytics/prototype/" in text
    persist_step = text.split(
        "Commit prototype history without force-pushing", 1
    )[1]
    assert 'if [ -f "$history_file" ]; then' in persist_step
    assert 'git add -- "$history_file"' in persist_step
    assert "data/cloud_analytics/prototype/observations.csv" in persist_step
    assert "data/cloud_analytics/prototype/daily_summary.csv" in persist_step
    assert "data/cloud_analytics/prototype/state.json" in persist_step
    assert "git add data/cloud_analytics/prototype/daily_summary.csv" not in persist_step
    environmental_step = text.split(
        "Run manually authorized environmental test", 1
    )[1].split("\n      - name:", 1)[0]
    assert "--mode environmental-test" in environmental_step
    assert "BLYNK_TOKEN:" in environmental_step
    assert "CONFIRM_ENVIRONMENTAL_INPUTS_FRESH" in environmental_step
    assert "AUTHORIZE_ENVIRONMENTAL_PUBLISH" in environmental_step
    assert "${{ inputs." not in environmental_step.split("run: |", 1)[1]
    assert "data/cloud_analytics/environmental_test/" in text
    assert "--merge-environmental-artifact" in text


def test_environmental_test_reads_only_environmental_pins_and_forecasts_after_three_samples(
    tmp_path,
):
    class EnvironmentalClient:
        def __init__(self):
            self.reads = []
            self.writes = []
            self.outputs = {}
            self.readbacks = []

        def is_hardware_connected(self):
            return True

        def read_input(self, name):
            self.reads.append(name)
            return {"temperature_c": 25, "relative_humidity_pct": 60}[name]

        def update_output(self, pin, value):
            self.writes.append(pin)
            self.outputs[pin] = value

        def read_output(self, pin):
            self.readbacks.append(pin)
            return self.outputs[pin]

    client = EnvironmentalClient()
    results = []
    for minutes in (-11, -6, 0):
        results.append(
            analytics.execute(
                "environmental-test",
                data_root=tmp_path,
                client_factory=lambda: client,
                now=NOW + timedelta(minutes=minutes),
                confirm_freshness=True,
                authorize_publish=True,
            )
        )

    assert client.reads == [
        "temperature_c",
        "relative_humidity_pct",
    ] * 3
    assert client.writes == ["v16", "v16", "v16", "v17"]
    assert client.readbacks == client.writes
    assert [result["publication_status"] for result in results] == [
        "PUBLISHED AND VERIFIED"
    ] * 3
    assert "v17" not in results[0]["outputs"]
    assert "v17" not in results[1]["outputs"]
    assert results[2]["outputs"]["v17"] == 25
    store = analytics.HistoryStore(tmp_path, "environmental_test", "environmental-test")
    with store.observations.open(newline="", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    assert len(rows) == 3
    assert all(
        set(json.loads(row["inputs_json"])) == {
            "temperature_c",
            "relative_humidity_pct",
        }
        for row in rows
    )
    assert not (tmp_path / "prototype").exists()
    assert not (tmp_path / "actual").exists()


@pytest.mark.parametrize(
    "flags",
    [
        {"authorize_publish": True},
        {"confirm_freshness": True},
    ],
)
def test_environmental_test_requires_freshness_and_publish_authorizations_before_client(
    tmp_path, flags
):
    def forbidden_client():
        pytest.fail("environmental client constructed before both confirmations")

    with pytest.raises(analytics.AnalyticsError):
        analytics.execute(
            "environmental-test",
            data_root=tmp_path,
            client_factory=forbidden_client,
            **flags,
        )


def test_environmental_test_rejects_supplied_or_fabricated_measurements(tmp_path):
    with pytest.raises(analytics.AnalyticsError, match="genuine Blynk"):
        analytics.execute(
            "environmental-test",
            data_root=tmp_path,
            raw_values={"temperature_c": 25, "relative_humidity_pct": 60},
            confirm_freshness=True,
            authorize_publish=True,
        )


def test_environmental_publication_fails_when_readback_differs():
    class MismatchClient:
        def __init__(self):
            self.writes = []

        def update_output(self, pin, _value):
            self.writes.append(pin)

        def read_output(self, _pin):
            return 70

    status, written, error = analytics.publish_environmental_outputs(
        MismatchClient(), {"v16": 72.76}
    )
    assert status == "VERIFICATION FAILED"
    assert written == ["v16"]
    assert "readback" in error


def test_offline_environmental_test_never_reads_or_writes_datastreams(tmp_path):
    class OfflineClient:
        def is_hardware_connected(self):
            return False

        def read_input(self, _name):
            pytest.fail("offline device should not trigger datastream reads")

        def update_output(self, _pin, _value):
            pytest.fail("offline device must not publish")

    result = analytics.execute(
        "environmental-test",
        data_root=tmp_path,
        client_factory=OfflineClient,
        now=NOW,
        confirm_freshness=True,
        authorize_publish=True,
    )
    assert result["publication_status"] == "DEVICE OFFLINE / NO DATA"
    assert result["validity"]["device_connection"] == "MISSING"
    assert result["outputs"] == {}


def test_environmental_history_merge_isolated_and_idempotent(tmp_path):
    source = analytics.HistoryStore(
        tmp_path / "artifact", "environmental_test", "environmental-test"
    )
    source.append_observation(
        {
            "record_id": "environmental-record",
            "source": "environmental_test",
            "execution_mode": "environmental-test",
            "execution_status": "ENVIRONMENTAL TEST",
            "measurement_timestamp": None,
            "processing_timestamp": NOW.isoformat(),
            "timestamp_basis": "manual_confirmation_processing_proxy",
            "inputs": {"temperature_c": 25, "relative_humidity_pct": 60},
            "outputs": {"v16": 72.76},
            "units": {"temperature_c": "degC", "relative_humidity_pct": "%", "v16": "index"},
            "configuration": {"freshness_confirmation": True},
            "validity": {"temperature_c": "VALID", "relative_humidity_pct": "VALID"},
            "publication_status": "PUBLISHED AND VERIFIED",
        }
    )
    target = tmp_path / "repository"
    assert analytics.merge_environmental_artifact(source.directory, target) == 1
    assert analytics.merge_environmental_artifact(source.directory, target) == 0
    with (
        target / "environmental_test" / "observations.csv"
    ).open(newline="", encoding="utf-8") as merged:
        assert len(list(csv.DictReader(merged))) == 1
    assert not (target / "prototype").exists()
