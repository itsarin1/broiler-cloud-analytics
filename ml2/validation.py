"""Strict, dependency-light validation for ML-2 input values."""

import math

from ml2.config import VALID_AGES
from ml2.errors import InputValidationError, ModelLoadError


def _finite_number(value, name, status):
    if value is None or isinstance(value, bool) or str(value).strip() == "":
        raise InputValidationError(status, f"{name} is required")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InputValidationError(status, f"{name} must be numeric") from exc
    if not math.isfinite(number):
        raise InputValidationError(status, f"{name} must be finite")
    return number


def _normalize_sex(value):
    if isinstance(value, bool) or value is None or str(value).strip() == "":
        raise InputValidationError("INVALID SEX", "sex must be 0, 1, F, or M")
    if isinstance(value, str):
        sex = value.strip().upper()
        if sex in ("F", "M"):
            return sex
        if sex in ("0", "1"):
            return "M" if sex == "1" else "F"
    elif isinstance(value, (int, float)):
        if math.isfinite(float(value)) and float(value) in (0.0, 1.0):
            return "M" if float(value) == 1.0 else "F"
    raise InputValidationError("INVALID SEX", "sex must be 0, 1, F, or M")


def validate_input(age_days, bw_g, sex, weight_ranges=None):
    """Validate datastream values and enforce the original model's training band."""
    age = _finite_number(age_days, "age", "INVALID AGE")
    if not age.is_integer() or int(age) not in VALID_AGES:
        raise InputValidationError(
            "INVALID AGE", f"age must be one of {list(VALID_AGES)} whole days"
        )
    age = int(age)

    weight = _finite_number(bw_g, "weight", "INVALID WEIGHT")
    if weight <= 0 or weight > 10000:
        raise InputValidationError(
            "INVALID WEIGHT", "weight must be greater than 0 and at most 10000 g"
        )

    normalized_sex = _normalize_sex(sex)
    if weight_ranges is None:
        from ml2.inference_ml2 import load_models

        weight_ranges = load_models()[0]["bw_range_by_age"]
    band = weight_ranges.get(age, weight_ranges.get(str(age)))
    if not band or len(band) != 2:
        raise ModelLoadError(f"Model training domain is unavailable for age {age}")
    low, high = (float(value) for value in band)
    if not math.isfinite(low) or not math.isfinite(high) or low <= 0 or high < low:
        raise ModelLoadError(f"Invalid model training domain for age {age}")
    if weight < low * 0.7 or weight > high * 1.3:
        raise InputValidationError(
            "INPUT OUTSIDE MODEL DOMAIN",
            f"weight {weight:g} g is outside the trained age-{age} biological domain",
        )

    notices = []
    if weight < low or weight > high:
        notices.append(
            f"Weight is outside the observed training range {low:g}-{high:g} g"
        )
    return age, weight, normalized_sex, notices
