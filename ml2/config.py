"""Single source of truth for ML-2 model paths, inputs, and Blynk pins."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = Path(__file__).resolve().parent / "models"
MODEL_BOBOT_PATH = MODEL_DIR / "model_bobot.joblib"
MODEL_PAKAN_PATH = MODEL_DIR / "model_pakan.joblib"
MODEL_SHA256 = {
    "model_bobot.joblib": "f1a4bd7bfa73af60caf6da53ad58b61116354bae84d5b7349248c68e7ded6d9a",
    "model_pakan.joblib": "6a58b2042545ead4541355c4e7917a64c805897cad48860e0779d7e26b363682",
}
MODEL_SHA256_VARIABLES = {
    "model_bobot.joblib": "ML2_MODEL_BOBOT_SHA256",
    "model_pakan.joblib": "ML2_MODEL_PAKAN_SHA256",
}

VALID_AGES = (0, 7, 14, 21, 28, 35)
FEATURE_ORDER = ("age_start_d", "bw_start_g", "sex_M", "interval_days")
AGE_INTERVAL_DAYS = {age: (5 if age == 35 else 7) for age in VALID_AGES}
WEIGHT_RANGE_BY_AGE_SEX = {
    (0, "F"): (46.60, 46.65),
    (0, "M"): (46.60, 46.65),
    (7, "F"): (140.05, 150.47),
    (7, "M"): (140.51, 149.30),
    (14, "F"): (337.36, 357.07),
    (14, "M"): (347.79, 362.83),
    (21, "F"): (657.40, 702.53),
    (21, "M"): (749.66, 781.47),
    (28, "F"): (1080.39, 1097.25),
    (28, "M"): (1266.68, 1275.39),
    (35, "F"): (1449.59, 1454.43),
    (35, "M"): (1728.96, 1775.46),
}

INPUT_PINS = {
    "weight_g": "v3",
    "age_days": "v22",
    "sex": "v31",
}

OUTPUT_PINS = {
    "weight_predicted_g": "v20",
    "feed_predicted_g_per_bird": "v27",
    "adg_predicted_g_per_day": "v32",
    "fcr_period_predicted": "v33",
    "age_target_days": "v34",
    "status": "v35",
    "interval_days": "v36",
    "published_at": "v37",
}

NUMERIC_OUTPUT_LIMITS = {
    "v20": (0.0, 10000.0),
    "v27": (0.0, 10000.0),
    "v32": (0.0, 500.0),
    "v33": (0.0, 10.0),
    "v34": (0.0, 40.0),
    "v36": (0.0, 7.0),
}

MODEL_PACKAGE_VERSIONS = {
    "numpy": "2.5.4",
    "pandas": "3.0.6",
    "scikit-learn": "1.9.1",
    "scipy": "1.18.1",
    "joblib": "1.6.0",
}

MODEL_VERSION = (
    os.environ.get("ML2_MODEL_VERSION") or "gb-cobb500-lolocv-v1"
).strip()
if not MODEL_VERSION:
    raise ValueError("ML2_MODEL_VERSION must not be empty")


def demo_publish_enabled():
    return os.environ.get("ML2_DEMO_PUBLISH_ENABLED", "").strip().lower() == "true"
