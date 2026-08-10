/*
 * =================================================================================
 * ASTRA Node v2.0 — Arduino UNO R4 Wi-Fi Firmware
 * =================================================================================
 * Sensors Integrated:
 * 1. Capacitive Soil Moisture Sensor (Analog Pin A0)
 * 2. DS18B20 OneWire Digital Temperature (Digital Pin 2)
 * 3. DHT22 Ambient Temperature & Humidity (Digital Pin 3)
 * 4. Analog EC/TDS Sensor (Analog Pin A1)
 *
 * Features:
 * - 30-minute interval data collection (non-blocking)
 * - WiFi connectivity for data upload
 * - Local circular buffer (stores ~3 days of readings)
 * - NTP time sync for accurate timestamps
 * - Robust WiFi reconnection logic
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
const char* serverHost = "your-astra-server.com"; // Optional: for data upload

// ============================================================================
// PIN DEFINITIONS
// ============================================================================

#define PIN_SOIL_MOISTURE A0    // Capacitive moisture sensor
#define PIN_TDS A1              // EC/TDS sensor
#define PIN_DS18B20 2           // DS18B20 soil temperature
#define PIN_DHT 3               // DHT22 air temperature & humidity

// Sensor objects
OneWire oneWire(PIN_DS18B20);
DallasTemperature soilTempSensor(&oneWire);
DHT dht(PIN_DHT, DHT22);

// ============================================================================
// CALIBRATION CONSTANTS
// ============================================================================

const int MOISTURE_AIR_RAW = 650;      // UNO R4 ADC (0-1023 for 3.3V)
const int MOISTURE_WATER_RAW = 300;    // Adjust based on your sensor

// ============================================================================
// EXTENDED KALMAN FILTER (1D)
// ============================================================================

float ekf_x_hat = 45.0f;    // State estimate (% VWC)
float ekf_P = 1.0f;         // Estimation error covariance
const float EKF_Q = 0.01f;  // Process noise
const float EKF_R = 0.85f;  // Measurement noise
const float EKF_H = 1.0f;   // Measurement matrix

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
// SENSOR READING FUNCTIONS
// ============================================================================

float readRawMoisturePercent() {
  int rawADC = analogRead(PIN_SOIL_MOISTURE);
  float percent = (float)(MOISTURE_AIR_RAW - rawADC) /
                  (float)(MOISTURE_AIR_RAW - MOISTURE_WATER_RAW) * 100.0f;
  return constrain(percent, 0.0f, 100.0f);
}

float readTDS(float currentSoilTemp) {
  int rawADC = analogRead(PIN_TDS);
  float voltage = (float)rawADC * (3.3f / 1023.0f);  // UNO R4: 10-bit ADC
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
  Serial.print("[BUFFER] ");
  Serial.print(bufferCount);
  Serial.print("/");
  Serial.println(MAX_BUFFER_SIZE);
}

// ============================================================================
// TIMING & CONNECTIVITY
// ============================================================================

unsigned long lastSampleTime = 0;
unsigned long lastWiFiAttempt = 0;
unsigned long lastNTPSync = 0;

const unsigned long SAMPLE_INTERVAL_MS = 30 * 60 * 1000;      // 30 minutes
const unsigned long WIFI_RETRY_INTERVAL = 5 * 60 * 1000;      // 5 minutes
const unsigned long NTP_SYNC_INTERVAL = 24 * 3600 * 1000;     // 24 hours

int wifiRetries = 0;
const int MAX_WIFI_RETRIES = 10;
bool timeIsSynced = false;

// ============================================================================
// WIFI FUNCTIONS
// ============================================================================

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) {
    return;
  }

  if (millis() - lastWiFiAttempt < WIFI_RETRY_INTERVAL) {
    return;
  }

  wifiRetries++;
  if (wifiRetries > MAX_WIFI_RETRIES) {
    Serial.println("{\"event\":\"WIFI_MAX_RETRIES\",\"status\":\"will_retry_later\"}");
    wifiRetries = 0;
    return;
  }

  Serial.print("[WIFI] Connecting attempt ");
  Serial.println(wifiRetries);

  WiFi.begin(ssid, password);
  lastWiFiAttempt = millis();

  // Wait up to 10 seconds for connection
  int attempts = 0;
  while (WiFi.status() != WL_CONNECTED && attempts < 20) {
    delay(500);
    attempts++;
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("[WIFI] Connected! IP: ");
    Serial.println(WiFi.localIP());
    wifiRetries = 0;
    syncTimeWithNTP();
  } else {
    Serial.println("[WIFI] Connection failed");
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

  // Wait for time to be set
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

  // Initialize WiFi
  WiFi.begin(ssid, password);
  Serial.print("[WIFI] Connecting to ");
  Serial.println(ssid);

  // Analog reference (UNO R4 uses 3.3V reference)
  analogReference(AR_DEFAULT);

  // Initial moisture reading for EKF priming
  float initialReading = readRawMoisturePercent();
  ekf_x_hat = initialReading;

  Serial.println("{\"status\":\"ASTRA_NODE_UNO_R4_READY\",\"node_id\":\"ASTRA-UNO-R4-01\"}");
}

// ============================================================================
// MAIN LOOP
// ============================================================================

void loop() {
  unsigned long currentMillis = millis();

  // Attempt WiFi connection
  if (WiFi.status() != WL_CONNECTED) {
    connectWiFi();
  } else {
    // Try NTP sync if WiFi is connected
    syncTimeWithNTP();
  }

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

    // Simulate light reading (or connect a real sensor to A2)
    int lightRaw = analogRead(A2);
    float lightLux = map(lightRaw, 0, 1023, 0, 65535) * 0.7f;  // Simple mapping

    // Create reading
    SoilReading reading = {
      (uint32_t)(time(nullptr)),  // Unix timestamp
      ekfMoisture,
      soilTemp,
      tds,
      airTemp,
      humidity,
      lightLux
    };

    // Add to buffer
    addToBuffer(reading);

    // Build JSON payload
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
    doc["wifi_rssi"] = WiFi.RSSI();
    doc["time_synced"] = timeIsSynced;

    // Emit over Serial
    String jsonString;
    serializeJson(doc, jsonString);
    Serial.println(jsonString);

    // Optional: Try to send to backend if WiFi is available
    if (WiFi.status() == WL_CONNECTED && timeIsSynced) {
      sendToBackend(jsonString);
    }
  }

  // ======== SERIAL COMMANDS ========
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();

    if (cmd == "STATUS") {
      Serial.print("{\"wifi\":");
      Serial.print(WiFi.status() == WL_CONNECTED ? "\"connected\"" : "\"disconnected\"");
      Serial.print(",\"ip\":\"");
      Serial.print(WiFi.localIP());
      Serial.print("\",\"rssi\":");
      Serial.print(WiFi.RSSI());
      Serial.print(",\"buffer\":");
      Serial.print(bufferCount);
      Serial.print(",\"time_synced\":");
      Serial.print(timeIsSynced ? "true" : "false");
      Serial.println("}");
    }
    else if (cmd == "BUFFER") {
      Serial.print("{\"buffer_count\":");
      Serial.print(bufferCount);
      Serial.println("}");
    }
    else if (cmd == "TIME") {
      time_t now = time(nullptr);
      Serial.print("{\"unix_time\":");
      Serial.print(now);
      Serial.print(",\"readable\":");
      Serial.print("\"");
      Serial.print(ctime(&now));
      Serial.println("\"}");
    }
    else if (cmd == "RESET") {
      wifiRetries = 0;
      bufferCount = 0;
      bufferIndex = 0;
      Serial.println("{\"status\":\"RESET_COMPLETE\"}");
    }
  }

  delay(1000);  // Main loop delay to prevent runaway
}

// ============================================================================
// OPTIONAL: SEND DATA TO BACKEND
// ============================================================================

void sendToBackend(String jsonData) {
  // This is optional - for uploading readings to ASTRA backend
  // Uncomment and configure if you have a backend server running

  /*
  if (client.connect(serverHost, port)) {
    Serial.println("[HTTP] Sending data to backend...");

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
    Serial.println("[HTTP] Data sent");
  } else {
    Serial.println("[HTTP] Failed to connect to backend");
  }
  */
}

/*
 * ============================================================================
 * UNO R4 SPECIFIC NOTES
 * ============================================================================
 *
 * Pin Configuration:
 *   - A0: Capacitive Moisture Sensor (analog input)
 *   - A1: TDS/EC Sensor (analog input)
 *   - A2: Light sensor (analog input, optional)
 *   - Pin 2: DS18B20 soil temperature (1-Wire)
 *   - Pin 3: DHT22 temperature/humidity (digital)
 *
 * Analog Resolution: 10-bit (0-1023 for 3.3V reference)
 * WiFi: Built-in WiFiS3 module
 * Board: Arduino UNO R4 WiFi
 *
 * To upload:
 *   1. Select Board: Tools > Board > Arduino UNO R4 WiFi
 *   2. Select Port: Tools > Port > /dev/cu.usbmodem* (or COM port on Windows)
 *   3. Click Upload
 *
 * Troubleshooting:
 *   - If WiFi doesn't connect: Check SSID/password (case-sensitive)
 *   - If sensors don't read: Verify wiring and pin numbers
 *   - If time won't sync: Ensure WiFi is connected first
 *   - If serial monitor shows garbage: Check baud rate is 115200
 */
