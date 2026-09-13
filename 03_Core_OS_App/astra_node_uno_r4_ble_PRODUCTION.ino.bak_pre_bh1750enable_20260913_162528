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
#include <Wire.h>
#include <BH1750.h>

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
float currentAirTemp = 0.0;
float currentLight = 0.0;
bool soilTempIsFallback = false;
bool airTempIsFallback = false;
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
BLEFloatCharacteristic airTempCharacteristic("12345678-1234-5678-1234-56781234567d",
                                              BLERead | BLENotify);
BLEFloatCharacteristic lightCharacteristic("12345678-1234-5678-1234-56781234567e",
                                            BLERead | BLENotify);

// Relay control -- WRITABLE from the browser (Core_UI.html's Web Bluetooth connection
// writes 1/0 here to turn the pump relay on/off, based on WATERING_ENGINE's decision
// polled from the Render backend over the phone's own internet connection). BLE-only:
// no WiFi networking on this board at all, by design -- the field has no WiFi/internet
// for the Arduino to use, and BLE doesn't compete with the phone's own connectivity the
// way joining a WiFi AP would.
BLEByteCharacteristic relayCharacteristic("12345678-1234-5678-1234-56781234567f",
                                           BLERead | BLEWrite | BLENotify);

bool bleInitialized = false;

// ============================================================================
// PIN DEFINITIONS  --  PHYSICAL WIRING REFERENCE (UNO R4 WiFi)
// ============================================================================
// Sensor                          | Wire        | Arduino Pin | Notes
// --------------------------------|-------------|-------------|---------------------------
// Capacitive Soil Moisture v1.2   | VCC (red)   | 5V          |
//                                 | GND (black) | GND         |
//                                 | AOUT (signal)| A0         | analog, no pull-up needed
// --------------------------------|-------------|-------------|---------------------------
// Analog TDS/EC probe             | VCC         | 3.3V or 5V  | check your module's rating
//                                 | GND         | GND         |
//                                 | AOUT        | A1          | analog, no pull-up needed
// --------------------------------|-------------|-------------|---------------------------
// DS18B20 waterproof soil temp    | VCC (red)   | 5V          |
// (OneWire digital probe)         | GND (black) | GND         |
//                                 | DATA (yellow/white) | D2  | REQUIRES a 4.7k ohm pull-up
//                                 |             |             | resistor between DATA and 5V
// --------------------------------|-------------|-------------|---------------------------
// DHT22 air temp/humidity         | VCC         | 5V          |
//                                 | GND         | GND         |
//                                 | DATA        | D3          | needs a 10k ohm pull-up
//                                 |             |             | between DATA and VCC if using
//                                 |             |             | a bare sensor (most 3-pin
//                                 |             |             | breakout modules already have
//                                 |             |             | this pull-up built in)
// --------------------------------|-------------|-------------|---------------------------
// BH1750 ambient light (I2C)      | VCC         | 3.3V or 5V  | check your module's rating
//                                 | GND         | GND         |
//                                 | SCL         | SCL (or A5) | I2C clock
//                                 | SDA         | SDA (or A4) | I2C data
//                                 | ADDR        | leave open  | selects I2C address 0x23
// ============================================================================

// --------------------------------|-------------|-------------|---------------------------
// Relay module (pump/solenoid)    | VCC         | 5V          |
//                                 | GND         | GND         |
//                                 | IN (signal) | D4          | see RELAY_ACTIVE_LOW below --
//                                 |             |             | most cheap 1-channel relay
//                                 |             |             | boards trigger on LOW, not HIGH
// ============================================================================

#define PIN_SOIL_MOISTURE A0
#define PIN_TDS A1
#define PIN_DS18B20 2
#define PIN_DHT 3
#define PIN_RELAY 4

// Set to true if your relay board is "active LOW" (energizes the relay when the signal
// pin is driven LOW, de-energizes on HIGH) -- this is the common case for cheap 1-channel
// relay modules with an opto-isolator. Set to false for an "active HIGH" board/driver
// transistor. If the pump comes on backwards (off when it should be on, or vice versa),
// flip this one constant -- nothing else needs to change.
const bool RELAY_ACTIVE_LOW = true;

bool relayState = false;  // logical state: true = pump ON, false = pump OFF
const unsigned long RELAY_MAX_ON_MS = 30UL * 60UL * 1000UL;  // hardware failsafe: auto-off
                                                               // after 30 min continuous run,
                                                               // in case the phone's BLE link
                                                               // is lost while the relay is ON
unsigned long relayOnSince = 0;

void setRelay(bool on) {
  relayState = on;
  bool pinLevel = RELAY_ACTIVE_LOW ? !on : on;
  digitalWrite(PIN_RELAY, pinLevel ? HIGH : LOW);
  relayCharacteristic.writeValue(on ? 1 : 0);
  if (on) {
    relayOnSince = millis();
  } else {
    relayOnSince = 0;
  }
  Serial.print("[RELAY] Pump -> ");
  Serial.println(on ? "ON" : "OFF");
}

OneWire oneWire(PIN_DS18B20);
DallasTemperature soilTempSensor(&oneWire);
DHT dht(PIN_DHT, DHT22);
BH1750 lightMeter;
bool lightMeterInitialized = false;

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
    Serial.println("[BLE] ERROR: BLE initialization failed");
    bleInitialized = false;
    return;
  }

  BLE.setLocalName("ASTRA-UNO-R4");
  BLE.setAdvertisedService(sensorService);

  sensorService.addCharacteristic(vwcCharacteristic);
  sensorService.addCharacteristic(tempCharacteristic);
  sensorService.addCharacteristic(ecCharacteristic);
  sensorService.addCharacteristic(humidityCharacteristic);
  sensorService.addCharacteristic(airTempCharacteristic);
  sensorService.addCharacteristic(lightCharacteristic);
  sensorService.addCharacteristic(relayCharacteristic);

  BLE.addService(sensorService);

  // Initialize with zero values
  vwcCharacteristic.writeValue(0.0);
  tempCharacteristic.writeValue(0.0);
  ecCharacteristic.writeValue(0.0);
  humidityCharacteristic.writeValue(0.0);
  airTempCharacteristic.writeValue(0.0);
  lightCharacteristic.writeValue(0.0);
  relayCharacteristic.writeValue(0);

  BLE.advertise();

  Serial.println("[BLE] OK: GATT server started, advertising as ASTRA-UNO-R4");
  Serial.println("[BLE] Ready to send LIVE sensor data");
  bleInitialized = true;
}

// ============================================================================
// PUSH LIVE DATA TO BLE (every 1-2 seconds)
// ============================================================================

void pushLiveDataToBLE() {
  if (!bleInitialized) {
    return;
  }

  vwcCharacteristic.writeValue(currentVWC);
  tempCharacteristic.writeValue(currentTemp);
  ecCharacteristic.writeValue(currentEC);
  humidityCharacteristic.writeValue(currentHumidity);
  airTempCharacteristic.writeValue(currentAirTemp);
  lightCharacteristic.writeValue(currentLight);

  Serial.print("[BLE] Live: SoilMoist=");
  Serial.print(currentVWC, 1);
  Serial.print("% SoilTemp=");
  Serial.print(currentTemp, 1);
  Serial.print(soilTempIsFallback ? "C(FALLBACK!) " : "C ");
  Serial.print("AirTemp=");
  Serial.print(currentAirTemp, 1);
  Serial.print(airTempIsFallback ? "C(FALLBACK!) " : "C ");
  Serial.print("AirHum=");
  Serial.print(currentHumidity, 1);
  Serial.print(airTempIsFallback ? "%(FALLBACK!) " : "% ");
  Serial.print("Light=");
  Serial.print(currentLight, 0);
  Serial.print(lightMeterInitialized ? "lux " : "lux(NO SENSOR!) ");
  Serial.print("EC=");
  Serial.print(currentEC, 0);
  Serial.println("ppm");
}

// ============================================================================
// SETUP
// ============================================================================

void setup() {
  Serial.begin(115200);
  delay(2000);

  Serial.println("\n\nASTRA Node v2.0 - UNO R4 BLE LIVE STREAMING\n");

  // Relay: default OFF at boot, always -- never assume a prior state. Set the raw pin
  // directly here (before BLE is up) so the pump is guaranteed off from power-on;
  // setRelay() is called again after setupBLE() below to sync the GATT characteristic.
  pinMode(PIN_RELAY, OUTPUT);
  digitalWrite(PIN_RELAY, RELAY_ACTIVE_LOW ? HIGH : LOW);

  // Initialize sensors
  soilTempSensor.begin();
  dht.begin();
  // BH1750 light sensor DISABLED for now (not wired up yet) -- skip touching the I2C bus
  // entirely so it doesn't spam "[BH1750] ERROR" at boot. lightMeterInitialized stays
  // false, which already makes every other part of this sketch report light = 0.
  // To re-enable: uncomment the block below once the sensor is actually wired (SDA/SCL).
  // Wire.begin();
  // if (lightMeter.begin(BH1750::CONTINUOUS_HIGH_RES_MODE)) {
  //   lightMeterInitialized = true;
  //   Serial.println("[SENSORS] BH1750 light sensor OK");
  // } else {
  //   lightMeterInitialized = false;
  //   Serial.println("[SENSORS] WARNING: BH1750 light sensor not found on I2C bus -- check SDA/SCL wiring");
  // }
  lightMeterInitialized = false;
  Serial.println("[SENSORS] BH1750 disabled -- light will report 0");
  Serial.println("[SENSORS] Initialized");

  // Initialize BLE
  setupBLE();
  setRelay(false);  // sync the relay characteristic + Serial log now that BLE is up

  analogReference(AR_DEFAULT);

  float initialReading = readRawMoisturePercent();
  ekf_x_hat = initialReading;

  Serial.println("\nOK SYSTEM READY");
  Serial.println("   BLE: Live streaming mode (every 1-2 seconds)");
  Serial.println("   Snapshots: Every 30 minutes");
  Serial.println("   Target: 25 readings for analysis\n");
}

// ============================================================================
// MAIN LOOP
// ============================================================================

void loop() {
  // CRITICAL: service the ArduinoBLE stack every single loop iteration. Without this,
  // BLE.central() connection state and pending GATT requests (service/characteristic
  // discovery from the browser's Web Bluetooth side) never get processed, so the central
  // sees "GATT server disconnected -- cannot retrieve services" right after connecting,
  // even though advertising and the initial connect handshake succeed. This one call is
  // the fix for that exact symptom.
  BLE.poll();

  unsigned long currentMillis = millis();

  // ======== RELAY: apply any pending write from the phone's browser ========
  // Core_UI.html writes 1 or 0 to relayCharacteristic whenever the WATERING_ENGINE
  // decision it polled from the Render backend changes. .written() is only true once
  // per incoming write, so this only fires on an actual command, not every loop.
  if (relayCharacteristic.written()) {
    bool wantOn = (relayCharacteristic.value() != 0);
    if (wantOn != relayState) {
      setRelay(wantOn);
    }
  }

  // ======== RELAY: hardware failsafe -- auto-off if left ON too long ========
  // Independent of whatever the phone intends: if the relay has been ON continuously
  // for longer than RELAY_MAX_ON_MS (e.g. because the farmer walked out of BLE range
  // and the phone never got to send the OFF command), cut it here regardless. Protects
  // against a flooded field from a lost connection.
  if (relayState && relayOnSince != 0 && (currentMillis - relayOnSince >= RELAY_MAX_ON_MS)) {
    Serial.println("[RELAY] WARN: max continuous runtime exceeded -- forcing OFF (failsafe)");
    setRelay(false);
  }

  // ======== LIVE BLE PUSH (every 1-2 seconds) ========
  if (currentMillis - lastLiveBLEPush >= LIVE_PUSH_INTERVAL_MS) {
    lastLiveBLEPush = currentMillis;

    // Read sensors
    float rawMoisture = readRawMoisturePercent();
    float ekfMoisture = execute_EKF(rawMoisture);

    soilTempSensor.requestTemperatures();
    float soilTemp = soilTempSensor.getTempCByIndex(0);
    soilTempIsFallback = (soilTemp == DEVICE_DISCONNECTED_C || soilTemp < -20.0f);
    if (soilTempIsFallback) {
      soilTemp = 22.5f;  // DS18B20 not responding -- check D2 wiring + 4.7k pull-up resistor
    }

    float airTemp = dht.readTemperature();
    float humidity = dht.readHumidity();
    airTempIsFallback = (isnan(airTemp) || isnan(humidity));
    if (isnan(airTemp)) airTemp = 28.4f;   // DHT22 not responding -- check D3 wiring + pull-up
    if (isnan(humidity)) humidity = 62.0f; // DHT22 not responding -- check D3 wiring + pull-up

    float tds = readTDS(soilTemp);

    float lightLevel = lightMeterInitialized ? lightMeter.readLightLevel() : -1.0f;
    if (lightLevel < 0.0f) lightLevel = 0.0f;  // BH1750 not responding -- check I2C wiring

    // Update current values for live stream
    currentVWC = ekfMoisture;
    currentTemp = soilTemp;
    currentEC = tds;
    currentHumidity = humidity;
    currentAirTemp = airTemp;
    currentLight = lightLevel;

    // Push to BLE (this sends to HTML in real-time)
    pushLiveDataToBLE();
  }

  // ======== FULL SNAPSHOT (every 30 minutes) ========
  if (currentMillis - lastSampleTime >= SAMPLE_INTERVAL_MS) {
    lastSampleTime = currentMillis;

    Serial.println("\nSNAPSHOT: Taking 30-minute reading...");

    float rawMoisture = readRawMoisturePercent();
    float ekfMoisture = execute_EKF(rawMoisture);

    soilTempSensor.requestTemperatures();
    float soilTemp = soilTempSensor.getTempCByIndex(0);
    bool snapSoilTempFallback = (soilTemp == DEVICE_DISCONNECTED_C || soilTemp < -20.0f);
    if (snapSoilTempFallback) {
      soilTemp = 22.5f;
    }

    float airTemp = dht.readTemperature();
    float humidity = dht.readHumidity();
    if (isnan(airTemp)) airTemp = 28.4f;
    if (isnan(humidity)) humidity = 62.0f;

    float tds = readTDS(soilTemp);
    float lightLux = lightMeterInitialized ? lightMeter.readLightLevel() : 0.0f;
    if (lightLux < 0.0f) lightLux = 0.0f;
    if (snapSoilTempFallback) {
      Serial.println("[WARN] Snapshot soil_temp is a FALLBACK default (22.5C) -- DS18B20 not detected on D2");
    }
    if (!lightMeterInitialized) {
      Serial.println("[WARN] Snapshot light_lux is 0 -- BH1750 not detected on I2C bus");
    }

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
    Serial.print("{\"node_id\":\"ASTRA-UNO-R4-01\",");
    Serial.print("\"timestamp_unix\":");
    Serial.print(reading.timestamp_unix);
    Serial.print(",\"ekf_moisture\":");
    Serial.print(ekfMoisture, 2);
    Serial.print(",\"soil_temp\":");
    Serial.print(soilTemp, 2);
    Serial.print(",\"air_temp\":");
    Serial.print(airTemp, 2);
    Serial.print(",\"humidity\":");
    Serial.print(humidity, 2);
    Serial.print(",\"tds\":");
    Serial.print(tds, 1);
    Serial.print(",\"light_lux\":");
    Serial.print((int)lightLux);
    Serial.print(",\"buffer_size\":");
    Serial.println(bufferCount);
    Serial.println("}");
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
      Serial.print(",\"relay_on\":");
      Serial.print(relayState ? "true" : "false");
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
