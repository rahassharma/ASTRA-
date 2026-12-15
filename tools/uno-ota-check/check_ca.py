#!/usr/bin/env python3
"""Local-only ASTRA OTA root certificate check; never sends header or credentials.

Tests the current server certificate using the OTA root in the selected local
header. Mac TLS behavior is not identical to the board, and the file might not
be the one compiled into the installed sketch.
"""
import re
import socket
import ssl
import sys
from pathlib import Path

CORE_HOST = 'astra-1-uf7q.onrender.com'


def get_ota_ca(text):
    # The ASTRA setup tool generates a C++ raw string literal with a PEM body.
    pattern = r'^[ \t]*(?:static\s+)?const\s+char\s+ASTRA_ROOT_CA\s*\[\s*\]\s*=\s*R"([A-Za-z0-9_]*)\((.*?)\)\1"\s*;'
    matches = list(re.finditer(pattern, text, re.MULTILINE | re.DOTALL))
    if len(matches) != 1:
        raise ValueError('Expected one ASTRA_ROOT_CA C++ raw string in the selected header.')
    root = matches[0].group(2).strip()
    if root.count('-----BEGIN CERTIFICATE-----') != 1 or root.count('-----END CERTIFICATE-----') != 1:
        raise ValueError('Expected one public PEM certificate in ASTRA_ROOT_CA.')
    try:
        ssl.PEM_cert_to_DER_cert(root)
    except ValueError:
        raise ValueError('ASTRA_ROOT_CA is not a valid PEM certificate.') from None
    return root + '\n'


def check_tls(root, host=CORE_HOST, port=443, timeout=12):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=root)
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with context.wrap_socket(sock, server_hostname=host):
            return True


def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python3 check_ca.py /path/to/arduino_secrets.h')
    try:
        text = Path(sys.argv[1]).read_text(encoding='utf-8')
        root = get_ota_ca(text)
    except (OSError, UnicodeError, ValueError) as e:
        print('CHECK COULD NOT RUN:', 'cannot read header' if isinstance(e, OSError) else str(e))
        return 2
    try:
        check_tls(root)
    except ssl.SSLCertVerificationError:
        print('RESULT: NOT TRUSTED. This header certificate did not verify the current Core server on this Mac.')
        return 1
    except (ssl.SSLError, OSError, TimeoutError):
        print('RESULT: INCONCLUSIVE. Could not complete the TLS connection from this Mac.')
        return 2
    print('RESULT: TRUSTED. This header certificate verified the current Core server on this Mac.')
    print('This does not prove the installed board uses this header or that its TLS implementation will succeed.')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
