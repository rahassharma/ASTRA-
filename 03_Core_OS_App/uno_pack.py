"""Arduino UNO R4 OTA container encoder using valid LZSS literal tokens."""
import zlib

MAX_UNO = 0x40000 - 0x4000

def package(raw):
    if not isinstance(raw, bytes) or not 64 <= len(raw) <= MAX_UNO:
        raise ValueError('Invalid UNO application image.')
    sp=int.from_bytes(raw[:4],'little'); pc=int.from_bytes(raw[4:8],'little')
    if not (0x20000000 < sp <= 0x20008000 and sp % 4 == 0 and pc & 1 and 0x4001 <= pc < 0x4000 + len(raw)):
        raise ValueError('Invalid UNO application vector table.')
    encoded=bytearray();bits=count=0
    for byte in raw:
        bits=(bits<<9)|(0x100|byte);count+=9
        while count>=8:
            count-=8;encoded.append((bits>>count)&255)
        bits &= (1<<count)-1
    if count:encoded.append((bits<<(8-count))&255)
    result=bytearray(20)+encoded
    result[:4]=(len(result)-8).to_bytes(4,'little')
    result[8:12]=(0x23411002).to_bytes(4,'little')
    result[19]=64
    result[4:8]=zlib.crc32(result[8:]).to_bytes(4,'little')
    return bytes(result)
