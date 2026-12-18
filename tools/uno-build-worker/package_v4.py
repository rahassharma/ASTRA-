#!/usr/bin/env python3
"""Make a deterministic, source-only Arduino V4 ZIP; never include secrets."""
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[2]
FOLDER = 'astra_node_uno_r4_v4'
FILES = ('README.md', 'arduino_secrets.h.example', FOLDER + '.ino', 'wifi_ble.h', 'wifi_store.h')


def build(output):
    source = ROOT / '03_Core_OS_App' / FOLDER
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in FILES:
            info=zipfile.ZipInfo(FOLDER + '/' + name, date_time=(2020,1,1,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED
            info.external_attr=0o100644 << 16
            z.writestr(info, (source / name).read_bytes())

if __name__ == '__main__':
    build(ROOT / 'ASTRA-UNO-R4-V4-source.zip')
