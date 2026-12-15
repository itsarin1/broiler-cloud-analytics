#ifndef GAS_MODEL_H
#define GAS_MODEL_H

#include <Arduino.h>
#include <math.h>

// ============================================================================
// KONFIGURASI HARDWARE & MODEL ML-1 (AUTO-GENERATED DARI PYTHON)
// ============================================================================
// Konfigurasi ADC ESP32: 12-bit (0-4095), Attenuation 11 dB
// Urutan 8 Fitur (JANGAN DIUBAH):
// [0] adc_curr, [1] delta_1, [2] delta_2, [3] roll_mean_5,
// [4] roll_std_5, [5] roll_max_5, [6] roll_min_5, [7] net_rise_5
// ============================================================================

#define GAS_WINDOW_SIZE 5
#define GAS_NUM_FEATURES 8
// Batas operasional ADC berdasarkan dataset prototipe (bukan ambang ppm amonia)
#define GAS_OPERATIONAL_ADC_THRESHOLD 315.0f
// Minimum siklus berturut-turut sebelum exhaust boleh dimatikan (anti-chattering)
#define EXHAUST_OFF_HOLD_CYCLES 3

enum GasPhase {
    GAS_BASELINE = 0,
    GAS_STIMULUS = 1,
    GAS_PEAK     = 2,
    GAS_RECOVERY = 3
};

class GasMLClassifier {
private:
    float buffer[GAS_WINDOW_SIZE];
    int count;
    int last_phase;
    float last_adc;
    int low_demand_streak;
    bool exhaust_latched;

    int predictTree(const float features[GAS_NUM_FEATURES]) {
        if (features[0] <= 1774.000000f) { // adc_curr
            if (features[0] <= 314.500000f) { // adc_curr
                if (features[2] <= -0.500000f) { // delta_2
                    if (features[5] <= 280.000000f) { // roll_max_5
                        if (features[2] <= -9.500000f) { // delta_2
                            if (features[4] <= 3.584427f) { // roll_std_5
                                return 3;
                            } else {
                                return 3;
                            }
                        } else {
                            if (features[1] <= -3.500000f) { // delta_1
                                return 0;
                            } else {
                                return 3;
                            }
                        }
                    } else {
                        if (features[3] <= 295.100006f) { // roll_mean_5
                            if (features[7] <= -17.500000f) { // net_rise_5
                                return 3;
                            } else {
                                return 0;
                            }
                        } else {
                            if (features[4] <= 3.411618f) { // roll_std_5
                                return 3;
                            } else {
                                return 3;
                            }
                        }
                    }
                } else {
                    if (features[2] <= 4.500000f) { // delta_2
                        if (features[3] <= 273.500000f) { // roll_mean_5
                            if (features[1] <= -1.500000f) { // delta_1
                                return 0;
                            } else {
                                return 0;
                            }
                        } else {
                            if (features[0] <= 290.500000f) { // adc_curr
                                return 0;
                            } else {
                                return 0;
                            }
                        }
                    } else {
                        if (features[4] <= 1.901343f) { // roll_std_5
                            return 3;
                        } else {
                            if (features[4] <= 3.019905f) { // roll_std_5
                                return 0;
                            } else {
                                return 0;
                            }
                        }
                    }
                }
            } else {
                if (features[7] <= 43.500000f) { // net_rise_5
                    if (features[5] <= 357.000000f) { // roll_max_5
                        if (features[7] <= -8.500000f) { // net_rise_5
                            if (features[5] <= 334.500000f) { // roll_max_5
                                return 3;
                            } else {
                                return 1;
                            }
                        } else {
                            if (features[4] <= 2.169739f) { // roll_std_5
                                return 1;
                            } else {
                                return 1;
                            }
                        }
                    } else {
                        if (features[7] <= -11.500000f) { // net_rise_5
                            if (features[6] <= 355.500000f) { // roll_min_5
                                return 3;
                            } else {
                                return 1;
                            }
                        } else {
                            if (features[5] <= 362.500000f) { // roll_max_5
                                return 1;
                            } else {
                                return 3;
                            }
                        }
                    }
                } else {
                    if (features[6] <= 255.000000f) { // roll_min_5
                        return 3;
                    } else {
                        if (features[7] <= 1083.500000f) { // net_rise_5
                            if (features[4] <= 179.232265f) { // roll_std_5
                                return 1;
                            } else {
                                return 1;
                            }
                        } else {
                            if (features[7] <= 1203.000000f) { // net_rise_5
                                return 3;
                            } else {
                                return 3;
                            }
                        }
                    }
                }
            }
        } else {
            if (features[3] <= 896.200012f) { // roll_mean_5
                return 3;
            } else {
                if (features[5] <= 1885.000000f) { // roll_max_5
                    if (features[6] <= 571.500000f) { // roll_min_5
                        return 3;
                    } else {
                        return 2;
                    }
                } else {
                    if (features[2] <= -359.000000f) { // delta_2
                        return 2;
                    } else {
                        return 2;
                    }
                }
            }
        }
    }

public:
    GasMLClassifier() {
        reset();
    }

    // Reset total saat pembacaan ADC invalid atau pergantian skenario uji
    void reset() {
        for (int i = 0; i < GAS_WINDOW_SIZE; i++) {
            buffer[i] = 0.0f;
        }
        count = 0;
        last_phase = GAS_BASELINE;
        last_adc = 0.0f;
        low_demand_streak = 0;
        exhaust_latched = false;
    }

    // Update sliding window (5 sampel) dan kembalikan prediksi fase (0..3)
    int updateAndPredict(float adc_val) {
        if (isnan(adc_val) || adc_val < 0.0f || adc_val > 4095.0f) {
            reset();
            return GAS_BASELINE;
        }

        last_adc = adc_val;

        if (count < GAS_WINDOW_SIZE) {
            buffer[count] = adc_val;
            count++;
        } else {
            for (int i = 0; i < GAS_WINDOW_SIZE - 1; i++) {
                buffer[i] = buffer[i + 1];
            }
            buffer[GAS_WINDOW_SIZE - 1] = adc_val;
        }

        float features[GAS_NUM_FEATURES];
        int k = count;

        // [0] adc_curr
        features[0] = adc_val;

        // [1] delta_1 & [2] delta_2 (konsisten untuk buffer awal 1-4 sampel)
        float delta_1 = (k >= 2) ? (buffer[k - 1] - buffer[k - 2]) : 0.0f;
        float delta_2 = (k >= 3) ? (buffer[k - 1] - buffer[k - 3]) : delta_1;
        features[1] = delta_1;
        features[2] = delta_2;

        // Statistik window k sampel
        float sum = 0.0f;
        float max_v = buffer[0];
        float min_v = buffer[0];
        for (int i = 0; i < k; i++) {
            sum += buffer[i];
            if (buffer[i] > max_v) max_v = buffer[i];
            if (buffer[i] < min_v) min_v = buffer[i];
        }
        float mean_v = sum / (float)k;

        // [4] roll_std_5 (Population Std ddof=0, identik dengan np.std(..., ddof=0))
        float sq_diff_sum = 0.0f;
        for (int i = 0; i < k; i++) {
            float diff = buffer[i] - mean_v;
            sq_diff_sum += diff * diff;
        }
        float std_v = sqrtf(sq_diff_sum / (float)k);

        features[3] = mean_v;                      // roll_mean_5
        features[4] = std_v;                       // roll_std_5
        features[5] = max_v;                       // roll_max_5
        features[6] = min_v;                       // roll_min_5
        features[7] = buffer[k - 1] - buffer[0];   // net_rise_5

        last_phase = predictTree(features);
        updateActuatorState();
        return last_phase;
    }

    void updateActuatorState() {
        // Stimulus & Peak langsung mengaktifkan dan mengunci exhaust
        if (last_phase == GAS_STIMULUS || last_phase == GAS_PEAK) {
            exhaust_latched = true;
            low_demand_streak = 0;
        }
        // Recovery: exhaust tetap ON selama ADC masih di atas batas operasional 315
        else if (last_phase == GAS_RECOVERY && last_adc >= GAS_OPERATIONAL_ADC_THRESHOLD) {
            exhaust_latched = true;
            low_demand_streak = 0;
        }
        // Baseline atau Recovery dengan ADC rendah: butuh EXHAUST_OFF_HOLD_CYCLES berturut-turut
        else {
            low_demand_streak++;
            if (low_demand_streak >= EXHAUST_OFF_HOLD_CYCLES) {
                exhaust_latched = false;
            }
        }
    }

    // Jika true -> Exhaust wajib ON. Jika false -> ikuti keputusan Fuzzy Logic suhu.
    bool should_activate_exhaust() const {
        return exhaust_latched;
    }

    // Alarm hanya aktif saat fase Peak
    bool should_activate_alarm() const {
        return (last_phase == GAS_PEAK);
    }

    int getLastPhase() const {
        return last_phase;
    }
};

inline const char* gas_phase_to_string(int phase) {
    switch (phase) {
        case GAS_BASELINE: return "Baseline";
        case GAS_STIMULUS: return "Stimulus";
        case GAS_PEAK:     return "Peak";
        case GAS_RECOVERY: return "Recovery";
        default:           return "Unknown";
    }
}

// Global instance siap pakai untuk firmware ESP32 V4
extern GasMLClassifier gasML;

#endif // GAS_MODEL_H
