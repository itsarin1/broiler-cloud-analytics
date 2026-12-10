"""Validated, source-isolated Cloud Analytics calculations and Blynk integration."""

import csv
import hashlib
import json
import math
import os
import random
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from urllib.error import HTTPError

TZ_JAKARTA = timezone(timedelta(hours=7), "Asia/Jakarta")
UTC = timezone.utc
FORECAST_WINDOW = timedelta(minutes=90)
FORECAST_HORIZON = timedelta(minutes=30)
FORECAST_MAX_AGE = timedelta(minutes=10)
FORECAST_MAX_OBSERVATIONS = 18
FORECAST_MIN_OBSERVATIONS = 3
FORECAST_MIN_SPAN = timedelta(minutes=10)
FEED_NOISE_G = 3.0
FEED_MAX_DELTA_G = 3000.0
FEED_MAX_INTERVAL = timedelta(hours=24)
WEIGHT_SAMPLING_CONTRACT_ID = "operator-confirmed-flock-mean-v1"
FORECAST_EVALUATION_HORIZON = timedelta(minutes=30)
FORECAST_EVALUATION_TOLERANCE = timedelta(minutes=5)
FORECAST_EVALUATION_MIN_PAIRS = 20
FORECAST_EVALUATION_MAX_MAE_C = 1.5

INPUT_PINS = {
    "temperature_c": "v0",
    "relative_humidity_pct": "v1",
    "mq2_raw_adc": "v2",
    "weight_g": "v3",
    "feed_inventory_g": "v4",
    "mortality_count": "v12",
    "age_days": "v22",
    "initial_population": "v23",
}

OUTPUT_PINS = {
    "representative_weight_g": "v10",
    "daily_feed_disappearance_g": "v11",
    "actual_adg_g_per_day": "v13",
    "actual_cumulative_fcr": "v14",
    "performance_index": "v15",
    "thi": "v16",
    "temperature_forecast_c": "v17",
    "daily_feed_requirement_g": "v21",
    "feed_fulfillment_pct": "v24",
    "feed_requirement_remaining_g": "v25",
}
ENVIRONMENTAL_INPUT_NAMES = ("temperature_c", "relative_humidity_pct")
ENVIRONMENTAL_OUTPUT_PINS = frozenset(("v16", "v17"))

INPUT_LIMITS = {
    "temperature_c": (5.0, 55.0),
    "relative_humidity_pct": (1.0, 100.0),
    "mq2_raw_adc": (0.0, 4095.0),
    "weight_g": (0.0, 10000.0),
    "feed_inventory_g": (0.0, 1000000.0),
    "mortality_count": (0.0, 100000.0),
    "age_days": (0.0, 100.0),
    "initial_population": (1.0, 100000.0),
}

OUTPUT_LIMITS = {
    "v10": (0.0, 10000.0),
    "v11": (0.0, 100000000.0),
    "v13": (0.0, 10000.0),
    "v14": (0.0, 1000.0),
    "v15": (0.0, 100000.0),
    "v16": (0.0, 200.0),
    "v17": (0.0, 60.0),
    "v21": (0.0, 100000000.0),
    "v24": (0.0, 100000.0),
    "v25": (-100000000.0, 100000000.0),
}

INPUT_UNITS = {
    "temperature_c": "degC",
    "relative_humidity_pct": "%",
    "mq2_raw_adc": "ADC count",
    "weight_g": "g",
    "feed_inventory_g": "g",
    "mortality_count": "bird",
    "age_days": "day",
    "initial_population": "bird",
}

OUTPUT_UNITS = {
    "representative_weight_g": "g",
    "daily_feed_disappearance_g": "g/flock/day",
    "actual_adg_g_per_day": "g/day",
    "actual_cumulative_fcr": "dimensionless",
    "performance_index": "dimensionless",
    "thi": "index",
    "temperature_forecast_c": "degC",
    "daily_feed_requirement_g": "g/flock/day",
    "feed_fulfillment_pct": "%",
    "feed_requirement_remaining_g": "g",
}

OBSERVATION_COLUMNS = (
    "record_id",
    "source",
    "execution_mode",
    "execution_status",
    "measurement_timestamp",
    "processing_timestamp",
    "timestamp_basis",
    "inputs_json",
    "outputs_json",
    "units_json",
    "configuration_json",
    "validity_json",
    "publication_status",
)

DAILY_COLUMNS = (
    "date",
    "source",
    "execution_mode",
    "daily_feed_disappearance_g",
    "validity_status",
    "processing_timestamp",
)


class AnalyticsError(RuntimeError):
    """A safe-to-report Cloud Analytics execution error."""


class BlynkAPIError(AnalyticsError):
    """A sanitized Blynk API failure with no authenticated URL in its message."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


_HTTP_OPENER = build_opener(_NoRedirect)


def urlopen(request, timeout):
    return _HTTP_OPENER.open(request, timeout=timeout)


def parse_timestamp(value):
    """Parse only timezone-aware timestamps; naive historical values are rejected."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _finite_number(value):
    if value is None or isinstance(value, bool) or str(value).strip() == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def validate_value(name, value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, "MISSING"
    number = _finite_number(value)
    if number is None:
        return None, "INVALID"
    low, high = INPUT_LIMITS[name]
    if not low <= number <= high:
        return None, "INVALID"
    if name in ("mortality_count", "initial_population", "age_days") and not number.is_integer():
        return None, "INVALID"
    if name == "weight_g" and number <= 0:
        return None, "INVALID"
    return number, "VALID"


def validate_freshness(timestamp, now, max_age=FORECAST_MAX_AGE):
    parsed = parse_timestamp(timestamp)
    current = parse_timestamp(now) if not isinstance(now, datetime) else parse_timestamp(now)
    if parsed is None or current is None:
        return "MISSING"
    if parsed > current or current - parsed > max_age:
        return "STALE"
    return "VALID"


def calculate_thi(temperature_c, relative_humidity_pct):
    temperature, t_status = validate_value("temperature_c", temperature_c)
    humidity, rh_status = validate_value("relative_humidity_pct", relative_humidity_pct)
    if t_status != "VALID" or rh_status != "VALID":
        return None
    result = (
        0.8 * temperature
        + (humidity / 100.0) * (temperature - 14.4)
        + 46.4
    )
    return round(result, 2) if math.isfinite(result) else None


def predict_temperature(samples, now=None):
    """Fit a linear trend to recent, aware, valid temperatures and project +30 min."""
    current = parse_timestamp(now or datetime.now(UTC))
    if current is None:
        return None, "INVALID"

    observations = {}
    saw_older_valid_sample = False
    for sample in samples:
        timestamp = parse_timestamp(sample.get("timestamp"))
        if timestamp is None:
            continue
        if timestamp > current:
            continue
        value, status = validate_value("temperature_c", sample.get("temperature_c"))
        if current - timestamp > FORECAST_WINDOW:
            if status == "VALID":
                saw_older_valid_sample = True
            continue
        observation = (
            ("VALID", value)
            if status == "VALID"
            else ("INVALID", repr(sample.get("temperature_c")))
        )
        observations.setdefault(timestamp, set()).add(observation)

    if any(len(values) > 1 for values in observations.values()):
        return None, "INVALID"
    unique = {}
    for timestamp, values in observations.items():
        if len(values) == 1:
            status, value = next(iter(values))
            if status == "VALID":
                unique[timestamp] = value

    rows = sorted(unique.items())[-FORECAST_MAX_OBSERVATIONS:]
    if len(rows) < FORECAST_MIN_OBSERVATIONS:
        return None, "STALE" if saw_older_valid_sample and not rows else "INSUFFICIENT DATA"
    if current - rows[-1][0] > FORECAST_MAX_AGE:
        return None, "STALE"
    if rows[-1][0] - rows[0][0] < FORECAST_MIN_SPAN:
        return None, "INSUFFICIENT DATA"

    origin = rows[0][0]
    xs = [(timestamp - origin).total_seconds() / 60.0 for timestamp, _ in rows]
    ys = [value for _, value in rows]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    if denominator <= 0:
        return None, "INSUFFICIENT DATA"
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denominator
    projected_x = xs[-1] + FORECAST_HORIZON.total_seconds() / 60.0
    prediction = mean_y + slope * (projected_x - mean_x)
    if not math.isfinite(prediction) or not 0 <= prediction <= 60:
        return None, "INVALID"
    return round(prediction, 2), "VALID"


def calculate_daily_requirement(
    target_per_bird_g,
    target_source,
    population,
    mortality,
    age_days=None,
    target_age_days=None,
):
    per_bird = _finite_number(target_per_bird_g)
    source = str(target_source or "").strip()
    age, age_status = validate_value("age_days", age_days)
    target_age, target_age_status = validate_value("age_days", target_age_days)
    pop, pop_status = validate_value("initial_population", population)
    dead, dead_status = validate_value("mortality_count", mortality)
    if per_bird is None or per_bird <= 0 or not source:
        return None, "INSUFFICIENT DATA"
    if (
        age_status != "VALID"
        or target_age_status != "VALID"
        or age != target_age
    ):
        return None, "INSUFFICIENT DATA"
    if pop_status != "VALID" or dead_status != "VALID":
        return None, "MISSING"
    if dead > pop:
        return None, "INVALID"
    alive = int(pop - dead)
    if alive <= 0:
        return None, "INVALID"
    result = per_bird * alive
    return (result, "VALID") if math.isfinite(result) and result > 0 else (None, "INVALID")


def calculate_fulfillment(consumption_g, target_g):
    consumption = _finite_number(consumption_g)
    target = _finite_number(target_g)
    if consumption is None or target is None:
        return None, None, "INSUFFICIENT DATA"
    if consumption < 0 or target <= 0:
        return None, None, "INVALID"
    fulfillment = 100.0 * consumption / target
    remaining = target - consumption
    if not math.isfinite(fulfillment) or not math.isfinite(remaining):
        return None, None, "INVALID"
    return round(fulfillment, 2), round(remaining, 2), "VALID"


def calculate_adg(start_weight_g, end_weight_g, elapsed_days):
    start = _finite_number(start_weight_g)
    end = _finite_number(end_weight_g)
    days = _finite_number(elapsed_days)
    if start is None or end is None or days is None:
        return None
    if start <= 0 or end <= 0 or days <= 0 or end < start:
        return None
    result = (end - start) / days
    return round(result, 3) if math.isfinite(result) else None


def calculate_cumulative_fcr(feed_disappearance_g, cumulative_flock_gain_g):
    feed = _finite_number(feed_disappearance_g)
    gain = _finite_number(cumulative_flock_gain_g)
    if feed is None or gain is None or feed <= 0 or gain <= 0:
        return None
    result = feed / gain
    return round(result, 4) if math.isfinite(result) and result > 0 else None


def calculate_performance_index(survival_pct, average_weight_g, age_days, cumulative_fcr):
    survival = _finite_number(survival_pct)
    weight = _finite_number(average_weight_g)
    age = _finite_number(age_days)
    fcr = _finite_number(cumulative_fcr)
    if None in (survival, weight, age, fcr):
        return None
    if not 0 <= survival <= 100 or weight <= 0 or age <= 0 or fcr <= 0:
        return None
    result = survival * (weight / 1000.0) * 100.0 / (age * fcr)
    return round(result, 3) if math.isfinite(result) and result >= 0 else None


def evaluate_temperature_forecast_history(rows):
    """Score only verified actual measurements at the configured forecast horizon."""
    measurement_observations = {}
    forecast_observations = {}
    for row in rows:
        if (
            row.get("source") != "actual"
            or row.get("execution_mode") != "live"
            or row.get("timestamp_basis") != "source_measurement"
        ):
            continue
        timestamp = parse_timestamp(row.get("measurement_timestamp"))
        if timestamp is None:
            continue
        try:
            inputs = json.loads(row.get("inputs_json", "{}"))
            outputs = json.loads(row.get("outputs_json", "{}"))
            validity = json.loads(row.get("validity_json", "{}"))
        except (TypeError, ValueError):
            continue
        if not all(isinstance(item, dict) for item in (inputs, outputs, validity)):
            continue
        if validity.get("measurement_timestamp") != "VALID":
            continue
        temperature, temperature_status = validate_value(
            "temperature_c", inputs.get("temperature_c")
        )
        if temperature_status == "VALID" and validity.get("temperature_c") == "VALID":
            measurement = ("VALID", temperature)
        else:
            measurement = ("INVALID", repr(inputs.get("temperature_c")))
        measurement_observations.setdefault(timestamp, set()).add(measurement)
        forecast = _finite_number(outputs.get("v17"))
        if (
            forecast is not None
            and 0 <= forecast <= 60
            and validity.get("temperature_forecast") == "VALID"
        ):
            forecast_observations.setdefault(timestamp, set()).add(
                ("VALID", forecast)
            )
        elif outputs.get("v17") is not None:
            forecast_observations.setdefault(timestamp, set()).add(
                ("INVALID", repr(outputs.get("v17")))
            )

    measurements = {}
    for timestamp, observations in measurement_observations.items():
        if len(observations) == 1:
            status, value = next(iter(observations))
            if status == "VALID":
                measurements[timestamp] = value
    forecasts = {}
    for timestamp, observations in forecast_observations.items():
        if len(observations) == 1:
            status, value = next(iter(observations))
            if status == "VALID":
                forecasts[timestamp] = value

    used_measurements = set()
    errors = []
    for issued_at, forecast in sorted(forecasts.items()):
        target_time = issued_at + FORECAST_EVALUATION_HORIZON
        candidates = [
            timestamp
            for timestamp in measurements
            if timestamp not in used_measurements
            and abs(timestamp - target_time) <= FORECAST_EVALUATION_TOLERANCE
        ]
        if not candidates:
            continue
        actual_time = min(
            candidates, key=lambda value: (abs(value - target_time), value)
        )
        used_measurements.add(actual_time)
        errors.append(abs(forecast - measurements[actual_time]))

    result = {
        "status": "INSUFFICIENT DATA",
        "paired_observations": len(errors),
        "required_observations": FORECAST_EVALUATION_MIN_PAIRS,
        "horizon_minutes": FORECAST_EVALUATION_HORIZON.total_seconds() / 60,
        "timestamp_tolerance_minutes": FORECAST_EVALUATION_TOLERANCE.total_seconds() / 60,
        "mae_c": None,
        "target_mae_c": FORECAST_EVALUATION_MAX_MAE_C,
    }
    if len(errors) >= FORECAST_EVALUATION_MIN_PAIRS:
        mae = sum(errors) / len(errors)
        result["mae_c"] = round(mae, 3)
        result["status"] = (
            "PASS" if mae <= FORECAST_EVALUATION_MAX_MAE_C else "FAIL"
        )
    return result


def build_shadow_early_warning(inputs, outputs, validity):
    """Report temperature trend only; this is not a calibrated risk alert."""
    temperature, temperature_status = validate_value(
        "temperature_c", inputs.get("temperature_c")
    )
    forecast = _finite_number(outputs.get("v17"))
    if (
        temperature_status != "VALID"
        or forecast is None
        or not 0 <= forecast <= 60
        or validity.get("temperature_forecast") != "VALID"
    ):
        return {
            "mode": "SHADOW ONLY",
            "status": "INSUFFICIENT DATA",
            "temperature_change_c": None,
            "risk_threshold": "NOT CONFIGURED",
            "publication": "NOT PUBLISHED",
        }
    change = round(forecast - temperature, 2)
    trend = "RISING" if change > 0 else "FALLING" if change < 0 else "STABLE"
    return {
        "mode": "SHADOW ONLY",
        "status": f"{trend} TEMPERATURE TREND",
        "temperature_change_c": change,
        "risk_threshold": "NOT CONFIGURED",
        "publication": "NOT PUBLISHED",
    }


def _safe_host(value):
    base = (value or "https://blynk.cloud").strip()
    if "://" not in base:
        base = "https://" + base
    try:
        parsed = urlsplit(base)
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        raise AnalyticsError("BLYNK_BASE_URL is invalid") from None
    if (
        parsed.scheme.lower() != "https"
        or not (hostname == "blynk.cloud" or hostname.endswith(".blynk.cloud"))
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or port not in (None, 443)
    ):
        raise AnalyticsError("BLYNK_BASE_URL must be an HTTPS Blynk Cloud host")
    return urlunsplit(("https", parsed.netloc, "", "", "")).rstrip("/")


class BlynkClient:
    """Minimal allow-listed client; exceptions never include authenticated URLs."""

    def __init__(self, token=None, base_url=None, timeout=15, retries=2, sleeper=time.sleep):
        self.token = token if token is not None else os.environ.get("BLYNK_TOKEN")
        if not self.token or not self.token.strip():
            raise BlynkAPIError("BLYNK_TOKEN is required")
        self.base_url = _safe_host(
            base_url if base_url is not None else os.environ.get("BLYNK_BASE_URL")
        )
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self._sleep = sleeper

    def _request(self, endpoint, params=None):
        if endpoint not in ("get", "update", "isHardwareConnected"):
            raise ValueError("Unsupported Blynk endpoint")
        query = {"token": self.token}
        query.update(params or {})
        url = f"{self.base_url}/external/api/{endpoint}?{urlencode(query)}"
        request = Request(url, headers={"Accept": "application/json"})
        for attempt in range(self.retries + 1):
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    body = response.read().decode("utf-8").strip()
                    status = getattr(response, "status", 200)
                if 200 <= status < 300:
                    return body
                retryable = status == 429 or status >= 500
                if not retryable or attempt == self.retries:
                    raise BlynkAPIError(f"Blynk {endpoint} returned HTTP {status}")
            except HTTPError as exc:
                code = exc.code
                if code != 429 and not 500 <= code < 600 or attempt == self.retries:
                    raise BlynkAPIError(f"Blynk {endpoint} returned HTTP {code}") from None
            except (URLError, TimeoutError, OSError):
                if attempt == self.retries:
                    raise BlynkAPIError(f"Blynk {endpoint} request failed") from None
            self._sleep(min(4.0, 0.5 * (2**attempt) + random.uniform(0, 0.2)))
        raise BlynkAPIError(f"Blynk {endpoint} request failed")

    def is_hardware_connected(self):
        response = self._request("isHardwareConnected").strip().lower()
        if response == "true":
            return True
        if response == "false":
            return False
        raise BlynkAPIError("Blynk returned invalid device status")

    def read_input(self, name):
        if name not in INPUT_PINS:
            raise ValueError("Unsupported analytics input pin")
        raw = self._request("get", {INPUT_PINS[name]: ""})
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            value = raw.strip()
        if isinstance(value, list):
            if len(value) != 1:
                raise ValueError("Blynk returned an unexpected input response")
            value = value[0]
        if isinstance(value, (dict, bool)):
            raise ValueError("Blynk returned an invalid input response")
        return value

    def update_output(self, pin, value):
        if pin not in OUTPUT_LIMITS:
            raise ValueError("Cloud Analytics may only write assigned analytics outputs")
        number = _finite_number(value)
        low, high = OUTPUT_LIMITS[pin]
        if number is None or not low <= number <= high:
            raise ValueError(f"{pin} output is invalid or outside its allowed range")
        self._request("update", {pin: str(number)})

    def read_output(self, pin):
        if pin not in OUTPUT_LIMITS:
            raise ValueError("Cloud Analytics may only verify assigned analytics outputs")
        raw = self._request("get", {pin: ""})
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            value = raw.strip()
        if isinstance(value, list):
            if len(value) != 1:
                raise ValueError("Blynk returned an unexpected output response")
            value = value[0]
        number = _finite_number(value)
        low, high = OUTPUT_LIMITS[pin]
        if number is None or not low <= number <= high:
            raise ValueError(f"Blynk returned an invalid {pin} output value")
        return number


def validate_snapshot(raw_values):
    values = {}
    statuses = {}
    for name in INPUT_PINS:
        value, status = validate_value(name, raw_values.get(name))
        values[name] = value
        statuses[name] = status
    population = values["initial_population"]
    mortality = values["mortality_count"]
    if (
        statuses["initial_population"] == "VALID"
        and statuses["mortality_count"] == "VALID"
        and mortality > population
    ):
        values["initial_population"] = None
        values["mortality_count"] = None
        statuses["initial_population"] = "INVALID"
        statuses["mortality_count"] = "INVALID"
    return values, statuses


def _record_id(source, mode, processing_timestamp, values, validity, configuration):
    material = json.dumps(
        {
            "source": source,
            "mode": mode,
            "processing_timestamp": processing_timestamp,
            "values": values,
            "validity": validity,
            "configuration": configuration,
        },
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class HistoryStore:
    """Source-isolated CSV/JSON history with atomic state replacement."""

    def __init__(self, root, source, mode):
        self.directory = Path(root) / source
        self.mode = mode
        self.observations = self.directory / "observations.csv"
        self.daily = self.directory / "daily_summary.csv"
        self.state_path = self.directory / "state.json"
        self.latest_run_path = self.directory / "latest_run.json"

    def load_state(self):
        if not self.state_path.exists():
            return {
                "daily_date": None,
                "last_feed_inventory_g": None,
                "daily_disappearance_g": None,
                "cumulative_disappearance_g": None,
                "daily_coverage_complete": True,
                "cumulative_coverage_complete": False,
                "last_feed_observation_timestamp": None,
                "performance_baseline": None,
                "performance_last": None,
                "performance_cycle_start_confirmed": False,
            }
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AnalyticsError("Analytics state JSON is invalid") from exc
        if not isinstance(state, dict):
            raise AnalyticsError("Analytics state must be a JSON object")
        return state

    def save_state(self, state):
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.directory, delete=False
            ) as output:
                temporary = Path(output.name)
                json.dump(state, output, ensure_ascii=False, indent=2, allow_nan=False)
                output.write("\n")
            os.replace(temporary, self.state_path)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def save_latest_run(self, record):
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.directory, delete=False
            ) as output:
                temporary = Path(output.name)
                json.dump(record, output, ensure_ascii=False, indent=2, allow_nan=False)
                output.write("\n")
            os.replace(temporary, self.latest_run_path)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    @staticmethod
    def _read_csv(path, columns):
        if not path.exists():
            return []
        with path.open(newline="", encoding="utf-8") as source:
            reader = csv.DictReader(source)
            if tuple(reader.fieldnames or ()) != tuple(columns):
                raise AnalyticsError(f"History schema mismatch: {path.name}")
            return list(reader)

    @staticmethod
    def _append_csv(path, columns, row):
        path.parent.mkdir(parents=True, exist_ok=True)
        exists = path.exists() and path.stat().st_size > 0
        if exists:
            with path.open(newline="", encoding="utf-8") as source:
                if tuple(next(csv.reader(source), ())) != tuple(columns):
                    raise AnalyticsError(f"History schema mismatch: {path.name}")
        with path.open("a", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=columns, extrasaction="raise")
            if not exists:
                writer.writeheader()
            writer.writerow({name: row.get(name, "") for name in columns})

    def has_record(self, record_id):
        return any(
            row.get("record_id") == record_id
            for row in self._read_csv(self.observations, OBSERVATION_COLUMNS)
        )

    def append_observation(self, record):
        if self.has_record(record["record_id"]):
            return False
        row = dict(record)
        for name in ("inputs", "outputs", "units", "configuration", "validity"):
            row[f"{name}_json"] = json.dumps(
                row.pop(name), ensure_ascii=False, sort_keys=True, allow_nan=False
            )
        self._append_csv(self.observations, OBSERVATION_COLUMNS, row)
        return True

    def append_daily(self, row):
        key = (row["date"], row["source"], row["execution_mode"])
        if any(
            (item["date"], item["source"], item["execution_mode"]) == key
            for item in self._read_csv(self.daily, DAILY_COLUMNS)
        ):
            return False
        self._append_csv(self.daily, DAILY_COLUMNS, row)
        return True

    def temperature_samples(self, allow_processing_proxy):
        samples = []
        for row in self._read_csv(self.observations, OBSERVATION_COLUMNS):
            if row.get("validity_json") is None:
                continue
            try:
                validity = json.loads(row["validity_json"])
                values = json.loads(row["inputs_json"])
            except (KeyError, ValueError, TypeError):
                continue
            if validity.get("temperature_c") != "VALID":
                continue
            measurement = row.get("measurement_timestamp")
            if measurement:
                timestamp = measurement
            elif allow_processing_proxy and row.get("timestamp_basis") == "manual_confirmation_processing_proxy":
                timestamp = row.get("processing_timestamp")
            else:
                continue
            samples.append(
                {"timestamp": timestamp, "temperature_c": values.get("temperature_c")}
            )
        return samples


def _mark_feed_gap(state):
    state["feed_tracking_valid"] = False
    state["daily_coverage_complete"] = False
    state["cumulative_coverage_complete"] = False
    state["performance_baseline"] = None


def _feed_state_update(state, inventory, observed_at=None):
    state.setdefault("daily_coverage_complete", True)
    state.setdefault("cumulative_coverage_complete", False)

    def result(status):
        return {
            "status": status,
            "daily": state.get("daily_disappearance_g"),
            "cumulative": state.get("cumulative_disappearance_g"),
            "daily_coverage_complete": state["daily_coverage_complete"],
            "cumulative_coverage_complete": state["cumulative_coverage_complete"],
        }

    if inventory is None:
        _mark_feed_gap(state)
        return result("MISSING")
    inventory = _finite_number(inventory)
    if inventory is None or inventory < 0:
        _mark_feed_gap(state)
        return result("INVALID")

    timestamp = parse_timestamp(observed_at)
    if timestamp is None:
        _mark_feed_gap(state)
        return result("MISSING TIMESTAMP" if observed_at is None else "INVALID TIMESTAMP")

    previous_timestamp = parse_timestamp(state.get("last_feed_observation_timestamp"))
    if previous_timestamp is not None and timestamp <= previous_timestamp:
        if timestamp == previous_timestamp:
            last_observed = _finite_number(
                state.get("last_feed_observed_inventory_g")
            )
            if last_observed == inventory:
                return result("DUPLICATE")
            _mark_feed_gap(state)
            return result("CONFLICTING TIMESTAMP")
        _mark_feed_gap(state)
        return result("OUT OF ORDER")

    raw_baseline = state.get("last_feed_inventory_g")
    baseline = _finite_number(raw_baseline)
    if raw_baseline is not None and baseline is None:
        _mark_feed_gap(state)
        return result("INVALID")
    if baseline is None or not state.get("feed_tracking_valid", False):
        state["last_feed_inventory_g"] = inventory
        state["last_feed_observed_inventory_g"] = inventory
        state["last_feed_observation_timestamp"] = timestamp.isoformat()
        state["feed_tracking_valid"] = True
        return result("INSUFFICIENT DATA")
    if previous_timestamp is None:
        _mark_feed_gap(state)
        state["last_feed_inventory_g"] = inventory
        state["last_feed_observation_timestamp"] = timestamp.isoformat()
        state["feed_tracking_valid"] = True
        return result("INSUFFICIENT DATA")

    elapsed = timestamp - previous_timestamp
    previous_day = previous_timestamp.astimezone(TZ_JAKARTA).date()
    current_day = timestamp.astimezone(TZ_JAKARTA).date()
    if elapsed > FEED_MAX_INTERVAL or previous_day != current_day:
        _mark_feed_gap(state)
        state["last_feed_inventory_g"] = inventory
        state["last_feed_observed_inventory_g"] = inventory
        state["last_feed_observation_timestamp"] = timestamp.isoformat()
        state["feed_tracking_valid"] = True
        return result("INSUFFICIENT DATA")

    delta = baseline - inventory
    if delta < -FEED_NOISE_G:
        _mark_feed_gap(state)
        state["last_feed_inventory_g"] = inventory
        state["last_feed_observed_inventory_g"] = inventory
        state["last_feed_observation_timestamp"] = timestamp.isoformat()
        state["feed_tracking_valid"] = True
        refill = result("INSUFFICIENT DATA")
        refill["refill_detected"] = True
        return refill
    if -FEED_NOISE_G <= delta < FEED_NOISE_G:
        state["last_feed_observed_inventory_g"] = inventory
        state["last_feed_observation_timestamp"] = timestamp.isoformat()
        return result("INSUFFICIENT DATA")
    if delta > FEED_MAX_DELTA_G:
        _mark_feed_gap(state)
        state["last_feed_inventory_g"] = inventory
        state["last_feed_observed_inventory_g"] = inventory
        state["last_feed_observation_timestamp"] = timestamp.isoformat()
        state["feed_tracking_valid"] = True
        return result("INVALID")
    daily = state.get("daily_disappearance_g")
    cumulative = state.get("cumulative_disappearance_g")
    state["daily_disappearance_g"] = (0.0 if daily is None else float(daily)) + delta
    state["cumulative_disappearance_g"] = (
        0.0 if cumulative is None else float(cumulative)
    ) + delta
    state["last_feed_inventory_g"] = inventory
    state["last_feed_observed_inventory_g"] = inventory
    state["last_feed_observation_timestamp"] = timestamp.isoformat()
    return result("VALID")


def _roll_daily_state(store, state, today, source, mode, processing_timestamp):
    prior = state.get("daily_date")
    if prior is None:
        state["daily_date"] = today.isoformat()
        return
    try:
        prior_date = date.fromisoformat(prior)
    except (TypeError, ValueError):
        raise AnalyticsError("Analytics daily state date is invalid") from None
    if today <= prior_date:
        return
    first = True
    current = prior_date
    while current < today:
        store.append_daily(
            {
                "date": current.isoformat(),
                "source": source,
                "execution_mode": mode,
                "daily_feed_disappearance_g": (
                    state.get("daily_disappearance_g") if first else ""
                ),
                "validity_status": (
                    "VALID"
                    if first
                    and state.get("daily_disappearance_g") is not None
                    and state.get("daily_coverage_complete", False)
                    else (
                        "INCOMPLETE COVERAGE"
                        if first and state.get("daily_disappearance_g") is not None
                        else "INSUFFICIENT DATA"
                    )
                ),
                "processing_timestamp": processing_timestamp,
            }
        )
        first = False
        current += timedelta(days=1)
    state["daily_date"] = today.isoformat()
    state["daily_disappearance_g"] = None
    state["daily_coverage_complete"] = True


def _performance_outputs(
    values,
    state,
    representative_weight,
    effective_timestamp,
    cumulative_feed,
    feed_interval_valid,
):
    outputs = {}
    population = values["initial_population"]
    mortality = values["mortality_count"]
    age = values["age_days"]
    if (
        representative_weight is None
        or population is None
        or mortality is None
        or age is None
    ):
        return outputs, "INSUFFICIENT DATA"
    alive = int(population - mortality)
    if alive <= 0:
        return outputs, "INVALID"

    now_text = effective_timestamp.isoformat()
    previous = state.get("performance_last")
    if previous is None:
        state["performance_last"] = {
            "weight_g": representative_weight,
            "live_birds": alive,
            "age_days": int(age),
            "timestamp": now_text,
        }
        return outputs, "INSUFFICIENT DATA"

    previous_time = parse_timestamp(previous.get("timestamp"))
    if previous_time is None:
        state["performance_last"] = None
        return outputs, "INVALID"

    elapsed_days = (effective_timestamp - previous_time).total_seconds() / 86400.0
    if (
        int(population) < int(previous.get("initial_population", population))
        or alive > int(previous["live_birds"])
        or int(age) < int(previous.get("age_days", age))
    ):
        return outputs, "INVALID"
    adg = calculate_adg(previous.get("weight_g"), representative_weight, elapsed_days)
    if adg is None:
        return outputs, "INVALID"
    outputs["actual_adg_g_per_day"] = adg
    interval_gain = representative_weight - float(previous["weight_g"])
    state["performance_last"] = {
        "weight_g": representative_weight,
        "live_birds": alive,
        "initial_population": int(population),
        "age_days": int(age),
        "timestamp": now_text,
    }
    if interval_gain == 0:
        return outputs, "NO POSITIVE WEIGHT GAIN"

    if not feed_interval_valid or cumulative_feed is None:
        return outputs, "VALID"

    baseline = state.get("performance_baseline")
    if baseline is None:
        state["performance_baseline"] = {
            "weight_g": representative_weight,
            "live_birds": alive,
            "initial_population": int(population),
            "cumulative_feed_g": cumulative_feed,
            "cumulative_flock_gain_g": 0.0,
            "age_days": int(age),
            "timestamp": now_text,
        }
        return outputs, "VALID"

    if int(population) != int(baseline["initial_population"]):
        return outputs, "INVALID"
    interval_gain = representative_weight - float(baseline["weight_g"])
    if interval_gain < 0:
        return outputs, "INVALID"
    live_avg = (int(baseline["live_birds"]) + alive) / 2.0
    baseline["cumulative_flock_gain_g"] = (
        float(baseline["cumulative_flock_gain_g"]) + interval_gain * live_avg
    )
    baseline["weight_g"] = representative_weight
    baseline["live_birds"] = alive
    feed_from_baseline = cumulative_feed - float(baseline["cumulative_feed_g"])
    if feed_from_baseline < 0:
        return outputs, "INVALID"
    baseline["cumulative_feed_g"] = cumulative_feed
    baseline["cumulative_feed_since_fcr_g"] = (
        float(baseline.get("cumulative_feed_since_fcr_g", 0.0))
        + feed_from_baseline
    )
    fcr = calculate_cumulative_fcr(
        baseline["cumulative_feed_since_fcr_g"],
        baseline["cumulative_flock_gain_g"],
    )
    if fcr is None:
        return outputs, "VALID"
    outputs["actual_cumulative_fcr"] = fcr
    if (
        baseline.get("age_days") != 0
        or not state.get("performance_cycle_start_confirmed", False)
        or not state.get("cumulative_coverage_complete", False)
    ):
        return outputs, "VALID"
    survival_pct = 100.0 * alive / int(baseline["initial_population"])
    pi = calculate_performance_index(
        survival_pct, representative_weight, age, fcr
    )
    if pi is not None:
        outputs["performance_index"] = pi
    return outputs, "VALID"


def _output_value(name, value):
    pin = OUTPUT_PINS[name]
    number = _finite_number(value)
    if number is None:
        return None
    low, high = OUTPUT_LIMITS[pin]
    if not low <= number <= high:
        return None
    return number


def process_snapshot(
    raw_values,
    *,
    mode,
    store,
    processing_timestamp=None,
    target_per_bird_g=None,
    target_age_days=None,
    target_source=None,
    weight_contract_id=None,
    confirm_representative_weight=False,
    confirm_freshness=False,
    measurement_timestamp=None,
):
    """Validate independent channels, update isolated history, and return allowed outputs."""
    now = parse_timestamp(processing_timestamp or datetime.now(UTC))
    if now is None:
        raise AnalyticsError("Processing timestamp must be timezone-aware")
    processing_text = now.isoformat()
    source = {
        "dry-run": "dry_run",
        "integration-test": "prototype",
        "live": "actual",
    }.get(mode)
    if source is None:
        raise AnalyticsError("Unsupported execution mode")
    if mode == "live":
        raise AnalyticsError("Live Cloud Analytics is blocked pending source timestamps.")
    if mode == "integration-test" and not confirm_freshness:
        raise AnalyticsError("Prototype mode requires manual freshness confirmation.")
    measurement = parse_timestamp(measurement_timestamp)
    if measurement_timestamp is None or measurement_timestamp == "":
        measurement_status = "MISSING"
    elif measurement is None:
        measurement_status = "INVALID"
    else:
        measurement_status = validate_freshness(measurement, now)
    if measurement is not None and measurement_status != "VALID":
        measurement = None
    if measurement is not None:
        timestamp_basis = "source_measurement"
    elif (
        mode == "integration-test"
        and confirm_freshness
        and measurement_status == "MISSING"
    ):
        timestamp_basis = "manual_confirmation_processing_proxy"
    elif mode == "dry-run":
        timestamp_basis = "synthetic_fixture"
    else:
        timestamp_basis = "unavailable"
    effective_timestamp = measurement or (
        now
        if mode == "dry-run"
        or (
            mode == "integration-test"
            and confirm_freshness
            and measurement_status == "MISSING"
        )
        else None
    )

    values, validity = validate_snapshot(raw_values)
    provided_statuses = raw_values.get("input_statuses") or {}
    for name, status in provided_statuses.items():
        if name in validity and validity[name] == "MISSING" and status in (
            "MISSING",
            "INVALID",
            "STALE",
        ):
            validity[name] = status
    validity["device_connection"] = raw_values.get(
        "device_connection_status", "VALID"
    )
    for name, timestamp in (raw_values.get("source_timestamps") or {}).items():
        if name in validity and validity[name] == "VALID":
            freshness = validate_freshness(timestamp, now)
            if freshness != "VALID":
                values[name] = None
                validity[name] = freshness
    if measurement_status in ("STALE", "INVALID"):
        for name in validity:
            if validity[name] == "VALID":
                validity[name] = measurement_status
                values[name] = None
    validity["measurement_timestamp"] = measurement_status

    configuration = {
        "feed_target_g_per_bird": _finite_number(target_per_bird_g),
        "feed_target_age_days": _finite_number(target_age_days),
        "feed_target_source": str(target_source or "").strip() or None,
        "weight_sampling_contract_id": weight_contract_id,
        "representative_weight_confirmed": bool(confirm_representative_weight),
        "freshness_confirmation": bool(confirm_freshness),
    }
    record_id = _record_id(
        source, mode, processing_text, values, validity, configuration
    )
    state = store.load_state()
    existing_record = store.has_record(record_id)
    state_timestamp = parse_timestamp(state.get("state_updated_at"))
    if existing_record and state_timestamp is not None and state_timestamp >= now:
        record = {
            "record_id": record_id,
            "source": source,
            "execution_mode": mode,
            "execution_status": (
                "SIMULATION / DEMO" if mode == "dry-run" else "PROTOTYPE / TEST"
            ),
            "measurement_timestamp": measurement.isoformat() if measurement else None,
            "processing_timestamp": processing_text,
            "timestamp_basis": timestamp_basis,
            "inputs": values,
            "outputs": {},
            "units": {},
            "configuration": configuration,
            "validity": {**validity, "execution": "VALID"},
            "publication_status": "DUPLICATE NOT PUBLISHED",
        }
        return record, {}, state, True

    today = (measurement or now).astimezone(TZ_JAKARTA).date()
    _roll_daily_state(store, state, today, source, mode, processing_text)

    outputs = {}
    thi = calculate_thi(values["temperature_c"], values["relative_humidity_pct"])
    if thi is not None:
        outputs["thi"] = thi
        validity["thi"] = "VALID"
    else:
        validity["thi"] = "INSUFFICIENT DATA"

    feed_result = _feed_state_update(
        state, values["feed_inventory_g"], effective_timestamp
    )
    validity["daily_feed_disappearance"] = feed_result["status"]
    if (
        feed_result["status"] == "VALID"
        and feed_result["daily"] is not None
        and feed_result["daily_coverage_complete"]
    ):
        outputs["daily_feed_disappearance_g"] = feed_result["daily"]
        validity["daily_feed_disappearance"] = "VALID"
    elif feed_result["daily"] is not None and not feed_result["daily_coverage_complete"]:
        validity["daily_feed_disappearance"] = "INSUFFICIENT DATA"

    requirement, requirement_status = calculate_daily_requirement(
        target_per_bird_g,
        target_source,
        values["initial_population"],
        values["mortality_count"],
        values["age_days"],
        target_age_days,
    )
    if requirement is not None:
        outputs["daily_feed_requirement_g"] = requirement
        validity["daily_feed_requirement"] = "VALID"
        fulfillment, remaining, fulfillment_status = calculate_fulfillment(
            outputs.get("daily_feed_disappearance_g"), requirement
        )
        if fulfillment is not None:
            outputs["feed_fulfillment_pct"] = fulfillment
            outputs["feed_requirement_remaining_g"] = remaining
        validity["feed_fulfillment"] = fulfillment_status
    else:
        validity["daily_feed_requirement"] = requirement_status

    weight_contract_ok = (
        weight_contract_id == WEIGHT_SAMPLING_CONTRACT_ID
        and confirm_representative_weight
        and validity["weight_g"] == "VALID"
    )
    representative_weight = values["weight_g"] if weight_contract_ok else None
    validity["representative_weight"] = (
        "VALID" if weight_contract_ok else "INSUFFICIENT DATA"
    )
    if representative_weight is not None:
        outputs["representative_weight_g"] = representative_weight

    performance_status = "INSUFFICIENT DATA"
    if weight_contract_ok and effective_timestamp is not None:
        performance, performance_status = _performance_outputs(
            values,
            state,
            representative_weight,
            effective_timestamp,
            state.get("cumulative_disappearance_g"),
            feed_result["status"] == "VALID"
            and not feed_result.get("refill_detected", False)
            and feed_result["daily"] is not None,
        )
        outputs.update(performance)
    validity["performance"] = performance_status
    validity["actual_adg_g_per_day"] = (
        "VALID"
        if "actual_adg_g_per_day" in outputs
        else performance_status
    )
    validity["actual_cumulative_fcr"] = (
        "VALID"
        if "actual_cumulative_fcr" in outputs
        else (
            "INSUFFICIENT DATA"
            if performance_status == "VALID"
            else performance_status
        )
    )
    validity["performance_index"] = (
        "VALID"
        if "performance_index" in outputs
        else (
            "INSUFFICIENT DATA"
            if performance_status == "VALID"
            else performance_status
        )
    )

    forecast_status = "INSUFFICIENT DATA"
    if effective_timestamp is not None and validity["temperature_c"] == "VALID":
        samples = store.temperature_samples(
            allow_processing_proxy=mode == "integration-test" and confirm_freshness
        )
        samples.append(
            {
                "timestamp": effective_timestamp.isoformat(),
                "temperature_c": values["temperature_c"],
            }
        )
        forecast, forecast_status = predict_temperature(samples, effective_timestamp)
        if forecast is not None:
            outputs["temperature_forecast_c"] = forecast
    validity["temperature_forecast"] = forecast_status

    safe_outputs = {}
    for name, value in outputs.items():
        checked = _output_value(name, value)
        if checked is not None:
            safe_outputs[OUTPUT_PINS[name]] = checked
        else:
            validity[name] = "INVALID"

    publication_status = "NOT PUBLISHED" if mode == "dry-run" else "PENDING"
    record = {
        "record_id": record_id,
        "source": source,
        "execution_mode": mode,
        "execution_status": (
            "SIMULATION / DEMO" if mode == "dry-run" else "PROTOTYPE / TEST"
        ),
        "measurement_timestamp": measurement.isoformat() if measurement else None,
        "processing_timestamp": processing_text,
        "timestamp_basis": timestamp_basis,
        "inputs": values,
        "outputs": safe_outputs,
        "units": {
            **INPUT_UNITS,
            **{
                OUTPUT_PINS[name]: unit
                for name, unit in OUTPUT_UNITS.items()
                if OUTPUT_PINS[name] in safe_outputs
            },
        },
        "configuration": configuration,
        "validity": validity,
        "publication_status": publication_status,
    }

    state["state_updated_at"] = processing_text
    state["last_record_id"] = record_id
    return record, safe_outputs, state, False


def read_blynk_snapshot(client):
    """Read each assigned input independently; one failed pin does not discard others."""
    values = {}
    statuses = {}
    for name in INPUT_PINS:
        try:
            values[name] = client.read_input(name)
            statuses[name] = "READ"
        except BlynkAPIError:
            values[name] = None
            statuses[name] = "MISSING"
        except ValueError:
            values[name] = None
            statuses[name] = "INVALID"
    values["input_statuses"] = statuses
    return values, statuses


def read_blynk_environmental_snapshot(client):
    """Read only the two environmental channels used by THI and forecasting."""
    values = {}
    statuses = {}
    for name in ENVIRONMENTAL_INPUT_NAMES:
        try:
            values[name] = client.read_input(name)
            statuses[name] = "READ"
        except BlynkAPIError:
            values[name] = None
            statuses[name] = "MISSING"
        except ValueError:
            values[name] = None
            statuses[name] = "INVALID"
    return values, statuses


def publish_outputs(client, outputs):
    """Write only prevalidated analytics pins; V19 and all ML pins are excluded."""
    written = []
    try:
        for pin, value in outputs.items():
            if pin not in OUTPUT_LIMITS:
                raise ValueError("Cloud Analytics output pin is not allow-listed")
            client.update_output(pin, value)
            written.append(pin)
    except (BlynkAPIError, ValueError) as exc:
        return "PARTIAL UPDATE" if written else "API ERROR", written, str(exc)
    return "PUBLISHED", written, ""


def publish_environmental_outputs(client, outputs):
    """Write and read back only validated environmental analytics pins."""
    if not outputs or not set(outputs).issubset(ENVIRONMENTAL_OUTPUT_PINS):
        return "INVALID OUTPUT", [], "Only validated V16/V17 values may be published."
    written = []
    try:
        for pin in ("v16", "v17"):
            if pin not in outputs:
                continue
            value = _finite_number(outputs[pin])
            low, high = OUTPUT_LIMITS[pin]
            if value is None or not low <= value <= high:
                raise ValueError(f"{pin} output is invalid or outside its allowed range")
            client.update_output(pin, value)
            written.append(pin)
            readback = _finite_number(client.read_output(pin))
            if readback is None or not math.isclose(
                readback, value, rel_tol=0.0, abs_tol=0.005
            ):
                return "VERIFICATION FAILED", written, f"{pin} readback did not match."
    except (BlynkAPIError, ValueError) as exc:
        return "PARTIAL UPDATE" if written else "API ERROR", written, str(exc)
    return "PUBLISHED AND VERIFIED", written, ""


def _fixture_values():
    return {
        "temperature_c": 25.0,
        "relative_humidity_pct": 60.0,
        "mq2_raw_adc": 400.0,
        "weight_g": 750.0,
        "feed_inventory_g": 1000.0,
        "mortality_count": 0,
        "age_days": 21,
        "initial_population": 100,
    }


def load_configured_target():
    raw = os.environ.get("FEED_TARGET_G_PER_BIRD")
    source = os.environ.get("FEED_TARGET_SOURCE")
    age = os.environ.get("FEED_TARGET_AGE_DAYS")
    if raw is None or not raw.strip():
        return None, None, None
    return raw, source, age


def _store_for_mode(data_root, mode):
    source = {"dry-run": "dry_run", "integration-test": "prototype", "live": "actual"}[mode]
    return HistoryStore(data_root, source, mode)


def run_performance_offline_reference():
    """Run the existing Performance Analytics pipeline against its labelled fixtures."""
    import pandas as pd

    from performance import performance_analytics as performance

    root = Path(__file__).resolve().parent / "performance"
    reference_dir = root / "reference_data"
    test_dir = root / "test_data"
    performance.load_reference_data(
        reference_dir / "cobb500_performance_targets.csv"
    )
    weight_history = pd.read_csv(
        test_dir / "weight_history_simulation.csv", parse_dates=["timestamp"]
    )
    daily_feed = pd.read_csv(
        test_dir / "daily_feed_history_simulation.csv", parse_dates=["timestamp"]
    )
    cumulative_history = pd.read_csv(
        test_dir / "cumulative_feed_history_simulation.csv", parse_dates=["date"]
    )
    expected_day = "2026-12-06"
    expected_flock_id = "SIAIYAM-DEMO-001"
    daily_history = performance.validate_daily_history(
        daily_feed,
        expected_day=expected_day,
        expected_flock_id=expected_flock_id,
    )
    cumulative = performance.calculate_cumulative_feed(
        cumulative_history,
        expected_age=21,
        expected_flock_id=expected_flock_id,
        expected_source="SIMULATION",
        expected_population=10,
    )
    if cumulative["status"] != "VALID":
        raise AnalyticsError("Performance Analytics simulation history is invalid.")
    config = {
        "flock_id": expected_flock_id,
        "age_days": 21,
        "sex": "male",
        "initial_population": 10,
        "mortality": 0,
        "initial_weight_g": 42.0,
        "cumulative_feed_per_bird_g": cumulative["cumulative_feed_per_bird_g"],
        "cumulative_feed_status": cumulative["status"],
        "cumulative_feed_days": cumulative.get("days_processed"),
        "daily_history_complete": daily_history["daily_history_complete"],
        "source": "SIMULATION",
    }
    outputs, status = performance.run_cloud_analytics(
        config, weight_history, daily_feed
    )
    return {
        "execution_mode": "performance-offline",
        "source": "SIMULATION",
        "execution_status": "SIMULATION / DEMO",
        "publication_status": "NOT PUBLISHED",
        "outputs": outputs,
        "status": status,
    }


def _summarize(record, publication_status, error=""):
    return {
        "execution_mode": record["execution_mode"],
        "source": record["source"],
        "execution_status": (
            record["execution_status"]
        ),
        "publication_status": publication_status,
        "processing_timestamp": record["processing_timestamp"],
        "measurement_timestamp": record["measurement_timestamp"],
        "validity": record["validity"],
        "outputs": record["outputs"],
        "shadow_early_warning": build_shadow_early_warning(
            record["inputs"], record["outputs"], record["validity"]
        ),
        "error": error,
    }


def _execute_environmental_test(
    *,
    data_root,
    client_factory,
    now,
    confirm_freshness,
    authorize_publish,
):
    client = client_factory()
    store = HistoryStore(data_root, "environmental_test", "environmental-test")
    try:
        connected = client.is_hardware_connected()
    except BlynkAPIError:
        connected = False

    raw_values = {}
    read_statuses = {}
    if connected:
        raw_values, read_statuses = read_blynk_environmental_snapshot(client)
    values = {}
    validity = {}
    for name in ENVIRONMENTAL_INPUT_NAMES:
        value, status = validate_value(name, raw_values.get(name))
        if status == "MISSING" and read_statuses.get(name) in ("INVALID", "MISSING"):
            status = read_statuses[name]
        values[name] = value
        validity[name] = status
    validity["device_connection"] = "VALID" if connected else "MISSING"
    validity["measurement_timestamp"] = "MISSING"

    outputs = {}
    thi = calculate_thi(values["temperature_c"], values["relative_humidity_pct"])
    if thi is not None:
        outputs["v16"] = thi
        validity["thi"] = "VALID"
    else:
        validity["thi"] = "INSUFFICIENT DATA"

    forecast_status = "INSUFFICIENT DATA"
    if connected and validity["temperature_c"] == "VALID":
        samples = store.temperature_samples(allow_processing_proxy=True)
        samples.append(
            {
                "timestamp": now.isoformat(),
                "temperature_c": values["temperature_c"],
            }
        )
        forecast, forecast_status = predict_temperature(samples, now)
        if forecast is not None:
            outputs["v17"] = forecast
    validity["temperature_forecast"] = forecast_status

    configuration = {
        "freshness_confirmation": bool(confirm_freshness),
        "publication_authorization": bool(authorize_publish),
        "timestamp_basis": "manual_confirmation_processing_proxy",
        "source_timestamp_available": False,
    }
    processing_text = now.isoformat()
    record_id = _record_id(
        "environmental_test",
        "environmental-test",
        processing_text,
        values,
        validity,
        configuration,
    )
    existing = store.has_record(record_id)
    safe_outputs = {}
    for pin, value in outputs.items():
        number = _finite_number(value)
        low, high = OUTPUT_LIMITS[pin]
        if number is not None and low <= number <= high:
            safe_outputs[pin] = number
        else:
            validity["thi" if pin == "v16" else "temperature_forecast"] = "INVALID"

    error = ""
    if not connected:
        publication_status = "DEVICE OFFLINE / NO DATA"
    elif existing:
        publication_status = "DUPLICATE NOT PUBLISHED"
    elif safe_outputs:
        publication_status, _, error = publish_environmental_outputs(
            client, safe_outputs
        )
    else:
        publication_status = "NO VALID OUTPUTS"
        error = ""

    record = {
        "record_id": record_id,
        "source": "environmental_test",
        "execution_mode": "environmental-test",
        "execution_status": "ENVIRONMENTAL TEST",
        "measurement_timestamp": None,
        "processing_timestamp": processing_text,
        "timestamp_basis": "manual_confirmation_processing_proxy",
        "inputs": values,
        "outputs": safe_outputs,
        "units": {
            **{name: INPUT_UNITS[name] for name in ENVIRONMENTAL_INPUT_NAMES},
            **{
                pin: (
                    OUTPUT_UNITS["thi"]
                    if pin == "v16"
                    else OUTPUT_UNITS["temperature_forecast_c"]
                )
                for pin in safe_outputs
            },
        },
        "configuration": configuration,
        "validity": validity,
        "publication_status": publication_status,
    }
    if not existing:
        store.append_observation(record)
    store.save_latest_run({**record, "error": error})
    return _summarize(record, publication_status, error)


def execute(
    mode,
    *,
    data_root="data/cloud_analytics",
    client_factory=BlynkClient,
    now=None,
    raw_values=None,
    confirm_freshness=False,
    authorize_publish=False,
    confirm_representative_weight=False,
):
    if mode not in ("dry-run", "integration-test", "environmental-test", "live"):
        raise AnalyticsError("Unsupported execution mode")
    if mode == "live":
        raise AnalyticsError(
            "LIVE BLOCKED: Blynk datastream reads do not provide reliable source timestamps; "
            "no live request or publication was made."
        )
    if mode == "environmental-test":
        if not confirm_freshness:
            raise AnalyticsError(
                "Environmental test requires manual freshness confirmation."
            )
        if not authorize_publish:
            raise AnalyticsError(
                "Environmental test requires explicit publication authorization."
            )
        if raw_values is not None:
            raise AnalyticsError(
                "Environmental test reads genuine Blynk values; supplied measurements are not accepted."
            )
        current = parse_timestamp(now or datetime.now(UTC))
        if current is None:
            raise AnalyticsError("Processing time must include a timezone.")
        return _execute_environmental_test(
            data_root=data_root,
            client_factory=client_factory,
            now=current,
            confirm_freshness=confirm_freshness,
            authorize_publish=authorize_publish,
        )
    if mode == "integration-test":
        if not confirm_freshness:
            raise AnalyticsError("Prototype mode requires manual freshness confirmation.")
        if not authorize_publish:
            raise AnalyticsError("Prototype mode requires explicit publication authorization.")
        client = client_factory()
        try:
            connected = client.is_hardware_connected()
        except BlynkAPIError:
            connected = False
        if connected:
            snapshot, _ = read_blynk_snapshot(client)
            snapshot["device_connection_status"] = "VALID"
        else:
            snapshot = {name: None for name in INPUT_PINS}
            snapshot["input_statuses"] = {
                name: "MISSING" for name in INPUT_PINS
            }
            snapshot["device_connection_status"] = "MISSING"
    else:
        if raw_values is not None:
            raise AnalyticsError("Dry-run does not accept externally supplied measurements.")
        client = None
        snapshot = _fixture_values()

    current = parse_timestamp(now or datetime.now(UTC))
    if current is None:
        raise AnalyticsError("Processing time must include a timezone.")
    store = _store_for_mode(data_root, mode)
    target, target_source, target_age = load_configured_target()
    contract_id = os.environ.get("ANALYTICS_WEIGHT_SAMPLING_CONTRACT_ID")
    record, outputs, state, duplicate = process_snapshot(
        snapshot,
        mode=mode,
        store=store,
        processing_timestamp=current,
        target_per_bird_g=target,
        target_age_days=target_age,
        target_source=target_source,
        weight_contract_id=contract_id,
        confirm_representative_weight=confirm_representative_weight,
        confirm_freshness=confirm_freshness,
    )
    publication_status = record["publication_status"]
    error = ""
    if duplicate:
        publication_status = "DUPLICATE NOT PUBLISHED"
    elif mode == "integration-test" and outputs:
        publication_status, _, error = publish_outputs(client, outputs)
        record["publication_status"] = publication_status
    elif mode == "integration-test":
        publication_status = (
            "DEVICE OFFLINE / NO DATA"
            if record["validity"].get("device_connection") != "VALID"
            else "NO VALID OUTPUTS"
        )
        record["publication_status"] = publication_status

    if not duplicate:
        store.append_observation(record)
        store.save_state(state)
    store.save_latest_run(
        {
            **record,
            "publication_status": publication_status,
            "error": error,
        }
    )
    return _summarize(record, publication_status, error)


def merge_prototype_artifact(source_directory, target_directory):
    """Idempotently merge only explicitly authorized prototype history."""
    source_root = Path(source_directory)
    if (source_root / "prototype").is_dir():
        source = HistoryStore(source_root, "prototype", "integration-test")
    else:
        source = HistoryStore(source_root.parent, "prototype", "integration-test")
        source.directory = source_root
        source.observations = source_root / "observations.csv"
        source.daily = source_root / "daily_summary.csv"
        source.state_path = source_root / "state.json"
    target = HistoryStore(target_directory, "prototype", "integration-test")
    source_rows = source._read_csv(source.observations, OBSERVATION_COLUMNS)
    known = {
        row["record_id"]
        for row in target._read_csv(target.observations, OBSERVATION_COLUMNS)
    }
    merged = 0
    for row in source_rows:
        if row.get("source") != "prototype" or row.get("execution_mode") != "integration-test":
            continue
        if row.get("record_id") not in known:
            target._append_csv(target.observations, OBSERVATION_COLUMNS, row)
            known.add(row.get("record_id"))
            merged += 1

    source_daily = source._read_csv(source.daily, DAILY_COLUMNS)
    target_daily_rows = target._read_csv(target.daily, DAILY_COLUMNS)
    known_daily = {(row["date"], row["source"], row["execution_mode"]) for row in target_daily_rows}
    for row in source_daily:
        key = (row["date"], row["source"], row["execution_mode"])
        if row.get("source") == "prototype" and key not in known_daily:
            target._append_csv(target.daily, DAILY_COLUMNS, row)
            known_daily.add(key)

    incoming_state = source.load_state()
    current_state = target.load_state()
    incoming_updated = parse_timestamp(incoming_state.get("state_updated_at"))
    current_updated = parse_timestamp(current_state.get("state_updated_at"))
    if incoming_updated and (current_updated is None or incoming_updated >= current_updated):
        target.save_state(incoming_state)
    return merged


def merge_environmental_artifact(source_directory, target_directory):
    """Idempotently merge only isolated environmental-test observations."""
    source_root = Path(source_directory)
    if (source_root / "environmental_test").is_dir():
        source_root = source_root / "environmental_test"
    source_path = source_root / "observations.csv"
    rows = HistoryStore._read_csv(source_path, OBSERVATION_COLUMNS)
    target = HistoryStore(target_directory, "environmental_test", "environmental-test")
    known = {
        row["record_id"]
        for row in target._read_csv(target.observations, OBSERVATION_COLUMNS)
    }
    merged = 0
    for row in rows:
        if (
            row.get("source") != "environmental_test"
            or row.get("execution_mode") != "environmental-test"
        ):
            continue
        if row.get("record_id") not in known:
            target._append_csv(target.observations, OBSERVATION_COLUMNS, row)
            known.add(row.get("record_id"))
            merged += 1
    return merged


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Cloud Analytics for Broiler IoT")
    parser.add_argument(
        "--mode",
        choices=(
            "dry-run",
            "integration-test",
            "environmental-test",
            "live",
            "performance-offline",
        ),
        default="dry-run",
    )
    parser.add_argument("--data-root", default="data/cloud_analytics")
    parser.add_argument("--confirm-freshness", action="store_true")
    parser.add_argument("--authorize-publish", action="store_true")
    parser.add_argument("--confirm-representative-weight", action="store_true")
    parser.add_argument("--merge-prototype-artifact")
    parser.add_argument("--merge-environmental-artifact")
    parser.add_argument("--evaluate-temperature-forecast")
    parser.add_argument("--target-directory", default="data/cloud_analytics")
    args = parser.parse_args(argv)
    try:
        if args.evaluate_temperature_forecast:
            history_path = Path(args.evaluate_temperature_forecast)
            if not history_path.is_file():
                raise AnalyticsError("Forecast evaluation history file does not exist.")
            rows = HistoryStore._read_csv(history_path, OBSERVATION_COLUMNS)
            print(json.dumps(evaluate_temperature_forecast_history(rows)))
            return 0
        if args.merge_prototype_artifact:
            count = merge_prototype_artifact(
                args.merge_prototype_artifact, args.target_directory
            )
            print(json.dumps({"merged_prototype_records": count}))
            return 0
        if args.merge_environmental_artifact:
            count = merge_environmental_artifact(
                args.merge_environmental_artifact, args.target_directory
            )
            print(json.dumps({"merged_environmental_records": count}))
            return 0
        if args.mode == "performance-offline":
            print(json.dumps(run_performance_offline_reference(), allow_nan=False))
            return 0
        result = execute(
            args.mode,
            data_root=args.data_root,
            confirm_freshness=args.confirm_freshness,
            authorize_publish=args.authorize_publish,
            confirm_representative_weight=args.confirm_representative_weight,
        )
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except Exception as exc:
        token = os.environ.get("BLYNK_TOKEN")
        message = (
            str(exc)
            if isinstance(exc, AnalyticsError)
            else f"Unexpected {type(exc).__name__} failure"
        )
        if token:
            message = message.replace(token, "[REDACTED]")
        print(
            json.dumps(
                {"execution_status": "FAILED", "error": message},
                ensure_ascii=False,
                allow_nan=False,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
