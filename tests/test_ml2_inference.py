import math

import pytest

from ml2 import inference_ml2
from ml2.errors import ModelLoadError
from ml2.inference_ml2 import load_models, predict_next


def test_original_gradient_boosting_artifacts_load_with_expected_schema():
    weight_model, feed_model = load_models()
    assert weight_model["target"] == "bw_end_g"
    assert feed_model["target"] == "feed_period_g_per_bird"
    assert weight_model["features"] == [
        "age_start_d",
        "bw_start_g",
        "sex_M",
        "interval_days",
    ]
    assert feed_model["features"] == weight_model["features"]


def test_model_digest_is_checked_before_deserialization(tmp_path, monkeypatch):
    tampered_model = tmp_path / "model_bobot.joblib"
    tampered_model.write_bytes(b"not the approved model artifact")
    monkeypatch.setattr(inference_ml2, "MODEL_BOBOT_PATH", tampered_model)
    monkeypatch.setattr(inference_ml2, "verify_environment", lambda: None)
    monkeypatch.setattr(
        inference_ml2.joblib,
        "load",
        lambda *_args, **_kwargs: pytest.fail("unverified artifact was deserialized"),
    )
    inference_ml2.load_models.cache_clear()
    try:
        with pytest.raises(ModelLoadError, match="SHA-256 mismatch"):
            inference_ml2.load_models()
    finally:
        inference_ml2.load_models.cache_clear()


def test_actions_requires_external_model_digest_variables(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.delenv("ML2_MODEL_BOBOT_SHA256", raising=False)
    monkeypatch.setattr(inference_ml2, "verify_environment", lambda: None)
    monkeypatch.setattr(
        inference_ml2.joblib,
        "load",
        lambda *_args, **_kwargs: pytest.fail("artifact loaded without protected digest"),
    )
    inference_ml2.load_models.cache_clear()
    try:
        with pytest.raises(ModelLoadError, match="protected SHA-256 variable is missing"):
            inference_ml2.load_models()
    finally:
        inference_ml2.load_models.cache_clear()


def test_model_digest_accepts_uppercase_repository_variable(monkeypatch):
    from ml2.config import MODEL_BOBOT_PATH, MODEL_SHA256

    monkeypatch.setenv(
        "ML2_MODEL_BOBOT_SHA256",
        MODEL_SHA256["model_bobot.joblib"].upper(),
    )
    assert inference_ml2._verify_model_digest(MODEL_BOBOT_PATH)


@pytest.mark.parametrize(
    ("age", "weight", "sex", "target_age", "interval"),
    [
        (21, 750, "M", 28, 7),
        (21, 750, "F", 28, 7),
        (35, 2200, "M", 40, 5),
    ],
)
def test_real_models_return_finite_interval_predictions(
    age, weight, sex, target_age, interval
):
    result = predict_next(age, weight, sex)
    assert result["age_target_days"] == target_age
    assert result["interval_days"] == interval
    assert result["sex"] == sex
    assert math.isfinite(result["weight_predicted_g"])
    assert math.isfinite(result["feed_predicted_g_per_bird"])
    assert math.isfinite(result["adg_predicted_g_per_day"])
    assert result["weight_predicted_g"] > 0
    assert result["feed_predicted_g_per_bird"] >= 0
    assert result["adg_predicted_g_per_day"] == round(
        result["weight_gain_g"] / interval, 1
    )
    if result["weight_gain_g"] > 0:
        assert result["fcr_period_predicted"] == round(
            result["feed_predicted_g_per_bird"] / result["weight_gain_g"], 2
        )
    else:
        assert result["fcr_period_predicted"] is None
