"""Package a candidate ESP32 app only. Never contacts or writes a device.

The pinned layout is checked, but the actual board layout and active slot are
unknown. This tool does not generate commands or authorize flashing.
"""
import hashlib
import json
from pathlib import Path

EXPECTED = {
    'otadata': (0x9000, 0x2000), 'cert': (0xB000, 0x45000),
    'app0': (0x50000, 0x190000), 'app1': (0x1E0000, 0x190000),
    'spiffs': (0x370000, 0x80000), 'nvs': (0x3F0000, 0x10000),
}

def parse_layout(text):
    layout = {}
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        parts = [v.strip() for v in line.split(',')]
        if len(parts) < 5 or parts[0] in layout:
            raise ValueError('Malformed or duplicate partition')
        layout[parts[0]] = (int(parts[3], 0), int(parts[4], 0))
    if layout != EXPECTED:
        raise ValueError('Partition layout differs from pinned 0.6.0 layout')
    return layout

def app_write_range(slot, size):
    if slot not in ('app0', 'app1') or not isinstance(size, int) or size <= 0:
        raise ValueError('Invalid slot or size')
    start, capacity = EXPECTED[slot]
    if size > capacity:
        raise ValueError('App image exceeds slot')
    # Flash sector erasure may round the write end up to 4 KiB.
    end = start + ((size + 4095) // 4096) * 4096
    if end > start + capacity:
        raise ValueError('Erase overlaps another partition')
    return start, end

def package(root, output):
    root, output = Path(root), Path(output)
    layout = root / 'hardware/esp32-patched/esp32/tools/partitions/unor4wifi.csv'
    parse_layout(layout.read_text())
    build = root / 'UNOR4USBBridge/build/esp32-patched.esp32.arduino_unor4wifi_usb_bridge'
    data = (build / 'UNOR4USBBridge.ino.bin').read_bytes()
    if not data or data[0] != 0xE9:
        raise ValueError('Not an ESP application image')
    ranges = {slot: [hex(x) for x in app_write_range(slot, len(data))] for slot in ('app0', 'app1')}
    output.mkdir(parents=True, exist_ok=True)
    (output / 'bridge-app-EXPERIMENTAL.bin').write_bytes(data)
    metadata = {
        'experimental': True,
        'warning': 'NOT FOR FLASHING: board layout, slot, and Cloud preservation are unverified.',
        'arduino_bridge_commit': 'ac27b7b1d9c6c00a341c196ad2185816fe6e589d',
        'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
        'hypothetical_sector_ranges_end_exclusive': ranges,
    }
    (output / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(json.dumps(metadata, indent=2))

if __name__ == '__main__':
    import sys
    if len(sys.argv) != 3:
        raise SystemExit('Usage: package_bridge.py BRIDGE_SOURCE_DIR OUTPUT_DIR')
    package(sys.argv[1], sys.argv[2])
