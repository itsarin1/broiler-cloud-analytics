# ML-1 gas-phase classification artifacts

This directory contains the locally supplied ML-1 notebook, dataset, model,
evaluation outputs, and exporter. The source README is retained separately as
[`README.source.md`](README.source.md). No training or artifact regeneration was
performed.

## Files

- `datasets/`: original raw and cleaned CSV files.
- `models/model_decision_tree.joblib`: original serialized model.
- `evaluation/`: supplied report, plots, comparison table, and test vectors.
- `firmware/gas_model.h`: header supplied with the deliverables, paired with
  their test vectors.
- `ML1_Gas_Prediction.ipynb`: original notebook, including its original outputs.
- `export_model.py` and `requirements.txt`: original export script and package
  requirements.

The exporter uses paths relative to its current working directory. To keep
generated output outside this repository, copy the script and model into a
temporary directory before running it. For example, from the repository root
in PowerShell:

```powershell
$work = Join-Path $env:TEMP "si-aiyam-ml1-export"
New-Item -ItemType Directory -Force $work | Out-Null
Copy-Item .\ml1\export_model.py $work
Copy-Item .\ml1\models\model_decision_tree.joblib $work
Push-Location $work
python .\export_model.py
Pop-Location
```

The notebook was parsed as JSON but not executed. One cell conditionally
installs `python-docx`; use an isolated Python environment if running it.

## Integrity and version findings

The supplied raw CSV has 2,955 rows. There are 857 repeated
`(session_id, timestamp, adc)` keys; the supplied cleaned CSV has 2,098 rows
with no repeated keys and three distinct session IDs. These do not match the
provided reference values of 1,039 removed rows, 1,916 cleaned rows, or six
experimental cycles. The test-vectors file has 337 rows.

The supplied classification report records 64.69% accuracy and a 69.09% macro
F1-score, not the reference values of 91.69% and 76.43%. Its predictions match
218 of 337 labels. These historical artifacts are preserved as supplied.

Two different headers were found and are intentionally kept separate:

| Header | Source and observed shape | Test-vector comparison |
|---|---|---|
| `firmware/gas_model.h` | Deliverables folder; depth 6, 33 leaves | Its decision-tree conditions match all 337 supplied `python_pred` values. |
| `../edge/KandangAyamV42_ML1Dashboard/gas_model.h` | Exact header used by the original V4.2 sketch; depth 6, 23 leaves | Its decision-tree conditions match 152 of 337 supplied `python_pred` values. |

Both headers use the eight documented features and map classes 0-3 to
Baseline, Stimulus, Peak, and Recovery. The static comparison interprets the
generated tree conditions from the source; it is not a native C++ compile or
execution. The joblib model was not deserialized because `joblib` is not
available in the system Python during the audit. It was not deserialized in
the temporary test environment either. Therefore exact compatibility with that
binary is not independently established. The conflicting reference metrics,
row counts, and header versions remain unresolved; none were changed.

ML-1 classifies relative gas-signal phases. It is not a calibrated NH3
concentration measurement or an ammonia-ppm estimator.
