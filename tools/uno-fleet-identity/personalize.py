#!/usr/bin/env python3
"""EXPERIMENT ONLY: personalize one template for a private local manifest.

Do not install the output. This does not upload, sign, or contact a server.
The manifest and output contain plaintext device and Wi-Fi credentials.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zlib
from make_candidate import MARKER


def record(item):
    if not isinstance(item, dict) or set(item) != {'device', 'token', 'ssid', 'password'}:
        raise ValueError('Each entry needs only device, token, ssid and password; Core check-in only.')
    dev, token, ssid, password = (item[k] for k in ('device','token','ssid','password'))
    if not all(isinstance(v,str) and '\0' not in v for v in (dev,token,ssid,password)):
        raise ValueError('All configuration fields must be strings without NUL bytes.')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',dev):
        raise ValueError('Invalid device ID.')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):
        raise ValueError('Invalid device token.')
    ssid, password = ssid.encode('utf-8'), password.encode('utf-8')
    if not 1 <= len(ssid) <= 32 or len(password) > 64:
        raise ValueError('Wi-Fi SSID/password exceed byte limits.')
    data=bytearray(344)
    data[:4]=b'ASI\x01'
    data[4:4+len(dev)]=dev.encode('ascii')
    data[69:112]=token.encode('ascii')
    data[113:113+len(ssid)]=ssid
    data[146:146+len(password)]=password
    data[340:344]=(zlib.crc32(data[:340]) & 0xffffffff).to_bytes(4,'little')
    return bytes(data)


def personalize(template, manifest, output):
    template, output = Path(template), Path(output)
    data=template.read_bytes()
    if len(data) < 64 or len(data) > 0x3c000:
        raise ValueError('Expected a UNO R4 application binary, not a full-flash image.')
    sp=int.from_bytes(data[:4], 'little'); entry=int.from_bytes(data[4:8], 'little')
    if not (0x20000000 < sp <= 0x20008000 and sp % 4 == 0 and entry & 1 and 0x4001 <= entry < 0x4000+len(data)):
        raise ValueError('Invalid UNO application vector table.')
    if data.count(MARKER) != 1:
        raise ValueError('Expected exactly one bootstrap marker. This is not a compatible template.')
    pos=data.index(MARKER)
    if pos < 8:
        raise ValueError('Invalid marker position.')
    if not isinstance(manifest,list) or not 1 <= len(manifest) <= 10000:
        raise ValueError('Manifest must be a nonempty list of at most 10000 entries.')
    # Validate all entries before writing anything.
    entries=[]; seen=set()
    for item in manifest:
        rec=record(item); name=item['device']
        if name in seen: raise ValueError('Duplicate device ID in manifest.')
        seen.add(name); entries.append((name,rec))
    if output.exists(): raise ValueError('Output path already exists; refuse to overwrite.')
    if not output.parent.is_dir(): raise ValueError('Output parent directory does not exist.')
    tmp=Path(tempfile.mkdtemp(prefix='.astra-private-',dir=output.parent))
    try:
        for name,rec in entries:
            dest=tmp / (name+'.bin')
            fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'wb') as f:
                f.write(data[:pos]);f.write(rec);f.write(data[pos+len(MARKER):])
        # Refuse an existing destination; never merge or overwrite other files.
        if output.exists(): raise ValueError('Output path appeared during generation.')
        os.rename(tmp,output)
    except BaseException:
        shutil.rmtree(tmp,ignore_errors=True)
        raise
    return len(entries)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('template'); parser.add_argument('manifest'); parser.add_argument('output')
    args=parser.parse_args()
    manifest_file=Path(args.manifest)
    if manifest_file.stat().st_mode & 0o077:
        parser.error('Manifest permissions must be private (chmod 600); it contains secrets.')
    try:
        manifest=json.loads(manifest_file.read_text())
        count=personalize(args.template,manifest,args.output)
    except (ValueError,OSError,json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(f'Generated {count} experimental private binaries; do not install.')

if __name__=='__main__': main()
