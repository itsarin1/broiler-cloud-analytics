# Original ESP32 V4.2 firmware

`KandangAyamV42_ML1Dashboard/KandangAyamV42_ML1Dashboard.ino` is the locally
found `KandangAyamV42_ML1Dashboard.ino` source. Its exact companion header is
kept beside it. The sketch contains the original local control, fuzzy logic,
ML-1, Blynk, sensor, and actuator implementations; this integration does not
replace those behaviors or introduce the V4.3 Exhibition firmware.

## Credential handling in the repository copy

The local source contained Wi-Fi and Blynk credentials. In this repository
copy only, those credential declarations were replaced by
`#include "secrets.h"`. No control, telemetry, pin, model, or actuator logic
was changed. Copy `secrets.example.h` to `secrets.h` locally and provide values
there before compiling. The sketch-local `.gitignore` excludes `secrets.h`;
never commit that private file. The original local source was not modified.

## Build dependencies and limits

The sketch's local header dependency is `gas_model.h`. It includes
`BlynkSimpleEsp32.h` and `DHT.h` from the Arduino Blynk and DHT sensor
libraries, plus the ESP32 Arduino core. HX711 sampling logic is implemented in
the sketch; no separate HX711 header was present beside the source. Library
versions were not specified in the supplied files.

The source sets its MQ sampling cadence to 2 seconds and its Blynk telemetry
cadence to 60 seconds; these original values have not been changed. Static
source and dependency checks were performed only. Arduino CLI/compiler tooling
was unavailable, and no board was flashed or actuators exercised.
