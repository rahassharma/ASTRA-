# STOP: experimental bridge application, not an installation package

Do not flash this image. A previous artifact `EXPERIMENTAL-UNO-R4-BRIDGE-BENCH-ONLY` contained `S3-ALL.bin`: **do not use it**. It overwrites the ESP32 bridge NVS and SPIFFS, risking Arduino Cloud provisioning. The previous artifact could not be removed using the available GitHub integration permissions.

The compiled candidate here contains **only** the ESP32 application image. It has not been installed, tested on a board, or shown to preserve Arduino Cloud credentials. This is not an RA4 sketch or an OTA Studio package. There is no safe flash procedure in this package.

## Findings and proof boundaries

The pinned Arduino 0.6.0 partition table has app slots at 0x50000–0x1e0000 and 0x1e0000–0x370000, SPIFFS at 0x370000–0x3f0000, and NVS at 0x3f0000–0x400000. Arduino's 0.6.0 bridge implements its software secure element using Preferences, which is backed by NVS. Arduino's UNO R4 Cloud documentation identifies the board's authentication as Device ID and secret key; the Cloud key is stored on the radio bridge. Thus keeping NVS intact matters. The exact layout, active OTA slot, existing firmware, provisioning and flash encryption on an individual board are not established merely by its reported version.

`test_preservation.py` models sector-rounded writes to either app slot on a synthetic 4 MiB flash image, and compares all untouched bytes. This demonstrates the arithmetic only. It does not operate a flash tool, check hardware eFuses or prove Cloud login, boot selection, power-loss recovery, or that the updater does not erase other ranges. Actual installation requires independent, read-only verification of the existing partition table and boot state, a preservation-aware validated update mechanism and recovery strategy, and a physical test with existing Cloud provisioning. No private flash contents or credentials should be shared in logs, chat, or uploaded to CI.

The bridge source guard avoids the known null poll after failed start; it does not establish why the observed OTA failed or whether the RA4 reset was caused by it. A successful compile and simulated range tests do not establish a field-safe update.

## Esptool source-level simulation

`test_esptool_scope.py` runs the actual esptool 4.8.1 `write_flash` Python logic against a simulated flash transport, using uncompressed writes with full-chip erase disabled. It checks both app slots, boundary lengths and a simulated interrupted write. In the simulation, the other app and NVS/SPIFFS/otadata/cert bytes remain unchanged, but interruption corrupts the selected app. The simulated transport is not the ESP32 ROM or physical flash; it cannot prove actual sector erase behavior, encryption settings, rollback, Cloud connection or recovery. In particular, writing in place to a selected slot can leave the bridge unbootable after power loss. Do not treat the app-only build as a field-safe updater.

## Important rollback limitation

The pinned Arduino ESP32 core enables rollback in its SDK config, but the installed board's actual bootloader and eFuse configuration have not been verified. More importantly, the pinned core's `esp32-hal-misc.c` defines weak `verifyOta()` returning true and `verifyRollbackLater()` returning false. `initArduino()` may therefore confirm a pending image before its bridge setup, Wi-Fi or Cloud handshake has been validated. Default rollback cannot be represented as protection against a working boot followed by a Cloud credential/handshake failure. `test_boot_recovery.py` models this narrow case; it is not a hardware bootloader emulation. There is no tested recovery method yet for this particular board, and app1's existing contents are unknown.
