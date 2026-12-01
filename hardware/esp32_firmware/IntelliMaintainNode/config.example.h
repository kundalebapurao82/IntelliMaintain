// ============================================================================
// IntelliMaintain node configuration
// Copy this file to config.h and fill it in - or download a ready-made config.h
// from the dashboard: Devices -> Register node (credentials are generated there).
// ============================================================================
#pragma once

// ---- Wi-Fi ----
#define WIFI_SSID        "YOUR_WIFI_SSID"
#define WIFI_PASSWORD    "YOUR_WIFI_PASSWORD"

// ---- Broker (IP of the PC/server running `python run.py start`) ----
#define MQTT_HOST        "192.168.1.50"
#define MQTT_PORT        8883

// ---- Device identity (from the provisioning bundle) ----
#define DEVICE_ID        "esp32-motor-07"
#define MQTT_PASSWORD    "paste-generated-password"
#define HMAC_KEY         "paste-generated-64-hex-char-key"

#define PUBLISH_INTERVAL_MS 5000

// ---- Sensors ----
// Set to 1 to publish synthetic values (bench test of Wi-Fi/TLS/MQTT without sensors)
#define USE_SIMULATED_SENSORS 0

#define PIN_I2C_SDA        21      // ADXL345 SDA
#define PIN_I2C_SCL        22      // ADXL345 SCL
#define PIN_ONEWIRE        4       // DS18B20 data (4.7k pull-up to 3V3)
#define PIN_CURRENT_ADC    34      // SCT-013 via burden + mid-rail bias (ADC1 pin only)
#define PIN_STATUS_LED     2

// Vibration sampling: 1 s at 1600 Hz (ADXL345 ODR 1600 Hz)
#define VIB_SAMPLE_RATE_HZ 1600
#define VIB_SAMPLES        1600

// SCT-013-030: 30 A -> 1 V RMS. Adjust after calibrating against a clamp meter.
#define CURRENT_AMPS_PER_VOLT 30.0f
#define CURRENT_SAMPLE_MS     200     // 10 mains cycles at 50 Hz

// ---- Broker CA certificate (backend/certs/ca.crt) ----
static const char CA_CERT[] =
"-----BEGIN CERTIFICATE-----\n"
"PASTE backend/certs/ca.crt HERE (the dashboard provisioning bundle does this for you)\n"
"-----END CERTIFICATE-----\n";
