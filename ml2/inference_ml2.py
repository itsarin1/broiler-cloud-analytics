"""Trusted-file inference for the supplied ML-2 Gradient Boosting models."""

import hashlib
import io
import math
import os
import warnings
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version

import joblib
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.exceptions import InconsistentVersionWarning

from ml2.config import (
    AGE_INTERVAL_DAYS,
    FEATURE_ORDER,
    MODEL_BOBOT_PATH,
    MODEL_PACKAGE_VERSIONS,
    MODEL_PAKAN_PATH,
    MODEL_SHA256,
    MODEL_SHA256_VARIABLES,
)
from ml2.errors import ModelLoadError, ModelOutputError
from ml2.validation import validate_input


def verify_environment():
    """Require the exact environment used to serialize the supplied models."""
    for package, expected in MODEL_PACKAGE_VERSIONS.items():
        try:
            installed = version(package)
        except PackageNotFoundError as exc:
            raise ModelLoadError(f"Required package missing: {package}") from exc
        if installed != expected:
            raise ModelLoadError(
                f"Incompatible {package} version {installed}; model requires {expected}"
            )


def _validate_model_bundle(bundle, expected_target, path):
    if not isinstance(bundle, dict):
        raise ModelLoadError(f"Unexpected model artifact structure: {path.name}")
    if tuple(bundle.get("features", ())) != FEATURE_ORDER:
        raise ModelLoadError(f"Feature order mismatch in {path.name}")
    if bundle.get("target") != expected_target:
        raise ModelLoadError(f"Unexpected target in {path.name}")
    if bundle.get("name") != "Gradient Boosting":
        raise ModelLoadError(f"Unexpected estimator selection in {path.name}")

    estimator = bundle.get("model")
    if not isinstance(estimator, GradientBoostingRegressor):
        raise ModelLoadError(f"Expected GradientBoostingRegressor in {path.name}")
    if getattr(estimator, "n_features_in_", None) != len(FEATURE_ORDER):
        raise ModelLoadError(f"Unexpected feature count in {path.name}")

    feature_names = getattr(estimator, "feature_names_in_", None)
    if feature_names is not None and tuple(feature_names) != FEATURE_ORDER:
        raise ModelLoadError(f"Serialized estimator feature order mismatch in {path.name}")

    ranges = bundle.get("bw_range_by_age")
    if not isinstance(ranges, dict) or not ranges:
        raise ModelLoadError(f"Missing biological weight domain in {path.name}")
    return bundle


def _verify_model_digest(path):
    expected = os.environ.get(MODEL_SHA256_VARIABLES.get(path.name, ""))
    if os.environ.get("GITHUB_ACTIONS", "").lower() == "true" and not expected:
        raise ModelLoadError(
            f"Required protected SHA-256 variable is missing for {path.name}"
        )
    expected = expected or MODEL_SHA256.get(path.name)
    if expected is None:
        raise ModelLoadError(f"No approved SHA-256 for model file: {path.name}")
    expected = expected.strip().lower()

    try:
        model_bytes = path.read_bytes()
    except OSError as exc:
        raise ModelLoadError(f"Could not read {path.name}") from exc

    if hashlib.sha256(model_bytes).hexdigest() != expected:
        raise ModelLoadError(f"SHA-256 mismatch for {path.name}")
    return model_bytes


@lru_cache(maxsize=1)
def load_models():
    """Load both original artifacts and reject sklearn serialization warnings."""
    verify_environment()
    paths = (
        (MODEL_BOBOT_PATH, "bw_end_g"),
        (MODEL_PAKAN_PATH, "feed_period_g_per_bird"),
    )
    loaded = []
    for path, target in paths:
        if not path.is_file():
            raise ModelLoadError(f"Model file is missing: {path.name}")
        model_bytes = _verify_model_digest(path)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", InconsistentVersionWarning)
                bundle = joblib.load(io.BytesIO(model_bytes))
        except InconsistentVersionWarning as exc:
            raise ModelLoadError(
                f"scikit-learn serialization version mismatch in {path.name}"
            ) from exc
        except Exception as exc:
            raise ModelLoadError(f"Could not load {path.name}") from exc
        loaded.append(_validate_model_bundle(bundle, target, path))
    if loaded[0]["bw_range_by_age"] != loaded[1]["bw_range_by_age"]:
        raise ModelLoadError("The two model artifacts have different training domains")
    return tuple(loaded)


def predict_next(age_days, bw_g, sex):
    """Predict next interval endpoint weight and feed consumption per bird."""
    weight_model, feed_model = load_models()
    age, weight, normalized_sex, notices = validate_input(
        age_days, bw_g, sex, weight_model["bw_range_by_age"]
    )
    interval = AGE_INTERVAL_DAYS[age]
    row = pd.DataFrame(
        [[age, weight, int(normalized_sex == "M"), interval]],
        columns=FEATURE_ORDER,
    )
    try:
        predicted_weight_raw = float(weight_model["model"].predict(row)[0])
        predicted_feed_raw = float(feed_model["model"].predict(row)[0])
    except Exception as exc:
        raise ModelOutputError("Model inference failed") from exc

    if not math.isfinite(predicted_weight_raw) or not math.isfinite(predicted_feed_raw):
        raise ModelOutputError("Model returned a non-finite prediction")
    if not 0 < predicted_weight_raw <= 10000:
        raise ModelOutputError("Predicted body weight is outside 0-10000 g")
    if not 0 <= predicted_feed_raw <= 10000:
        raise ModelOutputError("Predicted feed is outside 0-10000 g per bird")

    predicted_weight = round(predicted_weight_raw, 1)
    predicted_feed = round(predicted_feed_raw, 1)
    gain = round(predicted_weight - weight, 1)
    adg = round(gain / interval, 1)
    fcr = round(predicted_feed / gain, 2) if gain > 0 else None
    if adg > 500:
        raise ModelOutputError("Predicted ADG exceeds the configured datastream range")
    if fcr is not None and (not math.isfinite(fcr) or not 0 <= fcr <= 10):
        raise ModelOutputError("Predicted period FCR is outside the configured range")

    return {
        "age_start_days": age,
        "age_target_days": age + interval,
        "sex": normalized_sex,
        "weight_input_g": weight,
        "weight_predicted_g": predicted_weight,
        "feed_predicted_g_per_bird": predicted_feed,
        "interval_days": interval,
        "weight_gain_g": gain,
        "adg_predicted_g_per_day": adg,
        "fcr_period_predicted": fcr,
        "warnings": notices,
    }


if __name__ == "__main__":
    load_models()
    print("Both supplied Gradient Boosting artifacts loaded and validated.")
