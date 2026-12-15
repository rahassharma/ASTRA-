"""Validate and assemble the upstream 0.6.0 full-flash image in a bridge checkout.

No flashing is performed. The image includes erased NVS and is for bench
validation only; it is not a production update package.
"""
from pathlib import Path
import hashlib
import json
import subprocess

root = Path.cwd()
build = root / 'UNOR4USBBridge/build/esp32-patched.esp32.arduino_unor4wifi_usb_bridge'
subprocess.run(['python3', 'certificates/gen_crt_bundle.py', '-i', 'certificates/cacrt_all.pem'], check=True)
(root / 'x509_crt_bundle').replace(build / 'x509_crt_bundle')
segments = [
    (0x000000, 0x008000, build / 'UNOR4USBBridge.ino.bootloader.bin'),
    (0x008000, 0x001000, build / 'UNOR4USBBridge.ino.partitions.bin'),
    (0x009000, 0x002000, root / 'boot/boot_app0.bin'),
    (0x00B000, 0x045000, build / 'x509_crt_bundle'),
    (0x050000, 0x190000, build / 'UNOR4USBBridge.ino.bin'),
    (0x370000, 0x080000, root / 'spiffs/spiffs.bin'),
]
for offset, limit, path in segments:
    size = path.stat().st_size
    if not 0 < size <= limit:
        raise ValueError(f'{path}: {size} bytes exceeds or fails partition limit {limit}')
subprocess.run(['python3', 'combine.py'], check=True)
image = (build / 'S3-ALL.bin').read_bytes()
if len(image) != 0x400000:
    raise ValueError('Unexpected full image size')
for offset, _, path in segments:
    data = path.read_bytes()
    if image[offset:offset + len(data)] != data:
        raise ValueError(f'Incorrect image segment: {path}')
if image[0x3F0000:0x400000] != b'\xff' * 0x10000:
    raise ValueError('Unexpected NVS contents')
metadata = {'experimental': True, 'arduino_bridge_tag': '0.6.0',
            'arduino_bridge_commit': 'ac27b7b1d9c6c00a341c196ad2185816fe6e589d',
            'size_bytes': len(image), 'sha256': hashlib.sha256(image).hexdigest(),
            'warning': 'Full flash image erases NVS; not field validated.'}
(build / 'ASTRA-BENCH-METADATA.json').write_text(json.dumps(metadata, indent=2) + '\n')
print(json.dumps(metadata, indent=2))
