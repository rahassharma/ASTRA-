"""Validate marker placement in CI-built test-only Arduino binaries."""
from pathlib import Path
import sys
from make_candidate import MARKER

def image(folder):
    paths = [p for p in Path(folder).glob('*.bin') if 'with_bootloader' not in p.name]
    if len(paths) != 1:
        raise ValueError('Expected exactly one application .bin in each build directory.')
    return paths[0].read_bytes()

if __name__ == '__main__':
    boot, common = map(image, sys.argv[1:])
    if boot.count(MARKER) != 1 or common.count(MARKER) != 0:
        raise SystemExit('Candidate marker missing, duplicated, or present in common image.')
    print('Test-only bootstrap has one marker; common image has none.')
