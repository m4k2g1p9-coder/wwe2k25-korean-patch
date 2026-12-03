"""ctypes wrapper for the game's own oo2core_9_win64.dll (Oodle Data 2.9)."""
import ctypes, os

DEFAULT_DLLS = [
    r'F:\Steam\steamapps\common\WWE 2K25\oo2core_9_win64.dll',
]
KRAKEN = 8
LEVEL_NORMAL = 4
LEVEL_OPTIMAL2 = 6


class Oodle:
    def __init__(self, path=None):
        cands = [path] if path else DEFAULT_DLLS
        for p in cands:
            if p and os.path.exists(p):
                self.dll = ctypes.CDLL(p)
                break
        else:
            raise FileNotFoundError('oo2core_9_win64.dll not found')
        c = self.dll.OodleLZ_Compress
        c.restype = ctypes.c_int64
        c.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int64, ctypes.c_void_p, ctypes.c_int,
                      ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int64]
        d = self.dll.OodleLZ_Decompress
        d.restype = ctypes.c_int64
        d.argtypes = [ctypes.c_char_p, ctypes.c_int64, ctypes.c_void_p, ctypes.c_int64, ctypes.c_int, ctypes.c_int,
                      ctypes.c_int, ctypes.c_void_p, ctypes.c_int64, ctypes.c_void_p, ctypes.c_void_p,
                      ctypes.c_void_p, ctypes.c_int64, ctypes.c_int]

    def compress(self, data, compressor=KRAKEN, level=LEVEL_NORMAL):
        out = ctypes.create_string_buffer(len(data) + 274 * ((len(data) + 0x3FFFF) // 0x40000) + 0x1000)
        n = self.dll.OodleLZ_Compress(compressor, data, len(data), out, level, None, None, None, None, 0)
        if n <= 0:
            raise RuntimeError('OodleLZ_Compress failed')
        return out.raw[:n]

    def decompress(self, comp, rawlen):
        out = ctypes.create_string_buffer(rawlen)
        n = self.dll.OodleLZ_Decompress(comp, len(comp), out, rawlen, 1, 0, 0, None, 0, None, None, None, 0, 3)
        if n != rawlen:
            raise RuntimeError('OodleLZ_Decompress failed (%d != %d)' % (n, rawlen))
        return out.raw
