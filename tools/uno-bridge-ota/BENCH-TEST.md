# Experimental bridge: bench test plan

**Do not install on the field board.** This package changes the ESP32-S3 connectivity/USB bridge, not the RA4M1 application sketch. `S3-ALL.bin` is a 4 MiB complete flash image; it overwrites the bridge's NVS and SPIFFS as well as firmware. This can erase bridge settings, affect Wi-Fi/USB/BLE or require recovery. It has not been tested on hardware. It is not an OTA package and must not be uploaded through OTA Studio or Arduino IDE as the RA4 sketch.

## Before powering a spare

- Use a separate UNO R4 WiFi, no field actuator connected; have physical access, a data-capable USB cable and an independent recovery computer.
- Confirm the official Arduino UNO R4 WiFi connectivity firmware recovery procedure and original firmware package for that board and computer, and be prepared to restore it. Do not assume the experimental image supports the official updater.
- Record the current connectivity firmware, sketch version and normal Wi-Fi, USB serial and BLE behavior. Back up any data/settings using an appropriate, verified procedure. The full image replaces bridge settings.
- Verify the image length and SHA-256 against `ASTRA-BENCH-METADATA.json`; confirm the GitHub Actions run succeeded and matches the intended branch and commit.
- Do not proceed until a qualified person has verified the board-specific ESP32 download-mode and flashing procedure and reviewed the flash layout. The source build does not validate that procedure, and the actual board is not available here to verify it. Never flash the RA4M1 sketch as bridge firmware or vice versa.

## Test matrix after installation on a spare

1. Confirm USB enumeration and RA4 serial output, connectivity version, Wi-Fi, BLE and a normal authenticated Core check-in. Restore official firmware if basic functionality is lost.
2. On a **test-only** backend and test device, deliberately exercise failed starts independently: unavailable DNS/TLS endpoint, rejected HTTP request, and unavailable OTA storage if safely reproducible. Record native start results, bridge resets and RA4 resets. Do not log tickets or credentials. Confirm the bridge stays responsive after each failure and no installation happens.
3. On the same isolated setup, stage a signed test release with a strictly newer version and approve it once. Check one-use ticket behavior, exact package length, interrupted transfers, signature/verification rejection, idle gating, successful install, and the final version after reboot. A `Received` job is not proof of installation.
4. Repeat cold boots, failed starts and a successful update, checking Wi-Fi, USB and BLE after each. Document results, recovery, package hash and environment before considering a field deployment.

The null-poll guard fixes only an identified bridge failure path; it does not identify the original network/storage failure or establish reliable OTA in the field. A full physical test and risk review remain necessary. No test in this package constitutes those checks.
