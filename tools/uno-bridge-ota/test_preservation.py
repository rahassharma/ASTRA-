"""Simulation only: prove candidate sector ranges do not overlap known data."""
import random
import unittest
from package_bridge import EXPECTED, app_write_range, parse_layout

LAYOUT = '''\
otadata,data,ota,0x9000,0x2000,
cert,data,0x06,0xB000,0x45000,
app0,app,ota_0,0x50000,0x190000,
app1,app,ota_1,0x1E0000,0x190000,
spiffs,data,spiffs,0x370000,0x80000,
nvs,data,nvs,0x3F0000,0x10000,
'''

class FlashModel(unittest.TestCase):
    def test_layout_mismatch_fails_closed(self):
        self.assertEqual(parse_layout(LAYOUT), EXPECTED)
        with self.assertRaises(ValueError):
            parse_layout(LAYOUT.replace('0x3F0000','0x3E0000'))
        with self.assertRaises(ValueError):
            parse_layout(LAYOUT + 'app0,app,ota_0,0x50000,0x190000,\n')

    def test_app_write_sector_erase_never_touches_other_regions(self):
        rng = random.Random(123)
        original = rng.randbytes(0x400000)
        for slot in ('app0', 'app1'):
            for size in (1, 4095, 4096, 4097, 0x190000):
                start, end = app_write_range(slot, size)
                flash = bytearray(original)
                flash[start:end] = b'\xff' * (end-start)
                flash[start:start+size] = b'\xa5' * size
                self.assertEqual(flash[:start], original[:start])
                self.assertEqual(flash[end:], original[end:])
                for region in ('otadata', 'cert', 'spiffs', 'nvs'):
                    offset, length = EXPECTED[region]
                    self.assertEqual(flash[offset:offset+length], original[offset:offset+length])
                other = 'app1' if slot == 'app0' else 'app0'
                offset, length = EXPECTED[other]
                self.assertEqual(flash[offset:offset+length], original[offset:offset+length])

    def test_invalid_ranges_fail_closed(self):
        for slot, size in [('app0',0), ('app1',0x190001), ('nvs',1), ('app0',-1)]:
            with self.assertRaises(ValueError):
                app_write_range(slot,size)

if __name__ == '__main__':
    unittest.main()
