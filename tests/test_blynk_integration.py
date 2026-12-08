import csv
import json
from datetime import datetime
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
from ml2.errors import InputValidationError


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


def test_blynk_reads_ml2_inputs_from_v3_v22_and_v31(monkeypatch):
    calls = []
    responses = iter(('["691.2"]', '["21"]', '["1"]'))
    client = BlynkClient(token="test-token", base_url="blynk.cloud")

    def fake_request(endpoint, params):
        calls.append((endpoint, params))
        return next(responses)

    monkeypatch.setattr(client, "_request", fake_request)
    assert client.read_input("weight_g") == 691.2
    assert client.read_input("age_days") == 21
    assert client.read_input("sex") == 1
    assert calls == [
        ("get", {"v3": ""}),
        ("get", {"v22": ""}),
        ("get", {"v31": ""}),
    ]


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
            self.values = {}

        def is_hardware_connected(self):
            return True

        def read_input(self, input_name):
            return {"age_days": 21, "weight_g": 750, "sex": 1}[input_name]

        def update_output(self, pin, value):
            self.writes.append((pin, value))
            if pin == "v27":
                raise BlynkAPIError("update", "simulated API failure")
            self.values[pin] = value

        def read_output(self, pin):
            return self.values.get(pin)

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
    assert client.writes[0] == ("v35", "RUNNING")
    assert client.writes[1][0] == "v20"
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
            self.writes.append((pin, value))
            self.values[pin] = value

        def read_output(self, pin):
            return self.values[pin]

    client = EchoClient()
    assert publish_prediction(
        client, result, "SUCCESS | FCR NOT AVAILABLE; V33 UNCHANGED", "2026-01-01T00:00:00+00:00"
    ).startswith("SUCCESS")
    assert "v33" not in {pin for pin, _value in client.writes}
    assert {
        pin for pin, _value in client.writes
    }.issubset({"v20", "v27", "v32", "v34", "v35", "v36", "v37"})
    assert client.writes[-2:] == [
        ("v37", "2026-01-01T00:00:00+00:00"),
        ("v35", "SUCCESS | FCR NOT AVAILABLE; V33 UNCHANGED"),
    ]
    assert client.writes[0] == ("v35", "RUNNING")
    assert client.values["v35"] == "SUCCESS | FCR NOT AVAILABLE; V33 UNCHANGED"


def test_publication_timestamp_is_created_after_prediction_readbacks():
    events = []
    timestamp = "2026-12-08T14:00:00+00:00"

    class OrderedClient:
        def __init__(self):
            self.values = {}

        def update_output(self, pin, value):
            events.append(("write", pin))
            self.values[pin] = value

        def read_output(self, pin):
            events.append(("read", pin))
            return self.values[pin]

    def timestamp_factory():
        events.append(("clock", None))
        return timestamp

    client = OrderedClient()
    publish_prediction(
        client,
        valid_prediction(),
        "SUCCESS",
        timestamp_factory=timestamp_factory,
    )

    clock_index = events.index(("clock", None))
    v37_write_index = events.index(("write", "v37"))
    assert clock_index < v37_write_index
    assert max(
        index
        for index, event in enumerate(events)
        if event[0] == "read" and event[1] not in ("v35", "v37")
    ) < clock_index
    assert events[v37_write_index + 1] == ("read", "v37")
    assert client.values["v37"] == timestamp


def test_running_marker_readback_precedes_any_prediction_output():
    class StaleStatusClient:
        def __init__(self):
            self.values = {"v35": "SUCCESS"}
            self.writes = []

        def update_output(self, pin, value):
            self.writes.append((pin, value))
            if pin == "v35" and value == "RUNNING":
                return
            self.values[pin] = value

        def read_output(self, pin):
            return self.values.get(pin)

    client = StaleStatusClient()
    with pytest.raises(PublicationError) as error:
        publish_prediction(
            client,
            valid_prediction(),
            "SUCCESS",
            "2026-12-01T04:00:00+00:00",
        )

    assert error.value.status == "API ERROR"
    assert client.writes == [
        ("v35", "RUNNING"),
        ("v35", "API ERROR"),
    ]


def test_first_prediction_write_failure_is_classified_as_partial():
    class FirstOutputFailureClient:
        def __init__(self):
            self.values = {}
            self.writes = []

        def update_output(self, pin, value):
            self.writes.append((pin, value))
            if pin == "v20":
                raise BlynkAPIError("update", "simulated write timeout")
            self.values[pin] = value

        def read_output(self, pin):
            return self.values.get(pin)

    client = FirstOutputFailureClient()
    with pytest.raises(PublicationError) as error:
        publish_prediction(
            client,
            valid_prediction(),
            "SUCCESS",
            "2026-12-01T04:00:00+00:00",
        )

    assert error.value.status == "PARTIAL UPDATE"
    assert client.writes == [
        ("v35", "RUNNING"),
        ("v20", valid_prediction()["weight_predicted_g"]),
        ("v35", "PARTIAL UPDATE"),
    ]
    assert client.values["v35"] == "PARTIAL UPDATE"


def test_final_status_readback_failure_marks_publication_partial():
    class FinalStatusReadbackFailureClient:
        def __init__(self):
            self.values = {}
            self.writes = []

        def update_output(self, pin, value):
            self.writes.append((pin, value))
            self.values[pin] = value

        def read_output(self, pin):
            if pin == "v35" and self.values.get(pin) == "SUCCESS":
                return "RUNNING"
            return self.values.get(pin)

    client = FinalStatusReadbackFailureClient()
    with pytest.raises(PublicationError) as error:
        publish_prediction(
            client,
            valid_prediction(),
            "SUCCESS",
            "2026-12-01T04:00:00+00:00",
        )

    assert error.value.status == "PARTIAL UPDATE"
    assert client.writes[-2:] == [
        ("v35", "SUCCESS"),
        ("v35", "PARTIAL UPDATE"),
    ]
    assert client.values["v35"] == "PARTIAL UPDATE"


def test_final_status_write_failure_marks_publication_partial():
    class FinalStatusWriteFailureClient:
        def __init__(self):
            self.values = {}
            self.writes = []

        def update_output(self, pin, value):
            self.writes.append((pin, value))
            if pin == "v35" and value == "SUCCESS":
                raise BlynkAPIError("update", "simulated terminal status failure")
            self.values[pin] = value

        def read_output(self, pin):
            return self.values.get(pin)

    client = FinalStatusWriteFailureClient()
    with pytest.raises(PublicationError) as error:
        publish_prediction(
            client,
            valid_prediction(),
            "SUCCESS",
            "2026-12-01T04:00:00+00:00",
        )

    assert error.value.status == "PARTIAL UPDATE"
    assert client.writes[-2:] == [
        ("v35", "SUCCESS"),
        ("v35", "PARTIAL UPDATE"),
    ]
    assert client.values["v35"] == "PARTIAL UPDATE"


def test_unverified_failure_marker_is_reported():
    class FailureMarkerClient:
        def __init__(self):
            self.values = {}

        def update_output(self, pin, value):
            if pin == "v35" and value == "PARTIAL UPDATE":
                raise BlynkAPIError("update", "simulated marker outage")
            self.values[pin] = value

        def read_output(self, pin):
            if pin == "v35" and self.values.get(pin) == "SUCCESS":
                return "RUNNING"
            return self.values.get(pin)

    with pytest.raises(PublicationError) as error:
        publish_prediction(
            FailureMarkerClient(),
            valid_prediction(),
            "SUCCESS",
            "2026-12-01T04:00:00+00:00",
        )

    assert error.value.status == "PARTIAL UPDATE"
    assert "failure status could not be verified" in str(error.value)


def test_timestamp_update_failure_marks_publication_partial():
    class TimestampFailureClient:
        def __init__(self):
            self.writes = []
            self.values = {}

        def update_output(self, pin, value):
            self.writes.append(pin)
            if pin == "v37":
                raise BlynkAPIError("update", "simulated timestamp update failure")
            self.values[pin] = value

        def read_output(self, pin):
            return self.values[pin]

    client = TimestampFailureClient()
    with pytest.raises(PublicationError) as error:
        publish_prediction(
            client,
            valid_prediction(),
            "PROTOTYPE / TEST",
            "2026-12-01T04:00:00+00:00",
        )
    assert error.value.status == "PARTIAL UPDATE"
    assert client.writes[-2:] == ["v37", "v35"]
    assert client.values["v35"] == "PARTIAL UPDATE"


def test_integration_mode_records_partial_after_timestamp_api_failure(tmp_path):
    class TimestampFailureClient:
        def __init__(self):
            self.writes = []
            self.values = {}

        def is_hardware_connected(self):
            return True

        def read_input(self, name):
            return {"weight_g": 750.0, "age_days": 21, "sex": 1}[name]

        def update_output(self, pin, value):
            self.writes.append(pin)
            if pin == "v37":
                raise BlynkAPIError("update", "simulated timestamp update failure")
            self.values[pin] = value

        def read_output(self, pin):
            return self.values[pin]

    client = TimestampFailureClient()
    with pytest.raises(PublicationError) as error:
        execute(
            _integration_args(),
            client_factory=lambda: client,
            predictor=valid_prediction,
            data_root=tmp_path / "history",
        )
    assert error.value.status == "PARTIAL UPDATE"
    assert client.writes[-2:] == ["v37", "v35"]
    assert client.values["v35"] == "PARTIAL UPDATE"
    result = json.loads(
        (
            tmp_path
            / "history"
            / "integration_test"
            / "latest_integration_test.json"
        ).read_text()
    )
    assert result["publication_status"] == "PARTIAL UPDATE"


def test_timestamp_readback_failure_marks_prediction_as_partial():
    class TimestampReadbackFailureClient:
        def __init__(self):
            self.writes = []
            self.values = {}

        def update_output(self, pin, value):
            self.writes.append(pin)
            self.values[pin] = value

        def read_output(self, pin):
            if pin == "v37":
                return "2026-12-01T04:00:01+00:00"
            return self.values[pin]

    client = TimestampReadbackFailureClient()
    with pytest.raises(PublicationError) as error:
        publish_prediction(
            client,
            valid_prediction(),
            "SUCCESS",
            "2026-12-01T04:00:00+00:00",
        )

    assert error.value.status == "PARTIAL UPDATE"
    assert client.writes[-2:] == ["v37", "v35"]
    assert client.values["v35"] == "PARTIAL UPDATE"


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


def _integration_args(**overrides):
    values = {
        "mode": "integration-test",
        "confirm_input_fresh": True,
        "authorize_prototype_publish": True,
        "publish_demo": False,
        "age": None,
        "bw": None,
        "sex": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_prototype_integration_reads_inputs_publishes_reserved_outputs_and_isolates_history(
    tmp_path,
):
    class PrototypeClient:
        def __init__(self):
            self.values = {}
            self.read_inputs = []
            self.writes = []

        def is_hardware_connected(self):
            return True

        def read_input(self, name):
            self.read_inputs.append(name)
            return {"weight_g": 750.0, "age_days": 21, "sex": 1}[name]

        def update_output(self, pin, value):
            self.writes.append((pin, value))
            self.values[pin] = value

        def read_output(self, pin):
            return self.values[pin]

    client = PrototypeClient()

    def predict(age, weight, sex):
        assert (age, weight, sex) == (21, 750.0, 1)
        result = valid_prediction()
        result["weight_input_g"] = weight
        result["weight_gain_g"] = result["weight_predicted_g"] - weight
        result["adg_predicted_g_per_day"] = round(
            result["weight_gain_g"] / result["interval_days"], 1
        )
        result["fcr_period_predicted"] = round(
            result["feed_predicted_g_per_bird"] / result["weight_gain_g"], 2
        )
        return result

    data_root = tmp_path / "data" / "ml2"
    record = execute(
        _integration_args(),
        client_factory=lambda: client,
        predictor=predict,
        data_root=data_root,
    )

    assert client.read_inputs == ["weight_g", "age_days", "sex"]
    assert client.writes[0] == ("v35", "RUNNING")
    assert {pin for pin, _ in client.writes} == {
        "v20",
        "v27",
        "v32",
        "v33",
        "v34",
        "v35",
        "v36",
        "v37",
    }
    assert client.writes[-2:] == [
        ("v37", client.values["v37"]),
        ("v35", "PROTOTYPE / TEST"),
    ]
    assert datetime.fromisoformat(client.values["v37"]).tzinfo is not None
    assert record["publication_status"] == "PUBLISHED"
    assert record["age_input_days"] == 21
    assert record["weight_input_g"] == 750.0
    assert record["sex_input"] == 1
    assert not (data_root / "predictions.csv").exists()
    assert not (data_root / "latest_prediction.json").exists()
    assert not (data_root / "execution_log.csv").exists()

    history = data_root / "integration_test"
    with (history / "integration_test_results.csv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 1
    assert rows[0]["execution_status"] == "SUCCESS"
    assert rows[0]["publication_status"] == "PUBLISHED"
    saved = json.loads((history / "latest_integration_test.json").read_text())
    assert saved["weight_input_g"] == 750.0
    assert saved["weight_predicted_g"] == record["weight_predicted_g"]
    assert saved["timestamp"] == record["timestamp"]


def test_authorized_demo_publication_uses_running_and_final_markers(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("ML2_DEMO_PUBLISH_ENABLED", "true")

    class DemoClient:
        def __init__(self):
            self.values = {}
            self.writes = []

        def update_output(self, pin, value):
            self.writes.append((pin, value))
            self.values[pin] = value

        def read_output(self, pin):
            return self.values[pin]

    client = DemoClient()
    args = SimpleNamespace(
        mode="demo-simulation",
        confirm_input_fresh=False,
        authorize_prototype_publish=False,
        publish_demo=True,
        age="21",
        bw="750",
        sex="M",
    )
    record = execute(
        args,
        client_factory=lambda: client,
        predictor=valid_prediction,
        data_root=tmp_path / "demo",
    )

    assert client.writes[0] == ("v35", "RUNNING")
    assert client.writes[-2:] == [
        ("v37", client.values["v37"]),
        ("v35", "SIMULATION / DEMO"),
    ]
    assert datetime.fromisoformat(client.values["v37"]).tzinfo is not None
    assert record["publication_status"] == "SIMULATION PUBLISHED"
    assert record["source"] == "simulation"


@pytest.mark.parametrize(
    ("flag", "status"),
    [
        ("confirm_input_fresh", "INPUT FRESHNESS CONFIRMATION REQUIRED"),
        ("authorize_prototype_publish", "PROTOTYPE PUBLICATION NOT AUTHORIZED"),
    ],
)
def test_prototype_integration_requires_both_authorizations(
    tmp_path, flag, status
):
    client_factory = Mock(side_effect=AssertionError("unauthorized test made a client"))
    args = _integration_args(**{flag: False})
    with pytest.raises(ExecutionError) as error:
        execute(
            args,
            client_factory=client_factory,
            predictor=Mock(),
            data_root=tmp_path / "history",
        )
    assert error.value.status == status
    client_factory.assert_not_called()
    result = json.loads(
        (
            tmp_path
            / "history"
            / "integration_test"
            / "latest_integration_test.json"
        ).read_text()
    )
    assert result["execution_status"] == status
    assert result["publication_status"] == "FAILED"


def test_prototype_integration_invalid_blynk_input_skips_model_prediction(
    tmp_path,
):
    client = Mock()
    client.is_hardware_connected.return_value = True
    def read_input(name):
        if name == "sex":
            raise BlynkInputError("sex", "sex datastream must be 0 or 1")
        return {"weight_g": 691.2, "age_days": 21}[name]

    client.read_input.side_effect = read_input
    predictor = Mock(side_effect=AssertionError("invalid input must not infer"))
    with pytest.raises(BlynkInputError):
        execute(
            _integration_args(),
            client_factory=lambda: client,
            predictor=predictor,
            data_root=tmp_path / "history",
        )
    predictor.assert_not_called()
    client.update_output.assert_called_once_with("v35", "INVALID SEX")
    result = json.loads(
        (
            tmp_path
            / "history"
            / "integration_test"
            / "latest_integration_test.json"
        ).read_text()
    )
    assert result["weight_input_g"] == 691.2
    assert result["execution_status"] == "INVALID SEX"
    assert result["publication_status"] == "FAILED"


def test_prototype_integration_out_of_domain_weight_does_not_publish_predictions(
    tmp_path,
):
    from ml2.inference_ml2 import predict_next

    client = Mock()
    client.is_hardware_connected.return_value = True
    client.read_input.side_effect = lambda name: {
        "weight_g": 102.06,
        "age_days": 21,
        "sex": 1,
    }[name]
    with pytest.raises(InputValidationError, match="outside the observed"):
        execute(
            _integration_args(),
            client_factory=lambda: client,
            predictor=predict_next,
            data_root=tmp_path / "history",
        )
    client.update_output.assert_called_once_with(
        "v35", "INPUT OUTSIDE MODEL DOMAIN"
    )
