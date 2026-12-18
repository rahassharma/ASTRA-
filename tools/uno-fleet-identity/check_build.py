"""Validate and personalize CI-built test-only Arduino binaries; never install."""
from pathlib import Path
import sys
import tempfile
from make_candidate import MARKER
from personalize import personalize, record


def image(folder):
    paths = [p for p in Path(folder).glob('*.bin') if 'with_bootloader' not in p.name]
    if len(paths) != 1:
        raise ValueError('Expected exactly one application .bin in each build directory.')
    return paths[0]

if __name__ == '__main__':
    boot_path, common_path = map(image, sys.argv[1:])
    boot, common = boot_path.read_bytes(), common_path.read_bytes()
    if boot.count(MARKER) != 1 or common.count(MARKER) != 0 or common.count(b'ASTRA-COMMON-IDENTITY-V1:CORE') != 1:
        raise SystemExit('Candidate marker missing, duplicated, or present in common image.')
    manifest = [dict(device=name, token='x'*43, ssid='ci-only', password='fixture') for name in ('ci-one','ci-two')]
    with tempfile.TemporaryDirectory() as tmp:
        output=Path(tmp)/'private'
        if personalize(boot_path,manifest,output) != 2: raise SystemExit('Personalization failed.')
        pos=boot.index(MARKER)
        first=(output/'ci-one.bin').read_bytes(); second=(output/'ci-two.bin').read_bytes()
        if first[pos:pos+len(MARKER)] != record(manifest[0]) or second[pos:pos+len(MARKER)] != record(manifest[1]):
            raise SystemExit('Incorrect personalized record.')
        if first == second or first[:pos] != boot[:pos] or first[pos+len(MARKER):] != boot[pos+len(MARKER):]:
            raise SystemExit('Unexpected modification to template.')
        if b'ci-one' in common or b'ci-two' in common:
            raise SystemExit('Common image unexpectedly contains test identities.')
    print('Test-only bootstrap has one marker; two personalized binaries differ; common image has no marker.')
