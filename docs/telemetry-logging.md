# GitHub Blynk telemetry logging

## Status and activation

The independent workflow is `.github/workflows/telemetry_logging.yml`. It
collects read-only Blynk snapshots on a five-minute GitHub Actions schedule and
supports a manually dispatched run. GitHub Actions may delay scheduled starts;
the cron expression is a target cadence, not a real-time guarantee.

The workflow is on a feature branch until reviewed and merged. Scheduled runs
only execute when the repository Actions variable
`TELEMETRY_LOGGING_ENABLED` is exactly `true`. This variable is intentionally
not enabled by this change. A manual dispatch also requires checking
`confirm_read_only_collection`. Do not merge or enable the variable until
production collection is explicitly approved. The workflow never publishes to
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

## Datastream ownership and validation

| Category | Pins | Verified information |
|---|---|---|
| Sensor | V0–V4, V12, V22–V23 | Temperature °C; RH %; MQ-2 raw ADC count; scale weight g; feed inventory g; mortality bird; age day; initial population bird |
| Actuator / legacy | V5–V9, V18–V19 | Existing pins are observed only. Some exact names/units are undocumented and are therefore labeled generically with unknown units. |
| Cloud Analytics | V10–V11, V13–V17, V21, V24–V25 | Existing analytics pin meanings and units from `docs/cloud-analytics.md` |
| ML-1 | V26, V28–V30, V38–V41 | ML-1 ownership is known; exact names/units are not fully documented, so no meaning is inferred. |
| ML-2 | V20, V27, V31–V37 | Exact pin contract from `ml2/config.py` / `ml2/README.md` (including V31 input and V35 status) |

`getAll` values for all returned pin-shaped datastream keys are preserved,
including not-yet-mapped pins. Their category/units remain `unmapped`/`unknown`.
Known sensor, analytics, and ML-2 values are checked only against ranges/types
already defined by repository documentation. Unknown ML-1 and actuator values
are archived with `UNVERIFIED` validity rather than assigned guessed meanings.
V2 is always labeled raw ADC count, never ammonia ppm.

## Timestamp, freshness, and daily summary semantics

Each history row separates the collector's UTC and Asia/Jakarta poll timestamps
from `source_measurement_timestamp_utc`. Blynk `getAll` returns stored values
without a reliable source measurement timestamp, so the source timestamp is
blank and freshness is `UNKNOWN` (or `OFFLINE` when the connectivity API says
offline). A successful HTTP response, device connectivity, or repeated value
does not establish fresh measurement data. Value validity and freshness are
separate fields.

The logger labels missing values `MISSING`, out-of-contract values `INVALID`,
and offline polls `OFFLINE`. An explicit simulated/prototype status in V35 is
applied only to ML-2-owned rows; it does not classify separate sensor streams.
When no such explicit mode marker is present, source classification remains
`UNKNOWN`. API/network failure rows are retained as `API_ERROR`; absent values
remain JSON `null`, never zero.

The daily CSV is keyed by Asia/Jakarta date and pin. It includes quality/status
counts, plus explicitly labeled `observed_poll_*` statistics for numeric values
whose range is valid but freshness/source remain unknown. These describe
repeated cloud polls, not independent measurements or biological outcomes.
`validated_*` aggregates only include rows with validated source timestamps,
online device status, actual (not simulated/prototype) data, and valid mapped
values. With today's `getAll` contract those criteria cannot be met, so
validated means/min/max remain blank. Stale, offline, simulated, prototype,
missing, invalid, and unknown-freshness values never enter validated
aggregates.

## Tests and operational cost

The logger uses Python standard library only. Its mocked tests cover `getAll`,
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
