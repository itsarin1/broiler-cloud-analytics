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
| Input | V22 | Chicken age | Integer, day | 0–100; age zero is valid input, though age-dependent performance calculations may remain insufficient |
| Input | V23 | Initial population | Integer, bird | 1–100,000 |
| Output | V10 | Representative average chicken weight | Numeric, g | Written only with the approved representative-mean contract and explicit test confirmation |
| Output | V11 | Estimated daily feed inventory disappearance | Numeric, g/flock/day | Inventory estimate; not confirmed intake |
| Output | V13 | Interval ADG | Numeric, g/bird/day | Difference between confirmed representative mean weights divided by positive elapsed days |
| Output | V14 | Tracked-period estimated FCR | Numeric, dimensionless | Estimated feed disappearance / flock gain since the current performance baseline; not necessarily full-cycle |
| Output | V15 | Performance Index | Numeric, dimensionless | Cloud path withheld unless a verified full-cycle baseline and complete feed coverage are established |
| Output | V16 | THI | Numeric, index | Valid current temperature and RH required |
| Output | V17 | Temperature forecast +30 min | Numeric, °C | Valid, fresh recent observations required; environmental test uses operator-confirmed poll-time proxies |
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
broiler-specific validation reference for this equation is checked into the
repository, and no threshold is used to control actuators. Inputs must each be
present and within their configured ranges. A stale/invalid input makes THI
unavailable; values are rounded to two decimals only for the reported output.
The current Blynk API does not expose per-channel source timestamps or an atomic
sensor-sample identity, so temporal coherence between V0 and V1 cannot be proven.
Live output remains blocked; the environmental prototype path relies on an
operator-confirmed poll-time proxy, not verified sensor timestamps.

### Temperature forecast (V17)

The code preserves least-squares linear regression over a rolling **90-minute**
window, uses at most **18** valid observations, requires **3** unique timestamps
spanning at least **10 minutes**, and projects **30 minutes after the latest
observation**. Regression uses elapsed minutes, not sample index, so irregular
sampling is handled in the time coordinate. Timestamps must be timezone-aware;
rows are normalized to UTC and sorted. Identical duplicate instants collapse;
different values at the same instant make the forecast invalid instead of
choosing a row based on input order.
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

* Cloud `ADG = (ending representative mean g − starting representative mean g) /
  elapsed days`. Elapsed time must be positive and timezone-aware. Zero gain is a
  valid `0 g/bird/day` ADG but cannot produce FCR; negative gain is invalid for this
  growth metric. Performance Analytics V13 instead reports age-to-date gain divided
  by age.
* Cloud `tracked-period FCR = estimated flock feed disappearance / tracked-period
  flock weight gain`. Flock gain is accumulated by interval using per-bird mean
  gain multiplied by average live birds at the two interval boundaries. A valid
  tracking baseline and positive measured intervals are required. Unknown feed
  intervals reset the FCR baseline; the reported period is not necessarily the
  complete flock cycle. V14 is not overwritten with a daily FCR.
* `PI = survival percentage × mean weight (kg) × 100 / (age days × cumulative
  FCR)`, where survival percentage is current live birds divided by initial
  population × 100. The Cloud path does not currently have a verified cycle-start
  and complete-cycle feed-coverage contract, so it withholds V15 even when a
  short tracked-period FCR exists. Performance Analytics calculates this formula
  only from its complete, age-aligned cumulative-history path.

No value is substituted for missing mortality, population, baseline weight, feed
disappearance, or elapsed time. Cloud weight/ADG/FCR integration remains an
authorized prototype path; live publication is blocked. Cloud PI remains
withheld until a verified full-cycle baseline and complete feed coverage can be
established.

### Feed inventory and requirement (V11, V21, V24, V25)

V4 is feed inventory, not intake. A decrease between valid inventory readings is
recorded as **estimated inventory disappearance** and may include spillage, waste,
moisture changes, or measurement error. Increases above the 3 g noise tolerance
are treated as possible refills: the interval is unknown without a refill event
and amount, and no negative disappearance is recorded. Changes within 3 g are
`INSUFFICIENT DATA`, not zero consumption. A first observation only establishes a
baseline. Missing/invalid samples, out-of-order or conflicting timestamps, gaps
over 24 hours, and Jakarta-day boundary intervals break continuity. They rebase
the next observation but preserve previously accumulated known disappearance;
the affected daily total is marked `INCOMPLETE COVERAGE`, and V11/fulfillment
are withheld for that day. A retry or
process restart restores totals from `state.json`. A daily total is an observed
subtotal; without source measurements that bracket Jakarta midnight, it is not
proof of complete 24-hour coverage. Unknown intervals never add estimated
disappearance.

The preserved cumulative value is a subtotal of known inventory decreases, not
proof of full-cycle intake. A `VALID` feed interval still means estimated
disappearance, never biological consumption. In the separate Performance
Analytics pipeline, feed histories with intervals over 60 minutes are marked
incomplete; known valid interval subtotals are retained for review, but V11 is
not emitted for incomplete history.

V21 can use an explicitly configured positive `FEED_TARGET_G_PER_BIRD` only when
`FEED_TARGET_AGE_DAYS` exactly matches the current age and `FEED_TARGET_SOURCE`
provides provenance (reference, age/strain applicability, and version/date). No
target is enabled by default and no biological requirement table is invented. The
flock target is configured grams/bird/day × (initial population − cumulative
mortality), only when age and both counts are valid and consistent.

`V24 = estimated daily disappearance / daily requirement × 100`.
`V25 = daily requirement − estimated daily disappearance`. Over-fulfillment may
exceed 100%; a negative remaining amount is meaningful and is not clamped to zero.
Both are withheld when daily disappearance coverage or the target is incomplete.

### Cloud and Performance Analytics metric contract

| Metric / pin | Cloud Analytics definition | Performance Analytics definition | Units and period | Population basis / validity |
|---|---|---|---|---|
| V10 | Operator-confirmed representative mean read at V3 | Mean of per-bird medians after at least five valid weigh samples per bird | g/bird; one sampling session | Cloud requires the named sampling contract; Performance requires one session/age/source and valid bird IDs |
| V11 | Sum of valid within-day V4 inventory decreases | Sum of `confirmed_refill_g − stock_change_g` for a complete daily history | g/flock/day; observed intervals | Both are estimated disappearance, not intake. Performance also requires complete hourly coverage and intervals no longer than 60 minutes |
| V13 | Consecutive representative-mean weight difference / elapsed days | Current mean weight minus initial weight / flock age | g/bird/day; interval versus age-to-date | Cloud is interval ADG; Performance is cumulative ADG. Both need comparable weight scope |
| V14 | Tracked-period estimated flock disappearance / tracked-period flock gain | Validated cumulative feed per bird / per-bird gain from the initial-weight baseline | Dimensionless; tracked segment versus age-to-date | Feed and gain periods must match; Performance requires complete daily cumulative history |
| V15 | Same stated PI formula, but not emitted by Cloud without verified cycle-start and complete-cycle feed coverage | Survival % × mean weight kg × 100 / (age days × cumulative FCR) | Dimensionless; full flock-age period | Requires positive age/FCR, valid survival and mean weight, and a complete cycle-aligned FCR |
| V21 | Explicitly configured per-bird target × living population | Cobb 500 age/sex daily-feed reference × living population | g/flock/day; current age | Cloud target needs matching age and cited configuration; Performance uses the checked-in Cobb 500 Supplement 2022 table, with blank reference ages unavailable |
| V24 | Estimated daily disappearance / V21 × 100 | Same ratio | %; same daily period | Only when both inputs are valid and daily coverage is complete |
| V25 | V21 − estimated daily disappearance | Same difference | g; same daily period | Negative is permitted when disappearance exceeds target |

The Cloud and Performance variants are intentionally not numerically
interchangeable: Cloud V13 is interval-based while Performance V13 is age-to-date;
Cloud V14 is a local tracked segment while Performance V14 is based on validated
age-complete cumulative history. Cloud V15 is withheld because its current
tracking baseline is not proven to be flock placement. Performance V15 uses the
formula above only after its complete-age history checks pass. No physical
datastream capacity limit has been verified against the Blynk template; the
repository's numeric output bounds are application validation limits, not proof
of dashboard capacity.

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
| `environmental-test` | Only V0/V1, after separate manual freshness and publication confirmations | Only validated V16/V17 values, each read back and checked after writing | `data/cloud_analytics/environmental_test/`; separate artifact and isolated history commit |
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

The environmental test has its own history directory and stores only validated
V0/V1 values, their validation status, V16/V17 values actually calculated, and
publication/readback status. It never loads or updates the biological, feed, or
weight state. Blynk's External HTTP API does not expose source measurement
timestamps for these reads. The operator's freshness confirmation therefore labels
the processing time as a **poll-time proxy**; it is not asserted as a sensor
measurement timestamp.

CSV schemas are checked before append. Record IDs deduplicate replays; daily dates
are idempotent. History persistence stages only allow-listed files that exist;
missing daily summaries or state are not fabricated. State is not initialized with
a valid zero consumption value.
Concurrent history commits share the `kandang-analytics` Actions concurrency group;
the prototype persistence job stages only its three designated history files and
uses non-force push/rebase retries.

## Workflow, security, and message budget

`.github/workflows/analytics_schedule.yml` has pull-request CI and manual dispatch,
with **no periodic schedule trigger**. Automatic Blynk polling/publication remains
disabled; environmental observations require a manually dispatched run and two
separate operator confirmations. Push and pull-request validation runs pinned
offline tests and a synthetic dry-run; neither receives the Blynk token. Manual
`integration-test` remains separately authorized, `environmental-test` receives
only V0/V1 read access and V16/V17 write/readback access, while `live` remains
fail-closed.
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
readback is performed by `environmental-test` only. Unscheduled and dry-run
executions use **0** Blynk requests. Actual Blynk plan limits are account-specific
and were not inspected.
GitHub `repository_dispatch` is no longer consumed, avoiding one poll per event.

**Environmental-test budget:** 1 hardware-status read + 2 input reads, then one
update and one readback for each validated output (at most 7 nominal requests).
With two retries, the maximum is 21 attempts. No other input or output pin is
accessed by this mode.

### Running the V17 prototype forecast

Use the Actions **Cloud Analytics** workflow's `workflow_dispatch` form and choose
`environmental-test`. On each run, select both **Confirm environmental inputs
fresh** and **Authorize environmental publish** only after manually refreshing
the device's V0 temperature and V1 relative-humidity values. The workflow and
program validate the range; they cannot independently establish sensor freshness
because Blynk does not return source timestamps. Do not select `integration-test`
for this environmental procedure.

To supply the minimum forecast history, complete three separate authorized runs
on the same branch:

1. Run the first observation near minute 0 and wait for its history-persistence
   job to finish.
2. Run the second observation about 5 minutes later and again wait for persistence.
3. Run the third about 11 minutes after the first observation. Confirm that the
   Actions summary reports `PUBLISHED AND VERIFIED` and a valid V17 forecast.

Each invocation reads only V0/V1 and publishes V16 when both inputs validate.
V17 is left untouched until there are at least three valid temperatures spanning
10 minutes or more in the rolling 90-minute window, with the latest operator-
confirmed poll no older than 10 minutes. The forecast projects 30 minutes from
that latest poll-time proxy. If V0/V1 are missing, invalid, stale by operator
judgment, or the history is insufficient, the corresponding output is not written.
The history commit must finish between runs so the next run sees the prior
observations. Tests use mocked clients only and never contact Blynk.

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

## Performance integration, forecast evaluation, and shadow warning

The Performance Analytics module (`performance/performance_analytics.py`) is
available as an **offline-only** option in `cloud_analytics.py`:

```powershell
python analytics.py --mode performance-offline
```

This calls the existing pipeline with its checked-in Cobb reference table and
explicitly labelled simulation fixtures. It reports `SIMULATION / DEMO` and
`NOT PUBLISHED`; it does not read Blynk, persist outputs as actual history, or
replace the normal Cloud Analytics path. It reuses Performance Analytics'
calculations rather than copying its formulas. The modules are not yet unified for
operational history: Performance Analytics expects bird/session weight samples,
confirmed refill records, and complete flock history; Cloud Analytics currently
stores per-snapshot sensor values and source-specific state. Integrating those
histories into production would require a compatible verified measurement schema,
not inferred values from the failed load cells.

The default Cloud Analytics result also carries an in-memory
`shadow_early_warning` indicator. It reports only whether the valid +30-minute
forecast is rising, stable, or falling relative to the current temperature. It
has no risk threshold, does not claim thermal danger, is not persisted as
measurement history, and cannot publish or control actuators. Forecast accuracy
and biological risk thresholds remain unvalidated.

When actual timestamped history becomes available, calculate forecast MAE without
mixing proxy or simulation records:

```powershell
python analytics.py --evaluate-temperature-forecast data\cloud_analytics\actual\observations.csv
```

The evaluator pairs V17 forecasts with unique actual temperature observations at
the +30-minute target, allowing at most five minutes of timestamp offset. It
requires at least 20 verified actual pairs and reports PASS only when MAE is at
most 1.5 °C. Only `source=actual`, `execution_mode=live`,
`timestamp_basis=source_measurement`, and valid forecast/temperature records are
eligible. Existing environmental test rows use manually confirmed processing
time proxies, so they are excluded. The current repository contains no verified
source-timestamped actual series; therefore no actual MAE is currently available.

The Cloud Analytics CI installs the Python 3.12 test and ML-2 requirements, then
runs this offline bridge without `BLYNK_TOKEN`. The separate
`performance/requirements.txt` pins NumPy 2.4.6 and pandas 2.2.3, while
`ml2/requirements.txt` requires NumPy 2.5.4 and pandas 3.0.6. Keep these
environments separate; the offline bridge has been exercised with the ML-2
environment, and the standalone Performance Analytics regression continues to
run with its own pins.

## ESP32 recommendations and remaining blockers

No firmware changes are included. For future live analytics, firmware should
provide a clock-synchronized, timezone-aware source timestamp for every
measurement channel, or document and enforce an atomic snapshot timestamp. Each
sample needs a stable measurement ID linked to its device/channel, source time,
and any forecast or performance result derived from it. Export per-channel
`VALID`, `MISSING`, `INVALID`, or `STALE` status; a failed sensor must not be
encoded as numeric zero or cause valid environmental channels to be discarded.
For scale integration, include the flock/session and sampling identity, weight
units, and calibration/tare metadata; confirmed feed refill events must also be
distinguishable from inventory readings. V3 still requires an approved
representative sampling procedure rather than one arbitrary scale reading.
Review status/timestamp datastream candidates V42/V43 with the Blynk template
owner before allocating them.

Remaining blockers: no source measurement timestamps; no approved representative-
weight protocol or live birds; no age-specific requirement table (target remains
disabled until configured with provenance); no approved V42/V43 allocation; no
live Blynk/firmware/biological test. No live execution is enabled automatically.
