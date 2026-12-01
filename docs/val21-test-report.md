# VAL-21 offline test report

## Result

**PASS — 103 passed, 0 failed, 0 skipped.** The final offline validation ran in
GitHub Actions on Ubuntu with Python 3.12.16. The tested implementation revision
was `c2b853dd82f996a7fc656cfd91ea107541e20f6d` on
`val21-cloud-analytics-hardening`.

Actions run: [46586542155](https://github.com/itsarin1/broiler-cloud-analytics/actions/runs/46586542155).

## Runtime and model regression

Pinned packages installed successfully:

| Package | Version |
|---|---:|
| pytest | 8.3.5 |
| NumPy | 2.5.4 |
| pandas | 3.0.6 |
| scikit-learn | 1.9.1 |
| SciPy | 1.18.1 |
| joblib | 1.6.0 |

The full repository pytest suite included the existing ML-2 model-load, digest
verification, inference, and Blynk-client regression tests. Both original model
artifacts loaded under the protected SHA-256 variables and pinned library versions;
no `InconsistentVersionWarning` or compatibility error was reported. Neither model
artifact or training code was changed.

The first Actions attempt exposed missing ML-2 digest variables in the new
Cloud Analytics test job and three incorrect new-test expectations. The workflow
now passes the same protected digest variables as the ML-2 workflow, and the
expectations reflect feed-refill reset behavior. The subsequent complete run
passed.

## Offline dry-run and artifacts

The workflow executed `dry-run` after the test suite. It made no Blynk requests and
reported `SIMULATION / DEMO` / `NOT PUBLISHED`. The synthetic fixture produced
THI **72.76** on V16; feed disappearance, requirement, representative weight,
performance metrics, and forecast remained `INSUFFICIENT DATA` because the dry-run
has no valid measurement history or configured target/weight contract.

Artifact `cloud-analytics-offline-46586542155-1` contains:

* `observations.csv` — labelled synthetic record with inputs, outputs, units,
  configuration, validity, and publication status.
* `latest_run.json` — complete latest run record.
* `state.json` — isolated dry-run state.

`daily_summary.csv` was not created because no daily rollover occurred. The files
are stored under the workflow's dry-run artifact directory and are not committed
to production or prototype history.

## Not tested / blockers

No live or prototype Blynk read/write, ESP32 integration, actuator interaction,
physical scale validation, or biological validation was performed. Live mode
remains fail-closed because reliable source measurement timestamps are unavailable.
Representative-weight calculations remain gated on an approved sampling contract;
feed requirements remain unavailable until a documented source and matching age
are configured. Candidate status pins V42/V43 remain unallocated pending approval.
