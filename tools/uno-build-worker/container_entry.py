"""One-job container entrypoint. Standard input/output carry secrets; no logs."""
import json
import sys

from worker import build_one

MAX_REQUEST = 720000
FIELDS = {'device','token','ssid','password','version','ca_pem','source_sha256','bundle_sha256','ping_host','timeout'}


def main():
    try:
        payload = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(payload) > MAX_REQUEST:
            raise ValueError('request too large')
        args = json.loads(payload)
        if not isinstance(args, dict) or (not FIELDS <= set(args) or set(args)-FIELDS-{'source_b64','header_overrides'}):
            raise ValueError('invalid request')
        image = build_one(**args)
        sys.stdout.buffer.write(image)
        sys.stdout.buffer.flush()
    except Exception:
        # Compiler output and exceptions may contain private data.
        sys.stderr.write('Build failed.\n')
        sys.exit(1)

if __name__ == '__main__':
    main()
