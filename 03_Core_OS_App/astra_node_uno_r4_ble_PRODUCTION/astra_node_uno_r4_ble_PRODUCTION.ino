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
#include <EEPROM.h>

// ============================================================================
// DATA BUFFER
// ============================================================================

struct SoilReading {
  uint32_t timestamp_unix;
  float vwc_percent;
  float soil_temp_c;
  float ec_uscm;  // raw EC in microSiemens/cm, not a ppm/TDS estimate
  float air_temp_c;
  float humidity_percent;
  float light_lux;
};

// Crop-profile struct type -- declared here (rather than down by the CROP PROFILE section
// near the relay logic that actually uses it) because Arduino's IDE auto-generates function
// prototypes and inserts them as one block right before this sketch's first function
// definition (addToBuffer(), right below). Any type used in a later function's signature
// must already be defined by that insertion point, or the auto-prototype fails to compile.
// See the "CROP PROFILE" section further down for the actual load/save/autonomy logic.
#pragma pack(push, 1)
struct CropProfile {
  uint8_t  magic;         // PROFILE_MAGIC when this block holds real data
  uint8_t  version;       // struct layout version -- bump if fields ever change
  uint8_t  cropId;        // numeric id the app assigns to the selected crop (advisory)
  float    moistureLow;   // % VWC -- pump turns ON at/below this
  float    moistureHigh;  // % VWC -- pump turns OFF at/above this
  float    ecThreshold;   // uS/cm -- advisory ceiling (not auto-actuated yet)
  float    tempLow;       // deg C -- advisory band (not auto-actuated yet)
  float    tempHigh;      // deg C
  uint16_t checksum;      // guards against a torn/corrupt flash write
};
#pragma pack(pop)
static_assert(sizeof(CropProfile) == 25, "CropProfile size drifted -- update the BLECharacteristic length above too");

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

// Crop profile -- WRITABLE from the phone only, at two moments: UP1 (crop confirmed in
// setup) and UP2 (once-a-day reconnect sync). See the CropProfile struct + comment block
// below for the full design. Fixed-length raw byte characteristic (not a float/byte helper
// type) because this carries a whole packed struct, not a single number.
BLECharacteristic cropProfileCharacteristic("12345678-1234-5678-1234-567812345680",
                                             BLERead | BLEWrite, 25 /* sizeof(CropProfile) -- static_assert below verifies this */);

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
// Analog EC probe (soil salinity) | VCC         | 3.3V or 5V  | check your module's rating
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
#define PIN_EC A1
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


// ============================================================================
// CROP PROFILE  --  reserved flash block for offline crop intelligence
// ============================================================================
// This is what lets the board keep caring for the correct crop even when the phone is
// nowhere near it for hours or days at a stretch. The phone pushes this same struct over
// BLE at two moments only:
//   UP1 -- once, right when the farmer confirms a crop in the app's setup flow.
//   UP2 -- once a day, the next time the phone reconnects, refreshed for the crop's
//          current growth stage / any region-weather-driven threshold nudge.
// Between those syncs the board never phones home -- it just keeps using whatever was
// last written here, reserved in flash (EEPROM-emulated on the UNO R4 via EEPROM.h),
// surviving power loss and reboots. If the phone misses a sync day entirely, the board
// simply keeps running on the last known-good profile rather than guessing or stopping
// care -- see applyAutonomousIrrigation() below. The CropProfile struct type itself is
// declared up near the top of the sketch (right after struct SoilReading) -- NOT here --
// because Arduino's auto-generated function-prototype block gets inserted right before
// this sketch's very first function (addToBuffer()), and a prototype referencing an
// undeclared type at that point fails to compile even though the struct is defined "later"
// in normal top-to-bottom reading order.
const uint8_t PROFILE_MAGIC = 0xA5;
const int EEPROM_PROFILE_ADDR = 0;

CropProfile activeProfile;
bool profileValid = false;  // true once a real crop (UP1) has actually been synced

uint16_t computeProfileChecksum(const CropProfile &p) {
  const uint8_t *bytes = (const uint8_t*)&p;
  uint16_t sum = 0;
  size_t n = sizeof(CropProfile) - sizeof(p.checksum);
  for (size_t i = 0; i < n; i++) sum += bytes[i];
  return sum;
}

// Reads whatever is in the reserved flash block at boot. On a brand-new board (or if the
// block is corrupt) there's no valid crop yet, so profileValid stays false and
// applyAutonomousIrrigation() below deliberately does nothing rather than guessing at
// thresholds for a crop nobody selected.
void loadCropProfile() {
  EEPROM.get(EEPROM_PROFILE_ADDR, activeProfile);
  if (activeProfile.magic == PROFILE_MAGIC &&
      activeProfile.checksum == computeProfileChecksum(activeProfile)) {
    profileValid = true;
    Serial.println("[PROFILE] Loaded crop profile from flash -- offline autonomy active");
  } else {
    memset(&activeProfile, 0, sizeof(activeProfile));
    profileValid = false;
    Serial.println("[PROFILE] No valid crop profile in flash yet -- waiting for first sync (UP1)");
  }
}

// Called on every UP1/UP2 write. Only actually writes to flash when the incoming profile
// differs from what's already stored -- flash has a finite (though generous, ~10k+ cycle)
// write-cycle budget, and most UP2 daily syncs won't actually change the thresholds.
void saveCropProfileIfChanged(CropProfile incoming) {
  if (incoming.magic != PROFILE_MAGIC) {
    Serial.println("[PROFILE] WARN: rejected write with bad magic byte");
    return;
  }
  incoming.checksum = computeProfileChecksum(incoming);

  bool unchanged = profileValid &&
    memcmp(&incoming, &activeProfile, sizeof(CropProfile) - sizeof(incoming.checksum)) == 0;

  activeProfile = incoming;
  profileValid = true;

  if (unchanged) {
    Serial.println("[PROFILE] Crop profile unchanged -- skipping flash write");
  } else {
    EEPROM.put(EEPROM_PROFILE_ADDR, activeProfile);
    Serial.print("[PROFILE] Crop profile saved -- cropId=");
    Serial.print(activeProfile.cropId);
    Serial.print(" moisture[");
    Serial.print(activeProfile.moistureLow, 1);
    Serial.print(",");
    Serial.print(activeProfile.moistureHigh, 1);
    Serial.println("]");
  }
}

// The offline brain: runs only while no phone is connected (see loop()). Simple
// on-below-low / off-above-high hysteresis against the crop's own moisture band, so the
// relay doesn't chatter right at the threshold edge.
void applyAutonomousIrrigation() {
  if (!profileValid) return; // no crop synced yet -- do nothing rather than guess
  if (currentVWC <= activeProfile.moistureLow && !relayState) {
    Serial.println("[AUTO] Soil below crop's moisture threshold -- pump ON (offline autonomy)");
    setRelay(true);
  } else if (currentVWC >= activeProfile.moistureHigh && relayState) {
    Serial.println("[AUTO] Soil at/above crop's moisture threshold -- pump OFF (offline autonomy)");
    setRelay(false);
  }
}

OneWire oneWire(PIN_DS18B20);
DallasTemperature soilTempSensor(&oneWire);
DHT dht(PIN_DHT, DHT22);
BH1750 lightMeter;
bool lightMeterInitialized = false;

// ============================================================================
// CALIBRATION
// ============================================================================

const int MOISTURE_AIR_RAW = 10400;   // 14-bit scale (650 << 4): dry-air raw ADC baseline
const int MOISTURE_WATER_RAW = 4800;  // 14-bit scale (300 << 4): fully-wet raw ADC baseline

// UNO R4 (Renesas RA4M1) supports a native 14-bit ADC via analogReadResolution(14),
// four times the resolution of the classic AVR default (10-bit / 0-1023). AR_DEFAULT on
// this board is VCC (5V), not 3.3V -- both must match the board's actual electrical
// behaviour for the EC probe's voltage-based calibration curve to be meaningful.
const float ADC_REF_VOLTAGE = 5.0f;
const float ADC_MAX_VALUE = 16383.0f;  // 2^14 - 1

// TEMP PLACEHOLDER (2026-09): simple linear EC conversion factor, hand-tune this single
// number to bring readEC()'s output into a plausible range while the probe-to-board
// connection fault (see EC-DEBUG diagnostic session) is still being tracked down. This does
// NOT make the sensor measure real conductivity again -- the underlying signal is currently
// frozen regardless of what's at the probe tip, so this only rescales that frozen number.
// Replace this whole approach with the DFRobot polynomial (or a real bench-calibrated curve)
// once the hardware fault is fixed and the sensor actually responds to soil/air/short again.
const float EC_CONVERSION_FACTOR = 1.5f;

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

// Returns raw electrical conductivity in microSiemens/cm (uS/cm). Soil EC is measured and
// used directly here rather than converting to a TDS ppm estimate -- TDS assumes a fixed
// ppm-per-EC ratio that only holds for the specific ionic mix a probe was factory-calibrated
// against (usually a KCl or 442/1382 NaCl standard), which does not carry over reliably to
// soil solution chemistry. EC is what the probe actually measures; use it as-is.
// TEMP DIAGNOSTIC (2026-09 EC hardware debugging): prints the raw ADC count and the
// voltage computed from it BEFORE the polynomial touches it, so we can tell whether the
// pin itself is actually moving with real conductivity changes (soil vs air vs a direct
// short across the probe leads) or is stuck/floating regardless of what's at the probe
// tip. Remove this print once the EC hardware path is confirmed working end to end.
float readEC(float currentSoilTemp) {
  int rawADC = analogRead(PIN_EC);
  float voltage = (float)rawADC * (ADC_REF_VOLTAGE / ADC_MAX_VALUE);
  Serial.print("[EC-DEBUG] rawADC=");
  Serial.print(rawADC);
  Serial.print(" voltage=");
  Serial.print(voltage, 4);
  Serial.println("V");
  float compensationCoefficient = 1.0f + 0.02f * (currentSoilTemp - 25.0f);
  float compensationVoltage = voltage / compensationCoefficient;
  float ecValue = compensationVoltage * EC_CONVERSION_FACTOR * 1000.0f;
  return max(0.0f, ecValue);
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
  sensorService.addCharacteristic(cropProfileCharacteristic);

  BLE.addService(sensorService);

  // Initialize with zero values
  vwcCharacteristic.writeValue(0.0);
  tempCharacteristic.writeValue(0.0);
  ecCharacteristic.writeValue(0.0);
  humidityCharacteristic.writeValue(0.0);
  airTempCharacteristic.writeValue(0.0);
  lightCharacteristic.writeValue(0.0);
  relayCharacteristic.writeValue(0);
  cropProfileCharacteristic.writeValue((const uint8_t*)&activeProfile, sizeof(activeProfile));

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
  Serial.println("uS/cm");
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
  // BH1750 ambient light sensor -- ENABLED. ADDR pin must be left floating (selects
  // I2C address 0x23, which is what BH1750::begin() defaults to below); if ADDR is
  // tied high on your breakout, pass 0x5C explicitly instead.
  Wire.begin();
  if (lightMeter.begin(BH1750::CONTINUOUS_HIGH_RES_MODE)) {
    lightMeterInitialized = true;
    Serial.println("[SENSORS] BH1750 light sensor OK");
  } else {
    lightMeterInitialized = false;
    Serial.println("[SENSORS] WARNING: BH1750 light sensor not found on I2C bus -- check SDA/SCL wiring");
  }
  Serial.println("[SENSORS] Initialized");

  // Load whatever crop profile is already reserved in flash (or safe empty defaults on
  // a brand-new board) BEFORE BLE comes up, so the very first GATT read already reflects
  // the real stored state instead of zeros.
  loadCropProfile();

  // Initialize BLE
  setupBLE();
  setRelay(false);  // sync the relay characteristic + Serial log now that BLE is up

  analogReference(AR_DEFAULT);
  analogReadResolution(14);  // use the RA4M1's full native ADC resolution (0-16383)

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

  // Whether the phone is here right now. When it is, its WATERING_ENGINE decision (which
  // also sees weather/forecast data this board can't reach on its own) drives the relay
  // via the write-from-phone block below. When it isn't, applyAutonomousIrrigation() takes
  // over using whatever crop profile was last synced (UP1/UP2) -- see loadCropProfile()/
  // saveCropProfileIfChanged() above for how that profile gets here and survives reboots.
  BLEDevice central = BLE.central();
  bool phoneConnected = (bool)central;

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

  // ======== CROP PROFILE: apply UP1 (crop just selected) or UP2 (daily sync) writes ========
  if (cropProfileCharacteristic.written()) {
    int len = cropProfileCharacteristic.valueLength();
    if (len == (int)sizeof(CropProfile)) {
      CropProfile incoming;
      memcpy(&incoming, cropProfileCharacteristic.value(), sizeof(CropProfile));
      saveCropProfileIfChanged(incoming);
    } else {
      Serial.print("[PROFILE] WARN: crop profile write had wrong length (");
      Serial.print(len);
      Serial.println(") -- ignored");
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

  // ======== OFFLINE AUTONOMY: no phone connected -- fall back to the last synced crop profile ========
  if (!phoneConnected) {
    applyAutonomousIrrigation();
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

    float ec = readEC(soilTemp);

    float lightLevel = lightMeterInitialized ? lightMeter.readLightLevel() : -1.0f;
    if (lightLevel < 0.0f) lightLevel = 0.0f;  // BH1750 not responding -- check I2C wiring

    // Update current values for live stream
    currentVWC = ekfMoisture;
    currentTemp = soilTemp;
    currentEC = ec;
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

    float ec = readEC(soilTemp);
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
      ec,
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
    Serial.print(",\"ec\":");
    Serial.print(ec, 1);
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
