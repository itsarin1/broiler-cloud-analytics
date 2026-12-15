# Original Si AIyam system architecture

## Component boundaries

```text
ESP32 V4.2 firmware
  |-- DHT22, MQ gas sensor, dual HX711/load cells
  |-- local fuzzy logic + ML1 decision tree + demand policy
  |-- OR-fused demand, fail-safe, AUTO/MANUAL, actuators
  `-- Blynk telemetry and controls
         |
         +--> existing GitHub telemetry logger (read-only snapshots)
         +--> Campus Server Logger (separate read-only snapshots)
         +--> Cloud Analytics / environmental forecasting
         +--> Performance Analytics
         `--> ML2 cloud inference
```

The ESP32 remains the local control authority. Fuzzy logic, ML1 gas-phase
classification, demand policy, OR fusion, sensor validity, fail-safe behavior,
and actuator handling are implemented in the original V4.2 sketch and its
companion `gas_model.h`. The firmware source reports DHT22 on GPIO13, MQ ADC on
GPIO34, and two HX711 data lines on GPIO35/GPIO36 with a shared clock on
GPIO14. These assignments are documented as source observations, not changed
or tested on hardware.

The firmware uses local sampling and control independently of cloud
availability. Its Blynk path reports sensor/model/control state and accepts the
existing input pins. Blynk is the only dashboard integration verified in the
original V4.2 source. No public exhibition dashboard, Google Apps Script, or
Google Sheets integration is included in this repository completion.

## Cloud and server-side consumers

The existing GitHub telemetry logger collects read-only Blynk snapshots and
appends its existing CSV history. Cloud Analytics and Environmental
Forecasting use the existing GitHub Actions and file-based data paths.
Performance Analytics remains a separate analytics pipeline. ML2 consumes its
existing Blynk inputs and publishes only its existing ML2 outputs; it does not
control the ESP32 or ML1 pins.

The Campus Server Logger is an independent, optional read-only consumer
copied from `feature/campus-server-dual-storage`. It reads Blynk datastreams
and device connection status and appends JSONL/CSV snapshots under its own
`campus_server/data/` directory. It does not replace GitHub telemetry,
Cloud Analytics, ML1, ML2, firmware, or existing history. It was not started
or connected to a live Blynk or campus-server deployment during this work.

## ML1 and model deployment

ML1 classifies relative MQ sensor signal phases: Baseline, Stimulus, Peak, and
Recovery. Its input is an ADC signal and engineered temporal features. It does
not measure calibrated NH3 concentration and must not be described as a ppm
estimator.

The local V4.2 sketch uses its exact adjacent 23-leaf `gas_model.h`. The
separately supplied ML1 deliverables include a distinct 33-leaf header that
matches all 337 provided Python predictions. Both are retained in their
separate original contexts; they are not merged or substituted. The observed
dataset, report, and header results disagree with the supplied reference
values. See [`original-project-inventory.md`](original-project-inventory.md)
and [`../ml1/README.md`](../ml1/README.md). No model was loaded, retrained, or
regenerated.

## Data flow and interpretation limits

- Local sensing and actuator decisions remain on the ESP32; a cloud or server
  outage does not become an alternative actuator-control path.
- MQ readings are raw ADC counts. They are not NH3 ppm or calibrated gas
  concentration.
- Blynk snapshots are stored datastream values. They do not prove source
  measurement freshness or provide a reliable source measurement timestamp.
- Campus and GitHub telemetry are separate read-only archival paths. Their
  schedules and configurations were not changed or run.
- Analytics and ML2 remain separate from local fuzzy control and do not write
  actuator datastreams.
- No physical actuator, hardware flashing, live Blynk API, active campus
  service, Google deployment, or public exhibition endpoint was used.

## Excluded and unverified components

V4.3 Exhibition firmware and its private `secrets.h` were excluded. The
Exhibition dashboard, public visitor actuator control, exhibition-specific
configuration, Apps Script, watchdog, and telemetry changes were not copied.
The discovered `SiAIyam_Public_V2_Preview.html` has unverified provenance and
was excluded rather than assumed to be original. No original Watchdog,
Dashboard Sync Python source, or Google Apps Script source was found in the
inspected branches and local project directories.
