"""Exercise esptool 4.8.1's real write logic against a simulated ESP flash.

No serial connection or hardware. This is not a validated installation method.
"""
from contextlib import redirect_stdout
import hashlib
import io
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import esptool
from esptool import cmds
from esptool.util import FatalError
from package_bridge import EXPECTED

class File(io.BytesIO):
    name = 'synthetic.bin'

class SimulatedFlash:
    CHIP_NAME = 'ESP32-S3'
    FLASH_SECTOR_SIZE = 0x1000
    FLASH_WRITE_SIZE = 0x400
    BOOTLOADER_FLASH_OFFSET = 0
    WRITE_FLASH_ATTEMPTS = 2
    IS_STUB = False
    secure_download_mode = False
    def __init__(self):
        self.flash = bytearray(b'\x52' * 0x400000)
        self.begin_calls = []
    def get_secure_boot_enabled(self): return False
    def get_encrypted_download_disabled(self): return False
    def get_flash_encryption_enabled(self): return False
    def flash_begin(self, size, address, **kwargs):
        self.begin_calls.append((size,address))
        end = (address + size + 4095) // 4096 * 4096
        self.flash[address:end] = b'\xff' * (end-address)
        self.address = address
        return (size + self.FLASH_WRITE_SIZE - 1) // self.FLASH_WRITE_SIZE
    def flash_block(self, block, sequence):
        if getattr(self, 'fail_after_first', False) and sequence == 1:
            raise FatalError('simulated power loss')
        address = self.address + sequence * self.FLASH_WRITE_SIZE
        self.flash[address:address+len(block)] = block
    def flash_md5sum(self, address, size):
        return hashlib.md5(self.flash[address:address+size]).hexdigest()

class EsptoolScope(unittest.TestCase):
    def test_app_slot_scope(self):
        self.assertEqual(esptool.__version__, '4.8.1')
        for slot in ('app0', 'app1'):
            for size in (4, 4097, 0x190000):
                start, capacity = EXPECTED[slot]
                device = SimulatedFlash()
                args = SimpleNamespace(
                    compress=False, no_compress=True, no_stub=True, force=False,
                    encrypt=False, encrypt_files=None, flash_size='keep', erase_all=False,
                    addr_filename=[(start, File(b'\xa5' * size))],
                    flash_mode='keep', flash_freq='keep', verify=False,
                )
                with patch.object(cmds, 'detect_flash_size', return_value='4MB'), \
                     patch.object(cmds, 'LoadFirmwareImage', side_effect=FatalError('synthetic')), \
                     redirect_stdout(io.StringIO()):
                    cmds.write_flash(device,args)
                self.assertEqual(device.begin_calls[0][1],start)
                self.assertLessEqual(device.begin_calls[0][0],capacity)
                self.assertEqual(device.flash[start:start+size], b'\xa5'*size)
                for name in ('otadata','cert','spiffs','nvs', 'app1' if slot=='app0' else 'app0'):
                    offset, length = EXPECTED[name]
                    self.assertEqual(device.flash[offset:offset+length],b'\x52'*length,name)

    def test_interrupted_write_preserves_modelled_data_but_breaks_app(self):
        start, _ = EXPECTED['app0']
        device = SimulatedFlash()
        device.fail_after_first = True
        args = SimpleNamespace(
            compress=False, no_compress=True, no_stub=True, force=False,
            encrypt=False, encrypt_files=None, flash_size='keep', erase_all=False,
            addr_filename=[(start, File(b'\xa5' * 8192))],
            flash_mode='keep', flash_freq='keep', verify=False,
        )
        with patch.object(cmds, 'detect_flash_size', return_value='4MB'), \
             patch.object(cmds, 'LoadFirmwareImage', side_effect=FatalError('synthetic')), \
             redirect_stdout(io.StringIO()), self.assertRaises(FatalError):
            cmds.write_flash(device, args)
        # Selected app is damaged: preserving data != preserving availability.
        self.assertNotEqual(device.flash[start:start+8192], b'\x52'*8192)
        for name in ('otadata', 'cert', 'spiffs', 'nvs', 'app1'):
            offset, length = EXPECTED[name]
            self.assertEqual(device.flash[offset:offset+length], b'\x52'*length)

if __name__ == '__main__': unittest.main()
