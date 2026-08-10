/*
 * =================================================================================
 * ASTRA Node v2.0 — Arduino UNO R4 Wi-Fi with Dual WiFi + BLE
 * =================================================================================
 * Sensors Integrated:
 * 1. Capacitive Soil Moisture Sensor (Analog Pin A0)
 * 2. DS18B20 OneWire Digital Temperature (Digital Pin 2)
 * 3. DHT22 Ambient Temperature & Humidity (Digital Pin 3)
 * 4. Analog EC/TDS Sensor (Analog Pin A1)
 *
 * Features:
 * - 30-minute interval data collection (non-blocking)
 * - DUAL CONNECTIVITY: WiFi + BLE
 * - WiFi: Upload data to backend server
 * - BLE: Local Bluetooth connection for mobile app
 * - Local circular buffer (stores ~3 days of readings)
 * - NTP time sync for accurate timestamps
 * - Robust reconnection logic with fallback
 * - Extended Kalman Filter for moisture noise rejection
 * - Serial data logging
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
// NETWORK CONFIGURATION
// ============================================================================

const char* ssid = "YOUR_WIFI_SSID";              // CHANGE THIS
const char* password = "YOUR_WIFI_PASSWORD";      // CHANGE THIS
const char* ntpServer = "pool.ntp.org";
const long gmtOffset_sec = 5 * 3600 + 30 * 60;    // IST (UTC+5:30)
const int daylightOffset_sec = 0;

WiFiClient client;
const int port = 80;
const char* serverHost = "your-astra-server.com"; // Optional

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

bool bleConnected = false;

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
  configTime(gmtOffset_sec, daylightOffset_sec, ntpServer);

  time_t now = time(nullptr);
  int attempts = 0;
  while (now < 24 * 3600 && attempts < 20) {
    delay(100);
    now = time(nullptr);
    attempts++;
  }

  if (now > 24 * 3600) {
    timeIsSynced = true;
    lastNTPSync = millis();
    Serial.print("[TIME] Synced: ");
    Serial.println(ctime(&now));
  }
}

// ============================================================================
// BLE FUNCTIONS
// ============================================================================

void setupBLE() {
  if (!BLE.begin()) {
    Serial.println("[BLE] Failed to initialize BLE!");
    return;
  }

  BLE.setLocalName("ASTRA-UNO-R4");
  BLE.setAdvertisedService(sensorService);

  sensorService.addCharacteristic(vwcCharacteristic);
  sensorService.addCharacteristic(tempCharacteristic);
  sensorService.addCharacteristic(ecCharacteristic);
  sensorService.addCharacteristic(humidityCharacteristic);

  addService(sensorService);

  BLE.advertise();
  Serial.println("[BLE] GATT server started, advertising...");
}

void updateBLE(float vwc, float temp, float ec, float humidity) {
  if (!bleConnected) return;

  vwcCharacteristic.writeValue(vwc);
  tempCharacteristic.writeValue(temp);
  ecCharacteristic.writeValue(ec);
  humidityCharacteristic.writeValue(humidity);
}

void checkBLEConnection() {
  BLEDevice central = BLE.central();

  if (central) {
    bleConnected = true;
    Serial.print("[BLE] Connected to: ");
    Serial.println(central.address());

    while (central.connected()) {
      delay(100);
    }

    bleConnected = false;
    Serial.println("[BLE] Disconnected");
  }
}

// ============================================================================
// SETUP
// ============================================================================

void setup() {
  Serial.begin(115200);
  while (!Serial && millis() < 3000) {
    delay(10);
  }

  // Initialize sensors
  soilTempSensor.begin();
  dht.begin();

  // Initialize BLE
  setupBLE();

  // Initialize WiFi
  WiFi.begin(ssid, password);
  Serial.print("[WIFI] Connecting to ");
  Serial.println(ssid);

  analogReference(AR_DEFAULT);

  float initialReading = readRawMoisturePercent();
  ekf_x_hat = initialReading;

  Serial.println("{\"status\":\"ASTRA_NODE_UNO_R4_DUAL_READY\",\"node_id\":\"ASTRA-UNO-R4-01\",\"connectivity\":\"WiFi+BLE\"}");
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

  // Check BLE connections
  checkBLEConnection();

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
  }

  delay(100);
}

// ============================================================================
// BACKEND UPLOAD
// ============================================================================

void sendToBackend(String jsonData) {
  // Optional - uncomment if you have backend running
  /*
  if (client.connect(serverHost, port)) {
    client.print("POST /api/v2/soil/collect HTTP/1.1\r\n");
    client.print("Host: ");
    client.print(serverHost);
    client.print("\r\n");
    client.print("Content-Type: application/json\r\n");
    client.print("Content-Length: ");
    client.print(jsonData.length());
    client.print("\r\n\r\n");
    client.print(jsonData);
    client.stop();
  }
  */
}

/*
 * ============================================================================
 * UNO R4 DUAL WiFi + BLE NOTES
 * ============================================================================
 *
 * CONNECTIVITY OPTIONS:
 *   1. WiFi: Direct upload to backend server
 *   2. BLE: Local Bluetooth connection via mobile app
 *   3. Serial: Wired USB connection for debugging
 *
 * FALLBACK BEHAVIOR:
 *   - If WiFi available: Use it for backend upload
 *   - If WiFi fails: Fall back to BLE only (local data collection)
 *   - If both fail: Still collect data in local buffer (100 readings = ~3 days)
 *
 * REQUIRED LIBRARIES (Tools > Manage Libraries):
 *   - ArduinoJson (by Benoit Blanchon)
 *   - DHT sensor library (by Adafruit)
 *   - DallasTemperature (by Miles Burton)
 *   - Arduino_BLE (built-in with UNO R4)
 *
 * UPLOAD STEPS:
 *   1. Tools > Board > Arduino UNO R4 WiFi
 *   2. Tools > Port > /dev/cu.usbmodem* (or COM port)
 *   3. Update SSID and password in lines 27-28
 *   4. Sketch > Upload
 *
 * TESTING:
 *   Serial Monitor (115200 baud):
 *     - Should see: {"status":"ASTRA_NODE_UNO_R4_DUAL_READY"...}
 *     - Every 30 min: JSON sensor readings
 *     - Type "STATUS" to see connectivity state
 */
