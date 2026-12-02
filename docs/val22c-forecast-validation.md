# VAL-22C-B: Environmental Forecast Validation

## Result

**PASS — code and offline regressions validated; prototype publication not run.**
The full repository suite completed with **111 passed**. Tests use mocked clients
and make no Blynk requests. A separate CLI dry-run returned `SIMULATION / DEMO`
and `NOT PUBLISHED` using an isolated temporary directory. No real environmental
observation was collected or added to `data/cloud_analytics/`.

## Scope and safeguards

The manually authorized `environmental-test` path reads only Blynk V0 temperature
and V1 relative humidity. It validates each value against the existing analytics
ranges, calculates THI using the existing formula, and reuses the established
least-squares temperature predictor. The predictor requires at least three valid
observations spanning ten minutes in a rolling 90-minute window; V17 is not
written when that history is insufficient.

Because Blynk's External HTTP API does not provide source measurement timestamps,
the required operator freshness confirmation labels each processing timestamp as
a poll-time proxy. This is not a sensor timestamp or proof of freshness. Publishing
is separately authorized, restricted to validated V16/V17 values, and read back
after each write. Environmental records are isolated under
`data/cloud_analytics/environmental_test/`; they do not load or update weight,
feed, or biological history.

Dry-run remains offline, the existing integration-test path remains separately
authorized, and live mode remains fail-closed. No periodic workflow schedule is
configured. Firmware, ML-1, ML-2, HX711, and existing environmental history were
not changed.

## Automated coverage

The regression suite covers environmental-input isolation, separate authorization
gates, refusal of supplied/fabricated measurements, three observations at 0/5/11
minutes, withholding V17 before enough history exists, V16/V17-only writes and
readbacks, readback mismatch handling, offline no-read/no-write behavior,
isolated/idempotent history persistence, and workflow/manual-mode guards. Existing
THI, linear-regression, freshness, dry-run, live-blocking, and ML-2 tests also pass.

## Prototype procedure and limitations

Follow [the V17 prototype instructions](cloud-analytics.md#running-the-v17-prototype-forecast):
manually dispatch three authorized environmental runs near minutes 0, 5, and 11,
waiting for each history-persistence job before starting the next. The Actions
summary must report `PUBLISHED AND VERIFIED` and a valid V17 on the final run.

No claim is made that the physical prototype published V16/V17 or that its
dashboard was verified. Those checks require valid Blynk access, manually refreshed
V0/V1 readings, and the operator confirmations on each run. Biological
interpretation of THI and forecast accuracy remain unvalidated.
