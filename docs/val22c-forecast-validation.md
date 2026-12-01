# VAL-22C-A — Offline Temperature Forecast Validation

## Scope and result

This is synthetic functional validation of the existing forecast implementation in `cloud_analytics.py`. No production behavior was changed. The validation branch adds tests only; it does not change `analytics.py`, workflow configuration, Blynk configuration, firmware, ML-1/ML-2 artifacts, or existing prototype history.

The final offline GitHub Actions run [46589654930](https://github.com/itsarin1/broiler-cloud-analytics/actions/runs/46589654930) completed successfully on commit `97232ae64960bd7fd7b37d06167c835f356314ca`. The full suite reported **123 passed, 0 failed, 0 skipped**. Every scenario below was evaluated at `2026-12-01T05:00:00Z`; valid forecasts target `2026-12-01T05:30:00Z`.

## Forecast contract

The implementation parses timezone-aware timestamps, rejects future timestamps and invalid temperatures, filters to the 90-minute history window, keeps the last valid value for duplicate instants, sorts by timestamp, and fits a least-squares linear regression. It requires at least three unique observations spanning at least 10 minutes; the latest sample must be no more than 10 minutes old. At most 18 observations are used. The output is projected 30 minutes from the latest observation and rounded to two decimal places. Predictions outside 0–60 °C are rejected.

## Scenario results

All timestamps below are UTC on 2026-12-01. For rows with multiple observations, each `time / temperature` pair is an input sample. “Actual” is the returned function value; `None` means no forecast is produced.

| Scenario | Inputs | Expected prediction/status | Actual prediction/status | Result |
|---|---|---|---|---|
| Stable | 04:40 / 25, 04:50 / 25, 05:00 / 25 °C | 25.00 °C / VALID | 25.00 °C / VALID | PASS |
| Increasing | 04:40 / 20, 04:50 / 22, 05:00 / 24 °C | 30.00 °C / VALID | 30.00 °C / VALID | PASS |
| Decreasing | 04:40 / 30, 04:50 / 28, 05:00 / 26 °C | 20.00 °C / VALID | 20.00 °C / VALID | PASS |
| Out of order | 05:00 / 24, 04:40 / 20, 04:50 / 22 °C | 30.00 °C / VALID | 30.00 °C / VALID | PASS |
| Irregular intervals | 04:30 / 20, 04:50 / 22, 05:00 / 23 °C | 26.00 °C / VALID | 26.00 °C / VALID | PASS |
| Insufficient observations | 04:40 / 20, 05:00 / 22 °C | None / INSUFFICIENT DATA | None / INSUFFICIENT DATA | PASS |
| Span below 10 minutes | 04:55 / 20, 04:58 / 21, 05:00 / 22 °C | None / INSUFFICIENT DATA | None / INSUFFICIENT DATA | PASS |
| Stale latest observation | 04:35 / 20, 04:45 / 21, 04:49 / 22 °C | None / STALE | None / STALE | PASS |
| Duplicate timestamp | 04:40 / 20, 04:50 / 22, 04:50 / 24 (last valid duplicate), 05:00 / 26 °C | 35.33 °C / VALID | 35.33 °C / VALID | PASS |
| Invalid temperature | 04:40 / 20, 04:50 / 22, 05:00 / 24, 04:55 / 100 °C (excluded) | 30.00 °C / VALID | 30.00 °C / VALID | PASS |
| Forecast above allowed range | 04:40 / 50, 04:50 / 52.5, 05:00 / 55 °C; raw extrapolation 62.50 °C | None / INVALID | None / INVALID | PASS |

The test suite separately checks the 90-minute history window and 30-minute forecast horizon. A 03:25 sample (95 minutes old) is excluded; samples at 04:30 / 20, 04:45 / 22, and 05:00 / 24 °C produce 28.00 °C for 05:30.

## Publication and persistence checks

- **V17 suppression:** three `process_snapshot` cases verified that insufficient history, an out-of-range forecast, and an invalid current temperature do not return V17.
- **History isolation:** a prototype temperature observation was visible to the prototype store and absent from the dry-run store.
- **Prototype staging:** the workflow’s actual allow-listed staging loop ran in temporary Git repositories. Missing optional `daily_summary.csv`, missing `state.json`, and both files present were covered; only existing approved paths were staged.
- **Offline workflow:** dry-run completed with `SIMULATION / DEMO` and `NOT PUBLISHED`. The summary states that offline fixture runs make no Blynk requests. Prototype integration and persistence steps were skipped.
- **Artifact:** [`cloud-analytics-offline-46589654930-1`](https://github.com/itsarin1/broiler-cloud-analytics/actions/runs/46589654930/artifacts/15458498452) contains `latest_run.json`, `observations.csv`, and `state.json`. Its JSON marks the record as `dry-run`, has no measurement timestamp, and records the forecast as `INSUFFICIENT DATA`; only V16 was produced by that separate synthetic run.
- **Existing prototype data:** unchanged. The branch diff from `main` contains only the new VAL-22C test file and this report.

## Interpretation and limitations

These are deterministic synthetic functional checks of the code path, not field observations or biological validation. They do not measure real-world forecast accuracy and provide no basis for MAE or RMSE. The offline dry-run is a separate synthetic fixture and must not be interpreted as measured or forecast temperature evidence.
