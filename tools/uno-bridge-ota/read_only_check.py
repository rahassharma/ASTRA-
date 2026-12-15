#!/usr/bin/env python3
"""Read ONLY ESP32-S3 partition table/OTA selection. No cloud data, no writes.

Use with esptool 4.8.1 and a board already in ESP download mode. A successful
result is not authorization to flash. Raw data remains in a private temporary
folder and is deleted on exit; esptool output (including MAC) is not displayed.
"""
import glob
import hashlib
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

EXPECTED = {'otadata': (1, 0, 0x9000, 0x2000), 'cert': (1, 6, 0xb000, 0x45000),
            'app0': (0, 0x10, 0x50000, 0x190000), 'app1': (0, 0x11, 0x1e0000, 0x190000),
            'spiffs': (1, 0x82, 0x370000, 0x80000), 'nvs': (1, 2, 0x3f0000, 0x10000)}

def describe(data):
    if len(data) != 0x3000:
        raise ValueError('Unexpected read length')
    part = data[:0x1000]
    partitions = {}
    digest = hashlib.md5()
    checksum = False
    for i in range(0, 0xc00, 32):
        row = part[i:i+32]
        if row == b'\xff'*32:
            break
        if row[:2] == b'\xeb\xeb':
            if checksum or row[16:] != digest.digest():
                raise ValueError('Partition table checksum invalid')
            checksum = True
            continue
        if row[:2] != b'\xaa\x50' or checksum:
            raise ValueError('Partition table invalid or unreadable')
        magic, typ, sub, off, size, label, flags = struct.unpack('<2sBBII16sI', row)
        name = label.split(b'\0',1)[0].decode('ascii', 'strict')
        if name in partitions:
            raise ValueError('Duplicate partition label')
        partitions[name] = (typ, sub, off, size, flags)
        digest.update(row)
    if not checksum:
        raise ValueError('Partition table has no verified checksum')
    exact = len(partitions)==len(EXPECTED) and all(
        name in partitions and partitions[name][:4] == spec and partitions[name][4] == 0
        for name, spec in EXPECTED.items())
    lines = ['Partition table checksum: valid', 'Known 0.6.0 layout: ' + ('matches' if exact else 'does not match')]
    if not exact:
        lines.append('Boot selection: not interpreted for an unfamiliar layout')
        return lines
    entries = []
    for i in range(2):
        start = 0x1000+i*0x1000
        entry = data[start:start+32]
        seq, = struct.unpack_from('<I', entry, 0)
        state, crc = struct.unpack_from('<II', entry, 24)
        if entry == b'\xff'*32:
            lines.append(f'Boot record {i+1}: erased')
        elif seq in (0, 0xffffffff) or zlib.crc32(entry[:4], 0xffffffff) != crc:
            lines.append(f'Boot record {i+1}: invalid or unreadable')
        elif state not in (0,1,2,3,4,0xffffffff):
            lines.append(f'Boot record {i+1}: unrecognized state')
        else:
            labels = {0:'new',1:'pending',2:'valid',3:'invalid',4:'aborted',0xffffffff:'undefined'}
            lines.append(f'Boot record {i+1}: sequence {seq}, state {labels[state]}, slot app{(seq-1)%2}')
            entries.append((seq,state))
    lines.append('These are boot records, not proof of the currently running image; do not flash.')
    return lines

def main():
    ports = sorted(glob.glob('/dev/cu.usbmodem*'))
    if not ports:
        raise SystemExit('No /dev/cu.usbmodem port found. Check download mode and USB connection.')
    print('Available USB modem ports:')
    for i, port in enumerate(ports,1): print(f'{i}. {port}')
    try:
        number = int(input('Choose the UNO ESP download-mode port number: '))
        if number < 1 or number > len(ports): raise ValueError
        port = ports[number-1]
    except (ValueError, EOFError):
        raise SystemExit('No port selected; nothing was read.')
    with tempfile.TemporaryDirectory(prefix='astra-bridge-read-') as folder:
        raw = Path(folder) / 'partition-and-boot.bin'
        cmd = [sys.executable, '-m', 'esptool', '--chip', 'esp32s3', '--port', port,
               '--before', 'no_reset', '--after', 'no_reset', 'read_flash', '0x8000', '0x3000', str(raw)]
        try:
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
        except (OSError, subprocess.TimeoutExpired):
            raise SystemExit('Read failed or timed out. No flash write was requested.')
        if result.returncode != 0:
            raise SystemExit('Read failed. Verify ESP download mode, correct port, and esptool installation. No flash write was requested.')
        try:
            lines = describe(raw.read_bytes())
        except (ValueError, UnicodeError, OSError, struct.error) as exc:
            raise SystemExit('Read could not be safely interpreted: ' + str(exc))
    print('\n'.join(lines))
    print('Temporary raw read deleted. No Cloud credentials were requested.')

if __name__ == '__main__': main()
