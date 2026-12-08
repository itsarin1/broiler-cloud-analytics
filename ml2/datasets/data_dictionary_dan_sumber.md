# ML-2 Broiler - data dictionary & sumber

## Sumber (data asli, ditranskripsi dari tabel terbit)
Azabache Asmat LA, Callacna Custodio MA, Koga Yanagui YC, Azabache Asmat JA, Esqueche Llagas JR,
Mendoza Ordonez G, Villena Zapata LI, De La Cruz Castillo AJ. Growth performance, feed efficiency,
blood biochemical responses, and survival of Cobb 500 broilers receiving a phytogenic detoxifying
additive under natural multi-mycotoxin exposure. Veterinary World 2026;19(10):4569-4588.
DOI: 10.14202/vetworld.2026.4569-4588 | https://veterinaryworld.org/Vol.19/October-2026/16.php
- Tabel 2: bobot hidup rata-rata per umur (hari 0, 7, 14, 21, 28, 35, 40).
- Tabel 3: konsumsi pakan per periode (g/ekor, disesuaikan mortalitas) dan FCR.
Penelitian asli: 828 ayam Cobb 500, 4 kelompok x 207, 40 hari, 2 kandang komersial.
Dataset ML-2 = 24 baris AGREGAT (4 kelompok x 6 interval), bukan data per ekor.

## Pembanding standar (opsional, bukan data latih)
Aviagen, Ross 308/308 FF Broiler Performance Objectives 2022 (standar target breeder, 1 kurva, bukan pengamatan).

## Keterbatasan
- Tanpa suhu/RH harian dan tanpa amonia -> tidak ada klaim dampak lingkungan/NH3.
- Prediksi per titik timbang (7 hari; 5 hari dari umur 35), bukan harian.
- Pakan dan FCR: satu nilai per kompartemen per periode (tanpa replikasi). Aditif terkonfusi dengan kandang.
- Validasi Leave-One-Group-Out pada 4 kelompok dari 2 kandang satu penelitian: generalisasi ke peternakan lain belum terbukti.

## dataset_pertumbuhan_raw.csv (hasil transkripsi apa adanya)
| kolom | satuan | keterangan |
|---|---|---|
| group | - | T1-MC jantan kontrol, T2-HC betina kontrol, T3-ME jantan aditif, T4-HE betina aditif |
| sex | - | M / F |
| additive | - | control / additive |
| age_start_d, age_end_d | hari | batas interval |
| bw_start_g, bw_end_g | g | bobot rata-rata awal/akhir interval (Tabel 2) |
| feed_period_g_per_bird | g/ekor | konsumsi pakan interval (Tabel 3) |
| feed_cum_g_per_bird | g/ekor | akumulasi pakan (dihitung dari Tabel 3) |
| fcr_reported | rasio | FCR Tabel 3 (hasil cek: FCR kumulatif) |
| fcr_check_cum_feed_over_gain | rasio | verifikasi: pakan kumulatif / (bw_end - bobot awal); selisih maks dgn paper 0,011 |

## dataset_pertumbuhan_clean.csv (raw + kolom turunan rumus, bukan ML)
| kolom tambahan | rumus / keterangan |
|---|---|
| interval_days | age_end_d - age_start_d |
| sex_M | 1 jika jantan, 0 betina |
| gain_g | bw_end_g - bw_start_g |
| adg_g_per_day | gain_g / interval_days (ADG aktual) |
| fcr_period | feed_period_g_per_bird / gain_g (FCR periode) |
Pengecekan: missing = 0, duplikat = 0, satuan konsisten (g), tidak ada outlier IQR pada ADG/pakan.

## Input/output inference (inference_ml2.py -> predict_next)
Input: age_days in {0, 7, 14, 21, 28, 35}; bw_g adalah rata-rata kelompok dalam gram dan harus berada di dalam rentang observasi latih persis untuk kombinasi umur dan jenis kelamin tersebut (nilai di luar rentang ditolak, bukan diekstrapolasi); sex in {M,F}.
Output: umur_target_hari, bobot_prediksi_g, pakan_prediksi_g_per_ekor, adg_prediksi_g_per_hari, fcr_periode_turunan, peringatan.
