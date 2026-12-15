# Original Si AIyam repository inventory

## Baseline and scope

The audit baseline is `origin/main` at
`ee81076dbb173063e4025a6ccc2d45470c47bf2f`. The inventory below compares that
commit with locally accessible project files and tracked remote branches. The
current candidate branch is
`aisyahmursalaat-feature-original-project-completion`; this work is not merged
to `main`.

The Campus Server Logger source comes from
`feature/campus-server-dual-storage` at
`17e9c3b98d30fdbbbb172c4a02044aaf2d8f63f4`. The branch's complete tracked
`campus_server/` directory was absent from the baseline and is copied without
changing its implementation. No active server was accessed.

## Component status

"Before" describes the baseline and source discovery. "Candidate branch" says
what is available in this change, without implying that a pending pull request
is already part of `main`.

| Component | Before | Candidate branch / evidence |
|---|---|---|
| Cloud Analytics | EXISTS IN MAIN | Existing `cloud_analytics.py`, `analytics.py`, documentation, data, and workflow retained unchanged. |
| Environmental Forecasting | EXISTS IN MAIN | Existing Cloud Analytics path and documentation retained unchanged. |
| Performance Analytics | EXISTS IN MAIN | Existing `performance/` implementation and data retained unchanged. |
| ML2 Inference | EXISTS IN MAIN | Existing `ml2/` inference path retained unchanged. |
| ML2 Training Dataset | EXISTS IN MAIN | Existing `ml2/datasets/` files retained unchanged. |
| ML2 Joblib Models | EXISTS IN MAIN | Existing `ml2/models/` files retained unchanged. |
| GitHub Telemetry Logger | EXISTS IN MAIN | Existing logger, data, workflow, and documentation retained unchanged. |
| Unit Testing | EXISTS IN MAIN | Existing tests and workflows retained unchanged. |
| Campus Server Logger | EXISTS IN OTHER BRANCH | Copied into `campus_server/` from the verified branch commit above; tests use mocked responses. |
| Original Arduino IDE V4.2 Firmware | FOUND LOCALLY — ORIGINAL | `edge/KandangAyamV42_ML1Dashboard/`; local sketch copy only has credentials moved to an ignored `secrets.h` include. |
| Fuzzy Logic ESP32 | FOUND LOCALLY — ORIGINAL | Embedded in the V4.2 sketch; no separate fuzzy-logic source file was found. |
| ML1 `gas_model.h` | FOUND LOCALLY — ORIGINAL | Two distinct headers preserved by role: the V4.2 companion header and the deliverables header. Their test-vector agreement differs; see ML1 findings below. |
| ML1 Training Dataset | FOUND LOCALLY — ORIGINAL | Raw and cleaned CSVs copied unchanged to `ml1/datasets/`; actual counts differ from the supplied reference. |
| ML1 Training Notebook | FOUND LOCALLY — ORIGINAL | Original notebook copied unchanged to `ml1/ML1_Gas_Prediction.ipynb`; parsed, not executed. |
| ML1 Model Evaluation | FOUND LOCALLY — ORIGINAL | Supplied reports, plots, model comparison, and vectors copied unchanged to `ml1/evaluation/`. |
| ML1 Export Script | FOUND LOCALLY — ORIGINAL | Original `export_model.py` copied to `ml1/export_model.py`; not run. |
| Watchdog | NOT FOUND | No standalone original implementation was found in the baseline, tracked branches, local project directories, or source history searched. |
| Dashboard Sync Python | NOT FOUND | No original Python sync implementation was found in the inspected local files or tracked branches. |
| Google Apps Script | NOT FOUND | No `Code.gs` or verified original Apps Script source was found in the inspected files or branches. |
| HTML, CSS, JavaScript Dashboard | VERSION UNVERIFIED | A local `SiAIyam_Public_V2_Preview.html` exists, but its original-project provenance was not verified; it is excluded. The original firmware documents Blynk integration. |

The exact V4.2 firmware source and its adjacent `gas_model.h` were selected by
their filenames, in-source version markers, companion README, and exact header
checksum match. No V4.3 Exhibition sketch, `secrets.h`, exhibition dashboard,
or exhibition configuration was copied. The V4.3 source folders and the
unverified public-preview HTML remain unresolved/excluded candidates.

## ML1 verification findings

| Item | Observed value |
|---|---|
| Raw dataset | 2,955 rows; three `session_id` values |
| Repeated `(session_id, timestamp, adc)` keys | 857 |
| Supplied cleaned dataset | 2,098 rows; zero repeated keys |
| Test vectors | 337 rows |
| Supplied classification report | 64.69% accuracy; 69.09% macro F1 |
| Deliverables header | Depth 6, 33 leaves; tree outputs match all 337 supplied `python_pred` values |
| V4.2 firmware header | Depth 6, 23 leaves; tree outputs match 152/337 supplied `python_pred` values |
| Joblib model | Copied unchanged; SHA-256 `648a0b48f41946496fa580f6c2d3372fd122450074cae85fd9aecaeaff74a90d`; deserialization not performed because `joblib` is unavailable |

The observed row counts and evaluation differ from the supplied reference
(1,039 removed rows, 1,916 clean rows, 1,579 training rows, 91.69% accuracy,
76.43% macro F1, and six experimental cycles). Those reference values were not
substituted for the checked-in evidence. The two headers are kept in separate
locations and must not be interchanged. The tree comparison is a static
interpreter of the generated decision branches, not a native C++ runtime test.
No training, retraining, or model regeneration was performed.

## Added files

- ML1: `ml1/README.md`, `ml1/README.source.md`, `ml1/ML1_Gas_Prediction.ipynb`,
  `ml1/export_model.py`, `ml1/requirements.txt`,
  `ml1/datasets/dataset_gas_raw.csv`,
  `ml1/datasets/dataset_gas_clean.csv`,
  `ml1/models/model_decision_tree.joblib`,
  `ml1/firmware/gas_model.h`,
  and the five files in `ml1/evaluation/`.
- Edge firmware: `edge/README.md`,
  `edge/KandangAyamV42_ML1Dashboard/KandangAyamV42_ML1Dashboard.ino`,
  `edge/KandangAyamV42_ML1Dashboard/gas_model.h`,
  `edge/KandangAyamV42_ML1Dashboard/README.txt`,
  `edge/KandangAyamV42_ML1Dashboard/secrets.example.h`, and its
  sketch-local `.gitignore`.
- Campus logger: the nine original tracked files under `campus_server/`,
  including its isolated tests and runtime directory placeholders.
- Architecture documentation: this inventory and
  [`original-system-architecture.md`](original-system-architecture.md).

## Validation and unresolved items

- Existing source files, datasets, models, evaluation records, workflows, and
  root documentation were not edited.
- The candidate firmware copy was scanned and its credential values were
  replaced with an ignored local configuration include. The example contains
  placeholders only.
- Notebook JSON structure and supplied CSV row counts were checked. Notebook
  execution, model deserialization, native C++ compilation, Arduino
  compilation, and hardware testing were not performed.
- The Campus Server tests are isolated offline tests with fake HTTP responses;
  the logger and its one-shot mode were not run against Blynk.
- The Campus Server unit tests passed (13 tests) with `tzdata` supplied only in
  the temporary test environment. On this Windows host, the standard-library
  `zoneinfo` module had no system time-zone database without that package; no
  dependency manifest was changed.
- The unaffected offline regression subset passed (144 tests, 31 subtests).
  The full suite could not be collected because Application Control blocked a
  scikit-learn native DLL. ML2-dependent tests were therefore not run.
- No V4.2 sketch compiler was available in the audit environment. The
  additional 47 KB `Downloads/gas_model.h`, which has no established
  relationship to the V4.2 source or ML1 deliverables, was not included.
- Watchdog, Dashboard Sync Python, and Google Apps Script remain not found.
  The local public-preview dashboard remains version-unverified and excluded.
- No root README change was made. A separate documentation-only link to the
  new inventory and architecture pages can be considered later.
