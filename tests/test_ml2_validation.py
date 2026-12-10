import csv
from pathlib import Path

import pytest

from ml2.errors import InputValidationError
from ml2.config import WEIGHT_RANGE_BY_AGE_SEX
from ml2.validation import validate_input

WEIGHT_RANGES = {
    21: (657.4, 781.47),
    35: (1728.96, 1775.46),
}


@pytest.mark.parametrize("age", [3, 21.5, None, "", "NaN", "Infinity"])
def test_rejects_invalid_age(age):
    with pytest.raises(InputValidationError) as error:
        validate_input(age, 750, "M", WEIGHT_RANGES)
    assert error.value.status == "INVALID AGE"


@pytest.mark.parametrize(
    "weight", [None, "", "NaN", "Infinity", "-Infinity", -1, 0, 10001]
)
def test_rejects_invalid_numeric_weight(weight):
    with pytest.raises(InputValidationError) as error:
        validate_input(21, weight, "M", WEIGHT_RANGES)
    assert error.value.status == "INVALID WEIGHT"


def test_rejects_weight_outside_original_biological_domain():
    with pytest.raises(InputValidationError) as error:
        validate_input(21, 102.06, "M", WEIGHT_RANGES)
    assert error.value.status == "INPUT OUTSIDE MODEL DOMAIN"


@pytest.mark.parametrize("weight", [650.0, 900.0])
def test_rejects_extrapolation_outside_observed_training_range(weight):
    with pytest.raises(InputValidationError) as error:
        validate_input(21, weight, "M", WEIGHT_RANGES)
    assert error.value.status == "INPUT OUTSIDE MODEL DOMAIN"
    assert "observed age-21 sex-M training range" in str(error.value)


@pytest.mark.parametrize(
    ("weight", "sex"), [(657.4, "F"), (702.53, "F"), (749.66, "M"), (781.47, "M")]
)
def test_accepts_inclusive_observed_training_range_boundaries(weight, sex):
    age, validated_weight, sex, warnings = validate_input(
        21, weight, sex, WEIGHT_RANGES
    )
    assert (age, validated_weight, sex, warnings) == (21, weight, sex, [])


@pytest.mark.parametrize(("weight", "sex"), [(1500.0, "M"), (1700.0, "F")])
def test_rejects_weight_inside_age_union_but_outside_sex_training_domain(
    weight, sex
):
    with pytest.raises(InputValidationError) as error:
        validate_input(35, weight, sex)
    assert error.value.status == "INPUT OUTSIDE MODEL DOMAIN"


def test_sex_specific_domains_match_checked_in_training_rows():
    dataset_path = (
        Path(__file__).resolve().parents[1]
        / "ml2"
        / "datasets"
        / "dataset_pertumbuhan_raw.csv"
    )
    values = {}
    with dataset_path.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            key = (int(row["age_start_d"]), row["sex"])
            values.setdefault(key, []).append(float(row["bw_start_g"]))
    expected = {
        key: (min(group), max(group))
        for key, group in values.items()
    }

    assert WEIGHT_RANGE_BY_AGE_SEX == expected


@pytest.mark.parametrize("sex", [None, "", "male", "X", 2, -1, True])
def test_rejects_unknown_sex_instead_of_defaulting_to_female(sex):
    with pytest.raises(InputValidationError) as error:
        validate_input(21, 750, sex, WEIGHT_RANGES)
    assert error.value.status == "INVALID SEX"


@pytest.mark.parametrize(
    ("sex", "weight", "expected"),
    [(0, 680, "F"), (1, 750, "M"), ("F", 680, "F"), ("M", 750, "M")],
)
def test_accepts_only_supported_sex_values(sex, weight, expected):
    assert validate_input(21, weight, sex, WEIGHT_RANGES)[2] == expected


def test_rejects_weight_above_blynk_datastream_capacity():
    with pytest.raises(InputValidationError) as error:
        validate_input(35, 23000, "M", WEIGHT_RANGES)
    assert error.value.status == "INVALID WEIGHT"
