/*
 * =================================================================================
 * ASTRA Node v4 — Arduino UNO R4 WiFi + BLE (managed fleet)
 * =================================================================================
 * LIVE BLE STREAMING VERSION
 *
 * Features:
 * - Sends LIVE sensor data via BLE every 1-2 seconds (continuous stream)
 * - Full sensor collection every 5 minutes, first one immediate at boot (for real analysis)
 * - Extended Kalman Filter for noise rejection
 * - Optional WiFi data logging: each snapshot can also be posted straight to
 *   the backend's /api/sensor-reading over the internet (see ENABLE_WIFI_LOGGING
 *   below), so the analysis session keeps logging even when no phone is in BLE
 *   range. Relay control and the live dashboard stream stay BLE-only either way.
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
#include "arduino_secrets.h"  // SECRET_SSID / SECRET_PASS -- gitignored, not in git history

// ASTRA_MANAGED_HEADER_OVERRIDES_V1: values are editable in Admin without
// exposing per-device identity, token, Wi-Fi, or the trusted server certificate.
#ifndef ASTRA_MOISTURE_AIR_RAW
#define ASTRA_MOISTURE_AIR_RAW 16288
#endif
#ifndef ASTRA_MOISTURE_WATER_RAW
#define ASTRA_MOISTURE_WATER_RAW 7680
#endif
#ifndef ASTRA_RELAY_ACTIVE_LOW
#define ASTRA_RELAY_ACTIVE_LOW 1
#endif
static_assert(ASTRA_MOISTURE_WATER_RAW >= 0 && ASTRA_MOISTURE_AIR_RAW <= 16383 &&
              ASTRA_MOISTURE_WATER_RAW < ASTRA_MOISTURE_AIR_RAW,
              "Moisture calibration must have 0 <= wet < dry <= 16383");
static_assert(ASTRA_RELAY_ACTIVE_LOW == 0 || ASTRA_RELAY_ACTIVE_LOW == 1,
              "Relay polarity must be 0 or 1");

// V4 is a managed UNO R4 WiFi release. Identity and the network are supplied
// per device by the Admin build worker, or in the private Arduino IDE header.
// The header must also define ASTRA_ROOT_CA for the Core HTTPS OTA service.
#if !defined(ASTRA_DEVICE_ID) || !defined(ASTRA_DEVICE_TOKEN)
#error "ASTRA V4 requires ASTRA_DEVICE_ID and ASTRA_DEVICE_TOKEN in arduino_secrets.h"
#endif
#ifndef ASTRA_FIRMWARE_VERSION
#define ASTRA_FIRMWARE_VERSION "4.0.1"
#endif
static_assert(ASTRA_FIRMWARE_VERSION[0] == '4' && ASTRA_FIRMWARE_VERSION[1] == '.',
              "ASTRA V4 requires an update target in the 4.x.y version series");
#ifndef ASTRA_ENABLE_OTA
#define ASTRA_ENABLE_OTA 1
#endif
#ifndef ASTRA_ENABLE_CREDENTIAL_SYNC
#define ASTRA_ENABLE_CREDENTIAL_SYNC 1
#endif
#ifndef ASTRA_ENABLE_WIFI_PROVISIONING
#define ASTRA_ENABLE_WIFI_PROVISIONING 1
#endif
#if !ASTRA_ENABLE_OTA || !ASTRA_ENABLE_CREDENTIAL_SYNC || !ASTRA_ENABLE_WIFI_PROVISIONING
#error "ASTRA V4 requires OTA, credential sync, and BLE Wi-Fi provisioning"
#endif
#include <ArduinoBLE.h>
#include <Arduino_LED_Matrix.h>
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
// NETWORK CONFIGURATION -- OPTIONAL WIFI DATA LOGGING
// ============================================================================
// Lets the board push its snapshot (every 5 min, first one immediately at boot) straight to the ASTRA backend over the
// internet, so the analysis session keeps logging even when no phone is near enough
// for BLE. Entirely separate from, and does not replace, the BLE path below: relay
// control and the live 1-2s dashboard stream still require BLE and a nearby phone,
// exactly as before. Fill in your real network below and flip ENABLE_WIFI_LOGGING to
// true to turn this on; leave it false (default) to run exactly as this board always
// has -- BLE-only, no WiFi involved at all.
const bool ENABLE_WIFI_LOGGING = true;   // set true once ssid/password below are real
const char* ssid = SECRET_SSID;        // defined in arduino_secrets.h (gitignored)
const char* password = SECRET_PASS;    // defined in arduino_secrets.h (gitignored)
const char* BACKEND_HOST = "astra-1-uf7q.onrender.com";  // same backend Core_UI.html already talks to
const uint16_t BACKEND_PORT = 443;                       // HTTPS -- Render only serves TLS

// Separate, OPTIONAL add-on to the WiFi logging above -- off by default, does not change
// any existing behavior. When true, every snapshot ALSO asks the real backend watering
// engine (the same WateringDecisionEngine Core_UI.html drives) what it would decide for
// this exact reading, with no phone/BLE/Core_UI involved at all, and logs that answer to
// Firebase alongside the reading (source="backend_wifi" in /decisions.json, distinct from
// this board's own local offline-autonomy hysteresis). The point: the deployed data-
// collection nodes (outdoor/indoor, already logging thousands of readings) can also prove
// out whether the actual decision engine behind Core UI makes sensible calls across real
// field data, continuously, independent of whether anyone's phone is ever connected --
// i.e. validating that ASTRA/Core UI is useful, not just that this board's own hysteresis
// is. See queryBackendDecisionAndLog() below. Requires ENABLE_WIFI_LOGGING = true above.
const bool ENABLE_BACKEND_DECISION_VALIDATION = false;  // opt-in -- flip true to collect this
const uint32_t WIFI_CONNECT_TIMEOUT_MS = 20000;  // association + DHCP per attempt

// Render's free tier has no persistent disk -- confirmed on real hardware that its
// local research_log.jsonl gets wiped every time the free instance restarts (idle
// spin-down or a new deploy), which is often. Remote Monitor's "continuous research
// log" needs data that actually survives, so every snapshot also goes straight to a
// free Firebase Realtime Database below, which keeps it indefinitely. Render above is
// untouched and still gets the reading too (farmer-facing session/watering logic
// depends on that path) -- this is purely an additional, more durable copy.
const char* FIREBASE_HOST = "jk-astrasoil-pd-01kv-default-rtdb.asia-southeast1.firebasedatabase.app";
const uint16_t FIREBASE_PORT = 443;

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
// polled from the Render backend over the phone's own internet connection). BLE-only,
// by design, even when ENABLE_WIFI_LOGGING is on below: pump control needs the low-
// latency, no-AP-handshake link BLE gives for free. WiFi (when enabled) only ever makes
// one outbound POST every 5 minutes to log a reading -- it never receives commands, so
// it can't and shouldn't drive the relay.
BLEByteCharacteristic relayCharacteristic("12345678-1234-5678-1234-56781234567f",
                                           BLERead | BLEWrite | BLENotify);

// Crop profile -- WRITABLE from the phone only, at two moments: UP1 (crop confirmed in
// setup) and UP2 (once-a-day reconnect sync). See the CropProfile struct + comment block
// below for the full design. Fixed-length raw byte characteristic (not a float/byte helper
// type) because this carries a whole packed struct, not a single number.
BLECharacteristic cropProfileCharacteristic("12345678-1234-5678-1234-567812345680",
                                             BLERead | BLEWrite, 25 /* sizeof(CropProfile) -- static_assert below verifies this */);
#if defined(ASTRA_ENABLE_WIFI_PROVISIONING) && ASTRA_ENABLE_WIFI_PROVISIONING && (!defined(ASTRA_ENABLE_CREDENTIAL_SYNC) || !ASTRA_ENABLE_CREDENTIAL_SYNC || !defined(ASTRA_DEVICE_ID) || !defined(ASTRA_DEVICE_TOKEN))
#error "Wi-Fi provisioning requires device identity and credential sync"
#endif
#if defined(ASTRA_ENABLE_WIFI_PROVISIONING) && ASTRA_ENABLE_WIFI_PROVISIONING && defined(ASTRA_DEVICE_ID) && defined(ASTRA_DEVICE_TOKEN)
// Arduino library discovery scans sketch includes, not only nested headers.
#include <AES.h>
#include <GCM.h>
#include <SHA256.h>
#include "wifi_ble.h"
#define ASTRA_HAS_WIFI_PROVISIONING 1
#endif

// A small ASTRA "A" with a star on the UNO R4 WiFi's built-in 12x8 matrix.
// This stays visible after boot, making the OTA test easy to identify.
ArduinoLEDMatrix astraMatrix;
const uint32_t ASTRA_LOGO_FRAME[3] = {0x0600F119, 0xA30C3F86, 0x0C60C000};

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
//                                 | DATA        | D5          | needs a 10k ohm pull-up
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
#define PIN_DHT 5
#define PIN_RELAY 4

// Set to true if your relay board is "active LOW" (energizes the relay when the signal
// pin is driven LOW, de-energizes on HIGH) -- this is the common case for cheap 1-channel
// relay modules with an opto-isolator. Set to false for an "active HIGH" board/driver
// transistor. If the pump comes on backwards (off when it should be on, or vice versa),
// flip this one constant -- nothing else needs to change.
const bool RELAY_ACTIVE_LOW = ASTRA_RELAY_ACTIVE_LOW != 0;

bool relayState = false;  // logical state: true = pump ON, false = pump OFF
const unsigned long RELAY_MAX_ON_MS = 30UL * 60UL * 1000UL;  // software runtime cutoff: auto-off
                                                               // after 30 min continuous run,
                                                               // in case the phone's BLE link
                                                               // is lost while the relay is ON
unsigned long relayOnSince = 0;
// Once the runtime limit trips, do not let autonomy or BLE immediately restart
// the pump. The latch is RAM-only and clears on reboot; inspect the installation
// and isolate the pump before restarting. This is not an independent watchdog.
bool relayFailsafeTripped = false;

// decisionReason == nullptr means "don't log this transition to Firebase" -- pass that
// explicitly from the boot-time sync and from the phone-mirrored write (Core_UI.html logs
// that one itself, with the backend watering engine's full reason text attached; logging it
// again here too would just duplicate the same physical event with less context, since the
// board has no idea why the phone asked for it). Pass a real reason string only from a
// decision this board actually made on its own: offline autonomy or the relay failsafe
// below. No default value here on purpose -- Arduino's auto-generated function prototype
// would otherwise repeat the default-argument specifier and fail to compile ("default
// argument given for parameter 2... after a previous specification"), so every call site
// below passes decisionReason explicitly, nullptr included.
void setRelay(bool on, const char* decisionReason) {
  if (on && relayFailsafeTripped) {
    Serial.println("[RELAY] ON refused: runtime failsafe latched until restart");
    if (bleInitialized) relayCharacteristic.writeValue(0);
    return;
  }
  relayState = on;
  bool pinLevel = RELAY_ACTIVE_LOW ? !on : on;
  digitalWrite(PIN_RELAY, pinLevel ? HIGH : LOW);
  if (bleInitialized) relayCharacteristic.writeValue(on ? 1 : 0);
  if (on) {
    relayOnSince = millis();
  } else {
    relayOnSince = 0;
  }
  Serial.print("[RELAY] Pump -> ");
  Serial.println(on ? "ON" : "OFF");

  // The physical actuation above has already happened -- this is purely an additional,
  // best-effort audit-log entry and never gates or delays the real relay write.
  if (decisionReason != nullptr) {
    pushDecisionToFirebase(on, decisionReason);
  }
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
    pushSerialLogToFirebase("[PROFILE] Crop profile unchanged -- skipping flash write", "profile");
  } else {
    EEPROM.put(EEPROM_PROFILE_ADDR, activeProfile);
    Serial.print("[PROFILE] Crop profile saved -- cropId=");
    Serial.print(activeProfile.cropId);
    Serial.print(" moisture[");
    Serial.print(activeProfile.moistureLow, 1);
    Serial.print(",");
    Serial.print(activeProfile.moistureHigh, 1);
    Serial.println("]");

    // Mirror that same line to Firebase (see pushSerialLogToFirebase() further down for
    // why this goes straight to Firebase rather than through the backend/Render).
    String profileLine = "[PROFILE] Crop profile saved -- cropId=" + String(activeProfile.cropId) +
                          " moisture[" + String(activeProfile.moistureLow, 1) + "," +
                          String(activeProfile.moistureHigh, 1) + "]";
    pushSerialLogToFirebase(profileLine, "profile");
  }
}

// The offline brain: runs only while no phone is connected (see loop()). Simple
// on-below-low / off-above-high hysteresis against the crop's own moisture band, so the
// relay doesn't chatter right at the threshold edge.
void applyAutonomousIrrigation() {
  if (!profileValid) return; // no crop synced yet -- do nothing rather than guess
  if (currentVWC <= activeProfile.moistureLow && !relayState && !relayFailsafeTripped) {
    Serial.println("[AUTO] Soil below crop's moisture threshold -- pump ON (offline autonomy)");
    setRelay(true, "Offline autonomy: soil moisture at/below crop's low threshold");
    // Mirrors straight to Firebase too (see pushSerialLogToFirebase() further down) --
    // this is the exact event the "Terminal" tab is meant to surface: a pump decision
    // this board made entirely on its own, with no phone and no backend involved.
    pushSerialLogToFirebase(
      "[AUTO] Soil at " + String(currentVWC, 1) + "% <= threshold " +
      String(activeProfile.moistureLow, 1) + "% -- pump ON (offline autonomy)", "autonomy");
  } else if (currentVWC >= activeProfile.moistureHigh && relayState) {
    Serial.println("[AUTO] Soil at/above crop's moisture threshold -- pump OFF (offline autonomy)");
    setRelay(false, "Offline autonomy: soil moisture at/above crop's high threshold");
    pushSerialLogToFirebase(
      "[AUTO] Soil at " + String(currentVWC, 1) + "% >= threshold " +
      String(activeProfile.moistureHigh, 1) + "% -- pump OFF (offline autonomy)", "autonomy");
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

const int MOISTURE_AIR_RAW = ASTRA_MOISTURE_AIR_RAW;   // 14-bit scale (1018 << 4): dry-air raw ADC baseline
const int MOISTURE_WATER_RAW = ASTRA_MOISTURE_WATER_RAW;  // 14-bit scale (480 << 4): fully-wet raw ADC baseline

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

int lastMoistureADC = 0;
float readRawMoisturePercent() {
  int rawADC = analogRead(PIN_SOIL_MOISTURE);
  lastMoistureADC = rawADC;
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
int lastEcADC = 0;
float readEC(float currentSoilTemp) {
  int rawADC = analogRead(PIN_EC);
  lastEcADC = rawADC;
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
bool firstSnapshotTaken = false;  // forces the very first snapshot to fire immediately at
                                   // boot instead of waiting a full SAMPLE_INTERVAL_MS first
const unsigned long SAMPLE_INTERVAL_MS = 5 * 60 * 1000;  // 5 minutes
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
#ifdef ASTRA_HAS_WIFI_PROVISIONING
  astra_wifi_ble::setupService(sensorService);
#endif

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
// WIFI DATA LOGGING (OPTIONAL) -- push the snapshot straight to the backend
// ============================================================================
// Association and DHCP run independently of sampling. WiFiS3 normally waits
// inside begin(); let the modem associate while loop() services BLE instead.
bool wifiLoggingReady = false;
bool wifiJoining = false;
uint32_t wifiAttemptAt = 0, wifiPollAt = 0, wifiPollDelay = 0;
uint32_t wifiBackoff = 5000;
bool deferredUpload = false;
bool retryFleet = false, retryArchive = false;
uint32_t retryFleetAt = 0;

void releaseWiFiLink() {
  wifiLoggingReady = false;
  wifiJoining = false;
  WiFi.end();  // clear stale WiFiS3 sockets, not the board or the BLE service
  wifiPollAt = millis();
  wifiPollDelay = wifiBackoff;
  Serial.print("[WIFI] Rejoin in seconds: "); Serial.println(wifiBackoff / 1000);
  wifiBackoff = wifiBackoff >= 15000 ? 30000 : wifiBackoff * 2;
}

void serviceWiFi() {
  if (!ENABLE_WIFI_LOGGING) return;
  const uint32_t now = millis();
  if (uint32_t(now - wifiPollAt) < wifiPollDelay) return;
  wifiPollAt = now;
  if (!wifiJoining && !wifiLoggingReady) {
    Serial.println("[WIFI] Starting station; waiting for association and DHCP");
    WiFi.setTimeout(250);
    WiFi.begin(ssid, password); // a timeout here does not cancel association
    wifiAttemptAt = millis();
    wifiJoining = true;
    wifiPollDelay = 1000;
    return;
  }
  const int status = WiFi.status();
  IPAddress ip(0, 0, 0, 0);
  if (status == WL_CONNECTED) ip = WiFi.localIP();
  if (ip[0] != 0 && ip[0] < 224 && ip[0] != 127 && !(ip[0] == 169 && ip[1] == 254)) {
    if (!wifiLoggingReady) {
      Serial.print("[WIFI] Connected. IP: "); Serial.println(ip);
      // Failed destinations get a fresh report immediately after rejoin,
      // rather than waiting another minute or until the next 5-minute sample.
      if (retryFleet || retryArchive) retryFleetAt = millis() - 60000UL;
    }
    wifiLoggingReady = true;
    wifiJoining = false;
    if (!retryFleet && !retryArchive) wifiBackoff = 5000;
    wifiPollDelay = 5000;
    return;
  }
  if (wifiLoggingReady || uint32_t(now - wifiAttemptAt) >= WIFI_CONNECT_TIMEOUT_MS) {
    Serial.print(status == WL_CONNECTED ? "[WIFI] No usable DHCP lease. Status: " : "[WIFI] Station unavailable. Status: ");
    Serial.println(status);
#if defined(ASTRA_DEVICE_ID) && defined(ASTRA_DEVICE_TOKEN)
    if (wifiLoggingReady && !retryFleet && !retryArchive) {
      retryFleet = true;
      retryArchive = true;
      retryFleetAt = now;
    }
#endif
    releaseWiFiLink();
  }
}

// Retry affected destinations with a fresh reading and bounded backoff. A Firebase
// POST without a response may already have appended a row; never repeat it.
bool reportRetryDue(uint32_t now) {
  return wifiLoggingReady && (retryFleet || retryArchive) && uint32_t(now - retryFleetAt) >= 60000;
}

void finishReport(bool retrying, bool fleetReached, bool archiveReached, bool archiveStarted) {
  // Recompute only the attempted destinations; a skipped one is passed as
  // reached. Never retry an archive POST that might already have been sent.
  retryFleet = retryArchive = false;
#if defined(ASTRA_DEVICE_ID) && defined(ASTRA_DEVICE_TOKEN)
  retryFleet = !fleetReached;
#endif
  retryArchive = !archiveStarted && !archiveReached;
  if (retrying && !fleetReached && !archiveReached) {
    Serial.println("[WIFI] Both HTTPS paths still unavailable; restarting station");
    retryFleetAt = millis();
    releaseWiFiLink(); // keep retry flags; reconnect triggers a fresh report
    return;
  }
  if (retryFleet || retryArchive) {
    retryFleetAt = millis();
    Serial.print("[WIFI] Retry in 60s when idle:");
    if (retryFleet) Serial.print(" fleet");
    if (retryArchive) Serial.print(" Firebase");
    Serial.println("");
  } else {
    wifiBackoff = 5000;
  }
}

// NOTE (verify on real hardware before relying on this at the exhibition): WiFiSSLClient
// on the UNO R4's WiFiS3 core should validate Render's certificate against its bundled
// root CA store, but this hasn't been run against real hardware here -- the very first
// thing to test after flashing is whether client.connect() below actually succeeds.
// Enrolled boards use the isolated fleet endpoint, never the shared analysis session.
// Diagnostic updates affect reporting only, not sampling or relay behaviour.
#if defined(ASTRA_DEVICE_ID) != defined(ASTRA_DEVICE_TOKEN)
#error "Core enrollment needs both ASTRA_DEVICE_ID and ASTRA_DEVICE_TOKEN"
#endif
#ifdef ASTRA_FIREBASE_PING_HOST
#if !defined(ASTRA_DEVICE_ID) || !defined(ASTRA_DEVICE_TOKEN)
#error "Firebase ping requires a unique device ID and enrollment token"
#endif
#endif
#if defined(ASTRA_DEVICE_ID) && defined(ASTRA_DEVICE_TOKEN)
#define ASTRA_FLEET_NODE
static_assert(sizeof(ASTRA_DEVICE_TOKEN) == 44, "Use the original 43-character enrollment token, not a database hash or placeholder");
#define ASTRA_LOG_ID ASTRA_DEVICE_ID
#ifndef ASTRA_FIRMWARE_VERSION
#define ASTRA_FIRMWARE_VERSION "4.0.1"
#endif
#if defined(ASTRA_ENABLE_CREDENTIAL_SYNC) && ASTRA_ENABLE_CREDENTIAL_SYNC
// Without provisioning this sends initial compiled settings. With provisioning,
// it retries the persisted revision until acknowledged. Never log secrets.
bool initialCredentialsSynced = false;
// Sync has its own retry clock; a successful sensor report must not clear it.
uint32_t credentialSyncLastAttempt = 0;
bool credentialSyncAttempted = false;
void syncInitialCredentials() {
  if (initialCredentialsSynced || !wifiLoggingReady) return;
  credentialSyncAttempted = true;
  credentialSyncLastAttempt = millis();
  StaticJsonDocument<256> request;
  request["device"] = ASTRA_DEVICE_ID;
#ifdef ASTRA_HAS_WIFI_PROVISIONING
  const uint32_t activeRevision = astra_wifi_ble::revision();
#else
  const uint32_t activeRevision = 1;
#endif
  request["revision"] = activeRevision;
  request["ssid"] = ssid;
  request["password"] = password;
  String body;
  if (serializeJson(request, body) == 0) return;
  WiFiSSLClient client;
  client.setTimeout(1500);
  if (!client.connect(BACKEND_HOST, BACKEND_PORT)) {
    body = "";
    Serial.println("[FLEET] Wi-Fi sync connection failed; retrying when idle.");
    return;
  }
  client.println("POST /api/fleet/credentials HTTP/1.0");
  client.print("Host: "); client.println(BACKEND_HOST);
  client.println("Content-Type: application/json");
  client.print("X-Device-Token: "); client.println(ASTRA_DEVICE_TOKEN);
  client.print("Content-Length: "); client.println(body.length());
  client.println("Connection: close"); client.println(); client.print(body);
  body = ""; request.clear();
  // Render may respond after the former five-second limit. Use one bounded
  // budget for the status, headers and revision acknowledgement.
  const unsigned long SYNC_RESPONSE_TIMEOUT_MS = 20000UL;
  const unsigned long start = millis();
  while (client.connected() && !client.available() && uint32_t(millis()-start) < SYNC_RESPONSE_TIMEOUT_MS) delay(10);
  String line = client.available() ? client.readStringUntil('\n') : "";
  const bool ok = line.indexOf(" 200 ") >= 0;
  const String syncStatus = line;
  // HTTP headers and a small bounded JSON acknowledgment; no response bytes are logged.
  bool headersDone = false;
  while ((client.connected() || client.available()) && uint32_t(millis()-start) < SYNC_RESPONSE_TIMEOUT_MS) {
    if (!client.available()) { delay(10); continue; }
    line = client.readStringUntil('\n');
    if (line == "\r" || line.length() == 0) { headersDone = true; break; }
    if (line.length() > 512) break;
  }
  String reply;
  while (headersDone && uint32_t(millis()-start) < SYNC_RESPONSE_TIMEOUT_MS && reply.length() < 128) {
    if (client.available()) reply += (char)client.read();
    else if (!client.connected()) break;
    else delay(10);
  }
  client.stop();
  StaticJsonDocument<128> ack;
  if (ok && !deserializeJson(ack, reply) && ack["revision"].is<unsigned long>() && ack["revision"].as<unsigned long>() == activeRevision) {
    initialCredentialsSynced = true;
    Serial.println("[FLEET] Initial Wi-Fi settings synced; reporting OTA readiness.");
    // Publish the changed capability without waiting for the five-minute sample.
    retryFleet = true;
    retryFleetAt = millis() - 60000UL;
  } else {
    Serial.print("[FLEET] Wi-Fi sync not acknowledged; HTTP ");
    if (ok) Serial.println("200, invalid revision acknowledgement");
    else if (syncStatus.startsWith("HTTP/")) Serial.println(syncStatus);
    else Serial.println("no response");
    Serial.println("[FLEET] Wi-Fi sync will retry when idle.");
  }
}
#endif
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
// Only the configured Core host may deliver a server-verified, device-specific
// .ota file. Do not accept URLs from manifests, or update during irrigation.
#include <OTAUpdate.h>
void reportVerifiedTransfer();
String pendingTicket;
OTAUpdate updater;
char otaModem[12] = {};
const char *otaFailure = nullptr, *otaPhase = "preflight";
int otaNative = 0, otaExpected = 0, otaBytes = 0;
uint32_t otaStarted, otaLastByte, otaLastPoll, otaElapsed;
bool otaActive = false, otaBusy = false, otaLocked = false;
const uint32_t OTA_STALL_MS = 30000, OTA_TOTAL_MS = 120000;

// WiFiS3 OTAUpdate::setCACert sends strlen bytes, but bridge firmware 0.6.0
// stores those bytes in a vector and treats the data as a C string. Send the
// trailing NUL too, using the same modem command and response handling. This
// keeps the configured CA validation; it does not disable TLS verification.
int setTerminatedOtaCA(const char *pem) {
  if (!pem) return -25;
  const size_t n = strlen(pem);
  if (!n || n > 8191) return -25;
  std::string response;
  modem.write_nowait(std::string(PROMPT(_OTA_SETCAROOT)), response,
                     "%s%d\r\n", CMD_WRITE(_OTA_SETCAROOT), (int)(n + 1));
  return modem.passthrough((const uint8_t *)pem, n + 1) ? 0 : -26;
}

// The bridge defaults formatOnFail to true for OTA.begin(path), which can
// format SPIFFS if mounting fails. Explicitly refuse formatting: a storage
// problem must fail the update rather than erase unrelated bridge data.
int beginOtaWithoutFormatting(const char *path) {
  if (!path || !path[0]) return -25;
  std::string response;
  if (modem.write(std::string(PROMPT(_OTA_BEGIN)), response,
                  "%s%s,0\r\n", CMD_WRITE(_OTA_BEGIN), path))
    return atoi(response.c_str());
  return -26;
}

void recordOtaFailure(const char *stage, int result) {
  otaActive = false;
  otaFailure = stage;
  otaNative = result;
  otaElapsed = millis() - otaStarted;
  // Report the failure on the next idle loop rather than waiting five minutes.
  // This is best effort: a reset or unavailable network can still prevent it.
  retryFleet = true;
  retryFleetAt = millis() - 60000UL;
  Serial.print("[OTA] "); Serial.print(stage);
  Serial.print(" result="); Serial.print(result);
  Serial.print(" elapsed_ms="); Serial.println(otaElapsed);
}

bool otaNotIdle(bool phoneConnected) {
  return relayState || phoneConnected || (bleInitialized && BLE.central());
}

void applyPendingRelease(bool phoneConnected) {
  if (!pendingTicket.length() || otaActive) return;
  String ticket = pendingTicket;
  pendingTicket = "";
  otaStarted = millis();
  Serial.println("[OTA] Offer received; starting preflight");
  otaPhase = "preflight";
  otaBytes = 0;
  otaBusy = false;
  if (otaNotIdle(phoneConnected)) return recordOtaFailure("OTA_NOT_IDLE", 0);
  if (otaLocked) return recordOtaFailure("OTA_RESTART_REQUIRED", 0);
  if (ticket.length() != 64) return recordOtaFailure("OTA_INIT_FAILED", 0);
  for (size_t i = 0; i < ticket.length(); ++i) {
    if (!isxdigit(ticket[i])) return recordOtaFailure("OTA_INIT_FAILED", 0);
  }
  // Only accept a length from the authenticated offer. The server checks
  // the same immutable package digest again before releasing any bytes.
  if (otaExpected <= 20 || otaExpected > 8388608) return recordOtaFailure("OTA_SIZE_INVALID", 0);
  int majorVer, minorVer, patchVer;
  char extra;
  if (strspn(otaModem, "0123456789.") != strlen(otaModem) || !strcmp(otaModem, "99.99.99") || sscanf(otaModem, "%3d.%3d.%3d%c", &majorVer, &minorVer, &patchVer, &extra) != 3)
    return recordOtaFailure("OTA_MODEM_UNKNOWN", 0);
  if (majorVer == 0 && minorVer < 5) return recordOtaFailure("OTA_MODEM_UNSUPPORTED", 0);
  Serial.println("[OTA] Preflight: DNS");
  IPAddress address(0, 0, 0, 0);
  if (WiFi.hostByName(BACKEND_HOST, address) != 1 || !address[0] || address[0] >= 224)
    return recordOtaFailure("OTA_DNS_FAILED", 0);
  // WiFiS3 formats this complete command into a fixed MAX_BUFF_SIZE buffer.
  // Check the exact wire command including prefix, comma, CRLF and terminator;
  // vsnprintf silently truncates it otherwise, causing a 60s modem timeout.
  String url = String("https://") + BACKEND_HOST + "/r/" + ticket;
  const char *otaPath = "/u";
  if (strlen(CMD_WRITE(_OTA_DOWNLOAD_START)) + url.length() + 1 + strlen(otaPath) + 2 >= MAX_BUFF_SIZE)
    return recordOtaFailure("OTA_URL_TOO_LONG", 0);
  Serial.println("[OTA] Preflight: initialize storage");
  int result = beginOtaWithoutFormatting(otaPath);
  if (result != OTAUpdate::OTA_ERROR_NONE) return recordOtaFailure("OTA_INIT_FAILED", result);
  Serial.println("[OTA] Preflight: send trusted CA");
  result = setTerminatedOtaCA(ASTRA_ROOT_CA);
  if (result != OTAUpdate::OTA_ERROR_NONE) return recordOtaFailure("OTA_CA_FAILED", result);
  if (otaNotIdle(false)) return recordOtaFailure("OTA_NOT_IDLE", 0);
  otaPhase = "start";
  // The bridge offers no safe per-transfer cancellation. Never overlap a
  // second transfer with a possibly live task, or reset the shared BLE radio.
  otaLocked = true;
  Serial.println("[OTA] Starting download");
  result = updater.startDownload(url.c_str(), otaPath);
  Serial.print("[OTA] Download start result="); Serial.println(result);
  if (result <= 0) return recordOtaFailure("OTA_DOWNLOAD_FAILED", result);
  if (result != otaExpected) return recordOtaFailure("OTA_SIZE_INVALID", result);
  otaPhase = "progress";
  otaLastByte = otaLastPoll = millis();
  otaActive = true;
}

// No wait loops. The normal loop still services BLE, local control and
// the relay failsafe. Individual WiFiS3 modem calls can themselves block.
void serviceOta(bool phoneConnected) {
  if (!otaActive) return;
  otaBusy |= relayState || phoneConnected;
  uint32_t now = millis();
  if (now - otaStarted >= OTA_TOTAL_MS || now - otaLastByte >= OTA_STALL_MS)
    return recordOtaFailure("OTA_DOWNLOAD_TIMEOUT", 0);
  if (now - otaLastPoll < 500) return;
  otaLastPoll = now;
  int progress = updater.downloadProgress();
  now = millis();
  if (progress < 0) return recordOtaFailure("OTA_DOWNLOAD_FAILED", progress);
  if (now - otaStarted >= OTA_TOTAL_MS || now - otaLastByte >= OTA_STALL_MS)
    return recordOtaFailure("OTA_DOWNLOAD_TIMEOUT", 0);
  if (progress < otaBytes || progress > otaExpected) return recordOtaFailure("OTA_SIZE_INVALID", progress);
  if (progress == otaBytes) return;
  otaBytes = progress;
  otaLastByte = now;
  Serial.print("[OTA] bytes "); Serial.print(progress); Serial.print("/"); Serial.println(otaExpected);
  if (progress != otaExpected) return;
  otaActive = false;
  otaElapsed = now - otaStarted;
  if (otaBusy || otaNotIdle(phoneConnected)) return recordOtaFailure("OTA_NOT_IDLE", 0);
  otaPhase = "verify";
  Serial.println("[OTA] Download complete; verifying package");
  int result = updater.verify();
  if (result != OTAUpdate::OTA_ERROR_NONE) return recordOtaFailure("OTA_VERIFY_FAILED", result);
  if (otaNotIdle(false)) return recordOtaFailure("OTA_NOT_IDLE", 0);
  otaPhase = "install";
  reportVerifiedTransfer();
  if (bleInitialized) BLE.poll();
  if (otaNotIdle(false)) return recordOtaFailure("OTA_NOT_IDLE", 0);
  Serial.println("[OTA] Verified; requesting installation");
  result = updater.update("/u");
  if (result != OTAUpdate::OTA_ERROR_NONE) recordOtaFailure("OTA_INSTALL_FAILED", result);
}

#endif
bool extendedDiagnostics = false;
String lastFleetOffer;
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
void addOtaTelemetry(JsonDocument &doc, bool verified) {
  doc["ota_modem"] = otaModem;
  if (otaFailure) {
    doc["failed"] = true;
    doc["ota_error"] = otaFailure;
    doc["ota_native"] = otaNative;
  }
  if (verified || otaFailure) {
    doc["ota_phase"] = otaPhase;
    doc["ota_bytes"] = otaBytes;
    doc["ota_ms"] = otaElapsed;
  }
}

// Best effort only, after the download socket has closed. The receipt
// cannot complete a job; only a subsequent matching firmware report can.
void reportVerifiedTransfer() {
  StaticJsonDocument<512> doc;
  doc["device"] = ASTRA_DEVICE_ID;
  doc["firmware"] = ASTRA_FIRMWARE_VERSION;
  doc["mode"] = "OTA receipt";
  doc["ack"] = lastFleetOffer;
  doc["ota_verified"] = true;
  addOtaTelemetry(doc, true);
  if (doc.overflowed()) return;
  WiFiSSLClient receipt;
  if (!receipt.connect(BACKEND_HOST, BACKEND_PORT)) return;
#ifdef ASTRA_FIREBASE_PING_HOST
  receipt.println("POST /api/fleet/ota HTTP/1.0");
#else
  receipt.println("POST /api/fleet/check-in HTTP/1.0");
#endif
  receipt.print("Host: "); receipt.println(BACKEND_HOST);
  receipt.print("X-Device-Token: "); receipt.println(ASTRA_DEVICE_TOKEN);
  receipt.println("Content-Type: application/json");
  receipt.print("Content-Length: "); receipt.println(measureJson(doc));
  receipt.println("Connection: close"); receipt.println();
  String body;
  serializeJson(doc, body);
  receipt.print(body);
  receipt.stop();
}
#endif

void readFleetOffer(WiFiSSLClient &client) {
  client.setTimeout(1500);
  const unsigned long started = millis();
  while (millis() - started < 3000) {
    String header = client.readStringUntil('\n');
    if (header.length() == 0) return;
    if (header == "\r") break;
  }
  StaticJsonDocument<1024> offer;
  if (deserializeJson(offer, client)) return;
  const char *id = offer["id"] | "";
  if (!*id) return;
  const char *kind = offer["kind"] | "";
  const char *target = offer["target"] | "";
  if (strcmp(kind, "Diagnostics") == 0) {
    if (strcmp(target, "Standard") && strcmp(target, "Extended")) return;
    extendedDiagnostics = strcmp(target, "Extended") == 0;
    Serial.print("[FLEET] Diagnostics: "); Serial.println(target);
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
  } else if (strcmp(kind, "OTA") == 0) {
    pendingTicket = offer["ticket"] | "";
    otaExpected = offer["size"] | 0;
    otaFailure = nullptr;
#endif
  } else if (strcmp(kind, "Firmware") == 0) {
    // No arbitrary remote flash. A technician verifies and installs the release via USB.
    Serial.print("[FLEET] Firmware available: "); Serial.println(target);
    Serial.print("[FLEET] URL: "); Serial.println(offer["url"] | "");
    Serial.print("[FLEET] SHA256: "); Serial.println(offer["digest"] | "");
  } else return;
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
  if (strcmp(kind, "OTA")) otaFailure = nullptr;
#endif
  lastFleetOffer = id;
}
#else
#define ASTRA_LOG_ID "ASTRA-UNO-R4-01"
#endif

// Probe only after connect failed. DNS success here does not prove the
// original lookup succeeded, nor distinguish TCP from TLS failure.
void diagnoseHttps(const char *host, bool busy) {
  Serial.print("[WIFI] HTTPS connect failed before POST: "); Serial.println(host);
  if (busy || WiFi.status() != WL_CONNECTED) return;
  IPAddress resolved(0, 0, 0, 0);
  if (WiFi.hostByName(host, resolved) != 1 || !resolved[0] || resolved[0] >= 224) {
    Serial.println("[WIFI] DNS probe failed; check router DNS and internet access");
  } else {
    Serial.println("[WIFI] DNS probe OK; TCP/TLS connection not established");
  }
}

bool pushReadingOverWiFi(const SoilReading &reading, bool phoneConnected, bool soilOK, bool airOK, bool humidityOK, bool luxOK) {
  if (!wifiLoggingReady || WiFi.status() != WL_CONNECTED) return false;

  StaticJsonDocument<1536> doc;
#ifdef ASTRA_FLEET_NODE
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
#ifdef ASTRA_HAS_WIFI_PROVISIONING
  // Never request an OTA offer before the latest local Wi-Fi revision is
  // acknowledged; otherwise a pre-change queued image could be installed.
  doc["ota"] = initialCredentialsSynced;
#else
  doc["ota"] = true;
#endif
  const char *bridge = WiFi.firmwareVersion();
  snprintf(otaModem, sizeof(otaModem), "%s", bridge ? bridge : "");
  addOtaTelemetry(doc, false);
#endif
  doc["device"] = ASTRA_DEVICE_ID;
  doc["firmware"] = ASTRA_FIRMWARE_VERSION;
  doc["mode"] = phoneConnected ? "BLE connected" : (profileValid ? "Autonomous" : "Unconfigured");
  doc["rssi"] = WiFi.RSSI();
  doc["uptime_s"] = millis() / 1000UL;
  doc["profile"] = profileValid;
  doc["relay"] = relayState;
  doc["soil_ok"] = soilOK;
  doc["air_ok"] = airOK;
  doc["humidity_ok"] = humidityOK;
  doc["light_ok"] = luxOK;
  doc["ble_ready"] = bleInitialized;
  doc["ble_connected"] = phoneConnected;
  doc["adc_dry"] = MOISTURE_AIR_RAW;
  doc["adc_wet"] = MOISTURE_WATER_RAW;
  doc["adc_raw"] = lastMoistureADC;
  doc["ec_adc"] = lastEcADC;
  doc["ec_v"] = lastEcADC * (ADC_REF_VOLTAGE / ADC_MAX_VALUE);
  doc["snapshot_ms"] = SAMPLE_INTERVAL_MS;
  doc["ble_ms"] = LIVE_PUSH_INTERVAL_MS;
  doc["relay_limit_s"] = RELAY_MAX_ON_MS / 1000UL;
  doc["relay_elapsed_s"] = relayState ? (millis() - relayOnSince) / 1000UL : 0;
  doc["buffer_max"] = MAX_BUFFER_SIZE;
  if (profileValid) {
    doc["crop_id"] = activeProfile.cropId;
    doc["vwc_low"] = activeProfile.moistureLow;
    doc["vwc_high"] = activeProfile.moistureHigh;
    doc["ec_limit"] = activeProfile.ecThreshold;
    doc["temp_low"] = activeProfile.tempLow;
    doc["temp_high"] = activeProfile.tempHigh;
  }
  doc["diagnostics"] = extendedDiagnostics ? "Extended" : "Standard";
  if (extendedDiagnostics) doc["buffer"] = bufferCount;
  if (lastFleetOffer.length()) doc["ack"] = lastFleetOffer;
#endif
  doc["moisture_pct"] = serialized(String(reading.vwc_percent, 2));
  doc["soil_temp_c"] = serialized(String(reading.soil_temp_c, 2));
  doc["air_temp_c"] = serialized(String(reading.air_temp_c, 2));
  doc["humidity_pct"] = serialized(String(reading.humidity_percent, 2));
  doc["ec_uscm"] = serialized(String(reading.ec_uscm, 1));
  doc["light_lux"] = serialized(String(reading.light_lux, 0));
  String body;
  serializeJson(doc, body);

#ifdef ASTRA_FIREBASE_PING_HOST
  const char *pingHost = ASTRA_FIREBASE_PING_HOST;
#else
  const char *pingHost = BACKEND_HOST;
#endif
  WiFiSSLClient client;
  if (!client.connect(pingHost, 443)) {
    diagnoseHttps(pingHost, relayState || phoneConnected);
    Serial.print("(WiFi.status()=");
    Serial.print(WiFi.status());
    Serial.print(" RSSI=");
    Serial.print(WiFi.RSSI());
    Serial.println("dBm)");
    return false;
  }

#ifdef ASTRA_FLEET_NODE
#ifdef ASTRA_FIREBASE_PING_HOST
  client.println("POST /astraPing HTTP/1.1");
#else
  client.println("POST /api/fleet/check-in HTTP/1.0");
#endif
  client.print("X-Device-Token: ");
  client.println(ASTRA_DEVICE_TOKEN);
#else
  client.println("POST /api/sensor-reading HTTP/1.1");
#endif
  client.print("Host: ");
  client.println(pingHost);
  client.println("Content-Type: application/json");
  client.print("Content-Length: ");
  client.println(body.length());
  client.println("Connection: close");
  client.println();
  client.print(body);

  // A managed node also receives its pending manifest on this connection.
  // Slow server-side checks can take longer than the previous five seconds.
  // Preserve relay command handling and the pump timeout during the longer wait.
  const uint32_t FLEET_RESPONSE_TIMEOUT_MS = 60000UL;
  const uint32_t waitStart = millis();
  bool fleetWaitFailsafe = false;
  while (client.connected() && !client.available() && uint32_t(millis() - waitStart) < FLEET_RESPONSE_TIMEOUT_MS) {
    if (bleInitialized) BLE.poll();
    if (bleInitialized && relayCharacteristic.written()) {
      bool wantOn = relayCharacteristic.value() != 0;
      if (wantOn != relayState) setRelay(wantOn, nullptr);
    }
    if (relayState && uint32_t(millis() - relayOnSince) >= RELAY_MAX_ON_MS) {
      Serial.println("[RELAY] WARN: max continuous runtime exceeded -- forcing OFF (failsafe)");
      relayFailsafeTripped = true;
      setRelay(false, nullptr);  // don't start another TLS connection during this request
      fleetWaitFailsafe = true;
    }
    delay(10);
  }
  const bool fleetWaitTimedOut = uint32_t(millis() - waitStart) >= FLEET_RESPONSE_TIMEOUT_MS;
  String statusLine = client.available() ? client.readStringUntil('\n') : "(no response)";
#if defined(ASTRA_FLEET_NODE) && !defined(ASTRA_FIREBASE_PING_HOST)
  if (statusLine.indexOf(" 200 ") >= 0) readFleetOffer(client);
#endif
  client.stop();
  if (fleetWaitFailsafe) pushDecisionToFirebase(false, "Software runtime failsafe: max continuous runtime exceeded");

#ifdef ASTRA_FIREBASE_PING_HOST
  Serial.print("[FIREBASE] Fleet ping -> ");
#else
  Serial.print("[WIFI] Snapshot response -> ");
#endif
  Serial.println(statusLine);
  const bool responseReceived = statusLine.indexOf(" 200 ") >= 0;
#ifdef ASTRA_FLEET_NODE
  if (statusLine.indexOf(" 403 ") >= 0) Serial.println("[FLEET] Rejected. Compare this sketch's header using Admin > Devices > Check setup.");
  if (statusLine.indexOf(" 400 ") >= 0) Serial.println("[FLEET] Check-in data rejected. Check report format and sensor ranges.");
  if (statusLine == "(no response)") {
    if (fleetWaitTimedOut)
      Serial.println("[FLEET] No response within 60s. Check backend availability and logs; this does not prove token rejection.");
    else
      Serial.println("[FLEET] Connection closed before a response. Check backend availability and logs; this does not prove token rejection.");
  }
#endif
#if defined(ASTRA_FIREBASE_PING_HOST) && defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
  // Separate command-only poll. A Core outage cannot lose the Firebase snapshot.
  if (relayState || phoneConnected || (bleInitialized && BLE.central())) return responseReceived;
  doc.clear();
  doc["device"] = ASTRA_DEVICE_ID;
  doc["firmware"] = ASTRA_FIRMWARE_VERSION;
  doc["mode"] = "OTA poll";
#ifdef ASTRA_HAS_WIFI_PROVISIONING
  // Never request an OTA offer before the latest local Wi-Fi revision is
  // acknowledged; otherwise a pre-change queued image could be installed.
  doc["ota"] = initialCredentialsSynced;
#else
  doc["ota"] = true;
#endif
  doc["relay"] = false;
  doc["ble_connected"] = false;
  if (lastFleetOffer.length()) doc["ack"] = lastFleetOffer;
  addOtaTelemetry(doc, false);
  body = "";
  serializeJson(doc, body);
  if (!client.connect(BACKEND_HOST, BACKEND_PORT)) {
    // A successful Firebase ping is not a successful Core OTA poll. Keep
    // retryFleet set so pending OTA failure details aren't silently dropped.
    Serial.println("[OTA] Core poll connect failed; retry when idle");
    return false;
  }
  client.println("POST /api/fleet/ota HTTP/1.0");
  client.print("Host: "); client.println(BACKEND_HOST);
  client.print("X-Device-Token: "); client.println(ASTRA_DEVICE_TOKEN);
  client.println("Content-Type: application/json");
  client.print("Content-Length: "); client.println(body.length());
  client.println("Connection: close");
  client.println();
  client.print(body);
  client.setTimeout(5000);
  statusLine = client.readStringUntil('\n');
  Serial.print("[OTA] Poll: "); Serial.println(statusLine);
  if (statusLine.indexOf(" 200 ") >= 0) readFleetOffer(client);
  client.stop();
  if (!statusLine.startsWith("HTTP/")) return false;
#endif
  return responseReceived;
}

// ============================================================================
// FIREBASE RESEARCH LOG PUSH (OPTIONAL, ADDITIONAL -- see FIREBASE_HOST above)
// ============================================================================
// Firebase generates a unique key per POST. Only pre-POST failures may
// schedule a fresh recovery sample, never a missing or rejected response.
bool pushReadingToFirebase(const SoilReading &reading, bool phoneConnected, bool &started) {
  started = false;
  if (!wifiLoggingReady || WiFi.status() != WL_CONNECTED) return false;

  StaticJsonDocument<384> doc;
  doc["node_id"] = ASTRA_LOG_ID;
  doc["moisture_pct"] = serialized(String(reading.vwc_percent, 2));
  doc["soil_temp_c"] = serialized(String(reading.soil_temp_c, 2));
  doc["air_temp_c"] = serialized(String(reading.air_temp_c, 2));
  doc["humidity_pct"] = serialized(String(reading.humidity_percent, 2));
  doc["ec_uscm"] = serialized(String(reading.ec_uscm, 1));
  doc["light_lux"] = serialized(String(reading.light_lux, 0));
  // Ask Firebase to fill in its own server-side clock (epoch milliseconds) rather
  // than trusting this board's -- there's no RTC/NTP sync here, which is why the
  // BLE snapshot JSON's own timestamp_unix prints as 4294967295 (uninitialized).
  JsonObject sv = doc.createNestedObject("timestamp");
  sv[".sv"] = "timestamp";

  String body;
  serializeJson(doc, body);

  WiFiSSLClient client;
  if (!client.connect(FIREBASE_HOST, FIREBASE_PORT)) {
    diagnoseHttps(FIREBASE_HOST, relayState || phoneConnected);
    return false;
  }

  started = true;
  client.println("POST /readings.json HTTP/1.1");
  client.print("Host: ");
  client.println(FIREBASE_HOST);
  client.println("Content-Type: application/json");
  client.print("Content-Length: ");
  client.println(body.length());
  client.println("Connection: close");
  client.println();
  client.print(body);

  unsigned long waitStart = millis();
  while (client.connected() && !client.available() && (millis() - waitStart) < 5000) {
    delay(10);
  }
  String statusLine = client.available() ? client.readStringUntil('\n') : "(no response)";
  client.stop();

  Serial.print("[FIREBASE] Snapshot response -> ");
  Serial.println(statusLine);
  return statusLine.startsWith("HTTP/");
}

// ============================================================================
// DECISION LOG PUSH (OPTIONAL, ADDITIONAL -- same Firebase project as the research log
// above, different path: /decisions.json instead of /readings.json)
// ============================================================================
// Captures every decision THIS BOARD makes entirely on its own, with no phone involved:
// offline autonomy (applyAutonomousIrrigation() above) and the relay failsafe -- see the
// decisionReason comment on setRelay() for why the phone-mirrored write is deliberately
// NOT logged here (Core_UI.html logs that event itself, with the backend watering engine's
// actual reason text attached, which this board has no way to know). Same best-effort
// contract as the research-log push above: never retries, never blocks longer than a few
// seconds, a bad network just means this one decision's log entry is skipped -- the relay
// itself has already physically acted by the time this runs (see setRelay()).
void pushDecisionToFirebase(bool pumpOn, const char* reason) {
#if defined(ASTRA_FLEET_NODE) && defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
  if (otaActive) return;
#endif
  if (!wifiLoggingReady || WiFi.status() != WL_CONNECTED) return;

  StaticJsonDocument<256> doc;
  doc["node_id"] = ASTRA_LOG_ID;
  doc["source"] = "firmware";
  doc["action"] = pumpOn ? "pump_on" : "pump_off";
  doc["reason"] = reason;
  doc["moisture_pct"] = serialized(String(currentVWC, 2));
  if (profileValid) {
    doc["crop_id"] = activeProfile.cropId;
    // The actual numbers applyAutonomousIrrigation() just compared against -- included so
    // a validation dashboard can check the math itself (e.g. "was moisture_pct really <=
    // moisture_threshold_low when this logged a pump_on") instead of trusting the reason
    // string alone.
    doc["moisture_threshold_low"] = serialized(String(activeProfile.moistureLow, 2));
    doc["moisture_threshold_high"] = serialized(String(activeProfile.moistureHigh, 2));
  }
  // Same Firebase-server-clock trick as the research log push -- this board has no
  // RTC/NTP sync of its own (see pushReadingToFirebase() above).
  JsonObject sv = doc.createNestedObject("timestamp");
  sv[".sv"] = "timestamp";

  String body;
  serializeJson(doc, body);

  WiFiSSLClient client;
  if (!client.connect(FIREBASE_HOST, FIREBASE_PORT)) {
    Serial.println("[FIREBASE] WARN: could not reach Firebase over HTTPS -- skipping this decision log entry.");
    return;
  }

  client.println("POST /decisions.json HTTP/1.1");
  client.print("Host: ");
  client.println(FIREBASE_HOST);
  client.println("Content-Type: application/json");
  client.print("Content-Length: ");
  client.println(body.length());
  client.println("Connection: close");
  client.println();
  client.print(body);

  unsigned long waitStart = millis();
  while (client.connected() && !client.available() && (millis() - waitStart) < 5000) {
    delay(10);
  }
  String statusLine = client.available() ? client.readStringUntil('\n') : "(no response)";
  client.stop();

  Serial.print("[FIREBASE] Decision logged -> ");
  Serial.println(statusLine);
}

// ============================================================================
// SERIAL LOG MIRROR (OPTIONAL, ADDITIONAL -- same Firebase project, new path:
// /serial_log.json)
// ============================================================================
// Mirrors specific lines this board already prints to Serial straight to Firebase,
// as its own text entry -- a literal terminal transcript, not a restructured decision
// record (that's what pushDecisionToFirebase() above is for). Exists specifically
// because BOTH decision-logging paths already in this file (queryBackendDecisionAndLog()
// above, and the backend's own engine-side Firebase push) still depend on this board
// reaching Render over the internet at least periodically -- if it never does, neither
// of those ever fires. This path goes straight to Firebase and never touches Render at
// all, so it works even on a board that has NEVER once reached the backend, as long as
// it can reach Firebase -- which, unlike Render's free tier, never cold-starts or sleeps.
// Fired from exactly two places (see call sites): a crop-profile sync
// (saveCropProfileIfChanged()) and an offline-autonomy pump decision
// (applyAutonomousIrrigation()) -- the two events the user asked to see in a live
// terminal view. Same best-effort contract as every other push in this file: never
// retries, never blocks more than a few seconds, a bad network just means this one
// line is skipped -- whatever action it describes has already happened by the time
// this runs.
void pushSerialLogToFirebase(const String &line, const char* tag) {
#if defined(ASTRA_FLEET_NODE) && defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
  if (otaActive) return;
#endif
  if (!wifiLoggingReady || WiFi.status() != WL_CONNECTED) return;

  StaticJsonDocument<384> doc;
  doc["node_id"] = ASTRA_LOG_ID;
  doc["tag"] = tag;  // "profile" (crop-profile sync) or "autonomy" (offline-autonomy decision)
  doc["line"] = line;
  JsonObject sv = doc.createNestedObject("timestamp");
  sv[".sv"] = "timestamp";

  String body;
  serializeJson(doc, body);

  WiFiSSLClient client;
  if (!client.connect(FIREBASE_HOST, FIREBASE_PORT)) {
    Serial.println("[FIREBASE] WARN: could not reach Firebase over HTTPS -- skipping this serial log line.");
    return;
  }

  client.println("POST /serial_log.json HTTP/1.1");
  client.print("Host: ");
  client.println(FIREBASE_HOST);
  client.println("Content-Type: application/json");
  client.print("Content-Length: ");
  client.println(body.length());
  client.println("Connection: close");
  client.println();
  client.print(body);

  unsigned long waitStart = millis();
  while (client.connected() && !client.available() && (millis() - waitStart) < 5000) {
    delay(10);
  }
  client.stop();
}

// ============================================================================
// BACKEND DECISION VALIDATION (OPTIONAL -- see ENABLE_BACKEND_DECISION_VALIDATION above)
// ============================================================================
// Asks the REAL backend watering engine what it would decide for this exact reading --
// not this board's own local hysteresis, the actual WateringDecisionEngine Core_UI.html
// drives -- with no phone anywhere nearby, then logs that answer to /decisions.json
// tagged source="backend_wifi". Distinct from both existing decision sources: "firmware"
// (this board's own offline-autonomy hysteresis, see applyAutonomousIrrigation()) and
// "watering_engine" (what Core_UI.html observed while a phone happened to be connected).
// This is what lets the already-running data-collection deployments also validate the
// actual decision engine's behavior across thousands of real readings, unattended.
//
// POSTs to /api/watering/decision (not /api/sensor-reading) -- that route's handler
// force-ticks the engine immediately with the moisture/temp given and replies with the
// engine's full status as JSON. Only two fields are needed back (last_decision.should_water
// and last_decision.reason), and that status also carries a rolling 10-entry history array
// that would cost real RAM on this board to parse for no benefit here -- so rather than
// pull in a second JSON document just to decode a response that's mostly not needed, this
// does a bounded manual read of the body and picks those two fields out with indexOf, same
// "hand-roll the HTTP, skip the general-purpose parser" style as the rest of this file's
// network code. Known cosmetic limitation: the backend JSON-escapes non-ASCII characters
// (e.g. "30.0°C"), and this does not unescape them, so a reason string with a degree
// sign will log with a literal ° in it -- harmless, just not pretty.
//
// Same best-effort contract as every other push in this file: never retries, never blocks
// more than a few seconds, a bad network just means this one snapshot's validation entry
// is skipped. Never touches the relay -- this is read-only against the decision engine.
void queryBackendDecisionAndLog(const SoilReading &reading) {
  if (!ENABLE_WIFI_LOGGING || !ENABLE_BACKEND_DECISION_VALIDATION) return;

  if (!wifiLoggingReady || WiFi.status() != WL_CONNECTED) {
    return;  // serviceWiFi will rejoin independently
  }

  StaticJsonDocument<384> doc;
  doc["node_id"] = ASTRA_LOG_ID;
  doc["moisture_pct"] = serialized(String(reading.vwc_percent, 2));
  doc["air_temp_c"] = serialized(String(reading.air_temp_c, 2));
  if (profileValid) {
    doc["moisture_threshold_pct"] = serialized(String(activeProfile.moistureLow, 2));
  }
  String body;
  serializeJson(doc, body);

  WiFiSSLClient client;
  if (!client.connect(BACKEND_HOST, BACKEND_PORT)) {
    Serial.print("[BACKEND] WARN: could not reach decision engine over HTTPS -- skipping this validation entry. ");
    Serial.print("(WiFi.status()=");
    Serial.print(WiFi.status());
    Serial.print(" RSSI=");
    Serial.print(WiFi.RSSI());
    Serial.println("dBm)");
    return;
  }

  client.println("POST /api/watering/decision HTTP/1.1");
  client.print("Host: ");
  client.println(BACKEND_HOST);
  client.println("Content-Type: application/json");
  client.print("Content-Length: ");
  client.println(body.length());
  client.println("Connection: close");
  client.println();
  client.print(body);

  unsigned long waitStart = millis();
  while (client.connected() && !client.available() && (millis() - waitStart) < 8000) {
    delay(10);
  }
  if (!client.available()) {
    Serial.println("[BACKEND] WARN: no response from decision engine -- skipping this validation entry.");
    client.stop();
    return;
  }

  // Skip past the HTTP response headers -- the blank "\r" line marks the end of them --
  // then read a bounded chunk of the JSON body that follows.
  String headerLine;
  do {
    headerLine = client.readStringUntil('\n');
  } while (headerLine.length() > 1 && client.connected());

  const size_t BODY_CAP = 1200;
  String respBody;
  respBody.reserve(BODY_CAP);
  unsigned long bodyWaitStart = millis();
  while (respBody.length() < BODY_CAP && (millis() - bodyWaitStart) < 3000) {
    if (client.available()) {
      respBody += (char)client.read();
    } else if (!client.connected()) {
      break;
    }
  }
  client.stop();

  int swIdx = respBody.indexOf("\"should_water\":");
  if (swIdx < 0) {
    Serial.println("[BACKEND] WARN: decision engine has no decision yet for this crop/reading -- skipping this validation entry.");
    return;
  }
  bool shouldWater = respBody.startsWith("true", swIdx + 15);
  String decisionReason = "(reason unavailable)";
  int reasonIdx = respBody.indexOf("\"reason\":\"", swIdx);
  if (reasonIdx >= 0) {
    int start = reasonIdx + 10;
    int end = respBody.indexOf("\",\"state\"", start);  // "reason" is always followed by "state" in the engine's own decision-entry shape
    if (end < 0) end = respBody.indexOf("\"", start);
    if (end > start) decisionReason = respBody.substring(start, end);
  }

  StaticJsonDocument<256> logDoc;
  logDoc["node_id"] = ASTRA_LOG_ID;
  logDoc["source"] = "backend_wifi";
  logDoc["action"] = shouldWater ? "pump_on" : "pump_off";
  logDoc["reason"] = decisionReason;
  logDoc["moisture_pct"] = serialized(String(reading.vwc_percent, 2));
  if (profileValid) {
    logDoc["crop_id"] = activeProfile.cropId;
    logDoc["moisture_threshold_low"] = serialized(String(activeProfile.moistureLow, 2));
    logDoc["moisture_threshold_high"] = serialized(String(activeProfile.moistureHigh, 2));
  }
  JsonObject sv = logDoc.createNestedObject("timestamp");
  sv[".sv"] = "timestamp";

  String logBody;
  serializeJson(logDoc, logBody);

  WiFiSSLClient fbClient;
  if (!fbClient.connect(FIREBASE_HOST, FIREBASE_PORT)) {
    Serial.println("[FIREBASE] WARN: could not reach Firebase over HTTPS -- skipping this backend-decision log entry.");
    return;
  }
  fbClient.println("POST /decisions.json HTTP/1.1");
  fbClient.print("Host: ");
  fbClient.println(FIREBASE_HOST);
  fbClient.println("Content-Type: application/json");
  fbClient.print("Content-Length: ");
  fbClient.println(logBody.length());
  fbClient.println("Connection: close");
  fbClient.println();
  fbClient.print(logBody);

  unsigned long fbWaitStart = millis();
  while (fbClient.connected() && !fbClient.available() && (millis() - fbWaitStart) < 5000) {
    delay(10);
  }
  String fbStatusLine = fbClient.available() ? fbClient.readStringUntil('\n') : "(no response)";
  fbClient.stop();

  Serial.print("[BACKEND] Decision engine says ");
  Serial.print(shouldWater ? "WATER" : "no water");
  Serial.print(" -> logged (");
  Serial.print(fbStatusLine);
  Serial.println(")");
}

// ============================================================================
// SETUP
// ============================================================================

void setup() {
  // Set the relay to OFF before starting any sensor or radio initialization;
  // setRelay() is called again after setupBLE() below to sync the GATT characteristic.
  digitalWrite(PIN_RELAY, RELAY_ACTIVE_LOW ? HIGH : LOW);
  pinMode(PIN_RELAY, OUTPUT);
  digitalWrite(PIN_RELAY, RELAY_ACTIVE_LOW ? HIGH : LOW);
  Serial.begin(115200);

  delay(2000); // let the connectivity module boot with the relay already off
  Serial.println("\nASTRA Node - UNO R4 WiFi / automatic recovery");
  if (astraMatrix.begin()) {
    astraMatrix.loadFrame(ASTRA_LOGO_FRAME);
    Serial.println("[MATRIX] ASTRA logo displayed");
  } else {
    Serial.println("[MATRIX] Could not initialize LED matrix");
  }
#ifdef ASTRA_HAS_WIFI_PROVISIONING
  if (astra_wifi_ble::begin(ssid,password)) {
    ssid=astra_wifi_ble::network();password=astra_wifi_ble::password();
  } else {
    // Never overwrite a corrupt/newer persisted record with compiled defaults.
    ssid="";password="";
    Serial.println("[FLEET] Wi-Fi storage unavailable; provisioning disabled.");
  }
#endif
  serviceWiFi(); // start association before BLE starts using the shared modem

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
  setRelay(false, nullptr);  // sync the relay characteristic + Serial log now that BLE is up -- not a decision, not logged

  analogReference(AR_DEFAULT);
  analogReadResolution(14);  // use the RA4M1's full native ADC resolution (0-16383)

  float initialReading = readRawMoisturePercent();
  ekf_x_hat = initialReading;
  currentVWC = initialReading; // do not use a zero-initialized reading on a cold boot
  serviceWiFi();

  Serial.println("\nOK SYSTEM READY");
#ifdef ASTRA_FLEET_NODE
  Serial.print("[FLEET] Device: "); Serial.println(ASTRA_DEVICE_ID);
  Serial.print("[FLEET] Firmware: "); Serial.println(ASTRA_FIRMWARE_VERSION);
#ifdef ASTRA_FIREBASE_PING_HOST
  Serial.print("[FLEET] Firebase check-in: "); Serial.println(ASTRA_FIREBASE_PING_HOST);
#else
  Serial.print("[FLEET] Core check-in: "); Serial.println(BACKEND_HOST);
#endif
#else
  Serial.println("[FLEET] No enrollment configured. Sensor uploads are not authenticated check-ins.");
#endif
  Serial.println("   BLE: Live streaming mode (every 1-2 seconds)");
  Serial.println("   Snapshots: Every 5 minutes (first one immediately at boot)");
  Serial.println("   Target: 25 readings for analysis");
  Serial.println(ENABLE_WIFI_LOGGING ? "   WiFi logging: enabled (automatic reconnect)"
                                   : "   WiFi logging: off (BLE-only, as always)");
  if (ENABLE_BACKEND_DECISION_VALIDATION) {
    Serial.println("   Backend decision validation: ON -- each snapshot also asks the real decision engine directly and logs its answer");
  }
  Serial.println(ENABLE_WIFI_LOGGING ? "   Serial log mirror: ON -- crop-profile syncs and offline-autonomy decisions also go straight to Firebase (bypasses Render entirely)"
                                   : "   Serial log mirror: off (needs WiFi logging on)");
  Serial.println();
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
  if (bleInitialized) BLE.poll();

  // Whether the phone is here right now. When it is, its WATERING_ENGINE decision (which
  // also sees weather/forecast data this board can't reach on its own) drives the relay
  // via the write-from-phone block below. When it isn't, applyAutonomousIrrigation() takes
  // over using whatever crop profile was last synced (UP1/UP2) -- see loadCropProfile()/
  // saveCropProfileIfChanged() above for how that profile gets here and survives reboots.
  bool phoneConnected = bleInitialized && (bool)BLE.central();
#ifdef ASTRA_HAS_WIFI_PROVISIONING
  astra_wifi_ble::session(phoneConnected);
  static bool wifiChangePending=false;
  if (bleInitialized && astra_wifi_ble::poll()) {
    ssid=astra_wifi_ble::network();password=astra_wifi_ble::password();
    wifiChangePending=true;
#if defined(ASTRA_ENABLE_CREDENTIAL_SYNC) && ASTRA_ENABLE_CREDENTIAL_SYNC
    initialCredentialsSynced=false;
    credentialSyncAttempted=false;
#endif
  }
  if (wifiChangePending && !phoneConnected && !relayState) {
    wifiChangePending=false;
    releaseWiFiLink();wifiPollDelay=0;wifiBackoff=5000;deferredUpload=true;
  }
#endif

  unsigned long currentMillis = millis();

  // ======== RELAY: apply any pending write from the phone's browser ========
  // Core_UI.html writes 1 or 0 to relayCharacteristic whenever the WATERING_ENGINE
  // decision it polled from the Render backend changes. .written() is only true once
  // per incoming write, so this only fires on an actual command, not every loop.
  if (bleInitialized && relayCharacteristic.written()) {
    bool wantOn = (relayCharacteristic.value() != 0);
    if (wantOn != relayState) {
      // Mirrors the backend watering engine's decision -- Core_UI.html logs this event
      // itself (with the engine's actual reason text, which this board can't know), so
      // nullptr here deliberately skips a second, less-informative firmware-side entry.
      setRelay(wantOn, nullptr);
    }
  }

  // ======== CROP PROFILE: apply UP1 (crop just selected) or UP2 (daily sync) writes ========
  if (bleInitialized && cropProfileCharacteristic.written()) {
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

  // ======== RELAY: software runtime cutoff -- auto-off if left ON too long ========
  // Independent of whatever the phone intends: if the relay has been ON continuously
  // for longer than RELAY_MAX_ON_MS (e.g. because the farmer walked out of BLE range
  // and the phone never got to send the OFF command), cut it here regardless. Protects
  // against a flooded field from a lost connection.
  if (relayState && uint32_t(currentMillis - relayOnSince) >= RELAY_MAX_ON_MS) {
    Serial.println("[RELAY] WARN: max continuous runtime exceeded -- forcing OFF (failsafe)");
    relayFailsafeTripped = true;
    setRelay(false, "Software runtime failsafe: max continuous runtime exceeded");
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
    if (isnan(airTemp)) airTemp = 28.4f;   // DHT22 not responding -- check D5 wiring + pull-up
    if (isnan(humidity)) humidity = 62.0f; // DHT22 not responding -- check D5 wiring + pull-up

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

  // ======== FULL SNAPSHOT (every 5 minutes, first one immediately at boot) ========
#if defined(ASTRA_FLEET_NODE) && defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
  serviceOta(phoneConnected);
  if (otaActive) return; // reserve the modem for this bounded transfer
#endif
  serviceWiFi();
  currentMillis = millis();
  const bool scheduled = !firstSnapshotTaken || currentMillis - lastSampleTime >= SAMPLE_INTERVAL_MS;
  const bool catchUp = wifiLoggingReady && deferredUpload;
  const bool retrying = !scheduled && !catchUp && !relayState && !phoneConnected && reportRetryDue(currentMillis);
  if (scheduled || catchUp || retrying) {
    if (scheduled) {
      lastSampleTime = currentMillis;
      firstSnapshotTaken = true;
      Serial.println("\nSNAPSHOT: Taking reading...");
    } else {
      Serial.println("[WIFI] Sending fresh recovery report");
    }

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
    const bool airOK = !isnan(airTemp), humidityOK = !isnan(humidity);
    if (isnan(airTemp)) airTemp = 28.4f;
    if (isnan(humidity)) humidity = 62.0f;

    float ec = readEC(soilTemp);
    float lightLux = lightMeterInitialized ? lightMeter.readLightLevel() : 0.0f;
    const bool luxOK = lightMeterInitialized && lightLux >= 0.0f;
    if (!luxOK) lightLux = 0.0f;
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

    // Keep local analysis on the five-minute clock. Do not replay a stale
    // reading with a new timestamp after a long outage.
    if (scheduled) addToBuffer(reading);
    deferredUpload = ENABLE_WIFI_LOGGING && !wifiLoggingReady;
    if (wifiLoggingReady) {
      bool reachedServer = true, reachedArchive = true, archiveStarted = false;
      if (!retrying || retryFleet) {
        reachedServer = pushReadingOverWiFi(reading, phoneConnected, !snapSoilTempFallback, airOK, humidityOK, luxOK);
      }
#if defined(ASTRA_FLEET_NODE) && defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
      if (pendingTicket.length()) {
        // The server's one-use grant expires 90 seconds after the offer. Do
        // not spend that time on independent archive/decision network calls.
        // Record an unsent archive as retryable before preflight: if it fails,
        // recordOtaFailure can independently schedule an immediate fleet retry.
        bool archiveDue = !retrying || retryArchive;
        finishReport(retrying, reachedServer, !archiveDue, false);
        applyPendingRelease(phoneConnected);
        return; // reserve the modem while downloading; retry archive when idle
      }
#endif
      if (!retrying || retryArchive) {
        reachedArchive = pushReadingToFirebase(reading, phoneConnected, archiveStarted);
      }
      if (!retrying) queryBackendDecisionAndLog(reading);
      finishReport(retrying, reachedServer, reachedArchive, archiveStarted);
#if defined(ASTRA_FLEET_NODE) && defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
      applyPendingRelease(phoneConnected);
#endif
    }
    if (scheduled) {
      // Build JSON for snapshot
      Serial.print("{\"node_id\":\"" ASTRA_LOG_ID "\",");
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
  }

#if defined(ASTRA_FLEET_NODE) && defined(ASTRA_ENABLE_CREDENTIAL_SYNC) && ASTRA_ENABLE_CREDENTIAL_SYNC
  // Keep trying even if a check-in failed or its response was an HTTP error.
  // Do not interrupt an OTA transfer, BLE session or active relay.
  if (!initialCredentialsSynced && wifiLoggingReady && !relayState && !phoneConnected
#if defined(ASTRA_ENABLE_OTA) && ASTRA_ENABLE_OTA
      && !otaActive && !pendingTicket.length()
#endif
      && (!credentialSyncAttempted || uint32_t(millis() - credentialSyncLastAttempt) >= 30000UL)) {
    syncInitialCredentials();
  }
#endif

  // ======== SERIAL COMMANDS ========
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();

    if (cmd == "STATUS") {
      Serial.print("[WIFI] Link ready: "); Serial.println(wifiLoggingReady);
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
