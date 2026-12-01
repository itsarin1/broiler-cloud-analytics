import shutil
import subprocess
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import cloud_analytics as analytics

UTC = timezone.utc
NOW = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)


def _at(minutes_before):
    return (NOW - timedelta(minutes=minutes_before)).isoformat()


@pytest.mark.parametrize(
    "name,observations,expected_prediction,expected_status",
    [
        ("stable", [(20, 25), (10, 25), (0, 25)], 25.0, "VALID"),
        ("increasing", [(20, 20), (10, 22), (0, 24)], 30.0, "VALID"),
        ("decreasing", [(20, 30), (10, 28), (0, 26)], 20.0, "VALID"),
        ("out-of-order observations", [(0, 24), (20, 20), (10, 22)], 30.0, "VALID"),
        ("irregular intervals", [(30, 20), (10, 22), (0, 23)], 26.0, "VALID"),
        ("insufficient observations", [(20, 20), (0, 22)], None, "INSUFFICIENT DATA"),
        ("span below ten minutes", [(5, 20), (2, 21), (0, 22)], None, "INSUFFICIENT DATA"),
        ("stale latest observation", [(25, 20), (15, 21), (11, 22)], None, "STALE"),
        (
            "duplicate timestamps use last valid sample",
            [(20, 20), (10, 22), (10, 24), (0, 26)],
            35.33,
            "VALID",
        ),
        (
            "invalid value excluded",
            [(20, 20), (10, 22), (0, 24), (5, 100)],
            30.0,
            "VALID",
        ),
        (
            "forecast above output range",
            [(20, 50), (10, 52.5), (0, 55)],
            None,
            "INVALID",
        ),
    ],
)
def test_val22c_forecast_scenarios(
    name, observations, expected_prediction, expected_status
):
    del name
    samples = [
        {"timestamp": _at(minutes), "temperature_c": temperature}
        for minutes, temperature in observations
    ]
    actual_prediction, actual_status = analytics.predict_temperature(samples, NOW)
    assert actual_prediction == expected_prediction
    assert actual_status == expected_status


def test_forecast_window_is_ninety_minutes_and_horizon_is_thirty():
    assert analytics.FORECAST_WINDOW == timedelta(minutes=90)
    assert analytics.FORECAST_HORIZON == timedelta(minutes=30)
    samples = [
        {"timestamp": _at(95), "temperature_c": 55},
        {"timestamp": _at(30), "temperature_c": 20},
        {"timestamp": _at(15), "temperature_c": 22},
        {"timestamp": _at(0), "temperature_c": 24},
    ]
    assert analytics.predict_temperature(samples, NOW) == (28.0, "VALID")


def _history_record(timestamp, temperature):
    return {
        "record_id": f"forecast-{timestamp}",
        "source": "dry_run",
        "execution_mode": "dry-run",
        "execution_status": "SIMULATION / DEMO",
        "measurement_timestamp": timestamp,
        "processing_timestamp": NOW.isoformat(),
        "timestamp_basis": "source_measurement",
        "inputs": {"temperature_c": temperature},
        "outputs": {},
        "units": {"temperature_c": "degC"},
        "configuration": {},
        "validity": {"temperature_c": "VALID"},
        "publication_status": "NOT PUBLISHED",
    }


def _snapshot(temperature):
    return {
        "temperature_c": temperature,
        "relative_humidity_pct": 60,
        "mq2_raw_adc": 400,
        "weight_g": 750,
        "feed_inventory_g": 1000,
        "mortality_count": 0,
        "age_days": 21,
        "initial_population": 100,
    }


@pytest.mark.parametrize(
    "history,temperature,expected_temperature_status,expected_forecast_status",
    [
        (
            [(_at(5), 23), (_at(2), 24)],
            25,
            "VALID",
            "INSUFFICIENT DATA",
        ),
        (
            [(_at(20), 50), (_at(10), 52.5)],
            55,
            "VALID",
            "INVALID",
        ),
        ([], 60, "INVALID", "INSUFFICIENT DATA"),
    ],
)
def test_invalid_or_insufficient_forecasts_never_return_v17(
    tmp_path,
    history,
    temperature,
    expected_temperature_status,
    expected_forecast_status,
):
    store = analytics.HistoryStore(tmp_path, "dry_run", "dry-run")
    for timestamp, value in history:
        store.append_observation(_history_record(timestamp, value))
    record, outputs, _, _ = analytics.process_snapshot(
        _snapshot(temperature),
        mode="dry-run",
        store=store,
        processing_timestamp=NOW,
    )
    assert "v17" not in outputs
    assert record["validity"]["temperature_c"] == expected_temperature_status
    assert record["validity"]["temperature_forecast"] == expected_forecast_status


def test_prototype_temperature_history_is_not_used_by_dry_run(tmp_path):
    prototype = analytics.HistoryStore(tmp_path, "prototype", "integration-test")
    prototype.append_observation(_history_record(_at(10), 25))
    dry_run = analytics.HistoryStore(tmp_path, "dry_run", "dry-run")
    assert len(prototype.temperature_samples(allow_processing_proxy=True)) == 1
    assert dry_run.temperature_samples(allow_processing_proxy=True) == []


def _workflow_staging_loop():
    workflow = (
        Path(__file__).resolve().parents[1]
        / ".github"
        / "workflows"
        / "analytics_schedule.yml"
    )
    text = workflow.read_text(encoding="utf-8")
    start = text.index("          for history_file in \\\n")
    end = text.index("          done", start) + len("          done")
    return textwrap.dedent(text[start:end])


@pytest.mark.parametrize(
    "include_daily,include_state,expected_staged",
    [
        (
            False,
            True,
            [
                "data/cloud_analytics/prototype/observations.csv",
                "data/cloud_analytics/prototype/state.json",
            ],
        ),
        (False, False, ["data/cloud_analytics/prototype/observations.csv"]),
        (
            True,
            True,
            [
                "data/cloud_analytics/prototype/daily_summary.csv",
                "data/cloud_analytics/prototype/observations.csv",
                "data/cloud_analytics/prototype/state.json",
            ],
        ),
    ],
)
def test_prototype_staging_script_in_temporary_git_repo(
    tmp_path, include_daily, include_state, expected_staged
):
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("Bash is required to exercise the GitHub Actions staging script")

    repository = tmp_path / "temporary-repo"
    repository.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repository)], check=True)
    subprocess.run(
        ["git", "config", "user.name", "VAL-22C test"], cwd=repository, check=True
    )
    subprocess.run(
        ["git", "config", "user.email", "val22c@example.invalid"],
        cwd=repository,
        check=True,
    )
    (repository / "README.md").write_text("baseline\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repository, check=True)
    subprocess.run(
        ["git", "commit", "--quiet", "-m", "baseline"], cwd=repository, check=True
    )

    history = repository / "data" / "cloud_analytics" / "prototype"
    history.mkdir(parents=True)
    (history / "observations.csv").write_text("record_id\nr1\n", encoding="utf-8")
    if include_daily:
        (history / "daily_summary.csv").write_text("date\n", encoding="utf-8")
    if include_state:
        (history / "state.json").write_text('{"valid": true}\n', encoding="utf-8")
    (history / "unapproved.txt").write_text("must remain unstaged\n", encoding="utf-8")

    script = _workflow_staging_loop()
    subprocess.run([bash, "-e", "-c", script], cwd=repository, check=True)
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"],
        cwd=repository,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    assert staged == expected_staged
