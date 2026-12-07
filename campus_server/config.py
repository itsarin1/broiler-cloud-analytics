"""Standard-library configuration and the audited Blynk datastream contract."""

import math
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DEFAULT_BLYNK_BASE_URL = "https://blynk.cloud"
DEFAULT_POLL_INTERVAL_SECONDS = 60
DEFAULT_REQUEST_TIMEOUT_SECONDS = 10
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 30.0

CATEGORY_FILES = {
    "sensor": "sensor_history.csv",
    "actuator": "actuator_history.csv",
    "ml1": "ml1_history.csv",
    "ml2": "ml2_history.csv",
    "analytics": "analytics_history.csv",
}


def _pin(name, units, category):
    return {"name": name, "units": units, "category": category}


# Pin names and units are taken from the repository's existing ownership
# contract. ML-1 and actuator pin semantics are intentionally left generic.
PIN_METADATA = {
    "v0": _pin("temperature", "degC", "sensor"),
    "v1": _pin("relative_humidity", "%", "sensor"),
    "v2": _pin("mq2_raw_adc", "ADC count", "sensor"),
    "v3": _pin("chicken_scale_weight", "g", "sensor"),
    "v4": _pin("feed_inventory_weight", "g", "sensor"),
    "v5": _pin("actuator_v5", "unknown", "actuator"),
    "v6": _pin("actuator_v6", "unknown", "actuator"),
    "v7": _pin("actuator_v7", "unknown", "actuator"),
    "v8": _pin("actuator_v8", "unknown", "actuator"),
    "v9": _pin("actuator_v9", "unknown", "actuator"),
    "v10": _pin("representative_average_chicken_weight", "g", "analytics"),
    "v11": _pin("estimated_daily_feed_disappearance", "g/flock/day", "analytics"),
    "v12": _pin("mortality_count", "bird", "sensor"),
    "v13": _pin("actual_adg", "g/day", "analytics"),
    "v14": _pin("actual_cumulative_fcr", "dimensionless", "analytics"),
    "v15": _pin("performance_index", "dimensionless", "analytics"),
    "v16": _pin("thi", "index", "analytics"),
    "v17": _pin("temperature_forecast_plus_30_minutes", "degC", "analytics"),
    "v18": _pin("actuator_v18", "unknown", "actuator"),
    "v19": _pin("legacy_v19_read_only", "unknown", "actuator"),
    "v20": _pin("ml2_predicted_weight", "g", "ml2"),
    "v21": _pin("daily_feed_requirement", "g/flock/day", "analytics"),
    "v22": _pin("chicken_age", "day", "sensor"),
    "v23": _pin("initial_population", "bird", "sensor"),
    "v24": _pin("feed_requirement_fulfillment", "%", "analytics"),
    "v25": _pin("remaining_feed_requirement", "g", "analytics"),
    "v26": _pin("ml1_v26_unverified_semantics", "unknown", "ml1"),
    "v27": _pin("ml2_predicted_feed_per_bird", "g/interval/bird", "ml2"),
    "v28": _pin("ml1_v28_unverified_semantics", "unknown", "ml1"),
    "v29": _pin("ml1_v29_unverified_semantics", "unknown", "ml1"),
    "v30": _pin("ml1_v30_unverified_semantics", "unknown", "ml1"),
    "v31": _pin("ml2_sex_input", "category", "ml2"),
    "v32": _pin("ml2_predicted_adg", "g/day", "ml2"),
    "v33": _pin("ml2_predicted_period_fcr", "dimensionless", "ml2"),
    "v34": _pin("ml2_target_age", "day", "ml2"),
    "v35": _pin("ml2_status", "status", "ml2"),
    "v36": _pin("ml2_prediction_interval", "day", "ml2"),
    "v37": _pin("ml2_published_at", "ISO 8601 timestamp", "ml2"),
    "v38": _pin("ml1_v38_unverified_semantics", "unknown", "ml1"),
    "v39": _pin("ml1_v39_unverified_semantics", "unknown", "ml1"),
    "v40": _pin("ml1_v40_unverified_semantics", "unknown", "ml1"),
    "v41": _pin("ml1_v41_unverified_semantics", "unknown", "ml1"),
}


def _env_float(name, default, minimum):
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def _env_int(name, default, minimum):
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def load_settings():
    token = os.environ.get("BLYNK_TOKEN", "").strip()
    if not token:
        raise ValueError("BLYNK_TOKEN is required")
    retries = _env_int("MAX_RETRIES", DEFAULT_MAX_RETRIES, 0)
    if retries > 10:
        raise ValueError("MAX_RETRIES must be at most 10")
    return {
        "token": token,
        "base_url": os.environ.get(
            "BLYNK_BASE_URL", DEFAULT_BLYNK_BASE_URL
        ).strip(),
        "poll_interval_seconds": _env_float(
            "POLL_INTERVAL_SECONDS", DEFAULT_POLL_INTERVAL_SECONDS, 1
        ),
        "request_timeout_seconds": _env_float(
            "REQUEST_TIMEOUT_SECONDS", DEFAULT_REQUEST_TIMEOUT_SECONDS, 1
        ),
        "max_retries": retries,
        "data_dir": Path(os.environ.get("DATA_DIR", ROOT / "data")),
        "log_dir": Path(os.environ.get("LOG_DIR", ROOT / "logs")),
    }
