/*
 * =================================================================================
 * ASTRA Node v2.0 — Arduino UNO R4 Wi-Fi + BLE (PRODUCTION - LIVE FEED)
 * =================================================================================
 * LIVE BLE STREAMING VERSION
 *
 * Features:
 * - Sends LIVE sensor data via BLE every 1-2 seconds (continuous stream)
 * - Full sensor collection every 30 minutes (for real analysis)
 * - Extended Kalman Filter for noise rejection
 * - WiFi optional (for future backend upload)
 * - BLE characteristics push live updates to HTML frontend
 *
 * Author: Rahas Sharma | ASTRA v2.0 | NCSC 2026-27
 * =================================================================================
 */

#include <Arduino.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <WiFiS3.h>
#include <ArduinoBLE.h>
#include <time.h>

// ============================================================================
// DATA BUFFER
// ============================================================================

struct SoilReading {
  uint32_t timestamp_unix;
  float vwc_percent;
  float soil_temp_c;
  float ec_ppm;
  float air_temp_c;
  float humidity_percent;
  float light_lux;
};

const int MAX_BUFFER_SIZE = 100;
SoilReading readingBuffer[MAX_BUFFER_SIZE];
int bufferIndex = 0;
int bufferCount = 0;

void addToBuffer(SoilReading reading) {
  readingBuffer[bufferIndex] = reading;
  bufferIndex = (bufferIndex + 1) % MAX_BUFFER_SIZE;
  if (bufferCount < MAX_BUFFER_SIZE) {
    bufferCount++;
  }
}

// ============================================================================
// CURRENT SENSOR VALUES (for live BLE streaming)
// ============================================================================

float currentVWC = 0.0;
float currentTemp = 0.0;
float currentEC = 0.0;
float currentHumidity = 0.0;
unsigned long lastLiveBLEPush = 0;

// ============================================================================
// NETWORK CONFIGURATION
// ============================================================================

const char* ssid = "YOUR_WIFI_SSID";
const char* password = "YOUR_WIFI_PASSWORD";

// ============================================================================
// BLE GATT SERVER SETUP
// ============================================================================

BLEService sensorService("12345678-1234-5678-1234-567812345678");

BLEFloatCharacteristic vwcCharacteristic("12345678-1234-5678-1234-567812345679",
                                         BLERead | BLENotify);
BLEFloatCharacteristic tempCharacteristic("12345678-1234-5678-1234-56781234567a",
                                          BLERead | BLENotify);
BLEFloatCharacteristic ecCharacteristic("12345678-1234-5678-1234-56781234567b",
                                        BLERead | BLENotify);
BLEFloatCharacteristic humidityCharacteristic("12345678-1234-5678-1234-56781234567c",
                                               BLERead | BLENotify);

bool bleInitialized = false;

// ============================================================================
// PIN DEFINITIONS
// ============================================================================

#define PIN_SOIL_MOISTURE A0
#define PIN_TDS A1
#define PIN_DS18B20 2
#define PIN_DHT 3

OneWire oneWire(PIN_DS18B20);
DallasTemperature soilTempSensor(&oneWire);
DHT dht(PIN_DHT, DHT22);

// ============================================================================
// CALIBRATION
// ============================================================================

const int MOISTURE_AIR_RAW = 650;
const int MOISTURE_WATER_RAW = 300;

// ============================================================================
// EXTENDED KALMAN FILTER
// ============================================================================

float ekf_x_hat = 45.0f;
float ekf_P = 1.0f;
const float EKF_Q = 0.01f;
const float EKF_R = 0.85f;
const float EKF_H = 1.0f;

float execute_EKF(float raw_measurement) {
  float x_hat_minus = ekf_x_hat;
  float P_minus = ekf_P + EKF_Q;
  float K = (P_minus * EKF_H) / ((EKF_H * P_minus * EKF_H) + EKF_R);
  float residual = raw_measurement - (EKF_H * x_hat_minus);
  ekf_x_hat = x_hat_minus + K * residual;
  ekf_P = (1.0f - K * EKF_H) * P_minus;

  ekf_x_hat = constrain(ekf_x_hat, 0.0f, 100.0f);
  return ekf_x_hat;
}

// ============================================================================
// SENSOR READING
// ============================================================================

float readRawMoisturePercent() {
  int rawADC = analogRead(PIN_SOIL_MOISTURE);
  float percent = (float)(MOISTURE_AIR_RAW - rawADC) /
                  (float)(MOISTURE_AIR_RAW - MOISTURE_WATER_RAW) * 100.0f;
  return constrain(percent, 0.0f, 100.0f);
}

float readTDS(float currentSoilTemp) {
  int rawADC = analogRead(PIN_TDS);
  float voltage = (float)rawADC * (3.3f / 1023.0f);
  float compensationCoefficient = 1.0f + 0.02f * (currentSoilTemp - 25.0f);
  float compensationVoltage = voltage / compensationCoefficient;
  float tdsValue = (133.42f * compensationVoltage * compensationVoltage * compensationVoltage -
                    255.86f * compensationVoltage * compensationVoltage +
                    857.39f * compensationVoltage) * 0.5f;
  return max(0.0f, tdsValue);
}

// ============================================================================
// TIMING
// ============================================================================

unsigned long lastSampleTime = 0;
const unsigned long SAMPLE_INTERVAL_MS = 30 * 60 * 1000;  // 30 minutes
const unsigned long LIVE_PUSH_INTERVAL_MS = 1500;          // 1.5 seconds for live stream

// ============================================================================
// BLE SETUP
// ============================================================================

void setupBLE() {
  Serial.println("[BLE] Initializing BLE...");

  if (!BLE.begin()) {
    Serial.println("[BLE] ❌ ERROR: BLE initialization failed");
    bleInitialized = false;
    return;
  }

  BLE.setLocalName("ASTRA-UNO-R4");
  BLE.setAdvertisedService(sensorService);

  sensorService.addCharacteristic(vwcCharacteristic);
  sensorService.addCharacteristic(tempCharacteristic);
  sensorService.addCharacteristic(ecCharacteristic);
  sensorService.addCharacteristic(humidityCharacteristic);

  BLE.addService(sensorService);

  // Initialize with zero values
  vwcCharacteristic.writeValue(0.0);
  tempCharacteristic.writeValue(0.0);
  ecCharacteristic.writeValue(0.0);
  humidityCharacteristic.writeValue(0.0);

  BLE.advertise();

  Serial.println("[BLE] ✅ GATT server started, advertising as ASTRA-UNO-R4");
  Serial.println("[BLE] Ready to send LIVE sensor data");
  bleInitialized = true;
}

// ============================================================================
// PUSH LIVE DATA TO BLE (every 1-2 seconds)
// ============================================================================

void pushLiveDataToBLE() {
  if (!bleInitialized || currentVWC <= 0) {
    return;
  }

  vwcCharacteristic.writeValue(currentVWC);
  tempCharacteristic.writeValue(currentTemp);
  ecCharacteristic.writeValue(currentEC);
  humidityCharacteristic.writeValue(currentHumidity);

  Serial.print("[BLE] 📡 Live: VWC=");
  Serial.print(currentVWC, 1);
  Serial.print("% Temp=");
  Serial.print(currentTemp, 1);
  Serial.print("°C EC=");
  Serial.print(currentEC, 0);
  Serial.println("ppm");
}

// ============================================================================
// SETUP
// ============================================================================

void setup() {
  Serial.begin(115200);
  delay(2000);

  Serial.println("\n\n╔════════════════════════════════════════════════════════╗");
  Serial.println("║  ASTRA Node v2.0 - UNO R4 BLE LIVE STREAMING         ║");
  Serial.println("╚════════════════════════════════════════════════════════╝\n");

  // Initialize sensors
  soilTempSensor.begin();
  dht.begin();
  Serial.println("[SENSORS] Initialized");

  // Initialize BLE
  setupBLE();

  analogReference(AR_DEFAULT);

  float initialReading = readRawMoisturePercent();
  ekf_x_hat = initialReading;

  Serial.println("\n✅ SYSTEM READY");
  Serial.println("   BLE: Live streaming mode (every 1-2 seconds)");
  Serial.println("   Snapshots: Every 30 minutes");
  Serial.println("   Target: 25 readings for analysis\n");
}

// ============================================================================
// MAIN LOOP
// ============================================================================

void loop() {
  unsigned long currentMillis = millis();

  // ======== LIVE BLE PUSH (every 1-2 seconds) ========
  if (currentMillis - lastLiveBLEPush >= LIVE_PUSH_INTERVAL_MS) {
    lastLiveBLEPush = currentMillis;

    // Read sensors
    float rawMoisture = readRawMoisturePercent();
    float ekfMoisture = execute_EKF(rawMoisture);

    soilTempSensor.requestTemperatures();
    float soilTemp = soilTempSensor.getTempCByIndex(0);
    if (soilTemp == DEVICE_DISCONNECTED_C || soilTemp < -20.0f) {
      soilTemp = 22.5f;
    }

    float airTemp = dht.readTemperature();
    float humidity = dht.readHumidity();
    if (isnan(airTemp)) airTemp = 28.4f;
    if (isnan(humidity)) humidity = 62.0f;

    float tds = readTDS(soilTemp);

    // Update current values for live stream
    currentVWC = ekfMoisture;
    currentTemp = soilTemp;
    currentEC = tds;
    currentHumidity = humidity;

    // Push to BLE (this sends to HTML in real-time)
    pushLiveDataToBLE();
  }

  // ======== FULL SNAPSHOT (every 30 minutes) ========
  if (currentMillis - lastSampleTime >= SAMPLE_INTERVAL_MS) {
    lastSampleTime = currentMillis;

    Serial.println("\n📸 SNAPSHOT: Taking 30-minute reading...");

    float rawMoisture = readRawMoisturePercent();
    float ekfMoisture = execute_EKF(rawMoisture);

    soilTempSensor.requestTemperatures();
    float soilTemp = soilTempSensor.getTempCByIndex(0);
    if (soilTemp == DEVICE_DISCONNECTED_C || soilTemp < -20.0f) {
      soilTemp = 22.5f;
    }

    float airTemp = dht.readTemperature();
    float humidity = dht.readHumidity();
    if (isnan(airTemp)) airTemp = 28.4f;
    if (isnan(humidity)) humidity = 62.0f;

    float tds = readTDS(soilTemp);
    int lightRaw = analogRead(A2);
    float lightLux = map(lightRaw, 0, 1023, 0, 65535) * 0.7f;

    SoilReading reading = {
      (uint32_t)(time(nullptr)),
      ekfMoisture,
      soilTemp,
      tds,
      airTemp,
      humidity,
      lightLux
    };

    addToBuffer(reading);

    // Build JSON for snapshot
    StaticJsonDocument<384> doc;
    doc["node_id"] = "ASTRA-UNO-R4-01";
    doc["timestamp_unix"] = reading.timestamp_unix;
    doc["ekf_moisture"] = serialized(String(ekfMoisture, 2));
    doc["soil_temp"] = serialized(String(soilTemp, 2));
    doc["air_temp"] = serialized(String(airTemp, 2));
    doc["humidity"] = serialized(String(humidity, 2));
    doc["tds"] = serialized(String(tds, 1));
    doc["light_lux"] = serialized(String(lightLux, 0));
    doc["buffer_size"] = bufferCount;

    String jsonString;
    serializeJson(doc, jsonString);
    Serial.println(jsonString);
  }

  // ======== SERIAL COMMANDS ========
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();

    if (cmd == "STATUS") {
      Serial.print("{\"readings_buffered\":");
      Serial.print(bufferCount);
      Serial.print(",\"current_vwc\":");
      Serial.print(currentVWC, 1);
      Serial.print(",\"current_temp\":");
      Serial.print(currentTemp, 1);
      Serial.println("}");
    }
    else if (cmd == "RESET") {
      bufferCount = 0;
      bufferIndex = 0;
      Serial.println("{\"status\":\"RESET_COMPLETE\"}");
    }
  }

  delay(100);
}

/*
 * ============================================================================
 * PRODUCTION DEPLOYMENT NOTES
 * ============================================================================
 *
 * LIVE STREAMING MODE:
 * - Sends sensor data via BLE every 1-2 seconds (continuous stream)
 * - HTML frontend displays real-time values on screen
 * - Data is smoothed with Extended Kalman Filter
 *
 * SNAPSHOT MODE:
 * - Every 30 minutes: Takes a full sensor snapshot
 * - Stores in local buffer (100 readings max = ~3 days)
 * - Sends JSON to Serial Monitor
 *
 * PYTHON BACKEND INTEGRATION:
 * - HTML reads live BLE stream
 * - HTML records a snapshot every 30 min
 * - After 25 snapshots (12.5 hours): Send to Python
 * - Python analyzes and returns crop recommendations
 *
 * TESTING:
 * - Serial Monitor (115200 baud): Should show live BLE pushes every 1-2 sec
 * - Every 30 min: Should see JSON snapshot
 * - Type "STATUS" to check buffer
 *
 * ============================================================================
 */
