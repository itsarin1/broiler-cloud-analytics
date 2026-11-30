import math

import pytest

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
