# GitHub Blynk telemetry logging

## Status and activation

The independent workflow is `.github/workflows/telemetry_logging.yml`. It
collects read-only Blynk snapshots on a five-minute GitHub Actions schedule and
supports a manually dispatched run. GitHub Actions may delay scheduled starts;
the cron expression is a target cadence, not a real-time guarantee.

Scheduled runs only execute when the repository Actions variable
`TELEMETRY_LOGGING_ENABLED` is exactly `true`. Keep this gate unset or `false`
while production collection is not authorized. The source code does not set
this variable or dispatch the workflow. A manual dispatch also requires
checking `confirm_read_only_collection`. The workflow never publishes to
Blynk datastreams or enables live predictive analytics.

## Architecture

```text
GitHub Actions (every ~5 minutes)
  -> one read-only Blynk /external/api/getAll request
  -> one read-only isHardwareConnected request
  -> schema v1, deduplicated CSV rows
  -> data/telemetry/history_v1.csv
  -> Asia/Jakarta daily roll-up: data/telemetry/daily_summary_v1.csv
  -> commit only these two telemetry paths
```

The Blynk host defaults to `https://blynk.cloud`; configure the existing
`BLYNK_BASE_URL` repository variable to the exact HTTPS host displayed in the
Blynk console if the device uses a regional server. The token comes only from
the existing `BLYNK_TOKEN` repository secret. URLs and response bodies are
never printed. Redirects are rejected. The workflow permission is read-only
except for `contents: write` on this job, needed to commit the two telemetry
files; concurrency serializes scheduled/manual history writes, and safe
fetch/rebase/push retries refuse to overwrite conflicting history.

`TelemetryStore` uses `portalocker==3.2.0` for one cross-platform exclusive
file lock on Windows and Linux. The lock is released in a `finally` block even
when CSV persistence fails. The telemetry workflow installs this pinned
dependency; no second platform-specific lock implementation is retained.
Matching duplicate record IDs are idempotent; reusing an ID for different
rows is rejected. If history append succeeds but daily-summary replacement
fails, retrying that snapshot rebuilds the summary from history. History is
append-only, not atomically replaced, so a process interruption during the
append itself can still require manual inspection.

## Datastream ownership and validation

| Category | Pins | Verified information |
|---|---|---|
| Sensor | V0–V4, V12, V22–V23 | Temperature °C; RH %; MQ-2 raw ADC count; scale weight g; feed inventory g; mortality bird; age day; initial population bird |
| Actuator/control | V5–V9, V18 | Pin category is known; states are accepted only as numeric 0/1. Exact actuator names are not asserted without firmware source. |
| Cloud configuration | V19 | Configuration category is preserved; exact parameter name, unit, and value contract are not documented. |
| Cloud Analytics | V10–V11, V13–V17, V21, V24–V25 | Existing analytics pin meanings and units from `docs/cloud-analytics.md` |
| ML-1 | V26, V28–V30, V38–V41 | Ownership is known, but firmware source is not present; unverified names/units are kept generic. The ingestion validator currently constrains V28/V38/V39 to numeric 0/1 and V41 to integer -1 through 3; -1 is a sentinel, not a successful class. Confirm these encodings against firmware and the Blynk template before live use. |
| ML-2 | V20, V27, V31–V37 | Exact pin contract from `ml2/config.py` / `ml2/README.md` (including V31 input and V35 status) |

All V0–V41 pins are registered; `getAll` values for other pin-shaped keys are
preserved as `unmapped`/`unknown`. Pin names are case-normalized. Identical
duplicates collapse to one value; conflicting duplicates reject the snapshot
instead of choosing an arbitrary value. Integer and binary constraints are
applied only to the checked-in contract; unknown ML-1 semantics remain generic.
V22 age zero is a valid numeric input. V35 must be a non-empty status string of
at most 120 characters. V37 must be a timezone-aware ISO-8601 timestamp.
V2 is always labeled raw ADC count, never ammonia ppm.

## Timestamp, freshness, and daily summary semantics

Each history row separates the collector's UTC and Asia/Jakarta poll timestamps
from `source_measurement_timestamp_utc`. Blynk `getAll` returns stored values
without a reliable source measurement timestamp, so sensor source timestamps
remain blank and their freshness is `UNKNOWN`, including when the device is
offline. Device state is recorded separately. A successful HTTP response,
device connectivity, or repeated value does not establish fresh measurement
data. Value validity and freshness are separate fields.
No stable measurement ID or source timestamp is currently supplied by the
collector, so duplicate/conflicting source timestamps across separate polls
cannot be resolved or safely deduplicated.

Numeric validity, measurement freshness, device connectivity, and data
classification remain separate. The logger labels missing values `MISSING`,
out-of-contract values `INVALID`, and offline device state in `device_status`.
An explicit simulated/prototype status in V35 is applied only to ML-2-owned
rows; it does not classify sensor streams. When no such explicit mode marker
is present, source classification remains `UNKNOWN`. API/network failure rows
are retained as `API_ERROR`; absent values remain JSON `null`, never zero.

The daily CSV is keyed by Asia/Jakarta date and pin. It includes quality/status
counts, plus explicitly labeled `observed_poll_*` statistics for numeric values
whose range is valid but freshness/source remain unknown. These describe
repeated cloud polls, not independent measurements or biological outcomes.
`stale_count` means the number of numerically valid rows with
`freshness_status == STALE`; it is independent of final eligibility and may
overlap offline, simulated, or prototype counts. `unknown_freshness_count` similarly counts
numerically valid rows without a source measurement timestamp.
`invalid_count` counts invalid values or timestamps. These are quality-dimension
counts, not mutually exclusive categories.
Connectivity does not replace freshness: an offline row with an explicitly
stale timestamp can have `device_status=OFFLINE` and
`freshness_status=STALE`, and contributes to both counts. For ML-2 rows,
freshness and `stale_count` refer to V37 publication age, not sensor
measurement freshness.

For ML-2 outputs, V37 is treated only as the prediction publication time used
to assess prediction freshness; it is never copied into
`source_measurement_timestamp_utc`. A prediction row avoids
`record_status=UNVERIFIED` only when V35 exactly matches a supported successful
publication status, V37 is timezone-aware and no more than ten minutes old at
collection, the device is online, and every required output for that status
is present and valid. V32 and/or V33 remain numerically recorded but have
`record_status=UNVERIFIED` when the status says they were left unchanged.
Numeric `value_status` remains independent of prediction availability.
Simulation/prototype predictions and offline records are never eligible.
Even a complete ML-2 publication remains `UNKNOWN_SOURCE` without verified
input provenance; a prediction is not a biological measurement and is not
promoted to `VALIDATED`. Blynk does not provide a verified atomic
multi-datastream transaction here, so a concurrent `getAll` or another writer
may observe a mixed set of values despite the V35 completion marker. The
marker is a conservative gate, not an atomicity guarantee.

`validated_*` aggregates require verified source timestamps, online status,
actual provenance, and valid mapped values. Blynk `getAll` currently provides
no reliable source measurement timestamps, so validated means/min/max remain
blank. Existing history rows are not rewritten; the daily summary is rebuilt
from them under the same schema and preserves the existing `stale_count`
definition.

## Tests and operational cost

The logger uses Python 3.12 and the pinned `portalocker==3.2.0` lock dependency.
Its mocked tests cover `getAll`,
read-only device status, API and network errors, retry/backoff, token
redaction, offline/missing/invalid/unknown-freshness values, explicit
simulation/prototype labels, duplicate-run idempotency, and Jakarta midnight
rollover. No API credentials are needed to run tests.

A five-minute target cadence is 288 workflow runs/day (GitHub may delay them).
Each successful poll makes two API calls; the nominal maximum is 576 calls/day.
With three retries per endpoint, the worst case is 2,304 HTTP attempts/day.
Workflow execution minutes and Actions quotas should be reviewed before
enabling production collection.

## Enable after review

1. Review the feature branch and merge only after approval.
2. In repository **Settings → Secrets and variables → Actions**, confirm
   `BLYNK_TOKEN` is configured and `BLYNK_BASE_URL` is the exact Blynk console
   host.
3. Perform an approved manual run from **Actions → Blynk Read-Only Telemetry
   Logging → Run workflow**, check `confirm_read_only_collection`, and review
   only the resulting telemetry rows/status. This makes read-only Blynk API
   requests but no datastream writes.
4. To activate recurring collection, explicitly set Actions repository
   variable `TELEMETRY_LOGGING_ENABLED` to `true`. Remove/disable that variable
   to stop future scheduled collection.
5. Inspect `data/telemetry/history_v1.csv`,
   `data/telemetry/daily_summary_v1.csv`, and workflow summaries. Do not treat
   unknown-freshness poll summaries as validated measurements.

This workflow is independent of the campus-server logger. It neither contacts,
restarts, nor redeploys that service. Blynk, firmware controls, Cloud Analytics,
ML-1, and ML-2 remain unchanged.
