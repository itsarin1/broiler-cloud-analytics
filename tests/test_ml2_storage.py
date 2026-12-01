import csv
import json

from ml2.storage import (
    EXECUTION_COLUMNS,
    PREDICTION_COLUMNS,
    append_execution_log,
    merge_live_artifact,
    record_integration_result,
    record_prediction,
)


def record(source="live", weight=750.0, status="PUBLISHED"):
    return {
        "timestamp": "2026-11-30T12:00:00+00:00",
        "source": source,
        "age_start_days": 21,
        "age_target_days": 28,
        "sex": "M",
        "weight_input_g": weight,
        "weight_predicted_g": 1268.1,
        "feed_predicted_g_per_bird": 774.2,
        "interval_days": 7,
        "weight_gain_g": 518.1,
        "adg_predicted_g_per_day": 74.0,
        "fcr_period_predicted": 1.49,
        "model_version": "test-version",
        "inference_status": "SUCCESS",
        "publication_status": status,
        "warnings": [],
    }


def test_prediction_history_appends_and_deduplicates(tmp_path):
    directory = tmp_path / "live"
    first_id, inserted = record_prediction(record(), directory)
    assert inserted
    second_id, inserted_again = record_prediction(record(), directory)
    assert first_id == second_id
    assert not inserted_again
    with (directory / "predictions.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 1
    assert tuple(rows[0]) == PREDICTION_COLUMNS
    latest = json.loads((directory / "latest_prediction.json").read_text(encoding="utf-8"))
    assert latest["source"] == "live"
    assert latest["model_version"] == "test-version"
    assert latest["publication_status"] == "PUBLISHED"


def test_live_demo_and_dry_run_history_are_separate(tmp_path):
    live = tmp_path / "ml2"
    dry_run = tmp_path / "ml2" / "dry_run"
    demo = tmp_path / "ml2" / "demo"
    record_prediction(record("live"), live)
    record_prediction(record("dry_run"), dry_run)
    record_prediction(record("simulation"), demo)
    for folder, expected in ((live, "live"), (dry_run, "dry_run"), (demo, "simulation")):
        latest = json.loads((folder / "latest_prediction.json").read_text(encoding="utf-8"))
        assert latest["source"] == expected


def test_execution_log_schema_and_sanitization(tmp_path, monkeypatch):
    monkeypatch.setenv("BLYNK_TOKEN", "do-not-log-this")
    directory = tmp_path / "history"
    append_execution_log(
        {
            "timestamp": "2026-11-30T12:00:00+00:00",
            "execution_mode": "live",
            "execution_status": "API ERROR",
            "error_code": "blynk_get",
            "error_message": "failed https://blynk.cloud/?token=do-not-log-this",
        },
        directory,
    )
    with (directory / "execution_log.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert tuple(rows[0]) == EXECUTION_COLUMNS
    assert "do-not-log-this" not in rows[0]["error_message"]


def test_merge_live_artifact_is_idempotent_and_excludes_simulation(tmp_path):
    artifact = tmp_path / "artifact"
    artifact.mkdir()
    artifact_live = record("live")
    artifact_sim = record("simulation", weight=760)
    record_prediction(artifact_live, artifact)
    record_prediction(artifact_sim, artifact / "demo")
    target = tmp_path / "target"

    assert merge_live_artifact(artifact, target) == 1
    assert merge_live_artifact(artifact, target) == 0
    with (target / "predictions.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 1
    assert rows[0]["source"] == "live"


def test_integration_test_history_has_isolated_csv_and_json(tmp_path):
    data_root = tmp_path / "data" / "ml2"
    production = data_root / "predictions.csv"
    production.parent.mkdir(parents=True)
    production.write_text("unchanged production history\n", encoding="utf-8")
    record_integration_result(
        {
            "integration_test_id": "test-id",
            "timestamp": "2026-12-01T04:00:00+00:00",
            "age_input_days": 21,
            "weight_input_g": 691.2,
            "sex_input": 1,
            "age_target_days": 28,
            "weight_predicted_g": 1268.1,
            "feed_predicted_g_per_bird": 774.2,
            "interval_days": 7,
            "weight_gain_g": 576.9,
            "adg_predicted_g_per_day": 82.4,
            "fcr_period_predicted": 1.34,
            "model_version": "test-version",
            "execution_status": "SUCCESS",
            "publication_status": "PUBLISHED",
            "error_code": "",
            "error_message": "",
        },
        data_root / "integration_test",
    )
    integration_dir = data_root / "integration_test"
    with (integration_dir / "integration_test_results.csv").open(
        newline="", encoding="utf-8"
    ) as file:
        rows = list(csv.DictReader(file))
    result = json.loads(
        (integration_dir / "latest_integration_test.json").read_text(
            encoding="utf-8"
        )
    )
    assert rows[0]["weight_input_g"] == "691.2"
    assert rows[0]["publication_status"] == "PUBLISHED"
    assert result["age_target_days"] == 28
    assert result["timestamp"] == "2026-12-01T04:00:00+00:00"
    assert production.read_text(encoding="utf-8") == "unchanged production history\n"
