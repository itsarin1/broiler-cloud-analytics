"""Small, token-safe client for Blynk's External HTTP API."""

import json
import math
import os
import random
import time
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from ml2.config import INPUT_PINS, NUMERIC_OUTPUT_LIMITS, OUTPUT_PINS


class BlynkAPIError(RuntimeError):
    """Sanitized API failure; deliberately excludes request URLs and credentials."""

    def __init__(self, endpoint, message, status_code=None):
        self.endpoint = endpoint
        self.status_code = status_code
        super().__init__(message)


class BlynkInputError(ValueError):
    """Malformed input datastream with the matching dashboard status."""

    def __init__(self, input_name, message):
        self.status = {
            "age_days": "INVALID AGE",
            "weight_g": "INVALID WEIGHT",
            "sex": "INVALID SEX",
        }[input_name]
        super().__init__(message)


def normalize_base_url(value):
    base = (value or "https://blynk.cloud").strip()
    if "://" not in base:
        base = "https://" + base
    parsed = urlsplit(base)
    hostname = (parsed.hostname or "").lower()
    if (
        parsed.scheme.lower() != "https"
        or not (hostname == "blynk.cloud" or hostname.endswith(".blynk.cloud"))
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or parsed.port not in (None, 443)
    ):
        raise ValueError("BLYNK_BASE_URL must be an HTTPS Blynk Cloud host")
    return urlunsplit(("https", parsed.netloc, "", "", "")).rstrip("/")


def _decode_value(body):
    try:
        value = json.loads(body)
    except (TypeError, ValueError):
        value = body.strip()
    if isinstance(value, list):
        if len(value) != 1:
            raise ValueError("Blynk returned an unexpected datastream response")
        value = value[0]
    return value


class BlynkClient:
    def __init__(
        self,
        token=None,
        base_url=None,
        timeout=15,
        retries=2,
        sleeper=time.sleep,
    ):
        self.token = token if token is not None else os.environ.get("BLYNK_TOKEN")
        if not self.token or not self.token.strip():
            raise BlynkAPIError("configuration", "BLYNK_TOKEN is required")
        try:
            self.base_url = normalize_base_url(
                base_url if base_url is not None else os.environ.get("BLYNK_BASE_URL")
            )
        except ValueError:
            raise BlynkAPIError(
                "configuration", "BLYNK_BASE_URL is invalid"
            ) from None
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self._sleep = sleeper

    def _request(self, endpoint, params=None):
        if endpoint not in ("get", "update", "isHardwareConnected"):
            raise ValueError("Unsupported Blynk API endpoint")
        query = {"token": self.token}
        query.update(params or {})
        url = f"{self.base_url}/external/api/{endpoint}?{urlencode(query)}"
        request = Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "ML2-Broiler-Analytics"},
        )
        for attempt in range(self.retries + 1):
            retry_after = None
            try:
                with urlopen(request, timeout=self.timeout) as response:
                    status = getattr(response, "status", 200)
                    body = response.read().decode("utf-8").strip()
                if 200 <= status < 300:
                    return body
                retryable = status == 429 or 500 <= status < 600
                if not retryable or attempt == self.retries:
                    raise BlynkAPIError(
                        endpoint, f"Blynk {endpoint} returned HTTP {status}", status
                    )
            except HTTPError as exc:
                retryable = exc.code == 429 or 500 <= exc.code < 600
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if not retryable or attempt == self.retries:
                    raise BlynkAPIError(
                        endpoint,
                        f"Blynk {endpoint} returned HTTP {exc.code}",
                        exc.code,
                    ) from None
            except (URLError, TimeoutError, OSError) as exc:
                if attempt == self.retries:
                    raise BlynkAPIError(
                        endpoint, f"Blynk {endpoint} request failed"
                    ) from None

            delay = min(4.0, 0.5 * (2**attempt) + random.uniform(0, 0.2))
            if retry_after:
                try:
                    delay = min(4.0, max(0.0, float(retry_after)))
                except ValueError:
                    pass
            self._sleep(delay)
        raise BlynkAPIError(endpoint, f"Blynk {endpoint} request failed")

    def is_hardware_connected(self):
        response = self._request("isHardwareConnected").strip().lower()
        if response == "true":
            return True
        if response == "false":
            return False
        raise BlynkAPIError(
            "isHardwareConnected", "Blynk returned an invalid device status"
        )

    def read_input(self, input_name):
        if input_name not in INPUT_PINS:
            raise ValueError("Unsupported ML-2 input datastream")
        raw = self._request("get", {INPUT_PINS[input_name]: ""})
        try:
            value = _decode_value(raw)
        except ValueError as exc:
            raise BlynkInputError(input_name, f"{input_name} datastream is invalid") from exc
        if isinstance(value, bool):
            raise BlynkInputError(input_name, f"{input_name} datastream is not numeric")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise BlynkInputError(input_name, f"{input_name} datastream is not numeric") from exc
        if not math.isfinite(number):
            raise BlynkInputError(input_name, f"{input_name} datastream is not finite")
        if input_name == "sex" and number not in (0.0, 1.0):
            raise BlynkInputError(input_name, "sex datastream must be 0 or 1")
        return number

    def update_output(self, pin, value):
        allowed_pins = set(OUTPUT_PINS.values())
        if pin not in allowed_pins:
            raise ValueError("ML-2 may only write to its assigned output datastreams")
        if pin in NUMERIC_OUTPUT_LIMITS:
            if isinstance(value, bool):
                raise ValueError(f"{pin} requires a numeric value")
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"{pin} requires a numeric value") from exc
            low, high = NUMERIC_OUTPUT_LIMITS[pin]
            if not math.isfinite(number) or not low <= number <= high:
                raise ValueError(f"{pin} value is outside its configured datastream range")
            value = str(int(number)) if number.is_integer() else str(number)
        elif pin == OUTPUT_PINS["status"]:
            if not isinstance(value, str) or not value.strip() or len(value) > 120:
                raise ValueError("V35 requires a non-empty status string up to 120 chars")
        elif pin == OUTPUT_PINS["published_at"]:
            if not isinstance(value, str) or not value.strip() or len(value) > 64:
                raise ValueError("V37 requires an ISO 8601 timestamp")
            try:
                timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("V37 requires an ISO 8601 timestamp") from exc
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError("V37 requires an explicit timezone offset")
        self._request("update", {pin: str(value)})

    def read_output(self, pin):
        if pin not in set(OUTPUT_PINS.values()):
            raise ValueError("ML-2 may only verify its assigned output datastreams")
        raw = self._request("get", {pin: ""})
        return _decode_value(raw)
