# ML-2 Broiler Growth and Feed Prediction

## Overview and architecture

ML-2 is an experimental, cloud-only inference path. It reads V3 (body-weight input), V22 (age), and V31 (sex) from Blynk, validates them, and applies the supplied Gradient Boosting artifacts. It publishes only ML-2 outputs V20, V27, V32-V37. It does not control actuators and never writes ML-1 pins, actual ADG/FCR pins V13/V14, or input pins V3/V22/V31.

```text
ESP32 / manual Blynk inputs
        -> Blynk External HTTP API
        -> GitHub Actions (Python 3.12, ML-2 inference)
        -> V20, V27, V32-V37 and file-based history
```

Cloud Analytics remains a separate Blynk/GitHub Actions path. Its five-minute schedule is offline dry-run only; live Cloud Analytics currently fails closed because Blynk pin reads do not provide reliable source timestamps. Legacy history files are preserved but invalid all-zero records are excluded. Cloud Analytics never writes V19 or actuator pins. See [`docs/cloud-analytics.md`](../docs/cloud-analytics.md) for its ownership table, formulas, data provenance, and test boundaries. The ML-2 model artifacts, pin ownership, dependency pins, and validated inference behavior remain unchanged.

## Model, source data, and limitations

The repository includes the provided `model_bobot.joblib` and `model_pakan.joblib` without modifying or retraining them. Both serialized artifacts identify scikit-learn 1.9.1 and the `Gradient Boosting` estimator. Runtime loading checks the artifact structure, target, estimator type, exact feature order, and serialization warning.

| Artifact | SHA-256 |
|---|---|
| `ml2/models/model_bobot.joblib` | `F1A4BD7BFA73AF60CAF6DA53AD58B61116354BAE84D5B7349248C68E7DED6D9A` |
| `ml2/models/model_pakan.joblib` | `6A58B2042545EAD4541355C4E7917A64C805897CAD48860E0779D7E26B363682` |

The model inputs, in required order, are `age_start_d`, `bw_start_g`, `sex_M`, and `interval_days`. The targets are interval-end body weight (g) and interval feed intake (g/bird). Supported start ages are 0, 7, 14, 21, 28, and 35 days; intervals are seven days except the final five-day interval from age 35 to 40. V27 is feed per bird for the whole interval, not a daily total. ADG is predicted weight gain divided by interval days; period FCR is interval feed divided by weight gain. FCR is unavailable when weight gain is not positive.

The input dataset is documented as a transcription of a published Cobb 500 study (Veterinary World 2026;19(10):4569-4588, DOI [10.14202/vetworld.2026.4569-4588](https://doi.org/10.14202/vetworld.2026.4569-4588)). The original study is reported as 828 birds in four groups. The checked-in ML dataset contains 24 group-level aggregate rows across six intervals, not individual-bird observations. The project documentation reports Leave-One-Group-Out CV across the four groups, but this checkout contains no training notebook/script, fold assignments, or held-out prediction records; those results could not be independently reproduced in this audit. Treat the comparison table below as historical reported results, not a fresh evaluation of the serialized artifacts.

| Target | Gradient Boosting (MAE / RMSE / R²) | Age/sex baseline (MAE / RMSE / R²) | Interpretation |
|---|---:|---:|---|
| Interval-end weight (g) | 28.339 / 42.754 / 0.996 | 26.596 / 36.216 / 0.997 | Historical report: baseline is slightly better; do not claim ML superiority. |
| Interval feed (g/bird) | 60.865 / 84.616 / 0.902 | 68.667 / 90.505 / 0.888 | Historical report: Gradient Boosting is better on this target. |

The source dataset contains no daily temperature, humidity, or NH3 measurements. This model cannot establish causal environmental effects, infer ammonia concentration, or claim generalization to another farm. It is a proof of concept. The prototype does not contain live chickens; an object weighed on its scale is not automatically a valid biological input.

## Inputs, validation, and Blynk datastreams

| Direction | Pin | Meaning | Validation / limit |
|---|---|---|---|
| Input | V3 | Representative group-mean starting weight (g) | Must be within the exact observed age-and-sex-specific training range; individual-bird weights and extrapolation are unsupported. |
| Input | V22 | Start age (days) | Finite whole number in `{0, 7, 14, 21, 28, 35}`. |
| Input | V31 | Sex | `0`/`F` is female; `1`/`M` is male. Unknown values are rejected. |
| Output | V20 | Predicted weight (g) | 0-10,000. |
| Output | V27 | Predicted interval feed (g/bird) | 0-10,000. |
| Output | V32 | Predicted ADG (g/day) | 0-500. Negative gain is recorded but not written to this non-negative datastream. |
| Output | V33 | Predicted period FCR | 0-10; omitted when gain is not positive. |
| Output | V34 | Target age (days) | 0-40. |
| Output | V35 | ML-2 status | Informative state; distinguishes simulation, success, invalid input, offline device, model/API errors, and partial update. |
| Output | V36 | Prediction interval (days) | 0-7. |
| Output | V37 | Last successfully published prediction time | ISO 8601 UTC timestamp with `+00:00`. |

`ml2/config.py` is the single source of truth for pin assignments. The client refuses to write any pin outside the eight ML-2 outputs. In particular, it never modifies V13/V14, ML-1 V26/V28-V30/V38-V41, or the V3/V22/V31 inputs. Prediction ranges are checked before publication. The V3 feature in the source dataset is an aggregate group mean; the software cannot verify that an operator-provided value is a representative flock mean, so live input remains a material provenance limitation. If gain is not positive, FCR is `null` in history and V33 is left unchanged; if ADG is negative, V32 is also left unchanged and V35 explains why. No invalid value is replaced with zero.

The checked-in aggregate training rows yield these narrow age-and-sex-specific
starting-weight ranges. They represent only two treatment-group means per
age/sex combination, not individual-bird ranges:

| Start age (days) | Male range (g) | Female range (g) |
|---:|---:|---:|
| 0 | 46.60–46.65 | 46.60–46.65 |
| 7 | 140.51–149.30 | 140.05–150.47 |
| 14 | 347.79–362.83 | 337.36–357.07 |
| 21 | 749.66–781.47 | 657.40–702.53 |
| 28 | 1266.68–1275.39 | 1080.39–1097.25 |
| 35 | 1728.96–1775.46 | 1449.59–1454.43 |

Inference checks the sex-specific range against the broader age range recorded
in the verified model artifact, then rejects values outside the observed band
instead of accepting a 0.7–1.3× extension and returning a successful
extrapolation with only a warning. This conservative guard does not validate
real flock inputs; a compatible representative weighing protocol and provenance
are still required.

Publication marks V35 `RUNNING`, writes and reads back the available numeric
outputs, creates V37 after those read-backs, writes and verifies it, then writes
and verifies the final V35 status. A failed write or read-back attempts to mark
V35 `PARTIAL UPDATE` (or
`API ERROR` when no prediction output was written) and verifies that status.
If the failure status itself cannot be verified, the execution is still
recorded as failed; existing Blynk values are not cleared or replaced with
zero. The telemetry logger treats V32/V33 as unavailable when V35 says they
were left unchanged, and it does not treat a successful-looking V35 alone as
proof: it also requires a recent timezone-aware V37 and a complete set of
status-required outputs. V37 is publication time, not sensor measurement
time. Because the logger cannot verify the provenance/freshness of the V3
input from Blynk, even a coherent prediction is not included in validated
biological-measurement aggregates. Blynk does not provide an atomic
multi-datastream transaction, so the RUNNING/final-status sequence reduces
but cannot eliminate mixed snapshots seen by concurrent readers or writers.
It is a conservative publication marker, not a transaction guarantee.

### Input freshness

The current firmware does not provide an input-measurement timestamp. An online ESP32 therefore does not prove that the V3 reading is recent. Live execution requires the operator to set the `confirm_input_fresh` workflow input after manually confirming the age, weight, and sex values are current and biologically meaningful. This confirmation is a human safeguard, not automatic freshness detection. Do not use prototype-object weights as chicken measurements.

## Installation and dependency compatibility

Use Python 3.12 and install the isolated ML-2 requirements:

```powershell
python -m pip install -r ml2\requirements.txt -r ml2\requirements-test.txt
python -m ml2.inference_ml2
```

`ml2/requirements.txt` pins the package versions recorded by the supplied ML-2 requirements: NumPy 2.5.4, pandas 3.0.6, scikit-learn 1.9.1, SciPy 1.18.1, and joblib 1.6.0. The supplied notebook reports Python 3.12.3, and the original model bytes contain scikit-learn 1.9.1 serialization metadata. PyPI metadata and Linux CPython 3.12 wheels were checked for these exact versions; NumPy and SciPy require Python 3.12. Matplotlib is omitted because inference does not use it. Root Cloud Analytics now uses only the Python standard library; ML-2 dependencies remain isolated in `ml2/requirements.txt`.

Model files are trusted project assets because joblib/pickle loading can execute code. Before deserialization, `load_models()` verifies each artifact against the protected repository-variable SHA-256 values in GitHub Actions, then deserializes those same verified bytes. Actions fails closed if either digest variable is missing. Local runs use the matching hashes pinned in `ml2/config.py`. Model digest changes must be reviewed together with the artifact; do not approve unreviewed model uploads or digest changes. The loader also rejects missing artifacts, incompatible package versions, `InconsistentVersionWarning`, a changed estimator/target, or an unexpected feature order. No retraining or fallback/dummy model is used.

## GitHub Actions setup and execution

The manually triggered workflow is `.github/workflows/ml2.yml`, named **ML-2 Broiler Growth and Feed Prediction**. It uses Python 3.12, installs only ML-2 dependencies, validates the artifacts, runs the test suite, executes the selected mode, writes a summary, and uploads `data/ml2/` as a 90-day artifact. It is not scheduled.

Configure repository settings without adding credentials to files:

| Setting | Required | Purpose |
|---|---|---|
| Secret `BLYNK_TOKEN` | Live; demo only when publishing | Blynk device token. Never print or store it in history. |
| Variable `BLYNK_BASE_URL` | Optional | Blynk Cloud host; defaults to `https://blynk.cloud`. Both `blynk.cloud` and `https://blynk.cloud` forms are accepted. |
| Variables `ML2_MODEL_BOBOT_SHA256`, `ML2_MODEL_PAKAN_SHA256` | Required for Actions | Protected, non-secret SHA-256 digests for the supplied model files. Keep these values outside branch-controlled source and update only after model review. |
| Variable `ML2_HISTORY_ENABLED` | Optional, defaults off | Set to `true` to persist successful live history in the repository. |
| Variable `ML2_DEMO_PUBLISH_ENABLED` | Optional, defaults off | Must be `true` in addition to the explicit `publish_demo` workflow input to allow demo writes. |
| Variable `ML2_MODEL_VERSION` | Optional | Non-secret version label, default `gb-cobb500-lolocv-v1`. |

The default execution mode is `dry-run`; it does not construct a Blynk client or use a token. The workflow's sample age/weight/sex values are explicit simulation inputs and are stored only under the dry-run history directory.

### Dry-run

Run locally without ESP32 or Blynk:

```powershell
python -m ml2.blynk_ml2 --mode dry-run --age 21 --bw 750 --sex M
```

Or dispatch the workflow with `execution_mode=dry-run`. The result includes predicted weight, interval feed, ADG, period FCR (or `null`), target age, validation status, and warnings. It does not publish to Blynk.

### Live Blynk test

1. Add `BLYNK_TOKEN` as a GitHub Actions secret and, if needed, set `BLYNK_BASE_URL` as a variable. Confirm the V3/V22/V31 datastreams and their existing mapping in the Blynk template.
2. Ensure V3 is a current biologically plausible average chicken weight, V22 is one of the supported ages, and V31 is `0` or `1`. Because the firmware has no freshness timestamp, manually confirm the inputs.
3. Dispatch the workflow with `execution_mode=live` and `confirm_input_fresh=true`. Leave `publish_demo=false`.
4. Review the run log and artifact. A successful complete read-back reports `SUCCESS` (or `SUCCESS | ...` for unavailable derived metrics) and updates V37. `PARTIAL UPDATE` or `API ERROR` is not success; the previous prediction values may remain and must be treated as stale.
5. Verify V20, V27, V32, V33 (when gain is positive), V34, V35, V36, and V37. Confirm V13/V14 and every ML-1 pin are unchanged. No live Blynk test has been performed as part of this implementation.

The workflow never runs live inference when dry-run is selected. Live inference reads Blynk V3/V22/V31 and ignores workflow simulation values. When the device is offline or any input is invalid, it does not invoke the models or publish prediction numbers.

### Demo simulation

Use `execution_mode=demo-simulation` with explicit sample inputs. By default it makes no Blynk request and records `source=simulation` in its separate history. Demo publication requires both `publish_demo=true` and `ML2_DEMO_PUBLISH_ENABLED=true`; V35 then says `SIMULATION / DEMO`. The code never writes simulated values into V3/V22/V31, and demo records are excluded from live-history persistence.

## Historical storage and errors

| Path | Contents |
|---|---|
| `data/ml2/predictions.csv` | Append-only live prediction records with stable `prediction_id`. |
| `data/ml2/latest_prediction.json` | Latest valid live prediction and publication status. |
| `data/ml2/execution_log.csv` | Sanitized live execution outcomes; credentials are not stored. |
| `data/ml2/dry_run/` | Separate dry-run CSV, latest JSON, and log. |
| `data/ml2/demo/` | Separate simulation CSV, latest JSON, and log. |
| `data/ml2/integration_test/` | Prototype-only integration CSV, latest JSON, and execution log; uploaded as a separate Actions artifact and never merged into live history. |

Repeated inference with unchanged source, input, and model version reuses the same ID and does not append another prediction row. Actions artifacts retain each run's result. When `ML2_HISTORY_ENABLED=true`, a separate job with `contents: write` merges only live artifact records into the latest repository history, deduplicates IDs, and commits without force-pushing. It shares the existing `kandang-analytics` concurrency group to avoid racing the legacy analytics commit. Dry-run/demo histories are never merged into live repository history.

The Blynk client enforces HTTPS, a Blynk Cloud hostname, timeout, bounded retry/backoff for transient failures and rate limits, HTTP status checks, response parsing, datastream ranges, and output read-back. Errors and logs omit request URLs and tokens. Statuses distinguish invalid age/weight/sex, outside-domain input, offline device, model failure, API failure, and partial publication. Existing output values are not cleared to zero on failures.

## Tests and verification status

Automated tests are in `tests/` and use the real supplied artifacts for model inference plus mocked Blynk APIs for network behavior. The workflow runs them before inference. Tests cover artifact loading, the valid male/female and final-interval inputs, invalid ages/weights/sex, offline behavior, API errors, output pin restrictions, storage deduplication/source separation, dry-run isolation, partial updates, and prototype integration input/auth/output/history behavior.

| Check | Result |
|---|---|
| Ubuntu / Python runtime | PASS — Python 3.12.16. |
| Pinned dependencies | PASS — NumPy 2.5.4, pandas 3.0.6, scikit-learn 1.9.1, SciPy 1.18.1, and joblib 1.6.0 installed. |
| Original model loading and SHA-256 checks | PASS — both supplied artifacts loaded after integrity verification; no serialization-version warning. |
| ML-2 offline tests | PASS — 61 passed, 0 failed, 0 skipped, including T01-T08 and mocked prototype Blynk/storage cases. |
| Dry-run, age 21 / 750 g / male | PASS — target 28 days; predicted weight 1268.1 g, feed 774.2 g/bird, ADG 74.0 g/day, and period FCR 1.49. |
| Dry-run Blynk isolation | PASS — no Blynk client is constructed; live and demo-publish steps are skipped on the push workflow. |
| Legacy analytics regression | PASS — `analytics.py`, root `requirements.txt`, the existing analytics workflow, and existing historical data are unchanged. Only the new `data/ml2/` files are added. |
| Live Blynk, ESP32, dashboard read-back, and physical hardware | NOT TESTED — offline validation does not establish live or hardware behavior. |

The GitHub Actions dry-run is successful, but live deployment remains subject to the manual Blynk test above. The Windows-local model-backed run was not used because the local Python/native-library environment is unavailable; the Ubuntu Actions run performed the required model load and inference instead.

## Troubleshooting

- **Model dependency/version mismatch:** use Python 3.12 and reinstall `ml2/requirements.txt`. Do not suppress `InconsistentVersionWarning`, downgrade packages speculatively, or retrain as a compatibility workaround.
- **Model file missing/corrupt:** confirm both normalized paths under `ml2/models/` and compare against the supplied trusted artifacts. Do not create a replacement model.
- **Input outside domain:** verify age, units (grams), sex mapping, and that V3 is a real biologically meaningful average. For example, a 102 g reading at age 21 is outside this model's input domain and must be rejected.
- **Device offline / stale inputs:** check Blynk hardware connectivity, manually refresh V3/V22/V31, and re-run only after confirming freshness.
- **API ERROR / PARTIAL UPDATE:** check Blynk token/host, connectivity, rate limits, and the run's sanitized log. Compare V35/V37 and treat earlier output values as stale until a successful read-back.
- **History was not committed:** verify `ML2_HISTORY_ENABLED=true`, the workflow completed successfully, and the persistence job had its scoped `contents: write` permission. The Actions artifact is still the run record.

## Prototype integration test

The `integration-test` workflow mode reads current values directly from Blynk V3 (weight), V22 (age), and V31 (sex), applies the supplied verified models and normal validation, then publishes only ML-2 output datastreams V20, V27, V32-V37. On success V35 is exactly `PROTOTYPE / TEST`; available prediction outputs are written and read back before V37, and the final V35 status is written and verified after V37. If any publication step fails, the runner records a partial/failed result and attempts to replace the in-progress status with `PARTIAL UPDATE`. This mode does not write simulated inputs, production live history, actual ADG/FCR, ML-1 pins, or actuator controls.

Before dispatching, manually refresh and inspect the prototype's V3/V22/V31 values and confirm they are biologically meaningful inputs in the model's training domain. In GitHub Actions, choose `execution_mode=integration-test` and explicitly set both `confirm_prototype_inputs_fresh=true` and `authorize_prototype_publish=true`. Either confirmation left false prevents the integration command from running. The mode intentionally publishes to the configured ML-2 outputs, so use it only when that test publication is authorized. Do not hardcode expected sample readings; the workflow always reads the current Blynk datastreams.

The run writes `integration_test_results.csv`, `latest_integration_test.json`, and `execution_log.csv` under `data/ml2/integration_test/`; that directory alone is uploaded as the integration artifact. Test rows contain the observed inputs, predictions when available, timestamp, execution/publication status, and sanitized error details. Even invalid input attempts are recorded in this isolated directory. The live-history persistence job only runs for `execution_mode=live`.

## Rollback

1. Stop live dispatches and leave `ML2_HISTORY_ENABLED` unset/false. To disable demo writes, leave `ML2_DEMO_PUBLISH_ENABLED` unset/false.
2. If reverting the deployment change, remove only `.github/workflows/ml2.yml` and the ML-2 source/docs/model additions from the deployment commit or revert that commit. Do not remove `analytics.py`, `.github/workflows/analytics_schedule.yml`, root `requirements.txt`, or pre-existing `data/` history.
3. Preserve `data/ml2/` history and Actions artifacts unless an explicit retention decision is made. Do not clear Blynk output pins to zero; use V35 and V37 to identify stale predictions.
