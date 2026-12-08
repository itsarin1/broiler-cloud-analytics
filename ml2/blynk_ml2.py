"""CLI runner for dry-run, Blynk live, demo, and prototype integration inference."""

import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from ml2.blynk_api import BlynkAPIError, BlynkClient, BlynkInputError
from ml2.config import (
    MODEL_VERSION,
    OUTPUT_PINS,
    ROOT,
    demo_publish_enabled,
)
from ml2.errors import (
    InputValidationError,
    ModelLoadError,
    ModelOutputError,
)
from ml2.storage import (
    StorageError,
    append_execution_log,
    record_prediction,
    sanitize_error,
)


class ExecutionError(RuntimeError):
    def __init__(self, status, code, message):
        self.status = status
        self.code = code
        super().__init__(message)


class PublicationError(RuntimeError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def _iso_timestamp(now=None):
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).isoformat(timespec="seconds")


def _output_values(result, status, published_at):
    values = {
        OUTPUT_PINS["weight_predicted_g"]: result["weight_predicted_g"],
        OUTPUT_PINS["feed_predicted_g_per_bird"]: result[
            "feed_predicted_g_per_bird"
        ],
        OUTPUT_PINS["age_target_days"]: result["age_target_days"],
        OUTPUT_PINS["interval_days"]: result["interval_days"],
        OUTPUT_PINS["published_at"]: published_at,
        OUTPUT_PINS["status"]: status,
    }
    if result["adg_predicted_g_per_day"] >= 0:
        values[OUTPUT_PINS["adg_predicted_g_per_day"]] = result[
            "adg_predicted_g_per_day"
        ]
    if result["fcr_period_predicted"] is not None:
        values[OUTPUT_PINS["fcr_period_predicted"]] = result["fcr_period_predicted"]
    return values


def _integration_result(record, age, weight, sex):
    identity = {
        "timestamp": record["timestamp"],
        "age_input_days": age,
        "weight_input_g": weight,
        "sex_input": sex,
        "model_version": record["model_version"],
    }
    test_id = hashlib.sha256(
        json.dumps(identity, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return {
        "integration_test_id": test_id,
        "timestamp": record["timestamp"],
        "age_input_days": age,
        "weight_input_g": weight,
        "sex_input": sex,
        "age_target_days": record.get("age_target_days"),
        "weight_predicted_g": record.get("weight_predicted_g"),
        "feed_predicted_g_per_bird": record.get("feed_predicted_g_per_bird"),
        "interval_days": record.get("interval_days"),
        "weight_gain_g": record.get("weight_gain_g"),
        "adg_predicted_g_per_day": record.get("adg_predicted_g_per_day"),
        "fcr_period_predicted": record.get("fcr_period_predicted"),
        "model_version": record["model_version"],
        "execution_status": record["inference_status"],
        "publication_status": record["publication_status"],
        "error_code": record.get("error_code", ""),
        "error_message": sanitize_error(record.get("error_message", "")),
    }


def publish_prediction(
    client, result, status, published_at=None, *, timestamp_factory=None
):
    """Write predictions before their publication timestamp and final status."""
    outputs = _output_values(result, status, published_at)
    status_pin = OUTPUT_PINS["status"]
    published_at_pin = OUTPUT_PINS["published_at"]
    prediction_outputs = {
        pin: value
        for pin, value in outputs.items()
        if pin not in (status_pin, published_at_pin)
    }
    prediction_write_attempted = False
    try:
        client.update_output(status_pin, "RUNNING")
        actual_status = client.read_output(status_pin)
        if not _matches_output(status_pin, "RUNNING", actual_status):
            raise BlynkAPIError("get", "Blynk running status read-back mismatch")
        for pin, value in prediction_outputs.items():
            prediction_write_attempted = True
            client.update_output(pin, value)
        for pin, expected in prediction_outputs.items():
            actual = client.read_output(pin)
            if not _matches_output(pin, expected, actual):
                raise BlynkAPIError("get", f"Blynk read-back mismatch for {pin}")
        if published_at is None:
            published_at = (timestamp_factory or _iso_timestamp)()
        client.update_output(published_at_pin, published_at)
        actual_published_at = client.read_output(published_at_pin)
        if not _matches_output(
            published_at_pin, published_at, actual_published_at
        ):
            raise BlynkAPIError("get", "Blynk publication timestamp read-back mismatch")
        client.update_output(status_pin, status)
        actual_status = client.read_output(status_pin)
        if not _matches_output(status_pin, status, actual_status):
            raise BlynkAPIError("get", "Blynk status read-back mismatch")
    except (BlynkAPIError, ValueError) as exc:
        failure_status = (
            "PARTIAL UPDATE" if prediction_write_attempted else "API ERROR"
        )
        failure_marker_error = None
        try:
            client.update_output(status_pin, failure_status)
            actual_status = client.read_output(status_pin)
            if not _matches_output(status_pin, failure_status, actual_status):
                raise BlynkAPIError("get", "Blynk status read-back mismatch")
        except (BlynkAPIError, ValueError) as marker_exc:
            failure_marker_error = marker_exc
        message = str(exc)
        if failure_marker_error is not None:
            message += "; failure status could not be verified"
        raise PublicationError(failure_status, message) from exc
    return status


def _matches_output(pin, expected, actual):
    if pin in ("v35", "v37"):
        return str(actual) == str(expected)
    try:
        return math.isclose(float(actual), float(expected), rel_tol=0.0, abs_tol=0.01)
    except (TypeError, ValueError, OverflowError):
        return False


def _result_record(result, source, timestamp, inference_status, publication_status):
    return {
        **result,
        "timestamp": timestamp,
        "source": source,
        "model_version": MODEL_VERSION,
        "inference_status": inference_status,
        "publication_status": publication_status,
    }


def _history_directory(mode, data_root):
    if mode == "live":
        return data_root
    if mode == "integration-test":
        return data_root / "integration_test"
    return data_root / ("dry_run" if mode == "dry-run" else "demo")


def _error_status(exc):
    if isinstance(
        exc, (InputValidationError, BlynkInputError, ExecutionError, PublicationError)
    ):
        return exc.status
    if isinstance(exc, BlynkAPIError):
        return "API ERROR"
    if isinstance(exc, StorageError):
        return "STORAGE ERROR"
    if isinstance(exc, (ModelLoadError, ModelOutputError)):
        return "MODEL ERROR"
    return "MODEL ERROR"


def _error_code(exc):
    if isinstance(exc, (InputValidationError, BlynkInputError)):
        return exc.status.lower().replace(" ", "_")
    if isinstance(exc, ExecutionError):
        return exc.code
    if isinstance(exc, PublicationError):
        return exc.status.lower().replace(" ", "_")
    if isinstance(exc, BlynkAPIError):
        return f"blynk_{exc.endpoint.lower()}"
    if isinstance(exc, StorageError):
        return "storage"
    if isinstance(exc, ImportError):
        return "dependency_load"
    if isinstance(exc, ModelLoadError):
        return "model_load"
    if isinstance(exc, ModelOutputError):
        return "model_output"
    return "execution_error"


def execute(
    args,
    *,
    client_factory=BlynkClient,
    predictor=None,
    data_root=None,
    now=None,
):
    mode = args.mode
    data_root = Path(data_root or ROOT / "data" / "ml2")
    history = _history_directory(mode, data_root)
    timestamp = _iso_timestamp(now)
    source = {
        "dry-run": "dry_run",
        "live": "live",
        "demo-simulation": "simulation",
        "integration-test": "integration_test",
    }[mode]
    client = None
    raw_age = None
    raw_weight = None
    raw_sex = None
    result = None
    publication_completed = False
    publication_status = "NOT PUBLISHED"

    try:
        if mode in ("live", "integration-test"):
            if mode == "live" and not args.confirm_input_fresh:
                raise ExecutionError(
                    "INPUT FRESHNESS CONFIRMATION REQUIRED",
                    "freshness_confirmation",
                    "Confirm that Blynk V3, V22, and V31 were manually updated for this inference.",
                )
            if mode == "integration-test" and not args.confirm_input_fresh:
                raise ExecutionError(
                    "INPUT FRESHNESS CONFIRMATION REQUIRED",
                    "prototype_freshness_confirmation",
                    "Confirm that Blynk V3, V22, and V31 were manually refreshed for prototype testing.",
                )
            if mode == "integration-test" and not args.authorize_prototype_publish:
                raise ExecutionError(
                    "PROTOTYPE PUBLICATION NOT AUTHORIZED",
                    "prototype_publish_authorization",
                    "Explicitly authorize prototype test publication before running integration-test mode.",
                )
            client = client_factory()
            if not client.is_hardware_connected():
                raise ExecutionError(
                    "DEVICE OFFLINE",
                    "device_offline",
                    "Blynk reports that the ESP32 is offline.",
                )
            raw_weight = client.read_input("weight_g")
            raw_age = client.read_input("age_days")
            raw_sex = client.read_input("sex")
        else:
            raw_age = args.age
            raw_weight = args.bw
            raw_sex = args.sex
            if mode == "demo-simulation" and args.publish_demo:
                if not demo_publish_enabled():
                    raise ExecutionError(
                        "API ERROR",
                        "demo_publish_disabled",
                        "Demo publication requires ML2_DEMO_PUBLISH_ENABLED=true.",
                    )
                client = client_factory()

        if predictor is None:
            from ml2.inference_ml2 import predict_next

            predictor = predict_next
        result = predictor(raw_age, raw_weight, raw_sex)
        if mode == "live":
            inference_status = "SUCCESS"
            publication_status = "PENDING"
        elif mode == "integration-test":
            inference_status = "SUCCESS"
            publication_status = "PENDING"
        elif mode == "demo-simulation":
            inference_status = "SIMULATION / DEMO"
            publication_status = (
                "PENDING" if client is not None else "NOT PUBLISHED"
            )
        else:
            inference_status = "SUCCESS"
            publication_status = "NOT PUBLISHED"

        status = "PROTOTYPE / TEST" if mode == "integration-test" else inference_status
        if mode != "integration-test" and result["adg_predicted_g_per_day"] < 0:
            status += " | NEGATIVE GAIN; V32/V33 UNCHANGED (FCR N/A)"
        elif mode != "integration-test" and result["fcr_period_predicted"] is None:
            status += " | FCR NOT AVAILABLE; V33 UNCHANGED"

        if client is not None:
            try:
                publish_prediction(
                    client,
                    result,
                    status,
                    timestamp_factory=lambda: _iso_timestamp(now),
                )
            except PublicationError as exc:
                if mode != "integration-test":
                    partial_record = _result_record(
                        result, source, timestamp, inference_status, exc.status
                    )
                    record_prediction(partial_record, history)
                raise
            publication_completed = True
            if mode == "integration-test":
                publication_status = "PUBLISHED"
            else:
                metrics_unavailable = result["adg_predicted_g_per_day"] < 0
                publication_status = (
                    "SIMULATION PUBLISHED WITH UNAVAILABLE METRICS"
                    if mode == "demo-simulation" and metrics_unavailable
                    else "SIMULATION PUBLISHED"
                    if mode == "demo-simulation"
                    else "PUBLISHED WITH UNAVAILABLE METRICS"
                    if metrics_unavailable
                    else "PUBLISHED"
                )
        record = _result_record(
            result, source, timestamp, inference_status, publication_status
        )
        if mode == "integration-test":
            from ml2.storage import record_integration_result

            integration_record = _integration_result(
                record, raw_age, raw_weight, raw_sex
            )
            record_integration_result(integration_record, history)
            record.update(integration_record)
        else:
            prediction_id, inserted = record_prediction(record, history)
            record["prediction_id"] = prediction_id
            record["validation_status"] = "VALID"
            record["history_deduplicated"] = not inserted
        append_execution_log(
            {
                "timestamp": timestamp,
                "execution_mode": mode,
                "execution_status": inference_status,
                "error_code": "",
                "error_message": "",
            },
            history,
        )
        return record
    except Exception as exc:
        status = _error_status(exc)
        if client is not None and not (
            mode == "integration-test"
            and (
                isinstance(exc, PublicationError)
                or publication_completed
            )
        ):
            try:
                client.update_output(OUTPUT_PINS["status"], status)
            except (BlynkAPIError, ValueError):
                pass
        if mode == "integration-test":
            from ml2.storage import record_integration_result

            integration_record = _integration_result(
                {
                    **(result or {}),
                    "timestamp": timestamp,
                    "source": source,
                    "model_version": MODEL_VERSION,
                    "inference_status": status,
                    "publication_status": (
                        exc.status if isinstance(exc, PublicationError) else "FAILED"
                    ),
                    "error_code": _error_code(exc),
                    "error_message": sanitize_error(exc),
                },
                raw_age,
                raw_weight,
                raw_sex,
            )
            record_integration_result(integration_record, history)
        append_execution_log(
            {
                "timestamp": timestamp,
                "execution_mode": mode,
                "execution_status": status,
                "error_code": _error_code(exc),
                "error_message": sanitize_error(exc),
            },
            history,
        )
        raise


def _parser():
    parser = argparse.ArgumentParser(
        description="Predict the next broiler growth/feed interval using ML-2."
    )
    parser.add_argument(
        "--mode",
        choices=("dry-run", "live", "demo-simulation", "integration-test"),
        default="dry-run",
    )
    parser.add_argument("--age", type=str)
    parser.add_argument("--bw", type=str)
    parser.add_argument("--sex", type=str)
    parser.add_argument(
        "--data-root",
        default=str(ROOT / "data" / "ml2"),
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--confirm-input-fresh",
        action="store_true",
        help="Confirm Blynk V3/V22/V31 were manually refreshed for this inference.",
    )
    parser.add_argument(
        "--authorize-prototype-publish",
        action="store_true",
        help="Explicitly authorize publishing outputs for a prototype integration test.",
    )
    parser.add_argument(
        "--publish-demo",
        action="store_true",
        help="Explicitly allow this demo result to be published to ML-2 outputs.",
    )
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.mode in ("dry-run", "demo-simulation") and (
        args.age is None or args.bw is None or args.sex is None
    ):
        _parser().error("dry-run and demo-simulation require --age, --bw, and --sex")
    if args.mode != "demo-simulation" and args.publish_demo:
        _parser().error("--publish-demo is valid only with demo-simulation mode")
    if args.mode != "integration-test" and args.authorize_prototype_publish:
        _parser().error(
            "--authorize-prototype-publish is valid only with integration-test mode"
        )
    try:
        record = execute(args, data_root=args.data_root)
    except Exception as exc:
        print(
            json.dumps(
                {"status": _error_status(exc), "error": sanitize_error(exc)},
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps(record, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
