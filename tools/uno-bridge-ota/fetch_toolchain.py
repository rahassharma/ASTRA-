"""Cache the pinned Arduino ESP32 tools with verified TLS and manifest hashes.

Run from the pinned esp32/tools directory before upstream get.py. The pinned
upstream script otherwise fetches some archives without TLS verification.
"""
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

manifest = json.loads(Path('../package/package_esp32_index.template.json').read_text())
dest = Path('dist')
dest.mkdir(exist_ok=True)
for tool in manifest['packages'][0]['tools']:
    systems = [x for x in tool['systems'] if x['host'] == 'x86_64-pc-linux-gnu']
    if not systems:
        continue
    item, = systems
    algorithm, expected = item['checksum'].split(':', 1)
    if algorithm.upper() != 'SHA-256':
        raise ValueError('Unsupported checksum algorithm')
    target = dest / item['archiveFileName']
    print('Fetching', target.name, flush=True)
    digest = hashlib.sha256()
    with urlopen(item['url'], timeout=120) as response, target.open('wb') as output:
        while block := response.read(1024 * 1024):
            output.write(block)
            digest.update(block)
    if digest.hexdigest().lower() != expected.lower():
        target.unlink()
        raise ValueError('Tool checksum mismatch')
