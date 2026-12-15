# ML-1 Gas Phase Classification (MQ-2) — ESP32 Firmware V4

## 1. Deskripsi Sistem
Model **ML-1** mengklasifikasikan fase sinyal analog sensor gas MQ-2 (ADC 12-bit, attenuation 11 dB, interval sampling ~2 detik) ke dalam 4 fase operasional:
- **Class 0 — Baseline**: Kondisi udara normal/stabil. Keputusan kipas *exhaust* mengikuti Fuzzy Logic suhu & kelembapan.
- **Class 1 — Stimulus**: Kenaikan awal sinyal gas terdeteksi. *Exhaust* segera diaktifkan (`ON`).
- **Class 2 — Peak**: Puncak konsentrasi gas tercapai. *Exhaust* `ON` dan *Alarm* `ON`.
- **Class 3 — Recovery**: Fase penurunan sinyal menuju normal. *Exhaust* tetap dipertahankan `ON` selama nilai ADC masih di atas batas operasional prototipe (`315`) dan memiliki *hold-off counter* agar tidak mati akibat fluktuasi 1 sampel.

> **Catatan Metodologis:** Klasifikasi ini mengenali pola perubahan sinyal gas (bukan regresi konsentrasi amonia dalam satuan ppm). Nilai threshold `315` merupakan batas operasional empiris dari dataset prototipe.

## 2. Pencegahan Data Leakage & Feature Engineering
- Seluruh sampel sesi pengujian **`VAL-04_FIX`** dipisahkan sepenuhnya sebagai *unseen test set* dan dibersihkan dari dataset pelatihan berdasarkan kunci `(timestamp, adc)`.
- Delapan fitur (`adc_curr`, `delta_1`, `delta_2`, `roll_mean_5`, `roll_std_5`, `roll_max_5`, `roll_min_5`, `net_rise_5`) dihitung menggunakan *sliding window* kausal 5 sampel yang **di-reset setiap pergantian sesi** menggunakan standar deviasi populasi (`ddof=0`) agar 100% identik antara Python dan C++.

## 3. Cara Menjalankan & Reproduksi
1. Instal dependensi: `pip install -r requirements.txt`
2. Jalankan ulang pipeline pelatihan atau ekspor header C++: `python export_model.py`
3. Salin file `gas_model.h` ke direktori proyek Arduino IDE / PlatformIO ESP32 Firmware V4, lalu panggil `gasML.updateAndPredict(adc_val)` pada setiap siklus pembacaan sensor MQ-2.
