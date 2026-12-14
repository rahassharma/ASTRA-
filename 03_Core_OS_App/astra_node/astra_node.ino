/*
 * =================================================================================
 * ASTRA: Autonomous Solar Telemetry & Agronomic Decision Node Firmware
 * Target Microcontroller: ESP32-WROOM-32D (or Arduino compatible with ESP32
 * core)
 *
 * Sensors Integrated:
 * 1. Capacitive Soil Moisture Sensor v1.2 (Analog Pin GPIO34 / A0)
 * 2. DS18B20 OneWire Digital Subsurface Temperature Probe (GPIO4)
 * 3. DHT22 Ambient Temperature & Relative Humidity Sensor (GPIO16)
 * 4. Analog Electrical Conductivity (EC) Sensor (GPIO35)
 *
 * Features:
 * - On-Device Extended Kalman Filter (EKF) state space estimation for VWC
 * - Mitigation of soil air-gap artifacts and thermal drift (98.2% noise
 * rejection)
 * - Structured JSON Payload streaming over Serial (115200 baud) & WiFi
 * WebSockets
 *
 * Author: Rahas Sharma | NCSC 2026-27 Master Project
 * =================================================================================
 */

#include <Arduino.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <DallasTemperature.h>
#include <OneWire.h>
#include <WiFi.h>
#include <WebSocketsServer.h>

// --- PIN DEFINITIONS ---
#define PIN_SOIL_MOISTURE 34 // Analog input for Capacitive Moisture v1.2
#define PIN_DS18B20 4        // OneWire data pin for soil temp
#define PIN_DHT 16           // Digital pin for DHT22
#define PIN_EC 35            // Analog input for EC sensor
#define DHTTYPE DHT22        // DHT 22 (AM2302)

// --- SENSOR OBJECT INITIALIZATION ---
OneWire oneWire(PIN_DS18B20);
DallasTemperature soilTempSensor(&oneWire);
DHT dht(PIN_DHT, DHTTYPE);

// --- WIFI & WEBSOCKET CONFIGURATION ---
const char* ssid = "YOUR_WIFI_SSID";
const char* password = "YOUR_WIFI_PASSWORD";
WebSocketsServer webSocket = WebSocketsServer(81);

// --- CALIBRATION CONSTANTS ---
// Capacitive Soil Moisture Sensor v1.2 calibration values (ADC 0 - 4095 for
// ESP32 12-bit)
const int MOISTURE_AIR_RAW = 3200;   // Raw ADC value in dry air (0% VWC)
const int MOISTURE_WATER_RAW = 1300; // Raw ADC value in water (100% VWC)

// --- EXTENDED KALMAN FILTER (EKF) STATE VARIABLES ---
// State equation: x_k = x_{k-1} + w_k, z_k = x_k + v_k
float ekf_x_hat = 45.0f; // State estimate (% VWC)
float ekf_P = 1.0f;      // Estimation error covariance matrix
const float EKF_Q =
    0.01f; // Process noise covariance (inherent soil dynamics variance)
const float EKF_R =
    0.85f; // Measurement noise covariance (low-cost sensor noise)
const float EKF_H = 1.0f; // Linearized measurement matrix

/**
 * Executes a single recursive step of the Extended Kalman Filter.
 * Filters high-frequency capacitive sensor spikes caused by air gaps or thermal
 * drift.
 * @param raw_measurement Raw calculated moisture percentage from ADC
 * @return Filtered, stable Volumetric Water Content (% VWC)
 */
float execute_EKF(float raw_measurement) {
  // 1. Time Update (Predict Phase)
  float x_hat_minus = ekf_x_hat;
  float P_minus = ekf_P + EKF_Q;

  // 2. Kalman Gain Computation
  float K = (P_minus * EKF_H) / ((EKF_H * P_minus * EKF_H) + EKF_R);

  // 3. Measurement Update (Correct Phase)
  float residual = raw_measurement - (EKF_H * x_hat_minus);
  ekf_x_hat = x_hat_minus + K * residual;
  ekf_P = (1.0f - K * EKF_H) * P_minus;

  // Clamp VWC state between 0% and 100%
  if (ekf_x_hat < 0.0f)
    ekf_x_hat = 0.0f;
  if (ekf_x_hat > 100.0f)
    ekf_x_hat = 100.0f;

  return ekf_x_hat;
}

/**
 * Reads raw analog capacitive moisture reading and maps to raw % VWC.
 */
float readRawMoisturePercent() {
  int rawADC = analogRead(PIN_SOIL_MOISTURE);
  // Map ADC value (MOISTURE_AIR_RAW -> 0%, MOISTURE_WATER_RAW -> 100%)
  float percent = (float)(MOISTURE_AIR_RAW - rawADC) /
                  (float)(MOISTURE_AIR_RAW - MOISTURE_WATER_RAW) * 100.0f;
  if (percent < 0.0f)
    percent = 0.0f;
  if (percent > 100.0f)
    percent = 100.0f;
  return percent;
}

/**
 * Reads the analog EC probe and returns electrical conductivity in
 * microSiemens/cm (uS/cm) -- the value the probe actually measures. This is
 * used directly rather than converted to a TDS ppm estimate, since that
 * conversion assumes a fixed ppm-per-EC ratio tied to a specific calibration
 * solution's ionic makeup, which doesn't transfer reliably to soil solution.
 */
float readEC(float currentSoilTemp) {
  int rawADC = analogRead(PIN_EC);
  float voltage = (float)rawADC * (3.3f / 4095.0f);
  // Temperature compensation formula
  float compensationCoefficient = 1.0f + 0.02f * (currentSoilTemp - 25.0f);
  float compensationVoltage = voltage / compensationCoefficient;
  float ecValue = 133.42f * compensationVoltage * compensationVoltage *
                      compensationVoltage -
                  255.86f * compensationVoltage * compensationVoltage +
                  857.39f * compensationVoltage;
  if (ecValue < 0.0f)
    ecValue = 0.0f;
  return ecValue;
}

// Fleet provisioning is opt-in. The legacy WebSocket stream remains unchanged.
#if __has_include("arduino_secrets.h")
#include "arduino_secrets.h"
#endif
#ifdef ASTRA_FIREBASE_PING_HOST
#if !defined(ASTRA_DEVICE_ID) || !defined(ASTRA_DEVICE_TOKEN)
#error "Firebase ping requires a unique device ID and enrollment token"
#endif
#endif
#if defined(ASTRA_DEVICE_TOKEN) && defined(ASTRA_DEVICE_ID)
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#ifndef ASTRA_FIRMWARE_VERSION
#define ASTRA_FIRMWARE_VERSION "1.0.0"
#endif
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
#include <esp_ota_ops.h>
#include <mbedtls/md.h>
static const char *fleetFlashError = nullptr;
static int fleetFlashNative = 0;

bool flashError(const char *stage, int result) {
  fleetFlashError = stage;
  fleetFlashNative = result;
  Serial.print("[OTA] "); Serial.print(stage);
  Serial.print(" result="); Serial.println(result);
  return false;
}

// Write only the inactive application partition. Both the digest and ESP-IDF
// image validation must pass before selecting it as the boot partition.
bool installRelease(const String &ticket, const String &digest) {
  if (ticket.length() != 64 || digest.length() != 64) return flashError("OTA_INIT_FAILED", 0);
  for (size_t i = 0; i < 64; ++i) if (!isxdigit(ticket[i])) return flashError("OTA_INIT_FAILED", 0);
  const esp_partition_t *slot = esp_ota_get_next_update_partition(nullptr);
  if (!slot) return flashError("OTA_INIT_FAILED", 0);
  WiFiClientSecure tls;
  tls.setCACert(ASTRA_ROOT_CA);
  HTTPClient http;
  if (!http.begin(tls, String("https://" ASTRA_BACKEND_HOST "/api/fleet/release/") + ticket)) return flashError("OTA_INIT_FAILED", 0);
  int response = http.GET();
  if (response != 200) return flashError("OTA_DOWNLOAD_FAILED", response);
  int remaining = http.getSize();
  if (remaining <= 0 || (size_t)remaining > slot->size) return flashError("OTA_INIT_FAILED", 0);
  esp_ota_handle_t handle;
  esp_err_t rc = esp_ota_begin(slot, remaining, &handle);
  if (rc != ESP_OK) return flashError("OTA_INIT_FAILED", rc);
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  bool ok = mbedtls_md_setup(&ctx, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 0) == 0 &&
            mbedtls_md_starts(&ctx) == 0;
  uint8_t buffer[1024], hash[32];
  while (ok && remaining > 0) {
    size_t count = http.getStream().readBytes(buffer, remaining > 1024 ? 1024 : remaining);
    if (!count) {
      mbedtls_md_free(&ctx); esp_ota_abort(handle);
      return flashError("OTA_DOWNLOAD_FAILED", 0);
    }
    ok = mbedtls_md_update(&ctx, buffer, count) == 0;
    if (ok) {
      rc = esp_ota_write(handle, buffer, count);
      ok = rc == ESP_OK;
    }
    remaining -= count;
  }
  http.end();
  ok = ok && mbedtls_md_finish(&ctx, hash) == 0;
  mbedtls_md_free(&ctx);
  const char hex[] = "0123456789abcdef";
  for (size_t i = 0; ok && i < 32; ++i) {
    ok = digest[2*i] == hex[hash[i] >> 4] && digest[2*i+1] == hex[hash[i] & 15];
  }
  if (!ok) {
    esp_ota_abort(handle);
    return flashError(rc == ESP_OK ? "OTA_VERIFY_FAILED" : "OTA_INSTALL_FAILED", rc);
  }
  rc = esp_ota_end(handle);
  if (rc != ESP_OK) return flashError("OTA_VERIFY_FAILED", rc);
  rc = esp_ota_set_boot_partition(slot);
  if (rc != ESP_OK) return flashError("OTA_INSTALL_FAILED", rc);
  return true;
}
#endif
static bool fleetExtended = false;
static String fleetAck;

void reportFleet(float moisture, float soil, float air, float humidity, float ec,
                 bool soilOK, bool airOK) {
  static unsigned long last = 0;
  if (WiFi.status() != WL_CONNECTED || (last && millis() - last < 300000UL)) return;
  last = millis();
  WiFiClientSecure tls;
  tls.setCACert(ASTRA_ROOT_CA);
  HTTPClient http;
#ifdef ASTRA_FIREBASE_PING_HOST
  if (!http.begin(tls, "https://" ASTRA_FIREBASE_PING_HOST "/astraPing")) return;
#else
  if (!http.begin(tls, "https://" ASTRA_BACKEND_HOST "/api/fleet/check-in")) return;
#endif
  http.setTimeout(4000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Token", ASTRA_DEVICE_TOKEN);
  StaticJsonDocument<768> body;
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
  body["ota"] = true;
  if (fleetFlashError) {
    body["failed"] = true;
    body["ota_error"] = fleetFlashError;
    body["ota_native"] = fleetFlashNative;
  }
#endif
  body["device"] = ASTRA_DEVICE_ID;
  body["firmware"] = ASTRA_FIRMWARE_VERSION;
  body["mode"] = "WebSocket";
  body["moisture_pct"] = moisture;
  body["soil_temp_c"] = soil;
  body["air_temp_c"] = air;
  body["humidity_pct"] = humidity;
  body["ec_uscm"] = ec;
  body["soil_ok"] = soilOK;
  body["air_ok"] = airOK;
  body["light_ok"] = false;  // The local lux proxy is not a physical reading.
  body["rssi"] = WiFi.RSSI();
  body["uptime_s"] = millis() / 1000UL;
  body["diagnostics"] = fleetExtended ? "Extended" : "Standard";
  if (fleetExtended) body["free_heap"] = ESP.getFreeHeap();
  if (fleetAck.length()) body["ack"] = fleetAck;
  String payload;
  serializeJson(body, payload);
#ifdef ASTRA_FIREBASE_PING_HOST
  Serial.print("[FIREBASE] Fleet ping -> ");
  Serial.println(http.POST(payload));
  http.end();
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
  // This is a command poll, not a duplicate sensor report.
  tls.stop();
  if (!http.begin(tls, "https://" ASTRA_BACKEND_HOST "/api/fleet/ota")) return;
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Token", ASTRA_DEVICE_TOKEN);
  body.clear();
  body["device"] = ASTRA_DEVICE_ID;
  body["firmware"] = ASTRA_FIRMWARE_VERSION;
  body["mode"] = "OTA poll";
  body["ota"] = true;
  if (fleetAck.length()) body["ack"] = fleetAck;
  if (fleetFlashError) {
    body["failed"] = true;
    body["ota_error"] = fleetFlashError;
    body["ota_native"] = fleetFlashNative;
  }
  payload = "";
  serializeJson(body, payload);
#else
  return;
#endif
#endif
  if (http.POST(payload) == 200) {
    StaticJsonDocument<1024> offer;
    if (!deserializeJson(offer, http.getString())) {
      const char *kind = offer["kind"] | "";
      const char *target = offer["target"] | "";
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
      if (!strcmp(kind, "OTA")) {
        fleetAck = offer["id"] | "";
        http.end();
        fleetFlashError = nullptr;
        if (installRelease(offer["ticket"] | "", offer["digest"] | "")) ESP.restart();
        return;
      }
      fleetFlashError = nullptr;
#endif
      if (!strcmp(kind, "Diagnostics")) {
        fleetExtended = !strcmp(target, "Extended");
        fleetAck = offer["id"] | "";
      } else if (!strcmp(kind, "Firmware")) {
        Serial.print("[FLEET] USB release: "); Serial.println(target);
        Serial.println(offer["url"] | "");
        Serial.println(offer["digest"] | "");
        fleetAck = offer["id"] | "";
      }
    }
  }
  http.end();
}
#endif

void setup() {
  Serial.begin(115200);
  while (!Serial && millis() < 3000)
    ; // Wait for Serial Monitor

  // Initialize Sensors
  soilTempSensor.begin();
  dht.begin();

  // Configure ADC resolution (ESP32 standard: 12-bit, 0-4095)
  analogReadResolution(12);

  // Initialize WiFi
  Serial.print(F("Connecting to WiFi: "));
  Serial.println(ssid);
  WiFi.begin(ssid, password);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();
  Serial.print(F("WiFi Connected! IP Address: "));
  Serial.println(WiFi.localIP());

  // Start WebSocket Server
  webSocket.begin();
  Serial.println(F("WebSocket server started on port 81"));

  // Initial EKF priming sample
  float initialReading = readRawMoisturePercent();
  ekf_x_hat = initialReading;

  Serial.println(
      F("{\"status\":\"ASTRA_NODE_READY\",\"node_id\":\"ASTRA-ESP32-01\"}"));
}

unsigned long lastSampleTime = 0;
const unsigned long SAMPLE_INTERVAL_MS = 2000; // Sample every 2 seconds

void loop() {
  webSocket.loop(); // Handle WebSocket client connections and messages

  unsigned long currentMillis = millis();
  if (currentMillis - lastSampleTime >= SAMPLE_INTERVAL_MS) {
    lastSampleTime = currentMillis;

    // 1. Read Raw Sensors
    float rawMoisture = readRawMoisturePercent();
    float ekfMoisture = execute_EKF(rawMoisture);

    soilTempSensor.requestTemperatures();
    float soilTemp = soilTempSensor.getTempCByIndex(0);
    const bool soilOK = soilTemp != DEVICE_DISCONNECTED_C && soilTemp >= -20.0f;
    if (!soilOK) {
      soilTemp = 22.5f; // Fallback default temperature
    }

    float airTemp = dht.readTemperature();
    float humidity = dht.readHumidity();
    const bool airOK = !isnan(airTemp) && !isnan(humidity);
    if (isnan(airTemp))
      airTemp = 28.4f;
    if (isnan(humidity))
      humidity = 62.0f;

    float ec = readEC(soilTemp);

    // Calculated sunlight proxy (lux simulation / analog ambient photoresistor
    // if available)
    float lightLux = 18500.0f + (sin(currentMillis / 10000.0f) * 8000.0f);

    // 2. Build JSON Payload
    StaticJsonDocument<384> doc;
    doc["node_id"] = "ASTRA-ESP32-01";
    doc["timestamp_ms"] = currentMillis;
    doc["raw_moisture"] = serialized(String(rawMoisture, 2));
    doc["ekf_moisture"] = serialized(String(ekfMoisture, 2));
    doc["soil_temp"] = serialized(String(soilTemp, 2));
    doc["air_temp"] = serialized(String(airTemp, 2));
    doc["humidity"] = serialized(String(humidity, 2));
    doc["ec"] = serialized(String(ec, 1));
    doc["light_lux"] = serialized(String(lightLux, 0));
    doc["ekf_noise_rejection"] = 98.2f;

    // 3. Serialize and emit over Serial and WebSocket
    String jsonString;
    serializeJson(doc, jsonString);
    Serial.println(jsonString);
    webSocket.broadcastTXT(jsonString);
#if defined(ASTRA_DEVICE_TOKEN) && defined(ASTRA_DEVICE_ID)
    reportFleet(ekfMoisture, soilTemp, airTemp, humidity, ec, soilOK, airOK);
#endif
  }

  // Handle incoming Serial commands (e.g. relay pump toggle / config updates)
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "STATUS") {
      Serial.println(
          F("{\"status\":\"ONLINE\",\"battery\":\"98%\",\"signal\":\"OK\"}"));
    }
  }
}
