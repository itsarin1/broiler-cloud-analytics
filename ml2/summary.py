"""Write a concise, token-free GitHub Actions step summary."""

import csv
import json
import os
from pathlib import Path

from ml2.config import ROOT


def main():
    mode = os.environ.get("EXECUTION_MODE", "dry-run")
    folder = {
        "dry-run": "dry_run",
        "demo-simulation": "demo",
        "live": "",
        "integration-test": "integration_test",
    }.get(mode, "dry_run")
    result_name = (
        "latest_integration_test.json"
        if mode == "integration-test"
        else "latest_prediction.json"
    )
    path = ROOT / "data" / "ml2" / folder / result_name
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_file:
        return
    lines = ["## ML-2 prediction", "", f"- Execution mode: `{mode}`"]
    log_path = ROOT / "data" / "ml2" / folder / "execution_log.csv"
    if log_path.exists():
        with log_path.open(newline="", encoding="utf-8") as file:
            attempts = list(csv.DictReader(file))
        if attempts:
            lines.append(
                f"- Latest execution: `{attempts[-1].get('execution_status', 'unknown')}`"
            )
            if attempts[-1].get("error_code"):
                lines.append(f"- Error code: `{attempts[-1]['error_code']}`")
    if path.exists():
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lines.extend(["- Result: prediction history is not valid JSON"])
        else:
            if mode == "integration-test":
                lines.extend(
                    [
                        f"- Input age: `{result.get('age_input_days', 'n/a')} days`",
                        f"- Input weight: `{result.get('weight_input_g', 'n/a')} g`",
                        f"- Input sex: `{result.get('sex_input', 'n/a')}`",
                        f"- Execution status: `{result.get('execution_status', 'unknown')}`",
                        f"- Publication status: `{result.get('publication_status', 'unknown')}`",
                        f"- Predicted weight: `{result.get('weight_predicted_g', 'n/a')} g`",
                        f"- Predicted feed: `{result.get('feed_predicted_g_per_bird', 'n/a')} g/bird/interval`",
                        f"- Timestamp: `{result.get('timestamp', 'n/a')}`",
                    ]
                )
            else:
                lines.extend(
                    [
                        f"- Source: `{result.get('source', 'unknown')}`",
                        f"- Inference status: `{result.get('inference_status', 'unknown')}`",
                        f"- Publication status: `{result.get('publication_status', 'unknown')}`",
                        f"- Target age: `{result.get('age_target_days', 'n/a')} days`",
                        f"- Predicted weight: `{result.get('weight_predicted_g', 'n/a')} g`",
                        f"- Predicted feed: `{result.get('feed_predicted_g_per_bird', 'n/a')} g/bird/interval`",
                        f"- Timestamp: `{result.get('timestamp', 'n/a')}`",
                    ]
                )
    else:
        lines.append("- Result: no valid prediction was stored.")
    with Path(summary_file).open("a", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
