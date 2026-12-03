#!/usr/bin/env python3
"""
slugfont.py - parser / writer for single Slug font files ('guls' magic) as used by WWE 2K25.
Standard library only.  See NOTES.md in this folder for the field-level spec.

Usage:
  python -I slugfont.py dump <file.slug | dir> [outdir]   # human readable dump (+ validation) per font
  python -I slugfont.py roundtrip <dir>                    # parse -> rebuild -> byte compare, for every 'guls' file
Library:
  f = parse_font(data)        -> SlugFont
  data2 = build_font(f)       -> bytes   (recomputes every offset / padding / page table)
"""
import sys, os, struct, glob

PREFIX_SIZE = 16           # 'guls', u32 0xE5, u32 0, u32 1  (all offsets in the body are relative to file offset 16)
HDR_WORDS = 18             # body +0x00 .. +0x47
TEXDIR_OFF = 0x48          # body offset of the 2-entry texture directory
TAGTAB_OFF = 0x70          # body offset of the metric tag table (== header word 2)
ALIGN = 64                 # every region starts at an absolute file offset that is a multiple of 64

TAG_ORDER = ['MTRC', 'TYPO', 'HITE', 'BBOX', 'SUBS', 'SUPS', 'NAME', 'SNAM', 'UNDR', 'STRK', 'POLY', 'OTLN']

# header word index -> region name
H_FLAGS, H_NTAGS, H_TAGOFF, H_NPAGES, H_PAGETAB, H_PAGES, H_NGLYPH, H_GLYPHS, H_GLYPHS2 = range(9)
H_POLY, H_KERN, H_ANCHOR, H_SEQ, H_ALT, H_LAYER, H_EXT = 9, 10, 11, 12, 13, 14, 15
REGION_ORDER = [H_EXT, H_POLY, H_KERN, H_ANCHOR, H_SEQ, H_ALT, H_LAYER]   # order of the optional regions in the file
REGION_NAME = {H_EXT: 'ext(h15)', H_POLY: 'poly(h9)', H_KERN: 'kern(h10)', H_ANCHOR: 'anchor(h11)',
               H_SEQ: 'seq(h12)', H_ALT: 'alt(h13)', H_LAYER: 'layer(h14)'}


def align_abs(body_off):
    """Pad a body offset so that the absolute file offset (body_off + 16) is a multiple of 64."""
    a = body_off + PREFIX_SIZE
    a = (a + ALIGN - 1) // ALIGN * ALIGN
    return a - PREFIX_SIZE


# ----------------------------------------------------------------------------------------------- glyph records
class Glyph:
    """One 64-byte glyph record (both the fill table and the outline table use this layout)."""
    __slots__ = ('flags', 'b1', 'bands_x', 'bands_y', 'band_scale', 'bbox', 'advance', 'band_loc',
                 'ext_ref', 'poly_ref', 'kern_ref', 'anchor_ref', 'seq_ref', 'alt_ref', 'layer_ref')

    @staticmethod
    def unpack(rec):
        g = Glyph()
        g.flags, g.b1, g.bands_x, g.bands_y = rec[0], rec[1], rec[2], rec[3]
        f = struct.unpack_from('<7f', rec, 4)
        g.band_scale = (f[0], f[1]); g.bbox = (f[2], f[3], f[4], f[5]); g.advance = f[6]
        (g.band_loc, g.ext_ref, g.poly_ref, g.kern_ref, g.anchor_ref, g.seq_ref, g.alt_ref,
         g.layer_ref) = struct.unpack_from('<8I', rec, 32)
        return g

    def pack(self):
        return struct.pack('<4B7f8I', self.flags, self.b1, self.bands_x, self.bands_y,
                           self.band_scale[0], self.band_scale[1], *self.bbox, self.advance,
                           self.band_loc, self.ext_ref, self.poly_ref, self.kern_ref, self.anchor_ref,
                           self.seq_ref, self.alt_ref, self.layer_ref)

    # decoded reference helpers -------------------------------------------------------------
    @property
    def poly(self):        # (first vertex index, vertex count, raw type byte)
        if not self.poly_ref: return None
        t = self.poly_ref >> 24
        return (self.poly_ref & 0xFFFFFF, 3 if (t & 3) == 0 else 4, t)

    @property
    def kern(self):        # (start entry, count) in kern region (8-byte entries)
        return (self.kern_ref & 0xFFFFF, self.kern_ref >> 20) if self.kern_ref else None

    @property
    def anchors(self):     # (start entry, total count, nA, nB) in anchor region (12-byte entries)
        # anchor_ref = nA<<26 | nB<<20 | start ; nA = anchors this glyph offers as a base (6 bits, overflows
        # in jaliarabic where 65 are stored), nB = anchors of a mark glyph (combining marks have both).
        if not self.anchor_ref: return None
        a, b = self.anchor_ref >> 26, (self.anchor_ref >> 20) & 0x3F
        return (self.anchor_ref & 0xFFFFF, a + b, a, b)

    @property
    def seq(self):         # (start word, record count) in sequence region (u32 words)
        return (self.seq_ref & 0xFFFFF, self.seq_ref >> 20) if self.seq_ref else None

    @property
    def alts(self):        # (start entry, count) in alternate region (8-byte entries)
        return (self.alt_ref & 0xFFFFF, self.alt_ref >> 20) if self.alt_ref else None

    @property
    def layers(self):      # (start entry, count) in layer region (8-byte entries)
        return (self.layer_ref & 0xFFFFFF, self.layer_ref >> 24) if self.layer_ref else None

    @property
    def ext(self):         # (start word, type) in ext region (u32 words)
        return (self.ext_ref & 0xFFFFF, self.ext_ref >> 20) if self.ext_ref else None


# ----------------------------------------------------------------------------------------------- font
class SlugFont:
    def __init__(self):
        self.prefix = (0xE5, 0, 1)
        self.flags = 0xE              # header word 0
        self.hdr_reserved = (0, 0)    # header words 16, 17
        self.tags = []                # list of (tagname, raw bytes) in file order
        self.cmap = {}                # codepoint -> glyph index (BMP only)
        self.glyphs = []              # list[Glyph]  fill table   (header word 7)
        self.glyphs2 = []             # list[Glyph]  outline table (header word 8)
        self.regions = {}             # header word index -> bytes (used part, without alignment padding)
        self.textures = []            # list of (width, height, tag, compressed bytes)  [0]=curve tex, [1]=band tex
        self.raw = None
        self.layout = {}              # parsed offsets (for reporting)
        self.problems = []

    # ---- metric helpers
    def tag(self, name):
        for t, b in self.tags:
            if t == name: return b
        return None

    def metrics(self):
        out = {}
        for t, b in self.tags:
            if t in ('NAME', 'SNAM'):
                out[t] = b.split(b'\0')[0].decode('utf-8', 'replace')
            elif t == 'POLY':
                out[t] = struct.unpack('<If', b[:8])
            elif t == 'OTLN':
                v = struct.unpack('<ff4s', b[:12]); out[t] = (v[0], v[1], v[2][::-1].decode())
            elif t in ('UNDR', 'STRK'):
                out[t] = struct.unpack('<ffI', b[:12])
            else:
                out[t] = struct.unpack('<%df' % (len(b) // 4), b)
        return out


def _u32(d, o): return struct.unpack_from('<I', d, o)[0]


def region_used_size(font, hidx, data, off, limit):
    """Compute how many bytes of a region are referenced by the glyph records (semantic size)."""
    allg = font.glyphs + font.glyphs2
    end = 0
    if hidx == H_POLY:
        for g in allg:
            p = g.poly
            if p: end = max(end, (p[0] + p[1]) * 4)
    elif hidx == H_KERN:
        for g in allg:
            k = g.kern
            if k: end = max(end, (k[0] + k[1]) * 8)
    elif hidx == H_ANCHOR:
        starts = sorted(set(g.anchors[0] for g in allg if g.anchors))
        for g in allg:
            a = g.anchors
            if a:
                cnt = a[1]
                # the 6-bit count overflows in jaliarabic (65 anchors stored, field says 1): when the distance
                # to the next list is congruent mod 64, trust the distance
                nxt = [s for s in starts if s > a[0]]
                if nxt and nxt[0] - a[0] > cnt and (nxt[0] - a[0] - cnt) % 64 == 0: cnt = nxt[0] - a[0]
                end = max(end, (a[0] + cnt) * 12)
        # same overflow for the very last list: extend by 64 entries while non-zero data follows
        while off + end + 64 * 12 <= limit and any(data[off + end:off + end + 64 * 12]):
            end += 64 * 12
    elif hidx == H_SEQ:
        for g in allg:
            s = g.seq
            if not s: continue
            w = s[0]
            for _ in range(s[1]):
                hdr = _u32(data, off + w * 4)
                w += 1 + (hdr & 0xFF) + ((hdr >> 8) & 0xFF)
            end = max(end, w * 4)
    elif hidx == H_ALT:
        for g in allg:
            a = g.alts
            if a: end = max(end, (a[0] + a[1]) * 8)
    elif hidx == H_LAYER:
        for g in allg:
            a = g.layers
            if a: end = max(end, (a[0] + a[1]) * 8)
    elif hidx == H_EXT:
        for g in allg:
            e = g.ext
            if not e: continue
            st = e[0]
            hdr = _u32(data, off + (st + 2) * 4)
            end = max(end, (st + 3) * 4)
            if hdr: end = max(end, ((hdr & 0xFFFFFF) + (hdr >> 24)) * 4)
    return end


def parse_font(d):
    if d[:4] != b'guls':
        raise ValueError('not a guls font')
    f = SlugFont(); f.raw = d
    B = PREFIX_SIZE
    f.prefix = struct.unpack_from('<3I', d, 4)
    h = struct.unpack_from('<%dI' % HDR_WORDS, d, B)
    f.layout['header'] = h
    f.flags = h[H_FLAGS]
    f.hdr_reserved = (h[16], h[17])
    for i in range(2):
        w, ht, tg, sz, off = struct.unpack_from('<II4sII', d, B + TEXDIR_OFF + i * 20)
        f.textures.append((w, ht, tg, d[B + off:B + off + sz]))
        f.layout['tex%d' % i] = (off, sz)
    # tags
    ntag, toff = h[H_NTAGS], h[H_TAGOFF]
    ents = []
    for i in range(ntag):
        tg, v = struct.unpack_from('<4sI', d, B + toff + i * 8)
        ents.append((tg[::-1].decode('latin-1'), toff + i * 8 + v))
    for i, (tg, o) in enumerate(ents):
        if i + 1 < len(ents):
            e = ents[i + 1][1]
        else:
            e = o + 12            # OTLN: float size, float miter limit, fourCC join style ('BEVL')
        f.tags.append((tg, d[B + o:B + e]))
    f.layout['tags_end'] = ents[-1][1] + 12
    # cmap
    npages = h[H_NPAGES]
    pt = struct.unpack_from('<%dH' % npages, d, B + h[H_PAGETAB])
    for p, e in enumerate(pt):
        if e == 0xFFFF: continue
        g = struct.unpack_from('<256I', d, B + h[H_PAGES] + e * 1024)
        for i, gi in enumerate(g):
            if gi: f.cmap[p * 256 + i] = gi
    f.layout['pagetable'] = pt
    ng = h[H_NGLYPH]
    for gi in range(ng):
        f.glyphs.append(Glyph.unpack(d[B + h[H_GLYPHS] + gi * 64:B + h[H_GLYPHS] + gi * 64 + 64]))
        f.glyphs2.append(Glyph.unpack(d[B + h[H_GLYPHS2] + gi * 64:B + h[H_GLYPHS2] + gi * 64 + 64]))
    # optional regions: their extent is up to the next region start
    starts = sorted([h[i] for i in REGION_ORDER if h[i]] + [f.layout['tex0'][0], f.layout['tex1'][0]])
    for hi in REGION_ORDER:
        if not h[hi]: continue
        off = h[hi]
        nxt = min(s for s in starts if s > off)
        used = region_used_size(f, hi, d, B + off, B + nxt)
        span = nxt - off
        pad = d[B + off + used:B + nxt]
        ok = used <= span and not any(pad) and align_abs(off + used) == nxt
        if not ok:
            f.problems.append('%s: used=%d span=%d padnonzero=%s -> keeping full span' % (
                REGION_NAME[hi], used, span, any(pad)))
            used = span
            # trim trailing zero padding but keep alignment equal
            while used > 0 and d[B + off + used - 1] == 0 and align_abs(off + used - 1) == nxt: used -= 1
        f.regions[hi] = d[B + off:B + off + used]
        f.layout[REGION_NAME[hi]] = (off, used, span)
    return f


def build_font(f):
    """Serialize a SlugFont. All offsets, the page table and padding are recomputed."""
    B = PREFIX_SIZE
    body = bytearray(b'\0' * TAGTAB_OFF)
    h = [0] * HDR_WORDS
    h[H_FLAGS] = f.flags
    h[H_NTAGS] = len(f.tags)
    h[H_TAGOFF] = TAGTAB_OFF
    h[16], h[17] = f.hdr_reserved
    # tag table + data
    tab = TAGTAB_OFF
    data_off = tab + 8 * len(f.tags)
    body += b'\0' * (8 * len(f.tags))
    for i, (tg, raw) in enumerate(f.tags):
        struct.pack_into('<4sI', body, tab + i * 8, tg[::-1].encode('latin-1'), data_off - (tab + i * 8))
        body += raw
        data_off += len(raw)
    # cmap
    pages = sorted(set(cp >> 8 for cp in f.cmap))
    if any(p > 0xFF for p in pages):
        raise ValueError('only BMP code points are supported')
    npages = (max(pages) + 1) if pages else 0
    body += b'\0' * (align_abs(len(body)) - len(body))
    h[H_NPAGES] = npages
    h[H_PAGETAB] = len(body)
    ptab = [0xFFFF] * npages
    for i, p in enumerate(pages): ptab[p] = i
    body += struct.pack('<%dH' % npages, *ptab) + b'\0' * (0x200 - 2 * npages)
    body += b'\0' * (align_abs(len(body)) - len(body))
    h[H_PAGES] = len(body)
    for p in pages:
        arr = [f.cmap.get(p * 256 + i, 0) for i in range(256)]
        body += struct.pack('<256I', *arr)
    # glyph tables
    body += b'\0' * (align_abs(len(body)) - len(body))
    h[H_NGLYPH] = len(f.glyphs)
    h[H_GLYPHS] = len(body)
    for g in f.glyphs: body += g.pack()
    body += b'\0' * (align_abs(len(body)) - len(body))
    h[H_GLYPHS2] = len(body)
    for g in f.glyphs2: body += g.pack()
    for hi in REGION_ORDER:
        r = f.regions.get(hi)
        if not r: continue
        body += b'\0' * (align_abs(len(body)) - len(body))
        h[hi] = len(body)
        body += r
    texoffs = []
    for (w, ht, tg, blob) in f.textures:
        body += b'\0' * (align_abs(len(body)) - len(body))
        texoffs.append(len(body))
        body += blob
    struct.pack_into('<%dI' % HDR_WORDS, body, 0, *h)
    for i, (w, ht, tg, blob) in enumerate(f.textures):
        struct.pack_into('<II4sII', body, TEXDIR_OFF + i * 20, w, ht, tg, len(blob), texoffs[i])
    return b'guls' + struct.pack('<3I', *f.prefix) + bytes(body)


# ----------------------------------------------------------------------------------------------- dump
def f16pair(b, o): return struct.unpack_from('<2e', b, o)


def dump_font(path, out):
    d = open(path, 'rb').read()
    f = parse_font(d)
    w = out.write
    h = f.layout['header']
    w('FILE %s  (%d bytes)\n' % (path, len(d)))
    w('prefix words: %s\n' % (f.prefix,))
    w('header (body-relative offsets, absolute = +16):\n')
    names = ['flags', 'ntags', 'tagtab', 'npages', 'pagetab', 'pages', 'nglyph', 'glyphs', 'glyphs_outline',
             'poly', 'kern', 'anchor', 'seq', 'alt', 'layer', 'ext', 'rsv16', 'rsv17']
    for i, v in enumerate(h): w('  h[%2d] %-15s = 0x%X\n' % (i, names[i], v))
    for i, (tw, th, tg, blob) in enumerate(f.textures):
        w('  tex%d (%s texture): %dx%d tag=%r compSize=0x%X off=0x%X\n' % (
            i, 'curve' if i == 0 else 'band', tw, th, tg, len(blob), f.layout['tex%d' % i][0]))
    w('  nontexture data size = 0x%X\n' % (PREFIX_SIZE + f.layout['tex0'][0]))
    w('metrics:\n')
    for k, v in f.metrics().items():
        if isinstance(v, tuple): v = tuple(round(x, 5) if isinstance(x, float) else x for x in v)
        w('  %s = %s\n' % (k, v))
    w('cmap: %d pages %s, %d code points mapped\n' % (
        h[H_NPAGES], ' '.join('%02X' % p for p in sorted(set(c >> 8 for c in f.cmap))), len(f.cmap)))
    for cp in [0x20, 0x41, 0x42, 0x5A, 0x61, 0x7A, 0x30, 0xE9]:
        gi = f.cmap.get(cp)
        if gi is None: continue
        g = f.glyphs[gi]
        w('  U+%04X %r -> glyph %d adv=%.4f bbox=(%.4f,%.4f,%.4f,%.4f) bands=%dx%d loc=(%d,%d)\n' % (
            cp, chr(cp), gi, g.advance, *g.bbox, g.bands_x, g.bands_y, g.band_loc & 0xFFFF, g.band_loc >> 16))
    w('regions (off, used, span):\n')
    for hi in REGION_ORDER:
        if REGION_NAME[hi] in f.layout: w('  %-12s %s\n' % (REGION_NAME[hi], tuple('0x%X' % x for x in f.layout[REGION_NAME[hi]])))
    for p in f.problems: w('  PROBLEM: %s\n' % p)
    w('first glyphs (fill table / outline table):\n')
    for gi in range(min(len(f.glyphs), 6)):
        for tn, g in (('F', f.glyphs[gi]), ('O', f.glyphs2[gi])):
            s = '  %s%4d fl=%d bands=%dx%d scale=(%.3f,%.3f) bbox=(%.4f,%.4f,%.4f,%.4f) adv=%.4f loc=(%d,%d)' % (
                tn, gi, g.flags, g.bands_x, g.bands_y, *g.band_scale, *g.bbox, g.advance, g.band_loc & 0xFFFF, g.band_loc >> 16)
            p = g.poly
            if p and H_POLY in f.regions:
                r = f.regions[H_POLY]
                vs = [f16pair(r, (p[0] + k) * 4) for k in range(p[1])]
                s += ' poly[t=%02X]=%s' % (p[2], ' '.join('(%.3f,%.3f)' % v for v in vs))
            for nm in ('kern', 'anchors', 'seq', 'alts', 'layers', 'ext'):
                v = getattr(g, nm)
                if v: s += ' %s=%s' % (nm, v)
            w(s + '\n')
    rb = build_font(f)
    w('ROUNDTRIP: %s\n\n' % ('IDENTICAL' if rb == d else 'DIFFERENT (len %d vs %d)' % (len(rb), len(d))))
    return f, rb == d


def iter_fonts(root):
    if os.path.isfile(root):
        yield root; return
    for p in sorted(glob.glob(os.path.join(root, '**', '*.slug'), recursive=True)):
        with open(p, 'rb') as fh:
            if fh.read(4) == b'guls': yield p


def main(argv):
    if len(argv) < 3:
        print(__doc__); return 1
    cmd, root = argv[1], argv[2]
    if cmd == 'dump':
        outdir = argv[3] if len(argv) > 3 else None
        n = ok = 0
        for p in iter_fonts(root):
            n += 1
            if outdir:
                os.makedirs(outdir, exist_ok=True)
                tag = os.path.relpath(p, root).replace('\\', '_').replace('/', '_') if os.path.isdir(root) else os.path.basename(p)
                with open(os.path.join(outdir, tag + '.txt'), 'w', encoding='utf-8') as out:
                    _, good = dump_font(p, out)
            else:
                _, good = dump_font(p, sys.stdout)
            ok += good
        print('dumped %d fonts, %d roundtrip identical' % (n, ok))
    elif cmd == 'roundtrip':
        n = ok = 0
        for p in iter_fonts(root):
            d = open(p, 'rb').read()
            f = parse_font(d)
            same = build_font(f) == d
            n += 1; ok += same
            print('%-60s %s %s' % (os.path.relpath(p, root) if os.path.isdir(root) else p,
                                   'OK  ' if same else 'DIFF', '; '.join(f.problems)))
        print('%d/%d identical' % (ok, n))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
