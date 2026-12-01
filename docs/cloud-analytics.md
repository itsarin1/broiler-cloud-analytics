# Cloud Analytics: ownership, formulas, data, and operating limits

## Architecture and ownership

The ESP32 remains the authority for local fuzzy control, ML-1 inference, actuators,
and fail-safe behavior. Blynk is the monitoring/input cloud. GitHub Actions performs
offline calculations and explicitly authorized prototype integration. CSV and JSON
are the only history formats; no external database is used.

| Direction | Pin | Name | Type / units | Validation or use |
|---|---:|---|---|---|
| Input | V0 | Temperature | Numeric, °C | 5–55 °C |
| Input | V1 | Relative humidity | Numeric, % | 1–100% |
| Input | V2 | MQ-2 raw signal | Integer, ADC count | 0–4095; not ammonia concentration or ppm |
| Input | V3 | Chicken-scale weight | Numeric, g | Positive, at most 10,000 g; not assumed to be a flock mean |
| Input | V4 | Feed inventory | Numeric, g | 0–1,000,000 g |
| Input | V12 | Mortality count | Integer, bird | 0 through initial population |
| Input | V22 | Chicken age | Integer, day | Positive, up to 100 days |
| Input | V23 | Initial population | Integer, bird | 1–100,000 |
| Output | V10 | Representative average chicken weight | Numeric, g | Written only with the approved representative-mean contract and explicit test confirmation |
| Output | V11 | Estimated daily feed inventory disappearance | Numeric, g/flock/day | Inventory estimate; not confirmed intake |
| Output | V13 | Actual ADG | Numeric, g/day | Positive, timestamped representative-weight interval |
| Output | V14 | Actual cumulative FCR | Numeric, dimensionless | Cumulative estimated feed / cumulative flock weight gain; no daily FCR writes |
| Output | V15 | Performance Index | Numeric, dimensionless | Requires valid survival, mean weight, age, and cumulative FCR |
| Output | V16 | THI | Numeric, index | Valid current temperature and RH required |
| Output | V17 | Temperature forecast +30 min | Numeric, °C | Valid, fresh, timestamped recent observations required |
| Output | V21 | Daily feed requirement | Numeric, g/flock/day | Explicit positive per-bird target plus cited provenance and valid population/mortality |
| Output | V24 | Feed requirement fulfillment | Numeric, % | Estimated disappearance / daily requirement × 100 |
| Output | V25 | Remaining feed requirement | Numeric, g | Daily requirement minus estimated disappearance |

Analytics never writes V19, actuator pins V5–V9/V18, ML-1 pins V26/V28–V30/V38–V41,
or ML-2 pins V20/V27/V32–V37. It reads V3 and V22, which are also ML-2 inputs; it
does not write either. ML-2's model files, mappings, workflow, and integrity checks
remain separate and unchanged.

No analytics status or timestamp pin is allocated. **Candidate only, pending Blynk
template review and explicit approval:** V42 `analytics_status` (String, maximum 64
characters; `VALID`, `MISSING`, `INVALID`, `STALE`, `INSUFFICIENT DATA`,
`PROTOTYPE / TEST`, or `SIMULATION / DEMO`) and V43 `analytics_source_timestamp`
(String, ISO 8601 timestamp with UTC offset, maximum 40 characters). Confirm both
are unassigned before considering allocation. A single timestamp pin would describe
the snapshot only if firmware samples all contributing channels together; otherwise
per-datastream timestamps are needed. Until then, no output pin is repurposed for
status and retained dashboard values must be treated as last-known values, not fresh.

## Calculation definitions and limitations

### THI (V16)

`THI = 0.8 × T + (RH / 100) × (T − 14.4) + 46.4`, where `T` is temperature in
degrees Celsius and `RH` is relative humidity in percent. The result is a numeric
index, not a temperature, percent, or direct measure of bird stress. Formula
applicability, thresholds, and interpretation must be validated for broiler strain,
age, housing, and local conditions before biological conclusions are drawn. No
threshold is used to control actuators.

### Temperature forecast (V17)

The code preserves least-squares linear regression over a rolling **90-minute**
window, uses at most **18** valid observations, requires **3** unique timestamps
spanning at least **10 minutes**, and projects **30 minutes after the latest
observation**. Timestamps must be timezone-aware; rows are normalized to UTC,
sorted, and duplicate instants collapse deterministically to the last valid row.
Temperatures must be within 5–55 °C. The latest point must be no more than 10
minutes old; future, naive, malformed, invalid, and stale observations are excluded.
Insufficient history never writes V17.

The Blynk External HTTP API reads used here return pin values, not reliable source
measurement timestamps. Consequently live forecasting is blocked. Prototype tests
may use processing timestamps as an explicitly labelled proxy only after manual
freshness confirmation; that proxy is not represented as a measurement timestamp or
as evidence of biological validity.

### Representative weight (V10), ADG (V13), FCR (V14), and PI (V15)

A single scale reading is **not** a representative flock mean. V10 and all flock
performance calculations are suppressed unless the workflow operator confirms
`operator-confirmed-flock-mean-v1`. The proposed protocol for review is to enter at
V3 the arithmetic mean from at least 10 birds selected across the flock using a
documented random/stratified sampling method, using the same calibrated scale and a
recorded sampling time. This is a proposed sampling contract, not validated
biological evidence; the prototype has no live birds and must not claim a flock
average.

* `ADG = (ending representative mean g − starting representative mean g) / elapsed
  days`. Elapsed time must be positive and timezone-aware; negative gain is not
  published.
* `Cumulative FCR = cumulative estimated flock feed disappearance / cumulative
  flock weight gain`. Flock gain is accumulated by interval using per-bird mean
  gain multiplied by average live birds at the two interval boundaries. A valid
  tracking baseline and positive measured intervals are required. V14 is not
  overwritten with a daily FCR.
* `PI = survival percentage × mean weight (kg) × 100 / (age days × cumulative
  FCR)`, where survival percentage is current live birds divided by initial
  population × 100. Missing population, mortality, mean weight, age, or FCR leaves
  PI unavailable.

No value is substituted for missing mortality, population, baseline weight, feed
disappearance, or elapsed time. The weight/FCR/PI paths are intentionally blocked
by default until the sampling contract and timestamp capability are in place.

### Feed inventory and requirement (V11, V21, V24, V25)

V4 is feed inventory, not intake. A decrease between valid inventory readings is
recorded as **estimated inventory disappearance** and may include spillage, waste,
moisture changes, or measurement error. Increases above the noise threshold reset
the inventory baseline and are marked as refills; changes below 3 g are
`INSUFFICIENT DATA`, not zero consumption. A first observation only establishes a
baseline. Missing observations and invalid large changes do not create consumption.
Daily rollover writes unknown amounts as blank cells with an explicit status; it
does not fill missed days with zeros.

V21 can use an explicitly configured positive `FEED_TARGET_G_PER_BIRD` only when
`FEED_TARGET_AGE_DAYS` exactly matches the current age and `FEED_TARGET_SOURCE`
provides provenance (reference, age/strain applicability, and version/date). No
target is enabled by default and no biological requirement table is invented. The
flock target is configured grams/bird/day × (initial population − cumulative
mortality), only when age and both counts are valid and consistent.

`V24 = estimated daily disappearance / daily requirement × 100`.
`V25 = daily requirement − estimated daily disappearance`. Over-fulfillment may
exceed 100%; a negative remaining amount is meaningful and is not clamped to zero.

## Input validity, modes, and history schema

Values are processed independently. One bad sensor does not discard other valid
channels. Each input receives `VALID`, `MISSING`, `INVALID`, or `STALE`; derived
outputs may additionally be `INSUFFICIENT DATA`. Run records distinguish
`PROTOTYPE / TEST` and `SIMULATION / DEMO`. The records always include source,
execution mode, nullable measurement timestamp, processing timestamp, timestamp
basis, input/output units, output values, per-field validity, and publication status.

| Mode | Reads Blynk | Writes Blynk | History |
|---|---|---|---|
| `dry-run` | No | No | Synthetic, labelled fixtures under `data/cloud_analytics/dry_run/`; never actual history |
| `integration-test` | Only after separate manual freshness and publication confirmations | Only valid V10/V11/V13/V14/V15/V16/V17/V21/V24/V25 outputs; no other pins | `data/cloud_analytics/prototype/`; separate artifact and isolated prototype history commit |
| `live` | No; fails closed before client construction | No | Blocked until reliable source measurement timestamps and actual provenance are available |

The existing `data/log_5menit.csv` and `data/arsip_harian.csv` are preserved but
excluded from processing. Their all-zero rows are invalid, not a missing-value
encoding or valid observations. ML-2 research data remains under `ml2/datasets/`
and is never imported into operational history.

Each source directory has:

* `observations.csv`: record id, source, execution mode, nullable measurement time,
  execution status, processing time, timestamp basis, input JSON, output JSON,
  units JSON, validity JSON, configuration JSON (feed-target provenance, sampling
  contract, and operator confirmations), and publication status.
* `daily_summary.csv` (optional until a daily rollover): Asia/Jakarta date,
  source/mode, nullable daily disappearance, validity status, and processing
  timestamp.
* `state.json` (optional until initialized): source-local inventory/performance
  baselines, updated atomically.
* `latest_run.json`: the complete latest execution record, including validated
  inputs, outputs, timestamps, status, configuration, and publication result.

CSV schemas are checked before append. Record IDs deduplicate replays; daily dates
are idempotent. History persistence stages only allow-listed files that exist;
missing daily summaries or state are not fabricated. State is not initialized with
a valid zero consumption value.
Concurrent history commits share the `kandang-analytics` Actions concurrency group;
the prototype persistence job stages only its three designated history files and
uses non-force push/rebase retries.

## Workflow, security, and message budget

`.github/workflows/analytics_schedule.yml` has pull-request CI and manual dispatch,
with **no periodic schedule trigger**. Push and pull-request validation runs pinned
offline tests and a synthetic dry-run; neither receives the Blynk token. Manual
`integration-test` remains separately authorized, while `live` remains fail-closed.
`repository_dispatch` was removed because it supplied no usable measurement
timestamp or consumed event payload and could cause duplicate latest-value polling.

The manually selected `integration-test` path alone receives `BLYNK_TOKEN`, after
two boolean confirmations. A third confirmation and the exact configured sampling
contract are needed before representative-weight outputs are possible. The `live`
option fails closed before constructing a Blynk client. The Blynk client requires
HTTPS and a `blynk.cloud` host, has a timeout and bounded retries, allow-lists input
and output pins, and emits only sanitized endpoint/status errors. No request URL or
token is logged. Workflow inputs are passed through environment variables rather
than interpolated into shell source. Analytics jobs have read-only contents
permission; only the isolated prototype persistence job has `contents: write`.

**Estimated Blynk HTTP message budget per authorized integration run:** 1 hardware
status read + 8 input reads = 9 nominal reads; up to 10 output updates = 19 nominal
requests maximum. With two retries, worst-case request attempts are 57. No output
readback is currently performed. Scheduled and dry-run executions use **0** Blynk
requests. Actual Blynk plan limits are account-specific and were not inspected.
GitHub `repository_dispatch` is no longer consumed, avoiding one poll per event.

## VAL-21 offline test matrix

The automated suite covers:

| Test group | Coverage |
|---|---|
| VAL-21A | THI formula, units/ranges, invalid inputs |
| VAL-21B | Regression horizon/window/minimum samples, stale/naive/future timestamps, duplicate and out-of-order rows |
| VAL-21C | Representative-weight contract and confirmation; no single-reading flock mean |
| VAL-21D | First feed baseline, decreases, refill, noise, missing and invalid observations |
| VAL-21E | Explicit target provenance, population/mortality validation |
| VAL-21F | Fulfillment, over-100%, negative remaining, unknown consumption |
| VAL-21G | ADG interval, invalid/negative gain |
| VAL-21H | Cumulative flock FCR with nonpositive denominator rejection |
| VAL-21I | PI input requirements and valid formula |
| VAL-21J | Source-separated CSV/JSON, Asia/Jakarta rollover, idempotency, mocked Blynk, authorization, write isolation, token/host security |
| Regression | Existing ML-2 test suite using the unchanged supplied model artifacts |

Offline tests do not establish Blynk-template correctness, firmware timestamps,
physical scale accuracy, biological validity, or live dashboard behavior.

## ESP32 recommendations and remaining blockers

No firmware changes are included. For future live analytics, firmware should provide
an authenticated, timezone-aware source timestamp for each measurement (or a
documented synchronized snapshot timestamp), and V3 must have a representative
sampling procedure rather than merely one scale sample. Review status/timestamp
datastream candidates V42/V43 with the Blynk template owner before allocating them.

Remaining blockers: no source measurement timestamps; no approved representative-
weight protocol or live birds; no age-specific requirement table (target remains
disabled until configured with provenance); no approved V42/V43 allocation; no
live Blynk/firmware/biological test. No live execution is enabled automatically.
