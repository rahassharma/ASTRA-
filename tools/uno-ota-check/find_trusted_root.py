#!/usr/bin/env python3
"""Find a public system-root anchor for Core; does not read private headers.

Requires macOS security CLI for real use. No board access or flash operations.
"""
import hashlib
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys

HOST = 'astra-1-uf7q.onrender.com'
ROOTS = '/System/Library/Keychains/SystemRootCertificates.keychain'


def certificates(bundle):
    return re.findall(r'-----BEGIN CERTIFICATE-----\s*.*?-----END CERTIFICATE-----', bundle, re.DOTALL)


def verified_root(bundle, host=HOST, port=443):
    trusted = {ssl.PEM_cert_to_DER_cert(pem): pem for pem in certificates(bundle)}
    if not trusted:
        raise ValueError('No system roots available.')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=bundle)
    with socket.create_connection((host, port), timeout=12) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as tls:
            if hasattr(tls, 'get_verified_chain'):
                chain = tls.get_verified_chain()
            else:
                chain = tls._sslobj.get_verified_chain()
            if not chain:
                raise ValueError('No verified chain returned.')
            last = chain[-1]
            if not isinstance(last, bytes):
                last = last.public_bytes()
            if isinstance(last, str):
                last = ssl.PEM_cert_to_DER_cert(last)
            pem = trusted.get(last)
            if not pem:
                raise ValueError('Verified chain does not end at an exported system root.')
    # A second handshake with only this root rules out accidentally using an
    # intermediate or a root that cannot independently validate this server.
    only_root = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    only_root.load_verify_locations(cadata=pem)
    with socket.create_connection((host, port), timeout=12) as sock:
        with only_root.wrap_socket(sock, server_hostname=host):
            pass
    return pem + '\n'


def main():
    if sys.platform != 'darwin':
        raise SystemExit('Run this helper on macOS.')
    try:
        result = subprocess.run(['security','find-certificate','-a','-p',ROOTS],
                                check=True, capture_output=True, text=True, timeout=30)
        pem = verified_root(result.stdout)
        output = Path.home() / 'Downloads' / 'ASTRA-Core-OTA-root.pem'
        # Never overwrite a file, and never write the private sketch header.
        with open(output, 'x', encoding='ascii') as f:
            f.write(pem)
        print('Public certificate saved to Downloads/ASTRA-Core-OTA-root.pem')
        print('SHA256:', hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest())
        print('No board or sketch was changed. Do not flash until the build is verified.')
    except FileExistsError:
        print('A file with that name already exists; it was not overwritten.')
        return 2
    except (OSError, subprocess.SubprocessError, ssl.SSLError, ValueError, AttributeError):
        print('Could not identify and verify a macOS system-trusted root; nothing was written.')
        return 2
    return 0

if __name__ == '__main__': raise SystemExit(main())
