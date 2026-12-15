#!/usr/bin/env python3
"""Replace only ASTRA_ROOT_CA in a local header after verifying Core TLS.

No board access, no private data transmitted. A private backup is created next
to the header. OTA is not proven until an actual board test succeeds.
"""
import os
from pathlib import Path
import re
import stat
import tempfile
from check_ca import get_ota_ca, check_tls

PATTERN = re.compile(r'(^[ \t]*(?:static\s+)?const\s+char\s+ASTRA_ROOT_CA\s*\[\s*\]\s*=\s*R"([A-Za-z0-9_]*)\()(.*?)(\)\2"\s*;)', re.MULTILINE | re.DOTALL)


def replace_ca(text, cert):
    # Validates the existing literal, rejecting missing/duplicate definitions.
    get_ota_ca(text)
    matches = list(PATTERN.finditer(text))
    if len(matches) != 1:
        raise ValueError('Expected one OTA certificate definition.')
    m = matches[0]
    # Reject a PEM containing a C++ raw-string delimiter.
    if ')' + m.group(2) + '"' in cert:
        raise ValueError('Certificate contains raw-string terminator.')
    # Only the literal contents are replaced; every other byte is retained.
    return text[:m.start(3)] + '\n' + cert.strip() + '\n' + text[m.end(3):]


def update(header, certificate, verifier=check_tls):
    header, certificate = Path(header), Path(certificate)
    if header.is_symlink() or not header.is_file() or header.name != 'arduino_secrets.h':
        raise ValueError('Select a regular arduino_secrets.h file, not a symlink.')
    if not (header.parent / 'astra_node_uno_r4_ble_PRODUCTION.ino').is_file():
        raise ValueError('Header is not beside the V3 UNO sketch.')
    original = header.read_bytes()
    if len(original) > 131072:
        raise ValueError('Header unexpectedly large.')
    text = original.decode('utf-8')
    root = certificate.read_text(encoding='ascii').strip()
    if root.count('-----BEGIN CERTIFICATE-----') != 1 or root.count('-----END CERTIFICATE-----') != 1:
        raise ValueError('Expected one PEM public certificate.')
    result = replace_ca(text, root).encode('utf-8')
    # Verifier receives only the public certificate, never private header data.
    if verifier(root) is not True:
        raise ValueError('Certificate did not verify Core.')
    if result == original:
        return 'unchanged'
    backup = header.with_name('arduino_secrets.h.before-ota-ca')
    # Exclusive creation avoids overwriting a prior recovery copy.
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(original); f.flush(); os.fsync(f.fileno())
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    temp = None
    try:
        fd, name = tempfile.mkstemp(prefix='.astra-header-', dir=header.parent)
        temp = Path(name)
        os.fchmod(fd, stat.S_IMODE(header.stat().st_mode) & 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(result); f.flush(); os.fsync(f.fileno())
        if header.is_symlink() or header.read_bytes() != original:
            raise ValueError('Header changed while preparing update; original not overwritten.')
        os.replace(temp, header)
        temp = None
    finally:
        if temp is not None: temp.unlink(missing_ok=True)
    return 'updated'

if __name__ == '__main__':
    import sys
    if len(sys.argv) != 3: raise SystemExit('Usage: python3 update_header_ca.py HEADER CERTIFICATE')
    try:
        result = update(sys.argv[1], sys.argv[2])
        print('RESULT:', result.upper())
        if result == 'updated': print('Private backup: arduino_secrets.h.before-ota-ca (keep it private).')
        print('No firmware or board was changed.')
    except Exception as exc:
        # Avoid printing private paths or data.
        print('RESULT: NOT UPDATED. Check the header, certificate, network and backup file.')
        raise SystemExit(2)
