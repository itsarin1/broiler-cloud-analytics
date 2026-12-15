// V4.2 QUOTA OPTIMIZED - V4 INTEGRASI ML-1 (shadow default) - V3 INTEGRASI - 10 detik, dual HX711 gabungan, tare/lock manual.
// Turunan firmware revisi final; konfigurasi PIN tidak diubah.
/*
 * KANDANG AYAM CERDAS | ESP32 DevKit V1 30 pin
 * Board: ESP32 Dev Module; Monitor 115200
 * Sensor: DHT22 GPIO13, gas ADC GPIO34 (11 dB), 2x HX711 DT35/DT36 + SCK14.
 * Relay active HIGH: fan GPIO26, pump GPIO27; LEDs lamp GPIO33, conveyor GPIO25;
 * buzzer active HIGH GPIO32.
 * Important: Legacy GPIO12 powering sensors is TEMPORARY and NOT recommended.
 * Move sensor VCC to dedicated ESP32 3V3 for production, set flag 0.
 */
#include "secrets.h"
#define BLYNK_PRINT Serial

#include <Arduino.h>
#include <WiFi.h>
#include <BlynkSimpleEsp32.h>
#include <DHT.h>

#include <math.h>
#include <string.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <freertos/queue.h>
#include <atomic>
#include "gas_model.h"

// ML1 live telemetry; V27 and ML2 pins remain untouched.
#define ENABLE_ML1_BLYNK_TELEMETRY 1
constexpr unsigned long MQ_SAMPLE_MS=2000UL, MQ_WARMUP_MS=600000UL, MQ_STALE_MS=5000UL;
GasMLClassifier gasML;
unsigned long mqStart=0, mqLast=0, mlLatencyUs=0;
int mlPhase=-1, mlSamples=0;
bool mlActive=false, mlReady=false, mlFan=false, mlAlarm=false;
const char* mlStatus="WARMUP";
// Post-processing eksperimental, bukan perubahan Decision Tree atau ambang NH3.
struct DemandPolicy {
  bool fan=false, alarm=false;
  unsigned int low=0, nonPeak=0;
  void reset() { fan=false; alarm=false; low=0; nonPeak=0; }
  void update(int phase, int adc, bool rawFan) {
    // Fan tidak boleh berhenti hanya karena satu label baseline.
    if (rawFan || phase==GAS_STIMULUS || phase==GAS_PEAK || adc>=315) {
      fan=true; low=0;
    } else if (phase==GAS_BASELINE) {
      if (low<3) ++low;
      if (low>=3) fan=false;
    } else low=0;
    // Peak memicu langsung; 3 sampel non-Peak berturut-turut untuk melepas.
    if (phase==GAS_PEAK) { alarm=true; nonPeak=0; }
    else { if(nonPeak<3) ++nonPeak; if(nonPeak>=3) alarm=false; }
  }
};
DemandPolicy livePolicy;
bool mlRawFan=false, mlRawAlarm=false;
unsigned long mqGapMs=0;

void resetML(const char* status) {
  gasML.reset(); livePolicy.reset(); mlRawFan=false; mlRawAlarm=false; mlSamples=0; mlPhase=-1; mlReady=false; mlFan=false; mlAlarm=false; mlLatencyUs=0; mlStatus=status;
}



// 0 untuk wiring akhir: sensor menggunakan catu 3V3 yang sesuai.
// 1 hanya kompatibilitas wiring pengujian lama dengan GPIO12; TIDAK aman sebagai catu permanen.
#define LEGACY_GPIO12_POWER 0 // wiring final 3V3 asli
// Set 1 hanya setelah mengukur baseline ADC gas dan ambang respons dengan aman.
// Logika ini mendeteksi alkohol untuk DEMO, tidak mendeteksi konsentrasi amonia.
#define ENABLE_GAS_DEMO 0
constexpr int GAS_DEMO_ON_ADC = 350;   // CONTOH, WAJIB tentukan dari uji baseline dan paparan
constexpr int GAS_DEMO_OFF_ADC = 240;  // contoh; kalibrasi ambang sebelum mengaktifkan demo
// Menggunakan event Blynk khusus gas hanya bila kamu sudah membuat/mengganti
// salah satu dari lima slot event dengan kode 'peringatan_gas_simulasi'.
#define ENABLE_GAS_BLYNK_EVENT 0
#define ENABLE_SUHU_BLYNK_EVENT 1

constexpr int PIN_SENSOR_PWR = 12, PIN_DHT = 13, PIN_MQ = 34;
constexpr int HX_SCK = 14, HX_DT1 = 35, HX_DT2 = 36;
constexpr int PIN_FAN = 26, PIN_PUMP = 27, PIN_LAMP = 33;
constexpr int PIN_CONVEYOR = 25, PIN_BUZZER = 32;
constexpr unsigned long SENSOR_MS = 2500UL;
constexpr unsigned long TELEMETRY_MS = 60000UL;
constexpr unsigned long STATUS_HEARTBEAT_MS = 300000UL;
constexpr unsigned long WIFI_RETRY_MS = 30000UL;
constexpr unsigned long BLYNK_RETRY_MS = 10000UL;
constexpr unsigned long CONTROL_MS = 200UL;
constexpr unsigned long CONV_ON_MS = 5000UL;
constexpr unsigned long CONV_INTERVAL_MS = 6UL * 3600000UL;
constexpr unsigned long GAS_CONV_COOLDOWN_MS = 60000UL; // cegah pengulangan cepat
constexpr unsigned long STATUS_MS = 2000UL;             // sinkron status aktuator Blynk

DHT dht(PIN_DHT, DHT22);
// Semua pemanggilan Blynk berada pada task cloud; state edge hanya di loop Arduino.
struct CloudCommand { int pin; int value; float threshold; uint32_t session; uint32_t receivedMs; };
struct CloudSnapshot {
  float t,h,ayam,pakan; int adc; bool dht,mq,manual; bool outputs[5]; bool tempEvent;
  bool mlReady, mlFan, mlAlarm; unsigned long mlLatencyUs, mlGapMs; int mlClass;
  char mlPhaseLabel[24], mlStatusLabel[24];
};
QueueHandle_t commandQueue=nullptr, snapshotQueue=nullptr;
std::atomic<bool> cloudOnline(false);
std::atomic<uint32_t> cloudSession(0), cloudProgress(0);
uint32_t edgeSession=0;
bool alarmDemand=false; // logical alarm distinct from physical buzzer pulses
bool tempEventPending=false;
unsigned long lastSnapshot=0;


float suhu = NAN, lembap = NAN, bobotAyam = NAN, bobotPakan = NAN;
int mqADC = 0;
bool dhtValid = false, hxValid = false, mqValid = false;
bool manualMode = false, req[4] = {false, false, false, false};
bool actual[5] = {false, false, false, false, false};
int32_t raw[2] = {0, 0};
float fanThreshold = 30.0f;
constexpr double K1=-0.00524117, K2=-0.00477708;
constexpr unsigned long HX_WARMUP_MS=120000UL;
unsigned long hxStart=0, hxLast=0;
double zero1=0, zero2=0, weights[10], filtered=0, tareSum1=0, tareSum2=0;
int weightIndex=0, weightCount=0, tareCount=0;
bool tarePending=false, tareValid=false, weightStable=false;
unsigned long tareStart=0, tareDelayStart=0;
int weighMode=0; // 0 none, 1 ayam, 2 pakan
bool emptyConfirmed=false;

bool pumpRunning = false, conveyorRunning = false;
bool gasDemoAlert = false;
bool gasConveyorUsedThisEpisode = false;
bool tempHighEventSent = false;
bool gasEventSent = false;
bool statusDirty = true;
unsigned long gasConveyorLastStart = 0;
bool gasConveyorEverStarted = false;
int gasAboveCount = 0, gasBelowCount = 0;
unsigned long lastConveyor = 0, convBegin = 0;
unsigned long lastWifiTry = 0, lastBlynkTry = 0, lastControl = 0;
unsigned long lastSensorTime = 0;
unsigned long lastStatusSend = 0;
// Blynk V5..V8 dipakai sebagai tombol sekaligus status fisik. Device adalah
// sumber kebenaran, jadi state tombol akan direkonsiliasi ke output aktual.

void setAktuator(int index, bool on) {
  static const int pins[5] = {PIN_FAN, PIN_PUMP, PIN_LAMP, PIN_CONVEYOR, PIN_BUZZER};
  if (index < 0 || index >= 5) return;
  digitalWrite(pins[index], on ? HIGH : LOW);
  if (index!=4 && actual[index] != on) statusDirty = true; // do not send every buzzer pulse
  actual[index] = on;
}

// Pembacaan dua HX711 pada clock SCK yang sama, Channel A Gain 128.
bool bacaHX(int32_t &a, int32_t &b) {
  if (digitalRead(HX_DT1) == HIGH || digitalRead(HX_DT2) == HIGH) return false;
  uint32_t x = 0, y = 0;
  noInterrupts();
  for (int i = 0; i < 24; ++i) {
    digitalWrite(HX_SCK, HIGH); delayMicroseconds(2);
    x = (x << 1) | digitalRead(HX_DT1);
    y = (y << 1) | digitalRead(HX_DT2);
    digitalWrite(HX_SCK, LOW); delayMicroseconds(2);
  }
  digitalWrite(HX_SCK, HIGH); delayMicroseconds(2);
  digitalWrite(HX_SCK, LOW); delayMicroseconds(2);
  interrupts();
  if (x == 0x7FFFFF || x == 0x800000 || y == 0x7FFFFF || y == 0x800000) return false;
  a = (x & 0x800000) ? (int32_t)(x | 0xFF000000UL) : (int32_t)x;
  b = (y & 0x800000) ? (int32_t)(y | 0xFF000000UL) : (int32_t)y;
  return true;
}

// Nonblocking weighing: local control continues during warm-up and tare.
void mulaiTare() {
  if (millis()-hxStart < HX_WARMUP_MS) { Serial.println("HX WARM-UP: tunggu 120 detik"); return; }
  tarePending=true; tareValid=false; emptyConfirmed=false;
  tareCount=0; tareSum1=0; tareSum2=0; weightCount=0; weightIndex=0;
  weightStable=false; tareStart=millis(); tareDelayStart=millis();
  Serial.println("TARE DIMULAI: platform harus kosong");
}
void updateHX() {
  unsigned long now=millis();
  if (now-hxStart < HX_WARMUP_MS) return;
  static bool readyPrinted=false;
  if (!readyPrinted) { readyPrinted=true; Serial.println("HX SIAP: kosongkan platform lalu ketik T"); }
  if (tarePending && now-tareStart>20000UL) { tarePending=false; tareValid=false; Serial.println("TARE GAGAL: ulangi T"); }
  if (now-hxLast<500UL) return;
  int32_t a,b;
  if (!bacaHX(a,b)) { if(now-hxLast>2000UL) {hxValid=false; weightStable=false; weightCount=0; weightIndex=0;} return; }
  hxLast=now; hxValid=true; raw[0]=a; raw[1]=b;
  if(tarePending) {
    if(now-tareDelayStart<3000UL) return;
    tareSum1+=a; tareSum2+=b;
    if(++tareCount>=25) { zero1=tareSum1/tareCount; zero2=tareSum2/tareCount; tarePending=false; tareValid=true; weightCount=0; weightIndex=0; Serial.println("TARE OK"); }
    return;
  }
  if(!tareValid) return;
  double w=K1*(a-zero1)+K2*(b-zero2);
  weights[weightIndex]=w; weightIndex=(weightIndex+1)%10;
  if(weightCount<10) ++weightCount;
  double sum=0, lo=weights[0], hi=weights[0];
  for(int i=0;i<weightCount;i++){sum+=weights[i]; if(weights[i]<lo)lo=weights[i]; if(weights[i]>hi)hi=weights[i];}
  filtered=sum/weightCount; weightStable=weightCount==10 && hi-lo<=2.0;
  if(weightStable && fabs(filtered)<=1.0) emptyConfirmed=true;
  Serial.printf("HX1=%ld HX2=%ld RAW=%.2f FILTERED=%.2f STATUS=%s\n",(long)a,(long)b,w,filtered,weightStable?"STABLE":"UNSTABLE");
}
void mulaiConveyor(unsigned long now);
void printML();
void startReplay(bool drive);
void stopReplay();
bool replayRunning=false, replayDrive=false, replayFan=false, replayAlarm=false;

void perintahSerial(String cmd) {
  cmd.trim(); cmd.toUpperCase();
  if(cmd=="REPLAY") { startReplay(false); return; }
  if(cmd=="REPLAYACT") { startReplay(true); return; }
  if(cmd=="REPLAYSTOP") { stopReplay(); return; }
  if(cmd=="MLON") { if(replayRunning || !mlReady || millis()-mqLast>MQ_STALE_MS) {Serial.println("MLON DITOLAK: model belum siap"); return;} mlActive=true; Serial.println("ML ACTIVE: kontrol gas eksperimental"); return; }
  if(cmd=="MLOFF") {stopReplay(); mlActive=false; Serial.println("ML SHADOW: observasi saja"); return;}
  if(cmd=="MLSTATUS") {printML(); return;}
  if(cmd=="T") { mulaiTare(); return; }
  if(cmd=="AYAM" || cmd=="PAKAN") { weighMode=cmd=="AYAM"?1:2; tareValid=false; emptyConfirmed=false; Serial.println("MODE TIMBANG DIPILIH: kosongkan platform lalu T"); return; }
  if(cmd=="LOCK") {
    if(!weighMode || !tareValid || tarePending || !hxValid || millis()-hxLast>2000UL || !emptyConfirmed || !weightStable || filtered<=2 || filtered>10000) {Serial.println("LOCK DITOLAK: pilih mode, tare kosong, tunggu STABLE dengan beban"); return;}
    if(weighMode==1) bobotAyam=filtered; else bobotPakan=filtered;
    Serial.printf("LOCK OK %s %.2f g\n",weighMode==1?"AYAM":"PAKAN",filtered);
    tareValid=false; emptyConfirmed=false; weighMode=0;
    return;
  }
  if(cmd=="S") Serial.printf("T=%.1f RH=%.1f MQ=%d HX=%d FAN=%d MIST=%d LAMP=%d CONV=%d BUZZER=%d\n",suhu,lembap,mqADC,hxValid,actual[0],actual[1],actual[2],actual[3],actual[4]);
  else if(cmd=="CONVTEST" && !manualMode) { mulaiConveyor(millis()); Serial.println("CONVEYOR TEST: simulasi siklus jadwal"); }
  else Serial.println("Perintah: AYAM / PAKAN / T / LOCK / S / CONVTEST / MLSTATUS / MLON / MLOFF / REPLAY / REPLAYACT / REPLAYSTOP");
}

void cekSensor() {
  float t = dht.readTemperature(), h = dht.readHumidity();
  dhtValid = isfinite(t) && isfinite(h) && t >= 5 && t <= 55 && h >= 1 && h <= 100;
  suhu = dhtValid ? t : NAN;
  lembap = dhtValid ? h : NAN;

  lastSensorTime = millis();
  Serial.printf("DHT=%s T=%.1f RH=%.1f | MQ ADC(11dB)=%d %s | HX=%s raw1=%ld raw2=%ld | ayam=%.1fg pakan=%.1fg\n",
    dhtValid ? "OK" : "FAIL", suhu, lembap, mqADC, mqValid ? "RAW VALID" : "INVALID",
    hxValid ? "OK" : "FAIL", (long)raw[0], (long)raw[1], bobotAyam, bobotPakan);
}

void printML() {
  Serial.printf("ML STATUS=%s MODE=%s ADC=%d VALID=%d PHASE=%s CLASS=%d ML_FAN=%d ML_ALARM=%d LATENCY_US=%lu FINAL_FAN=%d FINAL_BUZZER=%d RAW_ML_FAN=%d RAW_ML_ALARM=%d GAP_MS=%lu\n",
    mlStatus,mlActive?"ACTIVE":"SHADOW",mqADC,mqValid,mlReady?gas_phase_to_string(mlPhase):"N/A",mlPhase,mlFan,mlAlarm,mlLatencyUs,actual[0],actual[4],mlRawFan,mlRawAlarm,mqGapMs);
}
void sampleMQ() {
  const unsigned long now=millis();
  if (mqLast && now-mqLast<MQ_SAMPLE_MS) return;
  mqGapMs=mqLast?now-mqLast:0;
  if (mqLast && mqGapMs>MQ_SAMPLE_MS+1000UL) resetML("GAP");
  mqLast=now;
  analogSetPinAttenuation(PIN_MQ, ADC_11db);
  delay(5);
  mqADC = analogRead(PIN_MQ);
  mqValid = mqADC > 0 && mqADC < 4090;

#if ENABLE_GAS_DEMO
  // Bukan ppm NH3. Tiga pembacaan berturut-turut mengurangi false trigger.
  if (mqValid && mqADC >= GAS_DEMO_ON_ADC) {
    gasAboveCount++; gasBelowCount = 0;
  } else if (mqValid && mqADC <= GAS_DEMO_OFF_ADC) {
    gasBelowCount++; gasAboveCount = 0;
  } else {
    gasAboveCount = 0; gasBelowCount = 0;
  }
  if (gasAboveCount >= 3 && !gasDemoAlert) {
    gasDemoAlert = true;
    gasConveyorUsedThisEpisode = false;
    gasEventSent = false;
  }
  if (gasBelowCount >= 3 && gasDemoAlert) {
    gasDemoAlert = false;
    gasConveyorUsedThisEpisode = false;
    gasEventSent = false;
  }
  // Jika sensor invalid sesaat, jangan klaim kondisi gas telah aman.
  // Pertahankan state peringatan; dua pembacaan valid rendah saja yang memulihkan.
  if (!mqValid) { gasAboveCount = 0; gasBelowCount = 0; }
#else
  gasDemoAlert = false;
#endif

  if (!mqValid) resetML("INVALID");
  else if (now-mqStart<MQ_WARMUP_MS) resetML("WARMUP");
  else {
    unsigned long started=micros();
    int prediction=gasML.updateAndPredict((float)mqADC);
    mlLatencyUs=micros()-started;
    if (mlSamples<GAS_WINDOW_SIZE) ++mlSamples;
    mlReady=mlSamples>=GAS_WINDOW_SIZE;
    mlPhase=mlReady?prediction:-1;
    mlRawFan=mlReady && gasML.should_activate_exhaust();
    mlRawAlarm=mlReady && gasML.should_activate_alarm();
    if (mlReady) livePolicy.update(mlPhase,mqADC,mlRawFan);
    mlFan=mlReady && livePolicy.fan;
    mlAlarm=mlReady && livePolicy.alarm;
    mlStatus=mlReady?"READY":"BUFFERING";
  }
  printML();
}

float ramp(float x, float a, float b) { return constrain((x - a) / (b - a), 0.0f, 1.0f); }
float centroid(float off, float on) {
  float mass = 0, moment = 0;
  for (int i = 0; i <= 100; ++i) {
    float z = i / 100.0f;
    float mu = max(min(off, 1.0f - z), min(on, z));
    mass += mu; moment += z * mu;
  }
  return mass > 0 ? moment / mass : 0;
}

// Pilih satu siklus conveyor, bukan menahan ON selama gas tetap tinggi.
void mulaiConveyor(unsigned long now) {
  conveyorRunning = true;
  convBegin = now;
  lastConveyor = now;
}

void kendali() {
  const unsigned long now = millis();
  const bool valid = dhtValid && (now - lastSensorTime <= 10000UL);
  const float hot = valid ? ramp(suhu, fanThreshold - 2, fanThreshold + 1) : 1.0f;
  const float cold = valid ? 1.0f - ramp(suhu, 24, 27) : 0.0f;
  const float moist = valid ? ramp(lembap, 65, 80) : 1.0f;
  const float needMist = min(hot, 1.0f - moist);

  bool fan = centroid(1 - hot, hot) > 0.53f;
  bool pump = centroid(1 - needMist, needMist) > 0.57f;
  bool lamp = centroid(1 - cold, cold) > 0.55f;

  // Conveyor: jadwal otomatis / perintah manual sesaat / gas demo satu siklus.
  if (conveyorRunning && now - convBegin >= CONV_ON_MS) conveyorRunning = false;
  if (!conveyorRunning && !manualMode && now - lastConveyor >= CONV_INTERVAL_MS)
    mulaiConveyor(now);

  // Kondisi gas demo memaksa ventilasi pada mode apa pun. Conveyor hanya 5 detik
  // dan maksimal satu siklus per episode gas, bukan terus menerus ON.
#if ENABLE_GAS_DEMO
  if (gasDemoAlert && !gasConveyorUsedThisEpisode && !conveyorRunning &&
      (!gasConveyorEverStarted || now - gasConveyorLastStart >= GAS_CONV_COOLDOWN_MS)) {
    mulaiConveyor(now);
    gasConveyorLastStart = now;
    gasConveyorEverStarted = true;
    gasConveyorUsedThisEpisode = true;
  }
#endif

  if (manualMode) {
    fan = req[0]; pump = req[1]; lamp = req[2];
    // Switch V8: perintah impuls; satu klik menghasilkan satu siklus 5 detik.
    if (req[3]) {
      if (!conveyorRunning) mulaiConveyor(now);
      req[3] = false;
    }
  }

  // Proteksi keselamatan tidak bisa dilewati mode MANUAL.
  if (!valid || suhu >= 35.0f) fan = true;
  if (!valid || lembap >= 80.0f || suhu < 27.0f) {
    pump = false;
    if (manualMode) req[1] = false; // jangan menyala belakangan tanpa klik baru
  }
  if (!valid || suhu >= 28.0f) {
    lamp = false;
    if (manualMode) req[2] = false;
  }
  if (gasDemoAlert) fan = true;
  // Active experiment: OR fusion; model cannot turn off temperature safety fan.
  // Invalid/stale/buffering is not baseline. Force fan in active mode only.
  const bool mlFresh=mlReady && mqValid && now-mqLast<=MQ_STALE_MS;
  if (mlActive && (!mlFresh || mlFan)) fan=true;
  const bool replayControls=replayRunning && replayDrive && !manualMode;
  if (replayControls && replayFan) fan=true;

// Mist menyala terus selama kondisi terpenuhi, tanpa cooldown.
pumpRunning = pump;

  const bool suhuBahaya = valid && suhu >= 35.0f;
  const bool alarm = !valid || suhuBahaya || gasDemoAlert || (mlActive && (!mlFresh || mlAlarm)) || (replayControls && replayAlarm);
  if (alarmDemand != alarm) statusDirty=true;
  alarmDemand=alarm;
  setAktuator(0, fan);
  setAktuator(1, pumpRunning);
  setAktuator(2, lamp);
  setAktuator(3, conveyorRunning);
  // Pulse starts immediately on alarm; avoid missing narrow modulo slot.
  static bool previousAlarm=false;
  static unsigned long alarmStart=0;
  if (alarm && !previousAlarm) alarmStart=now;
  previousAlarm=alarm;
  setAktuator(4, alarm && (now-alarmStart)%3000UL<400UL);

  // Event suhu dipindahkan ke task cloud; satu event per episode.
  if (!suhuBahaya && valid && suhu < 33.5f) { tempHighEventSent=false; tempEventPending=false; }
  if (suhuBahaya && !tempHighEventSent) { tempEventPending=true; tempHighEventSent=true; }
}

void setModeOtomatis() {
  manualMode=false;
  for(int i=0;i<4;++i) req[i]=false;
  statusDirty=true;
  Serial.println("MODE=AUTO");
}

// Replay lokal, terpisah dari model live. Nilai ilustratif, bukan dataset uji independen.
const int replayADC[]={235,234,240,237,240,346,411,402,368,338,325,313,314,301,293,284,
  831,875,924,837,1125,1830,1649,1667,2269,2219,2185,2157,2118,2290,2158,2044,
  2011,1981,1946,1905,1866,1811,1763,1711,1675,1639,1606,1535,1382,1162,903,700,
  500,400,350,320,310,300,290,280,270,260,250,240,235,234,233,235};
GasMLClassifier replayModel;
DemandPolicy replayPolicy;
size_t replayIndex=0;
unsigned long replayLast=0;
void stopReplay() {
  if(replayRunning) Serial.println("REPLAY END: kembali live shadow");
  replayRunning=false; replayDrive=false; replayFan=false; replayAlarm=false;
}
void startReplay(bool drive) {
  if(replayRunning || mlActive || manualMode || !mlReady || !mqValid || millis()-mqLast>MQ_STALE_MS || mqADC>=315 || !dhtValid || suhu>=35) {
    Serial.println("REPLAY DITOLAK: AUTO, live SHADOW, READY, sensor normal diperlukan"); return;
  }
  replayModel.reset(); replayPolicy.reset(); replayIndex=0; replayLast=millis()-MQ_SAMPLE_MS;
  replayRunning=true; replayDrive=drive; replayFan=false; replayAlarm=false;
  Serial.printf("REPLAY START MODE=%s SIMULATED=1\n",drive?"ACTUATOR":"SHADOW");
}
void updateReplay() {
  if(!replayRunning) return;
  // Stop jika live sensor/lingkungan tidak normal; safety asli selalu berjalan.
  if(manualMode || !mlReady || !mqValid || millis()-mqLast>MQ_STALE_MS || mqADC>=315 || !dhtValid || suhu>=35) { stopReplay(); return; }
  unsigned long now=millis();
  if(now-replayLast<MQ_SAMPLE_MS) return;
  replayLast=now;
  if(replayIndex>=sizeof(replayADC)/sizeof(replayADC[0])) { stopReplay(); return; }
  int adc=replayADC[replayIndex];
  int phase=replayModel.updateAndPredict((float)adc);
  bool ready=replayIndex+1>=GAS_WINDOW_SIZE;
  if(ready) replayPolicy.update(phase,adc,replayModel.should_activate_exhaust());
  replayFan=ready && replayPolicy.fan; replayAlarm=ready && replayPolicy.alarm;
  Serial.printf("REPLAY SIMULATED=1 INDEX=%u ADC=%d PHASE=%s RAW_FAN=%d RAW_ALARM=%d ML_FAN=%d ML_ALARM=%d DRIVE=%d\n",(unsigned)replayIndex,adc,ready?gas_phase_to_string(phase):"N/A",replayModel.should_activate_exhaust(),replayModel.should_activate_alarm(),replayFan,replayAlarm,replayDrive);
  ++replayIndex;
}

void queueCloud(int pin,int value,float threshold=0) {
  CloudCommand c={pin,value,threshold,cloudSession.load(),millis()};
  if(xQueueSend(commandQueue,&c,0)!=pdTRUE) {
    cloudSession.fetch_add(1); // invalidate queued commands, force edge AUTO
    xQueueReset(commandQueue);
  }
}
BLYNK_CONNECTED() {
  cloudSession.fetch_add(1); cloudOnline.store(true);
  Blynk.virtualWrite(V9,0); Blynk.syncVirtual(V19);
  Serial.println("BLYNK ONLINE");
}
BLYNK_WRITE(V9) { queueCloud(9,param.asInt()); }
BLYNK_WRITE(V5) { queueCloud(5,param.asInt()); }
BLYNK_WRITE(V6) { queueCloud(6,param.asInt()); }
BLYNK_WRITE(V7) { queueCloud(7,param.asInt()); }
BLYNK_WRITE(V8) { queueCloud(8,param.asInt()); }
BLYNK_WRITE(V19) {
  float threshold; int hours; String s=param.asStr();
  if(sscanf(s.c_str(),"FAN:%f,CONV:%d",&threshold,&hours)==2 && isfinite(threshold) && threshold>=29 && threshold<=30) queueCloud(19,0,threshold);
}
void applyCloudCommands() {
  bool online=cloudOnline.load() && millis()-cloudProgress.load()<5000UL;
  uint32_t session=cloudSession.load();
  if(session!=edgeSession || (!online && manualMode)) { edgeSession=session; setModeOtomatis(); }
  CloudCommand c;
  while(xQueueReceive(commandQueue,&c,0)==pdTRUE) {
    if(!online || c.session!=session || millis()-c.receivedMs>3000UL) continue;
    if(c.pin==19) fanThreshold=c.threshold;
    else if(c.pin==9) {
      if(c.value!=1) setModeOtomatis();
      else if(!manualMode) { stopReplay(); for(int i=0;i<4;++i) req[i]=false; manualMode=true; statusDirty=true; }
    } else if(c.pin>=5 && c.pin<=8) { if(manualMode) req[c.pin-5]=c.value!=0; statusDirty=true; }
  }
}
void publishSnapshot() {
  CloudSnapshot s={suhu,lembap,bobotAyam,bobotPakan,mqADC,dhtValid,mqValid,manualMode,{false,false,false,false,false},tempEventPending};
  for(int i=0;i<5;++i) s.outputs[i]=actual[i];
  s.outputs[4]=alarmDemand; // V18 alarm event, not buzzer pulse
  s.mlReady=mlReady; s.mlFan=mlFan; s.mlAlarm=mlAlarm;
  s.mlLatencyUs=mlLatencyUs; s.mlGapMs=mqGapMs; s.mlClass=mlReady?mlPhase:-1;
  snprintf(s.mlPhaseLabel,sizeof(s.mlPhaseLabel),"%s",mlReady?gas_phase_to_string(mlPhase):"N/A");
  snprintf(s.mlStatusLabel,sizeof(s.mlStatusLabel),"%s",mlStatus);
  xQueueOverwrite(snapshotQueue,&s);
  statusDirty=false; lastSnapshot=millis();
}
void cloudTask(void*) {
  WiFi.mode(WIFI_STA); WiFi.setAutoReconnect(true); WiFi.begin(WIFI_SSID,WIFI_PASS);
  Blynk.config(BLYNK_AUTH_TOKEN);
  unsigned long wifiTry=millis(), blynkTry=millis()-BLYNK_RETRY_MS, lastSend=0, lastState=0;
  bool eventSent=false, haveState=false, wasOnline=false; CloudSnapshot previous={};
  bool haveML=false; CloudSnapshot previousML={}; unsigned long lastML=0;
  for(;;) {
    cloudProgress.store(millis());
    unsigned long now=millis();
    if(WiFi.status()==WL_CONNECTED) {
      if(Blynk.connected()) Blynk.run();
      else if(now-blynkTry>=BLYNK_RETRY_MS) { blynkTry=now; Serial.println("Blynk reconnect (cloud task)..."); Blynk.connect(600); }
    } else {
      if(Blynk.connected()) Blynk.disconnect();
      if(now-wifiTry>=WIFI_RETRY_MS) { wifiTry=now; WiFi.reconnect(); }
    }
    bool online=WiFi.status()==WL_CONNECTED && Blynk.connected();
    if(!online) { haveState=false; haveML=false; wasOnline=false; if(cloudOnline.exchange(false)) cloudSession.fetch_add(1); }
    else if(!wasOnline) { wasOnline=true; lastSend=now-TELEMETRY_MS; lastState=now-STATUS_MS; }
    CloudSnapshot s;
    if(online && xQueuePeek(snapshotQueue,&s,0)==pdTRUE) {
      now=millis();
      if(now-lastSend>=TELEMETRY_MS) {
        lastSend=now;
        if(s.dht) { Blynk.virtualWrite(V0,s.t); Blynk.virtualWrite(V1,s.h); }
        if(s.mq) Blynk.virtualWrite(V2,s.adc);
        if(isfinite(s.ayam)) Blynk.virtualWrite(V3,s.ayam);
        if(isfinite(s.pakan)) Blynk.virtualWrite(V4,s.pakan);
        Serial.println("KIRIM BLYNK: snapshot");
      }
#if ENABLE_ML1_BLYNK_TELEMETRY
      // Live data only: replay never enters the live ML1 history.
      const bool mlHeartbeat=!haveML || now-lastML>=TELEMETRY_MS;
      const bool mlChanged=!haveML || s.mlClass!=previousML.mlClass ||
        s.mlFan!=previousML.mlFan || s.mlAlarm!=previousML.mlAlarm ||
        s.mq!=previousML.mq || strcmp(s.mlStatusLabel,previousML.mlStatusLabel)!=0;
      if(mlHeartbeat || (mlChanged && now-lastML>=STATUS_MS)) {
        if(mlHeartbeat || s.mlClass!=previousML.mlClass) {
          Blynk.virtualWrite(V26,s.mlPhaseLabel); Blynk.virtualWrite(V41,s.mlClass);
        }
        if(mlHeartbeat || s.mlFan!=previousML.mlFan) Blynk.virtualWrite(V28,s.mlFan?1:0);
        if(mlHeartbeat || s.mlAlarm!=previousML.mlAlarm) Blynk.virtualWrite(V38,s.mlAlarm?1:0);
        if(mlHeartbeat || s.mq!=previousML.mq) Blynk.virtualWrite(V39,s.mq?1:0);
        if(mlHeartbeat || strcmp(s.mlStatusLabel,previousML.mlStatusLabel)!=0) Blynk.virtualWrite(V30,s.mlStatusLabel);
        Blynk.virtualWrite(V29,s.mlReady?(double)s.mlLatencyUs:0.0);
        Blynk.virtualWrite(V40,s.mlGapMs);
        previousML=s; haveML=true; lastML=now;
      }
#endif
      bool changed=!haveState || s.manual!=previous.manual;
      for(int i=0;i<5;++i) changed=changed || s.outputs[i]!=previous.outputs[i];
      if((changed && now-lastState>=STATUS_MS) || now-lastState>=STATUS_HEARTBEAT_MS) {
        lastState=now;
        for(int i=0;i<4;++i) Blynk.virtualWrite(V5+i,s.outputs[i]?1:0);
        Blynk.virtualWrite(V9,s.manual?1:0); Blynk.virtualWrite(V18,s.outputs[4]?1:0); previous=s; haveState=true;
      }
#if ENABLE_SUHU_BLYNK_EVENT
      if(s.tempEvent && !eventSent) { Blynk.logEvent("peringatan_suhu_tinggi","Suhu kandang melampaui 35 C; periksa ventilasi."); eventSent=true; }
      if(!s.tempEvent) eventSent=false;
#endif
    }
    vTaskDelay(pdMS_TO_TICKS(20));
  }
}

void setup() {
  Serial.begin(115200); delay(300);
  const int pins[5] = {PIN_FAN, PIN_PUMP, PIN_LAMP, PIN_CONVEYOR, PIN_BUZZER};
  for (int i = 0; i < 5; ++i) {
    digitalWrite(pins[i], LOW); pinMode(pins[i], OUTPUT); setAktuator(i, false);
  }
#if LEGACY_GPIO12_POWER
  Serial.println("PERINGATAN: GPIO12 sebagai daya sensor hanya untuk tes; pindah ke 3V3!");
  pinMode(PIN_SENSOR_PWR, OUTPUT); digitalWrite(PIN_SENSOR_PWR, HIGH);
#endif
  pinMode(HX_SCK, OUTPUT); digitalWrite(HX_SCK, LOW);
  pinMode(HX_DT1, INPUT); pinMode(HX_DT2, INPUT);
  pinMode(PIN_MQ, INPUT); analogReadResolution(12);
  analogSetPinAttenuation(PIN_MQ, ADC_11db);
  dht.begin();
  hxStart=millis();
  Serial.println("HX WARM-UP 120 detik; kontrol lingkungan tetap aktif.");
  Serial.println("AYAM / PAKAN -> T -> tunggu STABLE kosong -> beban -> LOCK");
  mqStart=millis();
  sampleMQ();
  cekSensor();
  Serial.println("V4.2 ML SHADOW; MQ warm-up minimum 600 s; MLSTATUS / MLON / MLOFF / REPLAY / REPLAYACT / REPLAYSTOP");
  lastConveyor = millis();
  commandQueue=xQueueCreate(16,sizeof(CloudCommand));
  snapshotQueue=xQueueCreate(1,sizeof(CloudSnapshot));
  if(commandQueue && snapshotQueue) {
    publishSnapshot();
    if(xTaskCreatePinnedToCore(cloudTask,"cloud",8192,nullptr,1,nullptr,0)!=pdPASS) Serial.println("CLOUD TASK FAILED; EDGE ONLY");
  } else Serial.println("CLOUD QUEUE FAILED; EDGE ONLY");
}

void loop() {
  if(commandQueue) applyCloudCommands();
  updateHX();
  sampleMQ();
  if(mqLast && millis()-mqLast>MQ_STALE_MS) resetML("STALE");
  if(millis()-lastSensorTime>=SENSOR_MS) cekSensor();
  updateReplay();
  unsigned long now=millis();
  if(now-lastControl>=CONTROL_MS) { lastControl=now; kendali(); }
  if(snapshotQueue && (statusDirty || now-lastSnapshot>=STATUS_MS)) publishSnapshot();
  static String line;
  while(Serial.available()) {
    char c=Serial.read();
    if(c=='\r') continue;
    if(c=='\n') { perintahSerial(line); line=""; }
    else if(line.length()<60) line+=c;
  }
  delay(5);
}
