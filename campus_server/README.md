# Campus Server Data Logger

Independent, read-only Blynk snapshot archiver for Si AIyam. It uses only the
Python 3.12 standard library; it does not replace Blynk, GitHub Actions, ML-1,
ML-2, firmware, or existing repository history. The ESP32, fuzzy controller,
and existing cloud workflows do not depend on this process. Stopping the logger
or losing campus-server connectivity therefore cannot interrupt control or
existing storage.

## Blynk API and regional host

The logger performs one `GET /external/api/getAll?token=...` request per poll to
retrieve all stored datastream values in a single response. Blynk's official
[Get Multiple Datastream Values](https://docs.blynk.io/en/blynk.cloud/device-https-api/get-multiple-datastream-values)
documentation specifies this endpoint and says the server address comes from
the Blynk console. `BLYNK_BASE_URL` defaults to `https://blynk.cloud`; set it to
the exact HTTPS host displayed for this device if the account uses a regional
server. No repository data identifies the device's assigned region, so do not
assume a regional hostname such as `sgp1`.

After a successful `getAll`, a separate read-only
`/external/api/isHardwareConnected` request records the device online state.
The logger never calls Blynk update endpoints. Normal operation uses two API
requests per poll, plus retries after transient failures. At a 60-second
interval, that is approximately **2,880 requests/day**; if both API calls
exhaust all three configured retries before succeeding (four attempts each),
the maximum is **11,520 requests/day**. Check actual Blynk plan limits before
deployment.

The Blynk response does not provide trustworthy source measurement timestamps.
`polling_timestamp_utc` and `polling_timestamp_jakarta` are logger receipt times;
`measurement_timestamp_utc` is always JSON `null` and explicitly marked
`UNAVAILABLE_FROM_GETALL`. Repeated or retained Blynk values are snapshots of
stored values, not proof of fresh sensor measurements. The device-connected
flag is connectivity only, not freshness.

## Existing virtual pin contract

The list below preserves the repository's existing pin ownership. Sensor and
analytics mappings and units follow `docs/cloud-analytics.md`; ML-2 follows
`ml2/config.py` and `ml2/README.md`. ML-1/actuator pin semantics are not fully
documented in the repository, so their original pin numbers are retained with
generic labels and `unknown` units rather than guessed meanings. Values for
unmapped future pins are preserved in JSONL with unknown metadata.

| Category | Virtual pins | Known meaning / units |
|---|---|---|
| Sensors and profile | V0–V4, V12, V22–V23 | Temperature °C, RH %, MQ-2 raw ADC count, chicken-scale weight g, feed-inventory weight g, mortality bird, age day, initial population bird |
| Actuators / legacy | V5–V9, V18–V19 | Existing actuator/legacy values; exact pin semantics and units are not assigned by this logger |
| Cloud Analytics | V10–V11, V13–V17, V21, V24–V25 | Representative weight g; estimated daily feed disappearance g/flock/day; actual ADG g/day; cumulative FCR and PI dimensionless; THI index; forecast °C; daily feed target g/flock/day; fulfillment %; remaining feed g |
| ML-1 | V26, V28–V30, V38–V41 | ML-1-owned data; pin semantics and units are not sufficiently specified in repository documentation |
| ML-2 | V20, V27, V31–V37 | Predicted weight g; interval feed g/bird; sex category; predicted ADG g/day; period FCR dimensionless; target age day; status; interval day; published-at timestamp |

MQ-2 is archived as raw ADC. No ammonia ppm or calibrated gas concentration is
derived. V19 is only observed and never written.

## Files and schema

Runtime files are created below `data/` and `logs/`:

```text
data/
├── snapshots.jsonl
├── sensor_history.csv
├── actuator_history.csv
├── ml1_history.csv
├── ml2_history.csv
└── analytics_history.csv
logs/
└── logger.log
```

Each JSONL line is a complete immutable poll record, including every known pin
(absent values remain `null`), additional returned pins, source/API status,
device connectivity, and both polling time zones. Each categorized CSV has one
row per known pin per poll. Its `value` field is JSON-encoded (`null` for a
missing value), preserving the distinction between absent data and numeric
zero. The CSV's measurement timestamp field is the literal `null`.
CSV rows also include source/mode, measurement timestamp availability, and
sanitized API/device-status error codes.

API, connection, timeout, invalid-response, and device-status failures are
logged without request URLs, tokens, or response bodies. A failed `getAll`
still produces a snapshot with `api_status=ERROR`, a sanitized error code, and
null pin values; a device-status failure does not discard successfully fetched
datastream values. Each poll retries transient failures with bounded exponential
backoff and then continues on the next interval.

## Configuration and offline tests

No pip install, database, container, Node.js, web framework, or root access is
needed. Use Python 3.12.16 or compatible Python 3.9+ (for standard-library
`zoneinfo`).

```bash
cd campus_server
cp .env.example .env
chmod 600 .env
${EDITOR:-vi} .env
cd ..
python3.12 -m unittest discover -s campus_server/tests -v
```

Set `BLYNK_TOKEN` in `.env` to the device auth token. Do not put credentials in
shell command arguments, source files, commits, tickets, or logs. Configure the
regional host using the Blynk console. Supported environment settings:

| Variable | Default | Description |
|---|---:|---|
| `BLYNK_TOKEN` | required | Device auth token |
| `BLYNK_BASE_URL` | `https://blynk.cloud` | Exact HTTPS Blynk Cloud hostname from device console |
| `POLL_INTERVAL_SECONDS` | `60` | Poll cadence; minimum 1 second |
| `REQUEST_TIMEOUT_SECONDS` | `10` | Per-request timeout; minimum 1 second |
| `MAX_RETRIES` | `3` | Retries per API request; exponential backoff starts at 1 second and caps at 30 seconds |
| `DATA_DIR` | `campus_server/data` | Snapshot and CSV output directory |
| `LOG_DIR` | `campus_server/logs` | Logger output directory |

Offline tests use mocked responses and never contact Blynk. They validate the
one-request `getAll` behavior, status endpoint, input/host validation, retry
backoff, credential-safe errors, pin coverage, null preservation, timestamps,
CSV/JSONL appends, and API error handling.

## CentOS Stream 10 deployment over Teleport

From the workstation with the repository checkout and Teleport configured,
copy only the isolated logger directory (not ML models or historical datasets):

```bash
export TELEPORT_USER='<your-campus-account>'
tsh ssh "${TELEPORT_USER}@kelompok6" 'mkdir -p ~/si-aiyam'
tsh scp -r campus_server "${TELEPORT_USER}@kelompok6:~/si-aiyam/"
```

Connect and verify the installed interpreter and files:

```bash
tsh ssh "${TELEPORT_USER}@kelompok6"
cd ~/si-aiyam/campus_server
python3.12 --version
cd ~/si-aiyam
python3.12 -m unittest discover -s campus_server/tests -v
```

Create and protect the private runtime configuration:

```bash
umask 077
cp .env.example .env
${EDITOR:-vi} .env
chmod 600 .env
mkdir -p data logs
chmod 700 data logs
```

Set the token and the host shown in the device's Blynk console in `.env`.
`BLYNK_TOKEN` is sent to Blynk as the documented HTTPS query parameter but is
never printed or included in logger errors. The HTTP client rejects non-HTTPS
hosts, non-Blynk hosts, URL credentials, and redirects.

### Manual one-shot check

```bash
cd ~/si-aiyam/campus_server
set -a
. ./.env
set +a
python3.12 data_logger.py --once
```

Inspect the newest result without printing credentials:

```bash
tail -n 2 logs/logger.log
tail -n 1 data/snapshots.jsonl
head -n 3 data/sensor_history.csv
```

Verify output files and CSV rows:

```bash
find data -maxdepth 1 -type f -printf '%f %s bytes\n' | sort
python3.12 -c 'import csv,pathlib; p=pathlib.Path("data"); print({f.name: sum(1 for _ in csv.DictReader(f.open(encoding="utf-8", newline=""))) for f in p.glob("*_history.csv")})'
```

## Persistent execution without root

If user systemd is available and the account is configured to keep user services
running after logout:

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/campus-data-logger.service <<'UNIT'
[Unit]
Description=Si AIyam campus Blynk data logger
After=network-online.target

[Service]
Type=simple
WorkingDirectory=%h/si-aiyam/campus_server
EnvironmentFile=%h/si-aiyam/campus_server/.env
ExecStart=/usr/bin/python3.12 %h/si-aiyam/campus_server/data_logger.py
Restart=on-failure
RestartSec=10
UMask=0077

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable --now campus-data-logger.service
systemctl --user status campus-data-logger.service
```

Check `command -v python3.12` and replace `/usr/bin/python3.12` with its exact
path if different. Persistent execution after logout may require an administrator
to enable user lingering once (`loginctl enable-linger <account>`); without that
host-level setting, use a managed user shell or ask the campus administrator.

Monitor and stop the user service:

```bash
systemctl --user status campus-data-logger.service
journalctl --user -u campus-data-logger.service -f
tail -f ~/si-aiyam/campus_server/logs/logger.log
systemctl --user stop campus-data-logger.service
```

Alternatively, for a simple no-root background process when user systemd is not
available:

```bash
cd ~/si-aiyam/campus_server
set -a
. ./.env
set +a
nohup python3.12 data_logger.py </dev/null >/dev/null 2>&1 &
echo $! > logger.pid
```

Monitor with `tail -f logs/logger.log`; stop it with
`kill "$(cat logger.pid)"` and then remove only `logger.pid`. Prefer a supervised
systemd user service for automatic restart and reliable shutdown.
