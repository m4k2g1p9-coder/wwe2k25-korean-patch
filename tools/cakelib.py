"""Minimal reader/writer for Yuke's/2K 'cake' archives (FDIR v9.3, WWE 2K25).

Standard library only. Header/TOC encryption (XORCRC) and per-file data
mangling (first 0x100 bytes) are implemented; the per-cake main key itself is
derived from the file name by a complex routine (ChaCha20+SFMT+custom hash),
which is NOT reimplemented here: known keys are in KNOWN_KEYS (taken from
Bakery.CLI logs), or pass key explicitly.
"""
import struct, os

KNOWN_KEYS = {  # from Bakery.CLI 2.0.1 logs; validated by section CRCs
    'bakedfile00.cak': 0x2A158AB8, 'bakedfile01.cak': 0x2A158AB8,
    'bakedfile02.cak': 0x976D8958, 'bakedfile03.cak': 0x976D8958,
    'bakedfile50.cak': 0xAE0B193A, 'bakedfile51.cak': 0xAE0B193A,
    'bakedfile52.cak': 0x25ED8EBC,
    'bakedfile56.cak': 0x3B340725, 'bakedfile57.cak': 0x3B340725,
    'bakedfile60.cak': 0x9BF4B101, 'bakedfile61.cak': 0x9BF4B101,
    'bakedfile62.cak': 0xAD471170, 'bakedfile80.cak': 0xA8BA23F9,
    'bakedfile90.cak': 0x13FFB345, 'bakedfile100.cak': 0x1B6082C8,
}

SECTOR = 0x400

# ---------------------------------------------------------------- crc32c
_T = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ 0x82F63B78 if _c & 1 else _c >> 1
    _T.append(_c)


def crc32c_raw(crc, data):
    """CRC32C instruction semantics (no pre/post inversion)."""
    t = _T
    for b in data:
        crc = t[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc


def crc32c(data):
    return crc32c_raw(0xFFFFFFFF, data) ^ 0xFFFFFFFF


def fnv64i(s):
    h = 0xCBF29CE484222325
    for ch in s:
        h ^= ord(ch.lower())
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h

# ---------------------------------------------------------------- crypto


def xorcrc_decrypt(buf, key):
    """In-place decrypt (bytearray). Returns crc32c of plaintext."""
    n = len(buf)
    last = key
    full = n // 8
    words = list(struct.unpack_from('<%dI' % (full * 2), buf, 0))
    out = []
    for i in range(full):
        v1, v2 = words[2 * i], words[2 * i + 1]
        out.append(v1 ^ last)
        out.append(v2 ^ v1)
        last = v2
    struct.pack_into('<%dI' % (full * 2), buf, 0, *out)
    for i in range(full * 8, n):
        buf[i] ^= last & 0xFF
        last ^= buf[i]
    return crc32c(bytes(buf))


def xorcrc_encrypt(buf, key):
    """In-place encrypt (bytearray). Returns crc32c of plaintext."""
    crc = crc32c(bytes(buf))
    n = len(buf)
    last = key
    full = n // 8
    words = list(struct.unpack_from('<%dI' % (full * 2), buf, 0))
    out = []
    for i in range(full):
        p0, p1 = words[2 * i], words[2 * i + 1]
        c0 = p0 ^ last
        c1 = p1 ^ c0
        out += [c0, c1]
        last = c1
    struct.pack_into('<%dI' % (full * 2), buf, 0, *out)
    for i in range(full * 8, n):
        p = buf[i]
        buf[i] = p ^ (last & 0xFF)
        last ^= p
    return crc


def scramble(bs, key):
    """String scrambling (self-inverse). key = offset of the length byte."""
    return bytes(b ^ ((i + (key >> (8 * (i % 4)))) & 0xFF) for i, b in enumerate(bs))


def _scramble_gen_seed(bs):
    v = 0
    for b in bs:
        v = ((v << 4) + b) & 0xFFFFFFFF
        v = (v ^ ((v & 0xF0000000) >> 24)) & 0x0FFFFFFF
    return v


def file_mangling_key_v93(main_key, comp_size, data_offset):
    M32 = 0xFFFFFFFF
    M64 = 0xFFFFFFFFFFFFFFFF
    combined = (~(data_offset ^ main_key)) & M64
    th = struct.pack('<IIQII', main_key, (~comp_size) & M32, combined, comp_size, (~main_key) & M32)
    th += struct.pack('<I', crc32c_raw((combined >> 32) & M32, struct.pack('<I', combined & M32)))
    th += struct.pack('<I', crc32c_raw((~main_key) & M32, struct.pack('<I', comp_size)))
    h = 0xCBF29CE484222325
    for b in th:
        sb = b - 256 if b >= 128 else b
        h = ((sb ^ h) * 0x100000001B3) & M64
    return (~_scramble_gen_seed(struct.pack('<Q', h))) & M32


def _rotr8(v, n):
    n &= 7
    return ((v >> n) | (v << (8 - n))) & 0xFF


def _rotl8(v, n):
    n &= 7
    return ((v << n) | (v >> (8 - n))) & 0xFF


def _cs_mod(a, m):  # C# remainder semantics (sign of dividend)
    r = abs(a) % m
    return -r if a < 0 else r


def file_data_decrypt(buf, key, comp_size):
    for i in range(min(comp_size, 0x100)):
        kb = (key >> (8 * ((i + 1) % 4))) & 0xFF
        v = _rotr8(buf[i], _cs_mod(i - 1, 8) ^ 0xD)
        v = _rotl8((v ^ (i - 1 + kb)) & 0xFF, (i + 1) % 8)
        buf[i] = v


def file_data_encrypt(buf, key, comp_size):
    for i in range(min(comp_size, 0x100)):
        kb = (key >> (8 * ((i + 1) % 4))) & 0xFF
        v = _rotr8(buf[i], (i + 1) % 8)
        v ^= (i - 1 + kb) & 0xFF
        buf[i] = _rotl8(v, _cs_mod(i - 1, 8) ^ 0xD)

# ---------------------------------------------------------------- structures


class FileEntry:
    __slots__ = ('str_off', 'parent', 'comp_size', 'restype', 'offset', 'exp_size',
                 'flags', 'chunks', 'name', 'path', 'index')

    @property
    def compressed(self):
        return self.flags & 0xFF

    @property
    def encrypted(self):
        return (self.flags >> 8) & 0xFF

    @property
    def sectors_per_chunk(self):
        return (self.flags >> 16) & 0x3FFF

    def pack(self):
        b = struct.pack('<IIIIQIHI', self.str_off, self.parent, self.comp_size, self.restype,
                        self.offset, self.exp_size, len(self.chunks), self.flags)
        return b + struct.pack('<%dI' % len(self.chunks), *self.chunks)


class DirEntry:
    __slots__ = ('hash', 'str_off', 'pad1', 'pad2', 'subdirs', 'files', 'name')

    def pack(self):
        b = struct.pack('<QIHHHH', self.hash, self.str_off, len(self.subdirs), self.pad1,
                        len(self.files), self.pad2)
        return b + struct.pack('<%dI' % (len(self.subdirs) + len(self.files)), *(self.subdirs + self.files))


class Cake:
    def __init__(self, path, key=None, force_plain=False):
        self.path = path
        self.fname = os.path.basename(path)
        f = self.f = open(path, 'rb')
        hdr = f.read(0x5C)
        if hdr[:4] != b'FDIR':
            raise ValueError('not FDIR')
        self.vmaj, self.vmin = hdr[4], hdr[5]
        self.hflags = struct.unpack_from('<H', hdr, 6)[0]
        self.type = (self.hflags >> 8) & 0x7F
        self.unk_lo = self.hflags & 0xFF
        self.encrypted = bool(self.hflags >> 15) and not force_plain
        if self.encrypted:
            if key is None:
                key = KNOWN_KEYS.get(self.fname.lower())
            if key is None:
                raise ValueError('need key for ' + self.fname)
        self.key = key or 0
        info = bytearray(hdr[8:0x5C])
        if self.encrypted:
            xorcrc_decrypt(info, self.key)
        v = struct.unpack('<3I15I3I', info)
        self.nfiles, self.ndirs, self.nchunks = v[0:3]
        self.sections = [tuple(v[3 + 3 * i:6 + 3 * i]) for i in range(5)]  # (size, crc, offset)
        self.pad1, self.pad2, self.toc_size = v[18:21]
        self.raw_info = bytes(info)
        secs = []
        self.crc_ok = []
        for size, crc, off in self.sections:
            f.seek(off)
            d = bytearray(f.read(size))
            if self.encrypted:
                c = xorcrc_decrypt(d, self.key)
                self.crc_ok.append(c == crc)
            else:
                self.crc_ok.append(None)
            secs.append(bytes(d))
        self.sec_plain = secs
        self._parse(secs)

    def _parse(self, secs):
        self.dir_lut = [struct.unpack_from('<QI', secs[0], i * 12) for i in range(self.ndirs)]
        self.file_lut = [struct.unpack_from('<QI', secs[1], i * 12) for i in range(self.nfiles)]
        files = []
        p = 0
        s = secs[2]
        for i in range(self.nfiles):
            e = FileEntry()
            (e.str_off, e.parent, e.comp_size, e.restype, e.offset, e.exp_size, nch,
             e.flags) = struct.unpack_from('<IIIIQIHI', s, p)
            p += 0x22
            e.chunks = list(struct.unpack_from('<%dI' % nch, s, p))
            p += 4 * nch
            e.index = i
            files.append(e)
        self.files_tail = s[p:]
        self.files = files
        dirs = []
        p = 0
        s = secs[3]
        for i in range(self.ndirs):
            d = DirEntry()
            d.hash, d.str_off, nsub, d.pad1, nfil, d.pad2 = struct.unpack_from('<QIHHHH', s, p)
            p += 0x14
            idx = list(struct.unpack_from('<%dI' % (nsub + nfil), s, p))
            p += 4 * (nsub + nfil)
            d.subdirs, d.files = idx[:nsub], idx[nsub:]
            dirs.append(d)
        self.dirs = dirs
        # strings
        s = secs[4]
        self.strings = {}
        p = 0
        first = True
        while p < len(s):
            off = p
            ln = s[p]
            raw = s[p + 1:p + 1 + ln]
            if self.encrypted:
                raw = scramble(raw, off)
            p += ln + 2
            if first:
                self.base_dir = raw.decode('latin1')
                first = False
                continue
            self.strings[off] = raw.decode('latin1')
        for d in dirs:
            d.name = self.strings.get(d.str_off)
        for e in files:
            e.name = self.strings.get(e.str_off)
            dn = dirs[e.parent].name
            e.path = (dn + '/' + e.name) if dn else e.name
            e.path = e.path.replace('\\', '/')
        self.lut_by_hash = {h: fl for h, fl in self.file_lut}

    def read_raw(self, e):
        """Raw stored bytes (decrypted if needed), still compressed."""
        size = e.chunks[-1] if e.chunks else e.comp_size
        self.f.seek(e.offset)
        d = bytearray(self.f.read(size))
        if e.encrypted & 1:
            k = file_mangling_key_v93(self.key, e.comp_size, e.offset)
            file_data_decrypt(d, k, e.comp_size)
        return bytes(d)

    def extract(self, e, oodle):
        """Fully decoded file contents (mirrors Bakery ExtractChunked for v9.x)."""
        if e.comp_size == 0:
            return b''
        raw = self.read_raw(e)
        if not e.compressed:
            return raw
        dec_chunk = e.sectors_per_chunk * SECTOR
        out = []
        prev = 0
        dec_off = 0
        for end in e.chunks:
            chunk = raw[prev:end]
            dec_size = min(dec_off + dec_chunk, e.exp_size) - dec_off
            if dec_size != len(chunk):
                out.append(oodle.decompress(chunk, dec_size))
            else:
                out.append(chunk)
            dec_off += dec_size
            prev = end
        data = b''.join(out)
        if len(data) != e.exp_size:
            raise ValueError('size mismatch for ' + e.path)
        return data

    def lookup(self, gamepath):
        h = fnv64i(gamepath)
        fl = self.lut_by_hash.get(h)
        if fl is None:
            return None
        return self.files[fl & 0x7FFFFFFF]

    def close(self):
        self.f.close()


if __name__ == '__main__':
    import sys
    c = Cake(sys.argv[1], key=int(sys.argv[2], 16) if len(sys.argv) > 2 else None)
    print('version %d.%d flags=%04X type=%d enc=%s key=%08X' % (c.vmaj, c.vmin, c.hflags, c.type, c.encrypted, c.key))
    print('files %d dirs %d chunks %d toc_size %X pads %X %X' % (c.nfiles, c.ndirs, c.nchunks, c.toc_size, c.pad1, c.pad2))
    for s, ok in zip(c.sections, c.crc_ok):
        print('  section size=%X crc=%08X off=%X crc_ok=%s' % (s[0], s[1], s[2], ok))
    print('base dir', repr(c.base_dir), 'files_tail', len(c.files_tail))
    for e in c.files[:int(sys.argv[3]) if len(sys.argv) > 3 else 20]:
        print('%5d %-70s off=%X cs=%X es=%X t=%s fl=%08X ch=%d' % (e.index, e.path, e.offset, e.comp_size, e.exp_size,
              struct.pack('<I', e.restype), e.flags, len(e.chunks)))
