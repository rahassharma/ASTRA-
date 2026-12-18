# ASTRA UNO R4 WiFi firmware V4

V4 is the managed-fleet successor of the existing UNO R4 WiFi BLE sketch. It
retains its sensor, research Firebase, Core, relay/profile and telemetry paths.
It requires per-device fleet identity and enables signed OTA support, encrypted
BLE Wi-Fi provisioning, and authenticated Wi-Fi credential sync by default.
It is for **Arduino UNO R4 WiFi**, not UNO R4 Minima, UNO R3, or ESP32.
This test version displays a stylized A and star on the built-in LED matrix.

## Build through Admin

Select `astra_node_uno_r4_v4.ino` in **Admin → Bulk firmware update**, choose a
version in the `4.x.y` series (use `4.0.1` for the LED-logo OTA test), and review the masked
per-device headers. The durable worker uses each device's encrypted stored
identity and Wi-Fi; select one file for the fleet. It compiles and stages one
image per board. A separate typed `INSTALL` queues the update. The uploaded
sketch uses the fixed `wifi_ble.h` and `wifi_store.h` in the approved worker
image; this folder includes matching copies for local Arduino IDE builds.

A new V4 build **cannot recover Wi-Fi credentials from an old firmware image**.
The device's token and current Wi-Fi must already be available in the encrypted
vault. Existing older firmware must also support and advertise the compatible
signed OTA path for a remote update; this sketch does not change firmware on an
already-installed board until an update is separately installed.

## Build with Arduino IDE

Install Arduino IDE 2 and select **Arduino UNO R4 WiFi**, with Arduino Renesas
UNO core 1.5.3 and libraries `ArduinoJson` 6.21.5, `DHT sensor library`,
`OneWire`, `DallasTemperature`, `ArduinoBLE`, `BH1750`, and `Crypto` 0.4.0.
Keep both `.h` support files next to the sketch. Copy
`arduino_secrets.h.example` to `arduino_secrets.h` in this folder and supply the
board's own identity, current network, and the real trusted OTA root CA. The
example token/CA are placeholders. Set `ASTRA_FIREBASE_PING_HOST` only for a
board enrolled for that Firebase channel; Core is the default. Never commit or
share the populated header or compiled BIN: they contain private credentials.

## Wi-Fi sync and OTA readiness

After joining Wi-Fi, the board retries credential synchronization every 30 seconds
while idle, with up to 20 seconds to receive each response. A successful
acknowledgement schedules a fresh fleet check-in, rather
than waiting for the next five-minute snapshot. The sync status line contains no
Wi-Fi password or device token. A server-side stored revision can still conflict
with the board's current revision; check the reported HTTP status and server logs.
The fleet check-in waits up to 60 seconds for the first response while the connection remains open (a closed socket can fail sooner). During that wait the sketch polls BLE, processes relay writes and checks the relay timeout; individual modem calls may still block. Firebase snapshot and credential-sync timeouts are separate. This is not a guarantee that an OTA offer arrives or is installed. Existing installed firmware does not gain these changes until separately updated.

## What testing does and does not establish

CI compiles the V4 sketch for UNO R4 WiFi using synthetic credentials and tests
the uploaded sketch in the isolated durable build/sign/stage/OTA-download flow.
It does not flash a board or establish BLE pairing, modem behavior, Wi-Fi flash
retention, or real OTA compatibility. A successful compile is not hardware proof.
No pump or relay is required to build or to use fleet monitoring, but the
existing sensor/relay control code remains in the sketch for wired installations.

## Relay runtime cutoff

The 30-minute continuous runtime cutoff latches the relay off until the board restarts; BLE and offline autonomy cannot immediately turn it back on. The latch is in RAM and **does not survive a power cycle**. This is a software check, not an independent hardware watchdog: blocked modem calls, resets and wiring faults can delay or defeat it. Use a separate physical pump timeout/interlock and verify the installation before reconnecting the pump.
