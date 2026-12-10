
"""
Si AIyam - Cloud Performance Analytics
Version: 1.0.0-offline

Validated using reference datasets and simulations.
Not yet validated for live deployment.
"""

import pandas as pd
import numpy as np
from pathlib import Path

df_cobb = None

def load_reference_data(csv_path):
    global df_cobb
    df_cobb = pd.read_csv(csv_path)
    return df_cobb


def calculate_feed_requirement(
    age_days,
    sex,
    initial_population,
    mortality
):

    if sex not in ["male", "female", "as_hatched"]:
        raise ValueError("Invalid sex category")

    if not isinstance(age_days, (int, np.integer)):
        raise ValueError("Age must be an integer")

    if not 0 <= age_days <= 56:
        raise ValueError("Age outside reference range")

    if (
        not isinstance(initial_population, (int, np.integer))
        or not isinstance(mortality, (int, np.integer))
        or initial_population <= 0
        or mortality < 0
        or mortality > initial_population
    ):
        raise ValueError("Invalid population data")

    living_population = initial_population - mortality

    if living_population == 0:
        return {
            "status": "NO LIVE POPULATION",
            "v21": None
        }

    reference = df_cobb[
        (df_cobb["age_days"] == age_days) &
        (df_cobb["sex"] == sex)
    ]

    if len(reference) != 1:
        return {
            "status": (
                "INSUFFICIENT DATA"
                if reference.empty
                else "AMBIGUOUS REFERENCE DATA"
            ),
            "v21": None
        }

    daily_feed = pd.to_numeric(
        reference.iloc[0]["daily_feed_g"],
        errors="coerce"
    )
    if pd.isna(daily_feed) or not np.isfinite(daily_feed) or daily_feed <= 0:
        return {
            "status": "INSUFFICIENT DATA",
            "v21": None
        }

    daily_requirement = daily_feed * living_population

    return {
        "status": "VALID",
        "age_days": age_days,
        "sex": sex,
        "living_population": living_population,
        "feed_per_bird_g": float(daily_feed),
        "v21": float(daily_requirement)
    }


def calculate_feed_fulfillment(target_g, consumption_g):

    empty_result = {
        "status": "INSUFFICIENT DATA",
        "v24": None,
        "v25": None
    }

    if target_g is None or consumption_g is None:
        return empty_result

    if pd.isna(target_g) or pd.isna(consumption_g):
        return empty_result

    if (
        not np.isfinite(target_g)
        or not np.isfinite(consumption_g)
        or target_g <= 0
        or consumption_g < 0
    ):
        return {
            **empty_result,
            "status": "INVALID DATA"
        }

    fulfillment = (consumption_g / target_g) * 100
    gap = target_g - consumption_g

    return {
        "status": "VALID",
        "target_feed_g": target_g,
        "consumption_g": consumption_g,
        "v24": round(fulfillment, 2),
        "v25": round(gap, 2)
    }


def calculate_productivity(
    age_days,
    initial_weight_g,
    current_weight_g,
    cumulative_feed_per_bird_g,
    initial_population,
    mortality
):

    result = {
        "status": "INSUFFICIENT DATA",
        "living_population": None,
        "survival_pct": None,
        "v13": None,
        "v14": None,
        "v15": None
    }

    # Pemeriksaan kelengkapan data
    inputs = [
        age_days,
        initial_weight_g,
        current_weight_g,
        initial_population,
        mortality
    ]

    if any(pd.isna(x) for x in inputs):
        return result

    # Pemeriksaan nilai finite
    if not all(np.isfinite(x) for x in inputs):
        result["status"] = "INVALID DATA"
        return result

    # Validasi input
    if (
        age_days < 0
        or initial_weight_g <= 0
        or current_weight_g <= 0
        or initial_population <= 0
        or mortality < 0
        or mortality > initial_population
        or int(initial_population) != initial_population
        or int(mortality) != mortality
    ):
        result["status"] = "INVALID DATA"
        return result

    living_population = (
        initial_population - mortality
    )

    survival_pct = (
        living_population / initial_population
    ) * 100

    result["living_population"] = living_population
    result["survival_pct"] = survival_pct

    if living_population == 0:
        result["status"] = "NO LIVE POPULATION"
        return result

    if age_days == 0:
        result["status"] = "INSUFFICIENT HISTORY"
        return result

    weight_gain = (
        current_weight_g - initial_weight_g
    )

    # ADG kumulatif
    adg = weight_gain / age_days

    result["v13"] = adg

    # FCR tidak valid jika tidak ada kenaikan bobot
    if weight_gain <= 0:
        result["status"] = "NO POSITIVE WEIGHT GAIN"
        return result

    if cumulative_feed_per_bird_g is None or pd.isna(
        cumulative_feed_per_bird_g
    ):
        result["status"] = "INSUFFICIENT FEED HISTORY"
        return result

    if (
        not np.isfinite(cumulative_feed_per_bird_g)
        or cumulative_feed_per_bird_g < 0
    ):
        result["status"] = "INVALID FEED DATA"
        return result

    if cumulative_feed_per_bird_g == 0:
        result["status"] = "REVIEW FEED HISTORY"
        return result

    # FCR kumulatif per ekor
    fcr = (
        cumulative_feed_per_bird_g / weight_gain
    )

    # Performance Index
    ip = (
        survival_pct
        * (current_weight_g / 1000)
        / (fcr * age_days)
        * 100
    )

    result.update({
        "status": "VALID",
        "v13": adg,
        "v14": fcr,
        "v15": ip
    })

    return result


def analyze_feed_history(data, max_interval_minutes=60):

    df = data.copy()

    if len(df) < 2:
        raise ValueError("Insufficient history")

    parsed_timestamps = []
    for value in df["timestamp"]:
        try:
            timestamp = pd.Timestamp(value)
        except (TypeError, ValueError):
            raise ValueError("Invalid timestamps") from None
        if pd.isna(timestamp) or timestamp.tzinfo is None:
            raise ValueError("Timezone-aware timestamps required")
        parsed_timestamps.append(timestamp.tz_convert("UTC"))
    df["timestamp"] = pd.DatetimeIndex(parsed_timestamps)
    df = df.sort_values("timestamp").reset_index(drop=True)

    if df["timestamp"].duplicated().any():
        raise ValueError("Duplicate timestamps")

    if (
        not isinstance(max_interval_minutes, (int, np.integer))
        or isinstance(max_interval_minutes, (bool, np.bool_))
        or max_interval_minutes <= 0
    ):
        raise ValueError("Maximum feed interval must be a positive integer")
    max_interval = pd.Timedelta(minutes=max_interval_minutes)

    df["feed_stock_g"] = pd.to_numeric(
        df["feed_stock_g"], errors="coerce"
    )
    df["confirmed_refill_g"] = pd.to_numeric(
        df["confirmed_refill_g"], errors="coerce"
    )
    df["stock_change_g"] = df["feed_stock_g"].diff()

    df["event"] = "BASELINE"
    df["estimated_disappearance_g"] = np.nan
    df["refill_g"] = np.nan

    for i in range(1, len(df)):

        previous = df.iloc[i - 1]
        current = df.iloc[i]
        elapsed = current["timestamp"] - previous["timestamp"]

        if elapsed <= pd.Timedelta(0):
            df.loc[i, "event"] = "OUT OF ORDER TIMESTAMP"
            continue

        if elapsed > max_interval:
            df.loc[i, "event"] = "UNKNOWN INTERVAL"
            continue

        valid = (
            previous["sensor_valid"] == True
            and current["sensor_valid"] == True
            and np.isfinite(previous["feed_stock_g"])
            and np.isfinite(current["feed_stock_g"])
            and previous["feed_stock_g"] >= 0
            and current["feed_stock_g"] >= 0
        )

        if not valid:
            df.loc[i, "event"] = "INVALID SENSOR"
            continue

        change = current["stock_change_g"]
        refill = current["confirmed_refill_g"]

        if pd.isna(refill) or not np.isfinite(refill) or refill < 0:
            df.loc[i, "event"] = "INVALID REFILL DATA"
            continue

        disappearance = refill - change

        # Kenaikan stok tanpa konfirmasi isi ulang
        if disappearance < 0:

            df.loc[i, "event"] = "UNCONFIRMED STOCK INCREASE"
            continue

        df.loc[i, "refill_g"] = refill

        df.loc[i, "estimated_disappearance_g"] = disappearance

        if refill > 0:
            df.loc[i, "event"] = "CONFIRMED REFILL"

        elif disappearance > 0:
            df.loc[i, "event"] = "STOCK DECREASE"

        else:
            df.loc[i, "event"] = "STABLE"

    valid_history = (
        len(df) >= 2
        and
        df["estimated_disappearance_g"]
        .iloc[1:]
        .notna()
        .all()
    )
    known_disappearance = df["estimated_disappearance_g"].iloc[1:].sum(
        min_count=1
    )
    known_disappearance = (
        float(known_disappearance)
        if pd.notna(known_disappearance)
        else None
    )

    summary = {
        "status": (
            "VALID" if valid_history
            else "REVIEW REQUIRED"
        ),
        "initial_stock_g": df.iloc[0]["feed_stock_g"],
        "final_stock_g": df.iloc[-1]["feed_stock_g"],
        "total_refill_g": df["refill_g"].sum(),
        "known_estimated_disappearance_g": known_disappearance,
        "coverage_complete": valid_history,
        "estimated_disappearance_g": (
            known_disappearance
            if valid_history else None
        )
    }

    return df, summary


def analyze_weight_history(data, min_samples=5):

    df = data.copy()

    summary = {
        "status": "INSUFFICIENT DATA",
        "birds_weighed": 0,
        "v10": None
    }

    if df.empty:
        return pd.DataFrame(), summary

    # Pastikan satu sesi dan satu umur
    for column in [
        "session_id", "age_days", "source"
    ]:

        if (
            df[column].isna().any()
            or df[column].nunique() != 1
        ):
            summary["status"] = "INVALID SESSION"
            return pd.DataFrame(), summary

    if df["bird_id"].isna().any():
        summary["status"] = "INVALID BIRD ID"
        return pd.DataFrame(), summary

    if (
        df["timestamp"].isna().any()
        or df.duplicated(
            ["bird_id", "timestamp"]
        ).any()
    ):
        summary["status"] = "INVALID TIMESTAMP"
        return pd.DataFrame(), summary

    # Validasi pembacaan sensor
    df["valid_reading"] = (
        df["sensor_valid"].eq(True)
        & np.isfinite(df["raw_weight_g"])
        & (df["raw_weight_g"] > 0)
    )

    records = []

    for bird_id, group in df.groupby("bird_id"):

        valid = group[group["valid_reading"]]

        enough_samples = len(valid) >= min_samples

        records.append({
            "bird_id": bird_id,
            "total_samples": len(group),
            "valid_samples": len(valid),
            "representative_weight_g": (
                valid["raw_weight_g"].median()
                if enough_samples else np.nan
            ),
            "status": (
                "VALID" if enough_samples
                else "INSUFFICIENT SAMPLES"
            )
        })

    df_birds = pd.DataFrame(records)

    if not df_birds["status"].eq("VALID").all():

        summary["status"] = "REVIEW REQUIRED"

        return df_birds, summary

    weights = df_birds["representative_weight_g"]

    summary = {
        "status": "VALID",
        "birds_weighed": len(df_birds),
        "age_days": df["age_days"].iloc[0],
        "minimum_weight_g": weights.min(),
        "maximum_weight_g": weights.max(),
        "std_weight_g": weights.std(),
        "v10": weights.mean(),
        "source": df["source"].iloc[0]
    }

    return df_birds, summary


def validate_daily_history(
    data,
    expected_day,
    expected_flock_id,
    sample_interval_minutes=60
):

    result = {
        "status": "INSUFFICIENT HISTORY",
        "daily_history_complete": False,
        "duration_hours": None,
        "expected_samples": None,
        "actual_samples": len(data)
    }

    if data.empty:
        return result

    df = data.copy()

    if not df["flock_id"].eq(expected_flock_id).all():
        result["status"] = "FLOCK MISMATCH"
        return result

    if not df["sensor_valid"].eq(True).all():
        result["status"] = "INVALID SENSOR"
        return result

    timestamps = pd.to_datetime(
        df["timestamp"],
        errors="coerce"
    )

    if timestamps.isna().any():
        result["status"] = "INVALID TIMESTAMP"
        return result

    if timestamps.dt.tz is None:
        result["status"] = "TIMEZONE REQUIRED"
        return result

    timestamps = timestamps.dt.tz_convert(
        "Asia/Jakarta"
    ).sort_values()

    if timestamps.duplicated().any():
        result["status"] = "DUPLICATE TIMESTAMP"
        return result

    start = pd.Timestamp(
        expected_day,
        tz="Asia/Jakarta"
    ).normalize()

    end = start + pd.Timedelta(days=1)

    expected_times = pd.date_range(
        start=start,
        end=end,
        freq=f"{sample_interval_minutes}min"
    )

    duration = (
        timestamps.iloc[-1] - timestamps.iloc[0]
    ).total_seconds() / 3600

    result["duration_hours"] = duration
    result["expected_samples"] = len(expected_times)

    complete = pd.DatetimeIndex(
        timestamps
    ).equals(expected_times)

    result["daily_history_complete"] = complete

    result["status"] = (
        "VALID" if complete
        else "INCOMPLETE DAILY HISTORY"
    )

    return result


def calculate_cumulative_feed(
    data,
    expected_age,
    expected_flock_id,
    expected_source,
    expected_population
):

    result = {
        "status": "INSUFFICIENT HISTORY",
        "total_feed_g": None,
        "cumulative_feed_per_bird_g": None
    }

    if data.empty or expected_age <= 0:
        return result

    df = data.copy()

    # Validasi identitas kandang
    if not df["flock_id"].eq(expected_flock_id).all():
        result["status"] = "FLOCK MISMATCH"
        return result

    # Validasi sumber data
    if not df["source"].eq(expected_source).all():
        result["status"] = "SOURCE MISMATCH"
        return result

    # Validasi umur
    df = df.sort_values("age_days")

    if df["age_days"].tolist() != list(
        range(1, expected_age + 1)
    ):
        result["status"] = "INCOMPLETE AGE HISTORY"
        return result

    # Validasi tanggal
    dates = pd.to_datetime(
        df["date"], errors="coerce"
    )

    if dates.isna().any() or dates.duplicated().any():
        result["status"] = "INVALID DATE HISTORY"
        return result

    if not dates.diff().iloc[1:].eq(
        pd.Timedelta(days=1)
    ).all():
        result["status"] = "INCOMPLETE DATE HISTORY"
        return result

    # Validasi histori harian
    if (
        not df["history_complete"].eq(True).all()
        or not df["status"].eq("VALID").all()
    ):
        result["status"] = "INVALID DAILY HISTORY"
        return result

    feed = df["estimated_disappearance_g"]
    population = df["living_population"]

    # Validasi nilai
    if (
        not np.isfinite(feed).all()
        or not np.isfinite(population).all()
        or (feed < 0).any()
        or (population <= 0).any()
        or (population % 1 != 0).any()
        or (population > expected_population).any()
        or (population.diff().dropna() > 0).any()
    ):
        result["status"] = "INVALID DATA"
        return result

    # Versi awal: populasi harus tetap
    if not population.eq(expected_population).all():
        result["status"] = "MORTALITY REVIEW REQUIRED"
        return result

    total_feed = feed.sum()

    cumulative_per_bird = (
        feed / population
    ).sum()

    return {
        "status": "VALID",
        "days_processed": len(df),
        "total_feed_g": float(total_feed),
        "cumulative_feed_per_bird_g": float(
            cumulative_per_bird
        )
    }


def run_cloud_analytics(config, weight_history, feed_history):

    output = {
        "v10": None,
        "v11": None,
        "v13": None,
        "v14": None,
        "v15": None,
        "v21": None,
        "v24": None,
        "v25": None
    }

    # 1. Weight analytics
    _, weight = analyze_weight_history(weight_history)

    weight_status = weight["status"]

    if (
        weight_status == "VALID"
        and weight["age_days"] == config["age_days"]
        and weight["source"] == config["source"]
        and weight["birds_weighed"] <= (
            config["initial_population"] - config["mortality"]
        )
    ):
        output["v10"] = weight["v10"]

    elif weight_status == "VALID":
        weight_status = "METADATA MISMATCH"

    # 2. Feed history analytics
    _, feed = analyze_feed_history(feed_history)

    feed_status = feed["status"]

    if not feed_history["source"].eq(config["source"]).all():
        feed_status = "METADATA MISMATCH"

    observed_disappearance = None

    if feed_status == "VALID":

        observed_disappearance = (
            feed["estimated_disappearance_g"]
        )

        # Publish V11 only for complete daily history
        if config["daily_history_complete"]:
            output["v11"] = observed_disappearance

    # 3. Daily feed requirement
    target = calculate_feed_requirement(
        age_days=config["age_days"],
        sex=config["sex"],
        initial_population=config["initial_population"],
        mortality=config["mortality"]
    )

    output["v21"] = target["v21"]

    # 4. Productivity analytics
    productivity = calculate_productivity(
        age_days=config["age_days"],
        initial_weight_g=config["initial_weight_g"],
        current_weight_g=output["v10"],
        cumulative_feed_per_bird_g=(
            config.get("cumulative_feed_per_bird_g")
            if (
                config.get("cumulative_feed_status") == "VALID"
                and config.get("cumulative_feed_days")
                == config["age_days"]
            )
            else None
        ),
        initial_population=config["initial_population"],
        mortality=config["mortality"]
    )

    for pin in ["v13", "v14", "v15"]:
        output[pin] = productivity[pin]

    # 5. Feed fulfillment
    fulfillment = calculate_feed_fulfillment(
        target_g=output["v21"],
        consumption_g=output["v11"]
    )

    output["v24"] = fulfillment["v24"]
    output["v25"] = fulfillment["v25"]

    # 6. Status report
    statuses = {
        "weight_status": weight_status,
        "feed_status": feed_status,
        "target_status": target["status"],
        "productivity_status": productivity["status"],
        "fulfillment_status": fulfillment["status"],
        "daily_history_complete": config["daily_history_complete"],
        "observed_disappearance_g": observed_disappearance,
        "source": config["source"]
    }

    return output, statuses


