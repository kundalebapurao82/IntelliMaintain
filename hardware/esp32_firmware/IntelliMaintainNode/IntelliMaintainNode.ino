/*
 * IntelliMaintain ESP32 sensor node  (firmware v1.0.0)
 * -----------------------------------------------------------------------------
 * Sensors
 *   ADXL345 accelerometer (I2C)  -> vibration velocity RMS (mm/s, 10-1000 Hz),
 *                                   peak velocity, kurtosis, crest factor
 *   DS18B20 (1-Wire)             -> bearing-housing temperature (+ optional ambient probe)
 *   SCT-013-030 current clamp    -> RMS phase current (A)
 *
 * Contract (identical to the software simulator - see backend/intellimaintain/common/contract.py)
 *   topic   intellimaintain/v1/<DEVICE_ID>/telemetry
 *   payload {"device_id":..,"seq":..,"ts":..,"fw":"1.0.0","readings":{...},"sig":"<hmac>"}
 *   HMAC-SHA256 over the JSON without "sig"; "sig" is appended as the last key.
 *   LWT     intellimaintain/v1/<DEVICE_ID>/status  {"state":"offline"} (retained)
 *   cmd     intellimaintain/v1/<DEVICE_ID>/cmd     set_interval | reboot | identify
 *
 * Libraries (Arduino Library Manager)
 *   PubSubClient (Nick O'Leary)  |  OneWire  |  DallasTemperature
 *   Board: "ESP32 Dev Module" (esp32 by Espressif >= 2.0)
 */
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <time.h>
#include <math.h>
#include "mbedtls/md.h"
#include "config.h"

#define FW_VERSION "1.0.0"
#define ADXL345_ADDR 0x53

WiFiClientSecure tlsClient;
PubSubClient mqtt(tlsClient);
OneWire oneWire(PIN_ONEWIRE);
DallasTemperature tempSensors(&oneWire);

char topicTelemetry[96], topicStatus[96], topicCmd[96];
unsigned long publishIntervalMs = PUBLISH_INTERVAL_MS;
unsigned long lastPublish = 0;
unsigned long seqCounter = 0;          // restarts at 0 after reboot (IDS treats low seq + newer ts as reboot)
bool adxlOk = false;
unsigned long identifyUntil = 0;

float accBuf[VIB_SAMPLES];

struct Readings {
  float vibration_rms, vibration_peak, vibration_kurtosis, crest_factor;
  float temperature, ambient_temperature, current;
  bool hasAmbient;
};

// ---------------------------------------------------------------------------- ADXL345
void adxlWrite(uint8_t reg, uint8_t val) {
  Wire.beginTransmission(ADXL345_ADDR); Wire.write(reg); Wire.write(val); Wire.endTransmission();
}

bool adxlBegin() {
  Wire.beginTransmission(ADXL345_ADDR); Wire.write(0x00); Wire.endTransmission();
  Wire.requestFrom(ADXL345_ADDR, 1);
  if (!Wire.available() || Wire.read() != 0xE5) return false;   // DEVID
  adxlWrite(0x31, 0x0B);   // DATA_FORMAT: full resolution, +-16 g
  adxlWrite(0x2C, 0x0E);   // BW_RATE: 1600 Hz output data rate
  adxlWrite(0x2D, 0x08);   // POWER_CTL: measure
  return true;
}

// Reads the axis perpendicular to the shaft (mount the sensor radially). Returns acceleration in m/s^2.
float adxlReadZ() {
  Wire.beginTransmission(ADXL345_ADDR); Wire.write(0x36); Wire.endTransmission(false);
  Wire.requestFrom(ADXL345_ADDR, 2);
  int16_t raw = Wire.read() | (Wire.read() << 8);
  return raw * 0.0039f * 9.80665f;   // full-resolution scale 3.9 mg/LSB
}

// Velocity RMS per ISO 10816: high-pass (10 Hz) acceleration, integrate to velocity, high-pass again.
void measureVibration(Readings &r) {
  const float dt = 1.0f / VIB_SAMPLE_RATE_HZ;
  unsigned long periodUs = 1000000UL / VIB_SAMPLE_RATE_HZ;
  unsigned long next = micros();
  for (int i = 0; i < VIB_SAMPLES; i++) {
    while ((long)(micros() - next) < 0) {}
    accBuf[i] = adxlReadZ();
    next += periodUs;
  }
  // remove DC (gravity) component
  double mean = 0; for (int i = 0; i < VIB_SAMPLES; i++) mean += accBuf[i]; mean /= VIB_SAMPLES;
  const float rc = 1.0f / (2.0f * PI * 10.0f), alpha = rc / (rc + dt);
  double m2 = 0, m4 = 0, aPeak = 0, vSq = 0, vPeak = 0;
  float prevA = 0, hpA = 0, vel = 0, prevVel = 0, hpV = 0;
  int settle = VIB_SAMPLES / 8, n = 0;
  for (int i = 0; i < VIB_SAMPLES; i++) {
    float a = accBuf[i] - mean;
    hpA = alpha * (hpA + a - prevA); prevA = a;                 // HPF acceleration
    vel += hpA * dt;                                            // integrate -> m/s
    hpV = alpha * (hpV + vel - prevVel); prevVel = vel;         // HPF velocity (drift removal)
    if (i < settle) continue;                                   // skip filter transient
    double a2 = (double)a * a;
    m2 += a2; m4 += a2 * a2; aPeak = max(aPeak, (double)fabs(a));
    double vmm = hpV * 1000.0;                                  // mm/s
    vSq += vmm * vmm; vPeak = max(vPeak, fabs(vmm)); n++;
  }
  m2 /= n; m4 /= n;
  double aRms = sqrt(m2);
  r.vibration_rms = sqrt(vSq / n);
  r.vibration_peak = vPeak;
  r.vibration_kurtosis = m2 > 1e-9 ? m4 / (m2 * m2) : 3.0;
  r.crest_factor = aRms > 1e-6 ? aPeak / aRms : 0;
}

// ---------------------------------------------------------------------------- current
float measureCurrent() {
  // estimate the ADC mid-rail bias, then RMS over whole mains cycles
  unsigned long start = millis();
  double sum = 0, sumSq = 0; long n = 0;
  while (millis() - start < CURRENT_SAMPLE_MS) {
    double mv = analogReadMilliVolts(PIN_CURRENT_ADC);
    sum += mv; sumSq += mv * mv; n++;
  }
  double mean = sum / n;
  double varMv = sumSq / n - mean * mean;
  double vRms = sqrt(max(varMv, 0.0)) / 1000.0;
  return vRms * CURRENT_AMPS_PER_VOLT;
}

// ---------------------------------------------------------------------------- readings
bool readSensors(Readings &r) {
#if USE_SIMULATED_SENSORS
  r.vibration_rms = 0.6 + random(0, 100) / 500.0; r.vibration_peak = r.vibration_rms * 1.45;
  r.vibration_kurtosis = 3.0 + random(-20, 20) / 100.0; r.crest_factor = 3.1;
  r.temperature = 48 + random(0, 100) / 50.0; r.ambient_temperature = 30; r.hasAmbient = true;
  r.current = 9.5 + random(0, 100) / 100.0;
  return true;
#else
  if (!adxlOk) return false;
  measureVibration(r);
  tempSensors.requestTemperatures();
  r.temperature = tempSensors.getTempCByIndex(0);
  if (r.temperature == DEVICE_DISCONNECTED_C) return false;      // never publish a fake 0 degC
  r.hasAmbient = tempSensors.getDeviceCount() > 1;
  r.ambient_temperature = r.hasAmbient ? tempSensors.getTempCByIndex(1) : 0;
  r.current = measureCurrent();
  return true;
#endif
}

// ---------------------------------------------------------------------------- signing
void hmacSha256Hex(const char *msg, size_t len, char *outHex) {
  unsigned char out[32];
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  mbedtls_md_setup(&ctx, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 1);
  mbedtls_md_hmac_starts(&ctx, (const unsigned char *)HMAC_KEY, strlen(HMAC_KEY));
  mbedtls_md_hmac_update(&ctx, (const unsigned char *)msg, len);
  mbedtls_md_hmac_finish(&ctx, out);
  mbedtls_md_free(&ctx);
  for (int i = 0; i < 32; i++) sprintf(outHex + 2 * i, "%02x", out[i]);
  outHex[64] = 0;
}

bool publishTelemetry() {
  Readings r;
  if (!readSensors(r)) {
    Serial.println("[sensor] read failed - skipping publish");
    return false;
  }
  time_t now = time(nullptr);
  if (now < 1700000000) return false;                           // wait for NTP
  char body[640];
  int len = snprintf(body, sizeof(body),
    "{\"device_id\":\"%s\",\"seq\":%lu,\"ts\":%ld,\"fw\":\"%s\",\"readings\":{"
    "\"vibration_rms\":%.3f,\"vibration_peak\":%.3f,\"vibration_kurtosis\":%.3f,\"crest_factor\":%.3f,"
    "\"temperature\":%.2f,\"current\":%.3f}}",
    DEVICE_ID, ++seqCounter, (long)now, FW_VERSION,
    r.vibration_rms, r.vibration_peak, r.vibration_kurtosis, r.crest_factor, r.temperature, r.current);
  if (r.hasAmbient) {  // append optional ambient before the two closing braces
    len -= 2;
    len += snprintf(body + len, sizeof(body) - len, ",\"ambient_temperature\":%.2f}}", r.ambient_temperature);
  }
  char sig[65];
  hmacSha256Hex(body, len, sig);
  char payload[720];
  // replace the final '}' with ,"sig":"..."}  (signature must be the last key)
  snprintf(payload, sizeof(payload), "%.*s,\"sig\":\"%s\"}", len - 1, body, sig);
  bool ok = mqtt.publish(topicTelemetry, payload);
  Serial.printf("[mqtt] seq=%lu vib=%.2f mm/s T=%.1f C I=%.2f A -> %s\n", seqCounter, r.vibration_rms, r.temperature, r.current, ok ? "ok" : "FAILED");
  return ok;
}

// ---------------------------------------------------------------------------- MQTT
void onCommand(char *topic, byte *payload, unsigned int length) {
  String msg; for (unsigned int i = 0; i < length; i++) msg += (char)payload[i];
  Serial.printf("[cmd] %s\n", msg.c_str());
  if (msg.indexOf("\"set_interval\"") >= 0) {
    int idx = msg.indexOf("\"seconds\"");
    if (idx >= 0) {
      long s = msg.substring(msg.indexOf(':', idx) + 1).toInt();
      publishIntervalMs = constrain(s, 1, 60) * 1000UL;
    }
  } else if (msg.indexOf("\"reboot\"") >= 0) {
    ESP.restart();
  } else if (msg.indexOf("\"identify\"") >= 0) {
    identifyUntil = millis() + 10000;                           // blink LED for 10 s
  }
}

void connectMqtt() {
  while (!mqtt.connected()) {
    Serial.printf("[mqtt] connecting to %s:%d ...\n", MQTT_HOST, MQTT_PORT);
    if (mqtt.connect(DEVICE_ID, DEVICE_ID, MQTT_PASSWORD, topicStatus, 1, true, "{\"state\":\"offline\"}")) {
      char status[160];
      snprintf(status, sizeof(status), "{\"state\":\"online\",\"fw\":\"%s\",\"ip\":\"%s\",\"rssi\":%d}",
               FW_VERSION, WiFi.localIP().toString().c_str(), WiFi.RSSI());
      mqtt.publish(topicStatus, status, true);
      mqtt.subscribe(topicCmd, 1);
      Serial.println("[mqtt] connected");
    } else {
      // rc 4/5 = bad credentials or device blocked by the IDS; back off to avoid a lockout
      Serial.printf("[mqtt] failed rc=%d, retrying in 10 s\n", mqtt.state());
      delay(10000);
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_STATUS_LED, OUTPUT);
  snprintf(topicTelemetry, sizeof(topicTelemetry), "intellimaintain/v1/%s/telemetry", DEVICE_ID);
  snprintf(topicStatus, sizeof(topicStatus), "intellimaintain/v1/%s/status", DEVICE_ID);
  snprintf(topicCmd, sizeof(topicCmd), "intellimaintain/v1/%s/cmd", DEVICE_ID);

  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL, 400000);
  tempSensors.begin();
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_CURRENT_ADC, ADC_11db);
#if !USE_SIMULATED_SENSORS
  adxlOk = adxlBegin();
  Serial.printf("[sensor] ADXL345 %s, DS18B20 count=%d\n", adxlOk ? "ok" : "NOT FOUND", tempSensors.getDeviceCount());
#endif

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("[wifi] connecting");
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print("."); }
  Serial.printf("\n[wifi] ip=%s rssi=%d\n", WiFi.localIP().toString().c_str(), WiFi.RSSI());

  configTime(0, 0, "pool.ntp.org", "time.google.com");         // UTC; required for replay protection
  Serial.print("[ntp] syncing");
  while (time(nullptr) < 1700000000) { delay(300); Serial.print("."); }
  Serial.println(" ok");

  tlsClient.setCACert(CA_CERT);                                 // verify the broker certificate
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(1024);
  mqtt.setKeepAlive(30);
  mqtt.setCallback(onCommand);
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) { WiFi.reconnect(); delay(1000); return; }
  if (!mqtt.connected()) connectMqtt();
  mqtt.loop();
  if (millis() - lastPublish >= publishIntervalMs) {
    lastPublish = millis();
    publishTelemetry();
  }
  bool identifying = millis() < identifyUntil;
  digitalWrite(PIN_STATUS_LED, identifying ? (millis() / 150) % 2 : mqtt.connected());
}
