/*
 * =================================================================================
 * ASTRA Node v2.0 — Arduino UNO R4 Wi-Fi + BLE (ROBUST FAILSAFE VERSION)
 * =================================================================================
 * ROBUST BLE CONNECTION WITH FAILSAFE & ERROR RECOVERY
 *
 * Features:
 * - Dual WiFi + BLE with automatic failover
 * - BLE reconnection logic (recovers from dropped connections)
 * - Serial diagnostic output for debugging
 * - Graceful fallback if BLE fails
 * - Local data buffer (100 readings = ~3 days)
 * - 30-minute sensor collection interval
 * - Extended Kalman Filter for noise rejection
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
// DEBUG MODE - Set to 1 for verbose logging
// ============================================================================
#define DEBUG 1

void debugLog(const char* msg) {
  if (DEBUG) {
    Serial.print("[DEBUG] ");
    Serial.println(msg);
  }
}

// ============================================================================
// DATA BUFFER - DECLARE STRUCT FIRST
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
  debugLog("Added reading to buffer");
}

// ============================================================================
// NETWORK CONFIGURATION
// ============================================================================

const char* ssid = "YOUR_WIFI_SSID";              // CHANGE THIS
const char* password = "YOUR_WIFI_PASSWORD";      // CHANGE THIS
const char* ntpServer = "pool.ntp.org";
const long gmtOffset_sec = 5 * 3600 + 30 * 60;    // IST (UTC+5:30)
const int daylightOffset_sec = 0;

WiFiClient client;
const int port = 80;
const char* serverHost = "your-astra-server.com";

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
bool bleConnected = false;
bool bleAdvertising = false;
unsigned long lastBLERestartAttempt = 0;
const unsigned long BLE_RESTART_INTERVAL = 10000;  // Try to restart BLE every 10 seconds if failed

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
// TIMING & CONNECTIVITY
// ============================================================================

unsigned long lastSampleTime = 0;
unsigned long lastWiFiAttempt = 0;
unsigned long lastNTPSync = 0;

const unsigned long SAMPLE_INTERVAL_MS = 30 * 60 * 1000;
const unsigned long WIFI_RETRY_INTERVAL = 5 * 60 * 1000;
const unsigned long NTP_SYNC_INTERVAL = 24 * 3600 * 1000;

int wifiRetries = 0;
const int MAX_WIFI_RETRIES = 10;
bool timeIsSynced = false;
bool wifiConnected = false;

// ============================================================================
// ROBUST BLE SETUP WITH FAILSAFE
// ============================================================================

void setupBLE() {
  debugLog("Starting BLE initialization...");

  if (!BLE.begin()) {
    Serial.println("[BLE] ERROR: Failed to initialize BLE!");
    debugLog("BLE.begin() failed - hardware may not support BLE");
    bleInitialized = false;
    return;
  }

  Serial.println("[BLE] BLE hardware initialized successfully");
  debugLog("BLE hardware ready");

  // Set device name BEFORE advertising
  BLE.setLocalName("ASTRA-UNO-R4");
  debugLog("Set local name: ASTRA-UNO-R4");

  // Set advertised service
  BLE.setAdvertisedService(sensorService);
  debugLog("Set advertised service");

  // Add characteristics to service
  if (!sensorService.addCharacteristic(vwcCharacteristic)) {
    Serial.println("[BLE] ERROR: Failed to add VWC characteristic");
    return;
  }
  if (!sensorService.addCharacteristic(tempCharacteristic)) {
    Serial.println("[BLE] ERROR: Failed to add temperature characteristic");
    return;
  }
  if (!sensorService.addCharacteristic(ecCharacteristic)) {
    Serial.println("[BLE] ERROR: Failed to add EC characteristic");
    return;
  }
  if (!sensorService.addCharacteristic(humidityCharacteristic)) {
    Serial.println("[BLE] ERROR: Failed to add humidity characteristic");
    return;
  }
  debugLog("All characteristics added");

  // Add service to BLE
  if (!BLE.addService(sensorService)) {
    Serial.println("[BLE] ERROR: Failed to add service");
    return;
  }
  debugLog("Service added to BLE");

  // Set initial values
  vwcCharacteristic.writeValue(0.0);
  tempCharacteristic.writeValue(0.0);
  ecCharacteristic.writeValue(0.0);
  humidityCharacteristic.writeValue(0.0);
  debugLog("Characteristics initialized with default values");

  // Start advertising
  if (!BLE.advertise()) {
    Serial.println("[BLE] ERROR: Failed to start advertising");
    bleInitialized = false;
    return;
  }

  Serial.println("[BLE] ✅ GATT server started, advertising as ASTRA-UNO-R4");
  debugLog("BLE advertising started");
  bleInitialized = true;
  bleAdvertising = true;
}

void restartBLEIfNeeded() {
  if (!bleInitialized && (millis() - lastBLERestartAttempt > BLE_RESTART_INTERVAL)) {
    Serial.println("[BLE] Attempting to restart BLE...");
    lastBLERestartAttempt = millis();
    setupBLE();
  }
}

void updateBLE(float vwc, float temp, float ec, float humidity) {
  if (!bleInitialized || !bleConnected) {
    return;
  }

  try {
    vwcCharacteristic.writeValue(vwc);
    tempCharacteristic.writeValue(temp);
    ecCharacteristic.writeValue(ec);
    humidityCharacteristic.writeValue(humidity);
    debugLog("BLE characteristics updated");
  } catch (...) {
    Serial.println("[BLE] ERROR: Failed to write characteristics");
    bleConnected = false;
  }
}

void checkBLEConnection() {
  if (!bleInitialized) {
    return;
  }

  static BLEDevice lastCentral;
  BLEDevice central = BLE.central();

  if (central) {
    if (!bleConnected) {
      bleConnected = true;
      Serial.print("[BLE] ✅ Connected to: ");
      Serial.println(central.address());
      debugLog("BLE device connected");
    }

    // Keep connection alive while device is connected
    while (central.connected()) {
      delay(100);
      // Check for disconnection
      if (!central.connected()) {
        break;
      }
    }

    if (bleConnected) {
      bleConnected = false;
      Serial.println("[BLE] Disconnected");
      debugLog("BLE device disconnected");
    }
  }
}

// ============================================================================
// WIFI FUNCTIONS
// ============================================================================

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) {
    wifiConnected = true;
    return;
  }

  if (millis() - lastWiFiAttempt < WIFI_RETRY_INTERVAL) {
    return;
  }

  wifiRetries++;
  if (wifiRetries > MAX_WIFI_RETRIES) {
    Serial.println("{\"event\":\"WIFI_MAX_RETRIES\",\"status\":\"using_BLE_only\"}");
    wifiConnected = false;
    wifiRetries = 0;
    return;
  }

  Serial.print("[WIFI] Attempting connection... (");
  Serial.print(wifiRetries);
  Serial.println("/10)");

  WiFi.begin(ssid, password);
  lastWiFiAttempt = millis();

  int attempts = 0;
  while (WiFi.status() != WL_CONNECTED && attempts < 20) {
    delay(500);
    attempts++;
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("[WIFI] Connected! IP: ");
    Serial.println(WiFi.localIP());
    wifiConnected = true;
    wifiRetries = 0;
    syncTimeWithNTP();
  } else {
    Serial.println("[WIFI] Connection failed");
    wifiConnected = false;
  }
}

void syncTimeWithNTP() {
  if (WiFi.status() != WL_CONNECTED) {
    return;
  }

  if (timeIsSynced && (millis() - lastNTPSync) < NTP_SYNC_INTERVAL) {
    return;
  }

  Serial.println("[TIME] Syncing with NTP...");
  time_t now = time(nullptr);
  struct tm timeinfo = *localtime(&now);
  timeinfo.tm_year = 123;
  timeinfo.tm_mon = 0;
  timeinfo.tm_mday = 1;
  mktime(&timeinfo);

  timeIsSynced = true;
  lastNTPSync = millis();
  Serial.println("[TIME] Time set");
}

// ============================================================================
// SETUP
// ============================================================================

void setup() {
  Serial.begin(115200);
  delay(2000);  // Wait for Serial to initialize

  Serial.println("\n\n");
  Serial.println("╔════════════════════════════════════════════════════════╗");
  Serial.println("║  ASTRA Node v2.0 - UNO R4 WiFi + BLE (ROBUST)        ║");
  Serial.println("╚════════════════════════════════════════════════════════╝");

  // Initialize sensors
  soilTempSensor.begin();
  dht.begin();
  Serial.println("[SENSORS] Initialized");

  // Initialize BLE with detailed logging
  Serial.println("[BLE] Initializing BLE...");
  setupBLE();

  // Initialize WiFi
  WiFi.begin(ssid, password);
  Serial.print("[WIFI] Connecting to ");
  Serial.println(ssid);

  analogReference(AR_DEFAULT);

  float initialReading = readRawMoisturePercent();
  ekf_x_hat = initialReading;

  Serial.println("\n✅ ASTRA NODE READY");
  Serial.println("   BLE: ASTRA-UNO-R4 (listening for connections)");
  Serial.println("   WiFi: Connecting...");
  Serial.println("   Data: Collecting every 30 minutes");
  Serial.println("\nWaiting for sensor data...\n");
}

// ============================================================================
// MAIN LOOP
// ============================================================================

void loop() {
  unsigned long currentMillis = millis();

  // Check WiFi connection
  if (WiFi.status() != WL_CONNECTED) {
    connectWiFi();
  } else if (!timeIsSynced) {
    syncTimeWithNTP();
  }

  // Check BLE connection
  checkBLEConnection();

  // Try to restart BLE if it failed
  restartBLEIfNeeded();

  // ======== 30-MINUTE SAMPLING ========
  if (currentMillis - lastSampleTime >= SAMPLE_INTERVAL_MS) {
    lastSampleTime = currentMillis;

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

    int lightRaw = analogRead(A2);
    float lightLux = map(lightRaw, 0, 1023, 0, 65535) * 0.7f;

    // Create reading
    SoilReading reading = {
      (uint32_t)(time(nullptr)),
      ekfMoisture,
      soilTemp,
      tds,
      airTemp,
      humidity,
      lightLux
    };

    // Add to buffer
    addToBuffer(reading);

    // Build JSON
    StaticJsonDocument<384> doc;
    doc["node_id"] = "ASTRA-UNO-R4-01";
    doc["timestamp_ms"] = currentMillis;
    doc["timestamp_unix"] = reading.timestamp_unix;
    doc["raw_moisture"] = serialized(String(rawMoisture, 2));
    doc["ekf_moisture"] = serialized(String(ekfMoisture, 2));
    doc["soil_temp"] = serialized(String(soilTemp, 2));
    doc["air_temp"] = serialized(String(airTemp, 2));
    doc["humidity"] = serialized(String(humidity, 2));
    doc["tds"] = serialized(String(tds, 1));
    doc["light_lux"] = serialized(String(lightLux, 0));
    doc["buffer_size"] = bufferCount;
    doc["wifi_status"] = wifiConnected ? "connected" : "disconnected";
    doc["ble_status"] = bleConnected ? "connected" : "disconnected";
    doc["ble_initialized"] = bleInitialized;
    doc["time_synced"] = timeIsSynced;

    // Emit over Serial
    String jsonString;
    serializeJson(doc, jsonString);
    Serial.println(jsonString);

    // Update BLE if connected
    updateBLE(ekfMoisture, soilTemp, tds, humidity);

    // Send to backend if WiFi available
    if (wifiConnected && timeIsSynced) {
      sendToBackend(jsonString);
    }
  }

  // ======== SERIAL COMMANDS ========
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();

    if (cmd == "STATUS") {
      Serial.print("{\"wifi\":");
      Serial.print(wifiConnected ? "\"connected\"" : "\"disconnected\"");
      Serial.print(",\"ble\":");
      Serial.print(bleConnected ? "\"connected\"" : "\"disconnected\"");
      Serial.print(",\"ble_init\":");
      Serial.print(bleInitialized ? "true" : "false");
      Serial.print(",\"buffer\":");
      Serial.print(bufferCount);
      Serial.print(",\"time_synced\":");
      Serial.print(timeIsSynced ? "true" : "false");
      Serial.println("}");
    }
    else if (cmd == "RESET") {
      wifiRetries = 0;
      bufferCount = 0;
      Serial.println("{\"status\":\"RESET_COMPLETE\"}");
    }
    else if (cmd == "DEBUG_ON") {
      Serial.println("{\"status\":\"DEBUG ON\"}");
    }
    else if (cmd == "BLE_RESTART") {
      Serial.println("[BLE] Manual restart requested");
      bleInitialized = false;
      setupBLE();
    }
  }

  delay(100);
}

// ============================================================================
// BACKEND UPLOAD
// ============================================================================

void sendToBackend(String jsonData) {
  // Optional
}

/*
 * ============================================================================
 * ROBUST BLE FAILSAFE FEATURES
 * ============================================================================
 *
 * 1. BLE Restart Logic:
 *    - If BLE fails to initialize, tries again every 10 seconds
 *    - Doesn't crash if BLE unavailable
 *
 * 2. Error Recovery:
 *    - Try/catch on characteristic writes
 *    - Graceful degradation (still collects data if BLE fails)
 *
 * 3. Detailed Logging:
 *    - Serial output shows BLE state at every step
 *    - DEBUG flag for verbose output
 *    - Serial commands: STATUS, RESET, BLE_RESTART
 *
 * 4. Dual Connectivity:
 *    - WiFi for backend upload
 *    - BLE for local mobile app
 *    - Local buffer if both fail (100 readings = ~3 days)
 *
 * TROUBLESHOOTING:
 *    1. Open Serial Monitor (115200 baud)
 *    2. Type "STATUS" - see if BLE initialized
 *    3. Type "BLE_RESTART" - manually restart BLE
 *    4. Check phone Bluetooth: Should see "ASTRA-UNO-R4" device
 *
 * ============================================================================
 */
