import json
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import Mock

import pytest

from ml2.blynk_api import (
    BlynkAPIError,
    BlynkClient,
    BlynkInputError,
    normalize_base_url,
)
from ml2.blynk_ml2 import ExecutionError, PublicationError, execute, publish_prediction


class FakeResponse:
    status = 200

    def __init__(self, body):
        self.body = body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


def valid_prediction(*_args):
    return {
        "age_start_days": 21,
        "age_target_days": 28,
        "sex": "M",
        "weight_input_g": 750.0,
        "weight_predicted_g": 1268.1,
        "feed_predicted_g_per_bird": 774.2,
        "interval_days": 7,
        "weight_gain_g": 518.1,
        "adg_predicted_g_per_day": 74.0,
        "fcr_period_predicted": 1.49,
        "warnings": [],
    }


def test_base_url_normalization_and_rejection():
    assert normalize_base_url("blynk.cloud") == "https://blynk.cloud"
    assert normalize_base_url("https://blynk.cloud/") == "https://blynk.cloud"
    with pytest.raises(ValueError):
        normalize_base_url("http://blynk.cloud")
    with pytest.raises(ValueError):
        normalize_base_url("https://example.com")


def test_blynk_request_uses_https_and_parses_api_values(monkeypatch):
    captured = []

    def fake_urlopen(request, timeout):
        captured.append((request, timeout))
        return FakeResponse(json.dumps(["750"]))

    monkeypatch.setattr("ml2.blynk_api.urlopen", fake_urlopen)
    client = BlynkClient(token="test-token", base_url="blynk.cloud", sleeper=lambda _s: None)
    assert client.read_input("weight_g") == 750
    assert captured[0][0].full_url.startswith("https://blynk.cloud/")
    assert captured[0][1] == 15
    assert "test-token" not in repr(BlynkAPIError("get", "sanitized"))


def test_api_failure_does_not_expose_token(monkeypatch):
    def fail(request, timeout):
        raise HTTPError(request.full_url, 401, "unauthorized", {}, None)

    monkeypatch.setattr("ml2.blynk_api.urlopen", fail)
    client = BlynkClient(token="sensitive-test-token", base_url="blynk.cloud", retries=0)
    with pytest.raises(BlynkAPIError) as error:
        client.read_input("weight_g")
    assert "sensitive-test-token" not in str(error.value)
    assert "external/api" not in str(error.value)


def test_rate_limit_uses_bounded_retry(monkeypatch):
    calls = []
    delays = []

    def rate_limit_then_success(request, timeout):
        calls.append(request)
        if len(calls) == 1:
            raise HTTPError(request.full_url, 429, "rate limited", {"Retry-After": "1"}, None)
        return FakeResponse("true")

    monkeypatch.setattr("ml2.blynk_api.urlopen", rate_limit_then_success)
    client = BlynkClient(
        token="test-token",
        base_url="blynk.cloud",
        retries=1,
        sleeper=delays.append,
    )
    assert client.is_hardware_connected()
    assert len(calls) == 2
    assert delays == [1.0]


def test_ml2_client_only_writes_reserved_output_pins(monkeypatch):
    client = BlynkClient(token="test-token", base_url="blynk.cloud")
    calls = []
    monkeypatch.setattr(client, "_request", lambda endpoint, params: calls.append((endpoint, params)))
    client.update_output("v20", 1200.0)
    assert calls == [("update", {"v20": "1200"})]
    with pytest.raises(ValueError):
        client.update_output("v13", 99)
    with pytest.raises(ValueError):
        client.update_output("v31", 1)


def test_published_timestamp_requires_iso8601_timezone_offset(monkeypatch):
    client = BlynkClient(token="test-token", base_url="blynk.cloud")
    calls = []
    monkeypatch.setattr(
        client, "_request", lambda endpoint, params: calls.append((endpoint, params))
    )
    client.update_output("v37", "2026-11-30T12:00:00+00:00")
    assert calls == [("update", {"v37": "2026-11-30T12:00:00+00:00"})]
    with pytest.raises(ValueError):
        client.update_output("v37", "2026-11-30T12:00:00")
    with pytest.raises(ValueError):
        client.update_output("v37", "not-a-timestamp")


@pytest.mark.parametrize(
    ("input_name", "response", "expected_status"),
    [
        ("age_days", '["NaN"]', "INVALID AGE"),
        ("weight_g", '["Infinity"]', "INVALID WEIGHT"),
        ("sex", '["2"]', "INVALID SEX"),
    ],
)
def test_invalid_blynk_input_values_map_to_informative_status(
    input_name, response, expected_status
):
    client = BlynkClient(token="test-token", base_url="blynk.cloud")
    client._request = lambda _endpoint, _params: response
    with pytest.raises(BlynkInputError) as error:
        client.read_input(input_name)
    assert error.value.status == expected_status


def test_offline_device_does_not_run_inference_or_store_prediction(tmp_path):
    client = Mock()
    client.is_hardware_connected.return_value = False
    predictor = Mock(side_effect=AssertionError("inference must not run offline"))
    args = SimpleNamespace(
        mode="live", confirm_input_fresh=True, age=None, bw=None, sex=None
    )
    with pytest.raises(ExecutionError) as error:
        execute(
            args,
            client_factory=lambda: client,
            predictor=predictor,
            data_root=tmp_path / "live",
        )
    assert error.value.status == "DEVICE OFFLINE"
    predictor.assert_not_called()
    assert not (tmp_path / "live" / "predictions.csv").exists()


def test_dry_run_never_constructs_blynk_client(tmp_path):
    client_factory = Mock(side_effect=AssertionError("dry-run must remain offline"))
    args = SimpleNamespace(
        mode="dry-run", confirm_input_fresh=False, age="21", bw="750", sex="M"
    )
    record = execute(
        args,
        client_factory=client_factory,
        predictor=valid_prediction,
        data_root=tmp_path / "history",
    )
    client_factory.assert_not_called()
    assert record["source"] == "dry_run"
    assert record["publication_status"] == "NOT PUBLISHED"
    assert (tmp_path / "history" / "dry_run" / "predictions.csv").exists()


def test_partial_blynk_update_is_not_reported_as_success(tmp_path):
    class PartialClient:
        def __init__(self):
            self.writes = []

        def is_hardware_connected(self):
            return True

        def read_input(self, input_name):
            return {"age_days": 21, "weight_g": 750, "sex": 1}[input_name]

        def update_output(self, pin, value):
            self.writes.append((pin, value))
            if pin == "v27":
                raise BlynkAPIError("update", "simulated API failure")

        def read_output(self, _pin):
            return None

    args = SimpleNamespace(
        mode="live", confirm_input_fresh=True, age=None, bw=None, sex=None
    )
    client = PartialClient()
    with pytest.raises(PublicationError) as error:
        execute(
            args,
            client_factory=lambda: client,
            predictor=valid_prediction,
            data_root=tmp_path / "live",
        )
    assert error.value.status == "PARTIAL UPDATE"
    assert ("v35", "PARTIAL UPDATE") in client.writes
    with (tmp_path / "live" / "predictions.csv").open(encoding="utf-8") as file:
        rows = list(__import__("csv").DictReader(file))
    assert rows[-1]["publication_status"] == "PARTIAL UPDATE"
    assert rows[-1]["source"] == "live"


def test_publish_verifies_all_output_values_and_skips_unavailable_fcr():
    result = valid_prediction()
    result["fcr_period_predicted"] = None

    class EchoClient:
        def __init__(self):
            self.values = {}
            self.writes = []

        def update_output(self, pin, value):
            self.writes.append(pin)
            self.values[pin] = value

        def read_output(self, pin):
            return self.values[pin]

    client = EchoClient()
    assert publish_prediction(
        client, result, "SUCCESS | FCR NOT AVAILABLE; V33 UNCHANGED", "2026-01-01T00:00:00+00:00"
    ).startswith("SUCCESS")
    assert "v33" not in client.writes
    assert set(client.writes).issubset({"v20", "v27", "v32", "v34", "v35", "v36", "v37"})
    assert client.writes[-2:] == ["v35", "v37"]


def test_negative_gain_does_not_publish_negative_adg_or_fcr():
    result = valid_prediction()
    result["weight_predicted_g"] = 700.0
    result["weight_gain_g"] = -50.0
    result["adg_predicted_g_per_day"] = -7.1
    result["fcr_period_predicted"] = None
    from ml2.blynk_ml2 import _output_values

    values = _output_values(
        result, "SUCCESS | NEGATIVE GAIN; V32/V33 UNCHANGED (FCR N/A)", "2026-01-01T00:00:00+00:00"
    )
    assert "v32" not in values
    assert "v33" not in values
