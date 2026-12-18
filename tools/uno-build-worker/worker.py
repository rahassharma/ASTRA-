"""Isolated UNO per-device build primitive; not a network service or production worker.

Calling code must authenticate requests, protect credentials and the returned BIN,
provide sandboxing and pin the toolchain/source. Never run user-supplied sketches
in a privileged service. A successful compile is not permission to install.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile

from cryptography import x509

ROOT = Path(__file__).resolve().parents[2]
SKETCH = ROOT / '03_Core_OS_App/astra_node_uno_r4_ble_PRODUCTION/astra_node_uno_r4_ble_PRODUCTION.ino'
FQBN = 'arduino:renesas_uno:unor4wifi'
MAX_IMAGE = 0x40000 - 0x4000
SOURCE_FILES = (SKETCH.name, 'wifi_ble.h', 'wifi_store.h')
IMPLEMENTATION_FILES = ('worker.py', 'container_entry.py')


def read_bundle():
    """Read the fixed inputs once so validation and compilation use the same bytes."""
    bundle={name:(SKETCH.parent / name).read_bytes() for name in SOURCE_FILES}
    bundle.update({name:(Path(__file__).parent / name).read_bytes() for name in IMPLEMENTATION_FILES})
    return bundle


def bundle_digest(bundle=None):
    """Bind fixed sketch files and worker implementation, not only the .ino."""
    if bundle is None: bundle=read_bundle()
    digest = hashlib.sha256(b'ASTRA-UNO-SOURCE-BUNDLE/1\0')
    for name in SOURCE_FILES + IMPLEMENTATION_FILES:
        data = bundle[name]
        encoded = name.encode('ascii')
        digest.update(len(encoded).to_bytes(2, 'big'))
        digest.update(encoded)
        digest.update(len(data).to_bytes(8, 'big'))
        digest.update(data)
    return digest.hexdigest()


def _c_string(value: str, maximum: int, *, empty=False) -> str:
    if not isinstance(value, str) or '\0' in value:
        raise ValueError('Invalid configuration field.')
    try:
        raw = value.encode('utf-8')
    except UnicodeEncodeError:
        raise ValueError('Invalid configuration encoding.') from None
    if len(raw) > maximum or (not raw and not empty):
        raise ValueError('Invalid configuration field length.')
    # Octal escape every byte to prevent preprocessor injection and avoid C's
    # variable-length hexadecimal escapes. Never return secrets in exceptions.
    return '"' + ''.join('\\%03o' % c for c in raw) + '"'


def validate_header_overrides(value):
    """Allow only non-secret V4 calibration/polarity defines; never arbitrary C."""
    if value in (None, ''): return ''
    if not isinstance(value,str) or len(value)>400:
        raise ValueError('Invalid non-secret header settings.')
    allowed={'ASTRA_MOISTURE_AIR_RAW','ASTRA_MOISTURE_WATER_RAW','ASTRA_RELAY_ACTIVE_LOW'}
    values={}
    for line in value.splitlines():
        if not line.strip():continue
        match=re.fullmatch(r'\s*#define\s+(ASTRA_[A-Z_]+)\s+([0-9]{1,5})\s*',line)
        if not match or match.group(1) not in allowed or match.group(1) in values:
            raise ValueError('Header may contain only the three supported non-secret settings.')
        values[match.group(1)]=int(match.group(2))
    if set(values)!=allowed:
        raise ValueError('Provide air calibration, water calibration and relay polarity.')
    dry,wet,relay=(values['ASTRA_MOISTURE_AIR_RAW'],values['ASTRA_MOISTURE_WATER_RAW'],values['ASTRA_RELAY_ACTIVE_LOW'])
    if not (0<=wet<dry<=16383 and relay in (0,1)):
        raise ValueError('Use 14-bit calibration values with dry greater than wet, and relay polarity 0 or 1.')
    return ''.join(f'#define {name} {values[name]}\n' for name in sorted(allowed))


def make_header(device, token, ssid, password, version, ca_pem, ping_host=None, header_overrides=None):
    if not isinstance(device, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', device):
        raise ValueError('Invalid device ID.')
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        raise ValueError('Invalid enrollment token.')
    if not isinstance(version, str) or not re.fullmatch(r'(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})', version):
        raise ValueError('Invalid firmware version.')
    if not isinstance(ca_pem, str) or len(ca_pem) > 8192:
        raise ValueError('Invalid OTA trust certificate.')
    try:
        # A parseable certificate is not proof that it trusts the OTA endpoint.
        x509.load_pem_x509_certificate(ca_pem.encode('ascii'))
    except (ValueError, UnicodeEncodeError):
        raise ValueError('Invalid OTA trust certificate.') from None
    lines = [
        '#pragma once',
        '#define SECRET_SSID ' + _c_string(ssid, 32),
        '#define SECRET_PASS ' + _c_string(password, 64, empty=True),
        '#define ASTRA_DEVICE_ID ' + _c_string(device, 64),
        '#define ASTRA_DEVICE_TOKEN ' + _c_string(token, 43),
        '#define ASTRA_FIRMWARE_VERSION ' + _c_string(version, 32),
        '#define ASTRA_ENABLE_OTA 1',
        'static const char ASTRA_ROOT_CA[] = ' + _c_string(ca_pem, 8192) + ';',
    ]
    if ping_host is not None:
        if not isinstance(ping_host, str) or len(ping_host)>127 or not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?', ping_host) or '..' in ping_host:
            raise ValueError('Invalid Firebase ping host.')
        lines.append('#define ASTRA_FIREBASE_PING_HOST ' + _c_string(ping_host, 127))
    lines.append('#define ASTRA_ENABLE_CREDENTIAL_SYNC 1')
    lines.append('#define ASTRA_ENABLE_WIFI_PROVISIONING 1')
    lines.append(validate_header_overrides(header_overrides).rstrip('\n'))
    return ('\n'.join(lines) + '\n').encode('ascii')


def build_one(*, device, token, ssid, password, version, ca_pem, source_sha256, bundle_sha256,
              arduino_cli='arduino-cli', timeout=300, ping_host=None, source_b64=None, header_overrides=None):
    """Build a digest-checked sketch with fixed headers in a private temporary directory.

    Result is raw application BIN containing secrets. Caller must isolate this
    process and handle output as secret. The compiler and its libraries are
    trusted local configuration, never a value supplied by a remote requester.
    """
    header = make_header(device, token, ssid, password, version, ca_pem, ping_host, header_overrides)
    bundle = read_bundle()
    source = bundle[SKETCH.name]
    if source_b64 is not None:
        if not isinstance(source_b64,str) or len(source_b64)>700000:
            raise ValueError('Invalid uploaded sketch.')
        try:
            source=base64.b64decode(source_b64,validate=True)
            if not 0<len(source)<=512*1024 or b'\0' in source:raise ValueError()
            source.decode('utf-8')
        except (ValueError,UnicodeDecodeError):raise ValueError('Invalid uploaded sketch.') from None
    if header_overrides and b'ASTRA_MANAGED_HEADER_OVERRIDES_V1' not in source:
        raise ValueError('Selected sketch does not support these header settings.')
    if not isinstance(source_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', source_sha256) or not hmac.compare_digest(hashlib.sha256(source).hexdigest(), source_sha256):
        raise ValueError('Selected sketch digest does not match its source.')
    if not isinstance(bundle_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', bundle_sha256) or not hmac.compare_digest(bundle_digest(bundle), bundle_sha256):
        raise ValueError('Approved source bundle does not match the worker source.')
    if not 1 <= timeout <= 1800:
        raise ValueError('Invalid build timeout.')
    with tempfile.TemporaryDirectory(prefix='astra-build-') as tmp:
        root = Path(tmp)
        sketch = root / SKETCH.stem
        sketch.mkdir(mode=0o700)
        (sketch / SKETCH.name).write_bytes(source)
        # Fixed trusted support headers, never supplied by a remote request.
        for name in ('wifi_ble.h','wifi_store.h'):
            (sketch / name).write_bytes(bundle[name])
        secret = sketch / 'arduino_secrets.h'
        fd = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(header)
        out = root / 'output'
        out.mkdir(mode=0o700)
        build = root / 'build'
        build.mkdir(mode=0o700)
        cmd = [arduino_cli, 'compile', '--fqbn', FQBN, '--build-path', str(build), '--output-dir', str(out), str(sketch)]
        try:
            # The trusted compiler needs toolchain paths, not the backend's vault,
            # Supabase, Firebase, or signing secrets. This is defense in depth,
            # not OS sandboxing: same-user processes can still read local files.
            allowed = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'SYSTEMROOT',
                       'ARDUINO_DIRECTORIES_DATA', 'ARDUINO_DIRECTORIES_DOWNLOADS',
                       'ARDUINO_DIRECTORIES_USER')
            env = {key: os.environ[key] for key in allowed if key in os.environ}
            env['TMPDIR'] = str(root)
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True, env=env)
        except OSError:
            raise RuntimeError('Arduino build worker could not start.') from None
        try:
            status = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise RuntimeError('Arduino build timed out.') from None
        if status != 0:
            raise RuntimeError('Arduino build failed; inspect sanitized worker diagnostics.')
        result = out / (SKETCH.name + '.bin')
        if result.is_symlink() or not result.is_file() or result.stat().st_size > MAX_IMAGE:
            raise RuntimeError('Arduino build did not produce a valid application BIN.')
        image = result.read_bytes()
        if len(image) < 64:
            raise RuntimeError('Arduino build did not produce a valid application BIN.')
        sp = int.from_bytes(image[:4], 'little')
        entry = int.from_bytes(image[4:8], 'little')
        if not (0x20000000 < sp <= 0x20008000 and sp % 4 == 0 and entry & 1 and 0x4001 <= entry < 0x4000 + len(image)):
            raise RuntimeError('Arduino build has an invalid application vector table.')
        return image
