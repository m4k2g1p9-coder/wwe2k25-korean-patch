"""Build a WWE 2K25 Slug font ('guls', v0xE5) containing Hangul (and other CJK punctuation) from Noto Sans KR.

usage: python -I build_hangul_slug.py <out.slug> --wght 400 --name "Noto Sans KR" --style Regular
                                      [--chars charset.txt] [--ks2350] [--donor donor.slug] [--scale 1.0]

Format knowledge: re/meta/NOTES.md (container, records, cmap), re/band_a/NOTES.md (band texture),
re/verify/STATUS.md (build recipe). Writers: re/meta/slugfont.build_font, re/curve_b/slugtex.compress_texture.
"""
import sys, os, struct, math, argparse, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, rel))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


slugfont = _load('slugfont', 'slugfont.py')
slugtex = _load('slugtex', 'slugtex.py')
ttf = _load('ttf_outline', 'ttf_outline.py')

W = 4096
NO_SPLIT = 0xFFC00000
F16 = lambda v: struct.unpack('<e', struct.pack('<e', v))[0]


def f16_round_out(v, up):
    q = F16(v)
    if up and q < v:
        q = struct.unpack('<e', struct.pack('<H', struct.unpack('<H', struct.pack('<e', q))[0] + (1 if q >= 0 else -1)))[0]
    if not up and q > v:
        q = struct.unpack('<e', struct.pack('<H', struct.unpack('<H', struct.pack('<e', q))[0] + (-1 if q > 0 else 1)))[0]
    return q


def quad_extent(a, b, c):
    lo, hi = min(a, c), max(a, c)
    den = a - 2 * b + c
    if den != 0:
        t = (a - b) / den
        if 0 < t < 1:
            v = (1 - t) ** 2 * a + 2 * t * (1 - t) * b + t * t * c
            lo, hi = min(lo, v), max(hi, v)
    return lo, hi


def ks_x_1001_hangul():
    out = []
    for hi in range(0xB0, 0xC9):
        for lo in range(0xA1, 0xFF):
            try:
                ch = bytes((hi, lo)).decode('euc-kr')
            except UnicodeDecodeError:
                continue
            if '\uac00' <= ch <= '\ud7a3':
                out.append(ch)
    return out


class TexWriter:
    """Allocates runs of texels that never cross a 4096-texel row."""
    def __init__(self, start):
        self.pos = start
        self.data = bytearray()

    def alloc(self, n):
        if n > W:
            raise ValueError('run longer than a texture row: %d' % n)
        if (self.pos % W) + n > W:
            self.pos = (self.pos // W + 1) * W
        p = self.pos
        self.pos += n
        need = self.pos * 8
        if len(self.data) < need:
            self.data += b'\0' * (need - len(self.data))
        return p

    def put(self, p, raw8):
        self.data[p * 8:p * 8 + 8] = raw8

    def finish(self):
        rows = max(1, (self.pos + W - 1) // W)
        self.data += b'\0' * (rows * W * 8 - len(self.data))
        return bytes(self.data), rows


def build(args):
    font = ttf.get_font(args.ttf, args.wght)
    S = args.scale / font.upem
    donor = slugfont.parse_font(open(args.donor, 'rb').read())
    dcurve, _, _ = slugtex.decode_curve_texture(donor.raw)
    dband, _, _ = slugtex.decode_band_texture(donor.raw)

    # ---------------- character set
    chars = set()
    if args.chars:
        for ch in open(args.chars, encoding='utf-8').read():
            cp = ord(ch)
            if cp >= 0x1100 and cp <= 0xFFFF and not (0xD800 <= cp <= 0xDFFF) and not (0xE000 <= cp <= 0xF8FF):
                chars.add(cp)
    if args.ks2350:
        chars.update(ord(c) for c in ks_x_1001_hangul())
    chars.update(range(0x3131, 0x3164))          # compatibility jamo (ㄱ..ㅣ)
    chars = sorted(cp for cp in chars if font.glyph_index(cp))
    print('characters:', len(chars), 'hangul syllables:', sum(1 for c in chars if 0xAC00 <= c <= 0xD7A3))

    # ---------------- textures: copy the decoration glyphs (curve texels 0..9, band texels 0..11) from donor
    ctex = TexWriter(10); ctex.data += dcurve[:10 * 8]
    btex = TexWriter(12); btex.data += dband[:12 * 8]

    glyph_srcs = [0] + [font.glyph_index(cp) for cp in chars]   # glyph 0 = .notdef from Noto gid 0
    cmap = {cp: i + 1 for i, cp in enumerate(chars)}
    fill, outline, polys = [], [], []
    stats = dict(curves=0, maxband=0)

    for gi, src in enumerate(glyph_srcs):
        adv = font.advance(src) * S
        contours = font.contours(src)
        g = slugfont.Glyph()
        g.flags = g.b1 = 0
        g.ext_ref = g.kern_ref = g.anchor_ref = g.seq_ref = g.alt_ref = g.layer_ref = 0
        g.advance = adv
        if not contours:
            g.bands_x = g.bands_y = 0; g.band_scale = (0.0, 0.0); g.bbox = (0.0, 0.0, 0.0, 0.0)
            g.band_loc = 0; g.poly_ref = 0
            fill.append(g); outline.append(g); continue
        # ---- curves: quantize to f16, write chains
        curves = []   # (loc, (x1,y1,x2,y2,x3,y3))
        for c in contours:
            pts = []
            for (p0, p1, p2) in c:
                pts.append(((F16(p0[0] * S), F16(p0[1] * S)), (F16(p1[0] * S), F16(p1[1] * S)), (F16(p2[0] * S), F16(p2[1] * S))))
            n = len(pts)
            p = ctex.alloc(n + 1)
            for k, (a, b, e) in enumerate(pts):
                ctex.put(p + k, struct.pack('<4e', a[0], a[1], b[0], b[1]))
                if k + 1 < n:
                    pass
            last = pts[-1][2]
            ctex.put(p + n, struct.pack('<4e', last[0], last[1], 0.0, 0.0))
            for k, (a, b, e) in enumerate(pts):
                # chain consistency: p3 of segment k is texel k+1 .xy (= p1 of segment k+1)
                cur = (a[0], a[1], b[0], b[1], e[0], e[1])
                if a == b == e:
                    continue   # degenerate after quantization: never referenced
                curves.append(((p + k) % W, (p + k) // W, cur))
        # verify chain p3 == next p1
        stats['curves'] += len(curves)
        xs = []; ys = []
        for (_, _, c) in curves:
            lx, hx = quad_extent(c[0], c[2], c[4]); ly, hy = quad_extent(c[1], c[3], c[5])
            xs += [lx, hx]; ys += [ly, hy]
        xmin = f16_round_out(min(xs), False); xmax = f16_round_out(max(xs), True)
        ymin = f16_round_out(min(ys), False); ymax = f16_round_out(max(ys), True)
        if xmax <= xmin: xmax = xmin + 1 / 64
        if ymax <= ymin: ymax = ymin + 1 / 64
        nb = max(1, min(16, int(round(math.sqrt(len(curves)) * 1.2))))
        nh = nv = nb
        bw = (xmax - xmin) / nv; bh = (ymax - ymin) / nh
        # ---- bands
        bands = []   # list of (slot1 list, slot2 list, split)
        for axis, nbands, lo0, size in ((1, nh, ymin, bh), (0, nv, xmin, bw)):
            eps = size * 0.0625 + 1.0 / 1024
            for i in range(nbands):
                blo = lo0 + i * size - eps; bhi = lo0 + (i + 1) * size + eps
                members = []
                for (cx, cy, c) in curves:
                    a, b, e = c[axis], c[axis + 2], c[axis + 4]          # coordinate across the band
                    if a == b == e:
                        continue                                           # flat along the ray: no contribution
                    lo, hi = quad_extent(a, b, e)
                    if hi < blo or lo > bhi:
                        continue
                    ra, rb, rc = c[1 - axis], c[3 - axis], c[5 - axis]   # coordinate along the ray
                    members.append((max(ra, rb, rc), min(ra, rb, rc), cx, cy))
                s1 = [(m[2], m[3]) for m in sorted(members, key=lambda m: -m[0])]
                s2 = [(m[2], m[3]) for m in sorted(members, key=lambda m: m[1])]
                split = ((xmin + xmax) / 2) if axis == 1 else ((ymin + ymax) / 2)
                bands.append((s1, s2, split if members else None))
                stats['maxband'] = max(stats['maxband'], len(members))
        # ---- band texture layout: headers then shared lists, all in one row
        uniq = {}
        order = []
        for s1, s2, _ in bands:
            key = (tuple(s1), tuple(s2))
            if s1 and key not in uniq:
                uniq[key] = None; order.append(key)
        total = len(bands) + sum(len(k[0]) for k in order)
        loc = btex.alloc(total)
        cursor = loc + len(bands)
        for key in order:
            uniq[key] = cursor - loc
            for (a, b) in zip(key[0], key[1]):
                btex.put(cursor, struct.pack('<4H', a[0], a[1], b[0], b[1]))
                cursor += 1
        for k, (s1, s2, split) in enumerate(bands):
            if s1:
                off = uniq[(tuple(s1), tuple(s2))]
                sb = struct.unpack('<I', struct.pack('<f', split))[0]
                btex.put(loc + k, struct.pack('<HHI', len(s1), off, sb))
            else:
                btex.put(loc + k, struct.pack('<HHI', 0, len(bands), NO_SPLIT))
        g.bands_x, g.bands_y = nv, nh
        g.band_scale = (nv / (xmax - xmin), nh / (ymax - ymin))
        g.bbox = (xmin, ymin, xmax, ymax)
        g.band_loc = (loc % W) | ((loc // W) << 16)
        vi = len(polys)          # poly_ref holds the index of the first VERTEX (not of the polygon)
        polys += [(xmax, ymax), (xmin, ymax), (xmin, ymin), (xmax, ymin)]
        g.poly_ref = (0x11 << 24) | vi
        fill.append(g)
    # outline table: same geometry (no stroke expansion), its own polygon copies appended after the fill ones
    for g in fill:
        o = slugfont.Glyph()
        for k in slugfont.Glyph.__slots__:
            setattr(o, k, getattr(g, k))
        if g.poly_ref:
            vi = (g.poly_ref & 0xFFFFFF)
            nvi = len(polys)
            polys += polys[vi:vi + 4]
            o.poly_ref = (0x11 << 24) | nvi
        outline.append(o)

    craw, crows = ctex.finish()
    braw, brows = btex.finish()
    print('curve rows', crows, 'band rows', brows, 'curves', stats['curves'], 'max curves/band', stats['maxband'])

    # ---------------- tags
    tags = []
    asc = font.ascender * S; desc = font.descender * S; gap = font.line_gap * S
    bb = [min(g.bbox[0] for g in fill if g.bands_x), min(g.bbox[1] for g in fill if g.bands_x),
          max(g.bbox[2] for g in fill if g.bands_x), max(g.bbox[3] for g in fill if g.bands_x)]
    for t, raw in donor.tags:
        if t == 'MTRC':
            raw = struct.pack('<3f', asc, desc, gap)
        elif t == 'TYPO':
            raw = struct.pack('<3f', font.typo_asc * S, font.typo_desc * S, font.typo_gap * S)
        elif t == 'HITE':
            raw = struct.pack('<2f', (font.cap_height or 733) * S, (font.x_height or 543) * S)
        elif t == 'BBOX':
            raw = struct.pack('<8f', *bb, 0, 0, 0, 0)
        elif t == 'NAME':
            s = args.name.encode() + b'\0'; raw = s + b'\0' * (-len(s) % 4)
        elif t == 'SNAM':
            s = args.style.encode() + b'\0'; raw = s + b'\0' * (-len(s) % 4)
        tags.append((t, raw))

    f = slugfont.SlugFont()
    f.prefix = donor.prefix
    f.flags = 0xE
    f.hdr_reserved = (0, 0)
    f.tags = tags
    f.cmap = cmap
    f.glyphs = fill
    f.glyphs2 = outline
    f.regions = {slugfont.H_POLY: b''.join(struct.pack('<2e', x, y) for x, y in polys)}
    f.textures = [(W, crows, b'PMCT', slugtex.compress_texture(craw)),
                  (W, brows, b'PMCT', slugtex.compress_texture(braw))]
    data = slugfont.build_font(f)
    # self check: decoders reproduce what we encoded
    c2, _, h2 = slugtex.decode_curve_texture(data)
    b2, _, h3 = slugtex.decode_band_texture(data)
    assert c2 == craw and b2 == braw, 'texture round trip failed'
    back = slugfont.parse_font(data)
    assert len(back.glyphs) == len(fill) and back.cmap == cmap
    open(args.out, 'wb').write(data)
    print('wrote', args.out, len(data), 'bytes,', len(fill), 'glyphs')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--ttf', default=r'C:\Windows\Fonts\NotoSansKR-VF.ttf')
    ap.add_argument('--wght', type=float, default=400)
    ap.add_argument('--name', default='Noto Sans KR')
    ap.add_argument('--style', default='Regular')
    ap.add_argument('--chars', default=os.path.join(HERE, 'build', 'charset.txt'))
    ap.add_argument('--ks2350', action='store_true')
    ap.add_argument('--donor', default=os.path.join(HERE, r'slug_samples\62\UI\Assets\Slug\Fonts\proximanova-regular.slug'))
    ap.add_argument('--scale', type=float, default=1.0)
    build(ap.parse_args())


if __name__ == '__main__':
    main()
