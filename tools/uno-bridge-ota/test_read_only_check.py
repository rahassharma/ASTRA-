import hashlib
import struct
import unittest
import zlib
from read_only_check import EXPECTED, describe

def fixture():
    rows=[]
    for name,(typ,sub,off,size) in EXPECTED.items():
        rows.append(struct.pack('<2sBBII16sI',b'\xaa\x50',typ,sub,off,size,name.encode(),0))
    body=b''.join(rows)
    table=body+b'\xeb\xeb'+b'\xff'*14+hashlib.md5(body).digest()
    return bytearray(table+b'\xff'*(0x3000-len(table)))

class Check(unittest.TestCase):
    def test_known_layout_erased(self):
        lines=describe(fixture())
        self.assertIn('Known 0.6.0 layout: matches', lines)
        self.assertIn('Boot record 1: erased', lines)
    def test_boot_crc(self):
        data=fixture();seq=struct.pack('<I',2)
        data[0x1000:0x1020]=seq+b'\xff'*20+struct.pack('<II',2,zlib.crc32(seq,0xffffffff))
        self.assertIn('Boot record 1: sequence 2, state valid, slot app1',describe(data))
        data[0x101f] ^= 1
        self.assertIn('Boot record 1: invalid or unreadable',describe(data))
    def test_corruption_and_redaction(self):
        data=fixture();data[10]^=1
        with self.assertRaises(ValueError): describe(data)
        data=fixture();data[0x1010:0x1020]=b'secret-example!!'
        self.assertNotIn('secret', ' '.join(describe(data)))
    def test_unfamiliar_layout_no_boot_assumption(self):
        data=fixture();body=bytearray(data[:192]);body[4:8]=struct.pack('<I',0xa000)
        data[:192]=body;data[208:224]=hashlib.md5(body).digest()
        self.assertIn('Boot selection: not interpreted for an unfamiliar layout', describe(data))
    def test_short_read(self):
        with self.assertRaises(ValueError): describe(b'')

if __name__ == '__main__': unittest.main()
