#!/usr/bin/env python3
"""Generate an isolated EXPERIMENTAL candidate; never writes to the production sketch."""
from pathlib import Path
import argparse
import hashlib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / '03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/astra_node_uno_r4_ble_PRODUCTION.ino'
# Deterministic, unique placeholder embedded in the binary for *offline* patching.
MARKER = b''.join(hashlib.sha256(f'ASTRA identity template {i}'.encode()).digest() for i in range(11))[:344]


def replace_once(source, old, new):
    count = source.count(old)
    if count != 1:
        raise ValueError(f'Source changed: expected exactly one occurrence of {old[:60]!r}, got {count}')
    return source.replace(old, new, 1)


def generate(directory):
    directory = Path(directory).resolve()
    if directory == SOURCE.parent.resolve():
        raise ValueError('Refusing to write into the production sketch.')
    # Never overwrite existing files, especially an existing private header.
    names = (directory.name + '.ino', 'identity_store.h', 'candidate_identity.h', 'arduino_secrets.h')
    if any((directory / name).exists() or (directory / name).is_symlink() for name in names):
        raise ValueError('Refusing to overwrite an existing candidate or header.')
    directory.mkdir(parents=True, exist_ok=True)
    sketch = SOURCE.read_text()
    sketch = replace_once(sketch, '#include <EEPROM.h>', '''#include <EEPROM.h>
#include "candidate_identity.h"
// A compile-time marker only: never install this unpersonalized candidate.
#define ASTRA_DEVICE_ID identityDevice()
#define ASTRA_DEVICE_TOKEN identityToken()
''')
    sketch = replace_once(sketch, 'const char* ssid = SECRET_SSID;', 'const char* ssid = "";')
    sketch = replace_once(sketch, 'const char* password = SECRET_PASS;', 'const char* password = "";')
    sketch = replace_once(sketch, '  if (!ENABLE_WIFI_LOGGING) return;', '  if (!ENABLE_WIFI_LOGGING || !identityReady) return;')
    sketch = replace_once(sketch, '  const char *bridge = WiFi.firmwareVersion();', '  doc["identity_ready"] = identityRedundant;\n  const char *bridge = WiFi.firmwareVersion();')
    sketch = replace_once(sketch, 'static_assert(sizeof(ASTRA_DEVICE_TOKEN) == 44, "Use the original 43-character enrollment token, not a database hash or placeholder");', '// Device token is validated at runtime by the experimental identity store.')
    sketch = replace_once(sketch, '  Serial.println("\\nASTRA Node - UNO R4 WiFi / automatic recovery");', '''  if (initializeIdentity()) {
    ssid = identitySSID();
    password = identityPassword();
  }
  Serial.println("\\nASTRA Node - UNO R4 WiFi / identity EXPERIMENT");''')
    sketch = replace_once(sketch, '      Serial.print("{\\\"node_id\\\":\\\"" ASTRA_LOG_ID "\\\",");', '''      Serial.print("{\\\"node_id\\\":\\\"");
      Serial.print(ASTRA_LOG_ID);
      Serial.print("\\\",");''')
    sketch = replace_once(sketch, '#define ASTRA_FIRMWARE_VERSION "3.0.2"', '#define ASTRA_FIRMWARE_VERSION "0.0.0" // EXPERIMENT: never deploy')
    (directory / (directory.name + '.ino')).write_text(sketch)
    (directory / 'identity_store.h').write_bytes((HERE / 'identity_store.h').read_bytes())
    candidate = (HERE / 'candidate_identity.h.in').read_text().replace('@MARKER@', ','.join(str(v) for v in MARKER))
    (directory / 'candidate_identity.h').write_text(candidate)
    # Build-only fixture; the user must never use this file as real provisioning.
    (directory / 'arduino_secrets.h').write_text('''#pragma once
#define ASTRA_ENABLE_OTA 1
#define ASTRA_ROOT_CA "fixture-only"
''')

if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('directory', help='isolated Arduino sketch directory (not production)')
    args = ap.parse_args()
    target = Path(args.directory).resolve()
    if target == SOURCE.parent.resolve() or (target / (target.name + '.ino')).exists():
        ap.error('refusing to overwrite an existing sketch')
    generate(target)
