"""
slugtex.py - decoder/encoder for the compressed GPU textures ('PMCT' entries) in Slug (.slug, 'guls') font files
as used by WWE 2K25.  Standard library only.

Public API
----------
    decode_curve_texture(data: bytes, base: int = 0) -> (bytes raw, int width, int height)
    decode_band_texture(data: bytes, base: int = 0)  -> (bytes raw, int width, int height)
    texture_entries(data, base=0) -> list of dicts (width, height, tag, size, offset, stream_start)
    decompress_stream(stream: bytes, raw_size: int) -> bytes          (LZ + delta + unshuffle)
    compress_texture(raw: bytes) -> bytes                              (encoder, see NOTES.md)

'data' is the whole .slug file (or a whole FNTM pack, with 'base' = file offset of the embedded 'guls' font).

Raw texture layout returned (both textures): row-major, width 4096, 8 bytes per texel, little endian.
  Curve texture: RGBA16F texel = (p1.x, p1.y, p2.x, p2.y) as IEEE half floats, em units; the next texel's
                 .xy is p3 (contours are chained; the last texel of a contour has zw = 0).
  Band texture : 4 x uint16 per texel (R = count / curve x, G = offset / curve y, B, A = extra data).
"""
import struct

ROW_BYTES = 4096 * 8          # one texture row = one shuffle block (32768 bytes)
ELEM = 4                      # shuffle element size (bytes)


def texture_entries(data, base=0):
    if data[base:base + 4] != b'guls':
        raise ValueError('not a guls font at offset %d' % base)
    out = []
    for i in range(2):
        w, h, tag, size, off = struct.unpack_from('<II4sII', data, base + 0x58 + 20 * i)
        # header offsets are relative to (font start + 16)
        out.append(dict(width=w, height=h, tag=tag, size=size, offset=off,
                        stream_start=base + 16 + off))
    return out


# ---------------------------------------------------------------- LZ layer
def lz_decompress(src, raw_size):
    """Decode the byte-oriented LZ stream until raw_size bytes are produced.
    Opcode byte c: class = c >> 5, n = c & 31.
      0: literal run, n+1 bytes follow
      1: long literal run, length = X + 33, X = extended value (see _ext)
      2: match, len n+4,  offset = 1 byte + 1
      3: match, len X+36, offset = 1 byte + 1
      4: match, len n+4,  offset = 2 bytes (big endian) + 1
      5: match, len X+36, offset = 2 bytes (big endian) + 1
      6,7: not used by the encoder (0xE0 is used as padding after the end)
    Extended value X for classes 1/3/5: n+1 big-endian bytes, plus 256 if n>=1, plus 65536 if n>=2 ...
    """
    out = bytearray()
    p = 0
    n_src = len(src)
    while len(out) < raw_size:
        if p >= n_src:
            raise ValueError('stream exhausted at %d/%d' % (len(out), raw_size))
        c = src[p]
        cls = c >> 5
        n = c & 31
        p += 1
        if cls == 0:
            L = n + 1
            out += src[p:p + L]
            p += L
            continue
        if cls in (1, 3, 5):
            v = 0
            for i in range(n + 1):
                v = (v << 8) | src[p + i]
            for i in range(n):
                v += 1 << (8 * (i + 1))
            p += n + 1
            if cls == 1:
                L = v + 33
                out += src[p:p + L]
                p += L
                continue
            L = v + 36
        elif cls in (2, 4):
            L = n + 4
        else:
            raise ValueError('unsupported opcode %02x at %d' % (c, p - 1))
        if cls in (2, 3):
            off = src[p] + 1
            p += 1
        else:
            off = ((src[p] << 8) | src[p + 1]) + 1
            p += 2
        s = len(out) - off
        if s < 0:
            raise ValueError('bad offset %d at out %d' % (off, len(out)))
        if off >= L:
            out += out[s:s + L]
        else:
            for i in range(L):
                out.append(out[s + i])
    if len(out) != raw_size:
        raise ValueError('overrun %d vs %d' % (len(out), raw_size))
    return bytes(out), p


PLANE = ROW_BYTES // ELEM     # 8192 bytes: delta context is reset at the start of every plane


def undelta(buf):
    """byte-wise prefix sum (mod 256), restarted at 0 at every 8192-byte plane boundary"""
    o = bytearray(buf)
    for ps in range(0, len(o), PLANE):
        acc = 0
        for i in range(ps, min(len(o), ps + PLANE)):
            acc = (acc + o[i]) & 0xff
            o[i] = acc
    return o


def delta(buf):
    o = bytearray(len(buf))
    for ps in range(0, len(buf), PLANE):
        prev = 0
        for i in range(ps, min(len(buf), ps + PLANE)):
            x = buf[i]
            o[i] = (x - prev) & 0xff
            prev = x
    return bytes(o)


def unshuffle(buf):
    """inverse of shuffle: per 32768-byte block, plane j (8192 bytes) holds byte j of each 4-byte element"""
    out = bytearray(len(buf))
    for blk in range(0, len(buf), ROW_BYTES):
        n = min(ROW_BYTES, len(buf) - blk) // ELEM
        for j in range(ELEM):
            out[blk + j:blk + ELEM * n:ELEM] = buf[blk + j * n: blk + (j + 1) * n]
    return bytes(out)


def shuffle(raw):
    out = bytearray(len(raw))
    for blk in range(0, len(raw), ROW_BYTES):
        n = min(ROW_BYTES, len(raw) - blk) // ELEM
        for j in range(ELEM):
            out[blk + j * n: blk + (j + 1) * n] = raw[blk + j:blk + ELEM * n:ELEM]
    return bytes(out)


def decompress_stream(stream, raw_size):
    lz, used = lz_decompress(stream, raw_size)
    return unshuffle(undelta(lz))


def _decode(data, which, base):
    e = texture_entries(data, base)[which]
    raw_size = e['width'] * e['height'] * 8
    s = e['stream_start']
    stream = data[s:s + e['size']]
    return decompress_stream(stream, raw_size), e['width'], e['height']


def decode_curve_texture(data, base=0):
    return _decode(data, 0, base)


def decode_band_texture(data, base=0):
    return _decode(data, 1, base)


# ---------------------------------------------------------------- encoder
def _emit_literals(out, lit):
    i = 0
    n = len(lit)
    while i < n:
        L = n - i
        if L <= 32:
            out.append(L - 1)
            out += lit[i:i + L]
            i += L
        else:
            take = min(L, 33 + 256 + 65535)   # 1- or 2-byte length form
            v = take - 33
            if v < 256:
                out += bytes((0x20, v))
            else:
                v -= 256
                out += bytes((0x21, v >> 8, v & 255))
            out += lit[i:i + take]
            i += take


def _emit_match(out, L, off):
    o = off - 1
    while L > 0:
        if L <= 35:
            if L < 4:
                raise AssertionError
            if o < 256:
                out += bytes((0x40 | (L - 4), o))
            else:
                out += bytes((0x80 | (L - 4), o >> 8, o & 255))
            return
        take = min(L, 36 + 255 + 65536)
        if L - take != 0 and L - take < 4:
            take = L - 4
        v = take - 36
        if v < 256:
            ext = bytes((v,))
            n = 0
        else:
            v -= 256
            ext = bytes((v >> 8, v & 255))
            n = 1
        if o < 256:
            out += bytes((0x60 | n,)) + ext + bytes((o,))
        else:
            out += bytes((0xA0 | n,)) + ext + bytes((o >> 8, o & 255))
        L -= take


def lz_compress(src, max_off=32768, min_len=4, chain=32):
    """Greedy LZ77 with hash chains producing the opcode format above."""
    n = len(src)
    out = bytearray()
    head = {}
    prev = [-1] * n
    lit_start = 0
    i = 0
    def insert(k):
        if k + 4 <= n:
            key = src[k:k + 4]
            prev[k] = head.get(key, -1)
            head[key] = k
    while i < n:
        best_len = 0; best_off = 0
        if i + min_len <= n:
            key = src[i:i + 4]
            cand = head.get(key, -1)
            tries = 0
            while cand >= 0 and tries < chain:
                off = i - cand
                if off > max_off:
                    break
                L = 4
                while i + L < n and src[cand + L] == src[i + L] and L < 70000:
                    L += 1
                if L > best_len:
                    best_len = L; best_off = off
                cand = prev[cand]; tries += 1
        if best_len >= min_len:
            if i > lit_start:
                _emit_literals(out, src[lit_start:i])
            _emit_match(out, best_len, best_off)
            for k in range(i, i + best_len):
                insert(k)
            i += best_len
            lit_start = i
        else:
            insert(i)
            i += 1
    if n > lit_start:
        _emit_literals(out, src[lit_start:n])
    while len(out) % 4:
        out.append(0xE0)          # padding observed in original files
    return bytes(out)


def compress_texture(raw):
    """raw: row-major texture bytes (width 4096, 8 bytes/texel). Returns the stream stored in the file."""
    return lz_compress(delta(shuffle(raw)))
