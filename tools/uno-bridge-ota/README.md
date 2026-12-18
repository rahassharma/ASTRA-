# UNO R4 WiFi bridge OTA failed-start guard (experimental)

This is a **source patch** and an experimentally compiled application; it is not hardware-validated bridge firmware. Do not flash it or reattempt an update on a field unit based solely on this test. It does not change the ASTRA sketch, Render service, or an already installed bridge. Keep the Arduino bridge license and notices when using or distributing a modified build.

## Finding

Arduino UNO R4 WiFi USB bridge tag [0.6.0](https://github.com/arduino/uno-r4-wifi-usb-bridge/tree/0.6.0) pins Arduino_ESP32_OTA at [7b509784ce4dd988b5213b14babec2f8338f6619](https://github.com/arduino-libraries/Arduino_ESP32_OTA/tree/7b509784ce4dd988b5213b14babec2f8338f6619). Its two `+OTADOWNLOADSTART` handlers enqueue `otaDownloadProgress` even when `startDownload` returns a negative error. A network/HTTP failure in the pinned library calls `clean()`, setting `_http_client` to null; the queued task calls `downloadPoll()`, which dereferences `_http_client` without a null check. A file-storage initialization failure also leaves no HTTP client. The same unconditional scheduling is present in the 0.6.1 bridge source. This is a source-confirmed defect; it is **not proof** that it caused a particular field reset or what caused the initial start error.

`guard-failed-start.patch` avoids scheduling the poll on a negative start result in both overloads; it preserves existing handling for nonnegative results and does not alter TLS, signatures, version policy, or ticket use. It cannot fix the underlying connection/storage/HTTP failure. It does not address other possible failure modes or establish safe OTA behavior for real hardware.

## Reproduce the focused host test

Requires `gh`, `base64`, `patch`, Python 3 and `g++`. The script checks the upstream source hash, applies the patch in a temporary directory, compiles the real handler fragments with a mocked OTA/client, and checks that failures schedule invalid polls before the patch but not after it; successful results still schedule. It does **not** emulate ESP32 crashes, TLS, filesystem, Arduino build, power loss or actual flashing.

```sh
gh api 'repos/arduino/uno-r4-wifi-usb-bridge/contents/UNOR4USBBridge/cmds_ota.h?ref=0.6.0' --jq .content | base64 -d > /tmp/arduino-cmds-ota-0.6.0.h
python3 tools/uno-bridge-ota/test_guard.py /tmp/arduino-cmds-ota-0.6.0.h
```

## Before any field use

Build the full pinned bridge with the patch using Arduino's documented toolchain; bench-test both failed and successful transfers, verify no bridge reset and that failure results propagate to the sketch, and test the complete signed ASTRA workflow on a spare UNO R4 WiFi. Determine the original failure (TLS trust/time/connectivity, HTTP status, storage, or service instance/state are possibilities, not conclusions). Validate physical recovery and control safety. The current tests do none of those things. Since this patch targets the ESP32 connectivity firmware, changing the RA4 sketch or deploying the backend does not install it; updating an installed bridge requires a supported, separately validated bridge update procedure.

**Cloud preservation warning:** Do not use the earlier `EXPERIMENTAL-UNO-R4-BRIDGE-BENCH-ONLY` artifact or its `S3-ALL.bin`; it writes over NVS and SPIFFS. See `BENCH-TEST.md` for the app-only investigation and its limits.
