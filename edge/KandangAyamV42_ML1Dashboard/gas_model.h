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
        if (features[0] <= 309.500000f) { // adc_curr
            if (features[1] <= -3.500000f) { // delta_1
                if (features[2] <= 2.500000f) { // delta_2
                    return 0;
                } else {
                    if (features[4] <= 2.822106f) { // roll_std_5
                        return 1;
                    } else {
                        return 0;
                    }
                }
            } else {
                if (features[3] <= 311.900009f) { // roll_mean_5
                    return 0;
                } else {
                    if (features[2] <= -6.500000f) { // delta_2
                        return 0;
                    } else {
                        return 3;
                    }
                }
            }
        } else {
            if (features[5] <= 1774.000000f) { // roll_max_5
                if (features[4] <= 13.388002f) { // roll_std_5
                    if (features[3] <= 756.799988f) { // roll_mean_5
                        if (features[3] <= 332.900009f) { // roll_mean_5
                            if (features[4] <= 8.233557f) { // roll_std_5
                                return 3;
                            } else {
                                return 1;
                            }
                        } else {
                            return 3;
                        }
                    } else {
                        return 1;
                    }
                } else {
                    if (features[6] <= 409.000000f) { // roll_min_5
                        if (features[0] <= 321.000000f) { // adc_curr
                            if (features[2] <= -71.000000f) { // delta_2
                                return 0;
                            } else {
                                return 3;
                            }
                        } else {
                            if (features[4] <= 17.042831f) { // roll_std_5
                                return 1;
                            } else {
                                return 1;
                            }
                        }
                    } else {
                        if (features[1] <= 162.500000f) { // delta_1
                            return 3;
                        } else {
                            return 1;
                        }
                    }
                }
            } else {
                if (features[1] <= 600.500000f) { // delta_1
                    if (features[5] <= 1840.000000f) { // roll_max_5
                        if (features[3] <= 1502.900024f) { // roll_mean_5
                            if (features[7] <= 26.000000f) { // net_rise_5
                                return 3;
                            } else {
                                return 1;
                            }
                        } else {
                            return 2;
                        }
                    } else {
                        if (features[7] <= -122.000000f) { // net_rise_5
                            return 3;
                        } else {
                            if (features[2] <= -461.500000f) { // delta_2
                                return 3;
                            } else {
                                return 2;
                            }
                        }
                    }
                } else {
                    return 1;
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
