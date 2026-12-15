V4.2 ML1 Dashboard patch (live telemetry only).
Copy BLYNK_TEMPLATE_ID, BLYNK_TEMPLATE_NAME, BLYNK_AUTH_TOKEN, WIFI_SSID and WIFI_PASS from your currently working sketch before uploading. Do not expose credentials in recordings.
V26 phase string; V28 fan demand; V29 latency in microseconds; V30 status; V38 alarm demand; V39 gas validity; V40 sampling gap ms; V41 class -1..3.
Initial/reconnect snapshot, changes throttled to 2 seconds, full refresh 60 seconds. Replay remains separate in Serial Monitor; V5/V18 report physical fan/logical alarm. V26/V41 show live classification only. No changes to model, fuzzy, actuator control, HX711 or ML2.
Static review only: Arduino compilation and hardware test not performed.
