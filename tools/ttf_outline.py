"""Minimal TrueType (glyf) reader with variable-font instancing (fvar/avar/gvar), stdlib only.

get_font(path, wght=None) -> Font with:
  .upem, .ascender, .descender, .line_gap, .cap_height
  .glyph_index(cp) -> gid or 0
  .advance(gid) -> advance width in font units (HVAR is ignored: Noto Sans KR keeps CJK advances fixed)
  .contours(gid) -> list of contours, each a list of quadratic segments ((x0,y0),(cx,cy),(x1,y1)) in font units
"""
import struct


class Font:
    def __init__(self, path, wght=None):
        self.b = b = open(path, 'rb').read()
        n = struct.unpack_from('>H', b, 4)[0]
        self.t = {}
        for i in range(n):
            tag, _, off, ln = struct.unpack_from('>4sIII', b, 12 + 16 * i)
            self.t[tag.decode('latin-1')] = (off, ln)
        head = self.t['head'][0]
        self.upem = struct.unpack_from('>H', b, head + 18)[0]
        self.loca_long = struct.unpack_from('>h', b, head + 50)[0] == 1
        self.num_glyphs = struct.unpack_from('>H', b, self.t['maxp'][0] + 4)[0]
        hh = self.t['hhea'][0]
        self.ascender, self.descender, self.line_gap = struct.unpack_from('>hhh', b, hh + 4)
        self.num_hmetrics = struct.unpack_from('>H', b, hh + 34)[0]
        os2 = self.t.get('OS/2')
        self.cap_height = None
        if os2:
            ver = struct.unpack_from('>H', b, os2[0])[0]
            self.typo_asc, self.typo_desc, self.typo_gap = struct.unpack_from('>hhh', b, os2[0] + 68)
            if ver >= 2:
                self.x_height, self.cap_height = struct.unpack_from('>hh', b, os2[0] + 86)
        self._cmap = self._read_cmap()
        self.coords = None  # normalized variation coords
        if wght is not None and 'fvar' in self.t:
            self.coords = self._normalize({'wght': wght})

    # ---------- cmap ----------
    def _read_cmap(self):
        b = self.b
        base = self.t['cmap'][0]
        n = struct.unpack_from('>H', b, base + 2)[0]
        best = None
        for i in range(n):
            pid, eid, off = struct.unpack_from('>HHI', b, base + 4 + 8 * i)
            fmt = struct.unpack_from('>H', b, base + off)[0]
            if fmt == 12 and (best is None or best[0] != 12):
                best = (12, base + off)
            elif fmt == 4 and best is None:
                best = (4, base + off)
        m = {}
        fmt, o = best
        if fmt == 12:
            ng = struct.unpack_from('>I', b, o + 12)[0]
            for i in range(ng):
                s, e, g = struct.unpack_from('>III', b, o + 16 + 12 * i)
                for c in range(s, e + 1):
                    m[c] = g + (c - s)
        else:
            segx2 = struct.unpack_from('>H', b, o + 6)[0]
            seg = segx2 // 2
            ends = struct.unpack_from('>%dH' % seg, b, o + 14)
            starts = struct.unpack_from('>%dH' % seg, b, o + 16 + segx2)
            deltas = struct.unpack_from('>%dh' % seg, b, o + 16 + 2 * segx2)
            ro_base = o + 16 + 3 * segx2
            ros = struct.unpack_from('>%dH' % seg, b, ro_base)
            for i in range(seg):
                for c in range(starts[i], ends[i] + 1):
                    if c == 0xFFFF:
                        continue
                    if ros[i] == 0:
                        g = (c + deltas[i]) & 0xFFFF
                    else:
                        a = ro_base + 2 * i + ros[i] + 2 * (c - starts[i])
                        g = struct.unpack_from('>H', b, a)[0]
                        if g:
                            g = (g + deltas[i]) & 0xFFFF
                    m[c] = g
        return m

    def glyph_index(self, cp):
        return self._cmap.get(cp, 0)

    def advance(self, gid):
        o = self.t['hmtx'][0]
        i = min(gid, self.num_hmetrics - 1)
        return struct.unpack_from('>H', self.b, o + 4 * i)[0]

    # ---------- variations ----------
    def _normalize(self, user):
        b = self.b
        o = self.t['fvar'][0]
        _, _, ao, _, ac, asz = struct.unpack_from('>HHHHHH', b, o)
        self.axes = []
        coords = []
        for k in range(ac):
            tag, mn, df, mx = struct.unpack_from('>4siii', b, o + ao + k * asz)
            tag = tag.decode()
            mn, df, mx = mn / 65536, df / 65536, mx / 65536
            v = min(max(user.get(tag, df), mn), mx)
            if v < df:
                n = (v - df) / (df - mn)
            elif v > df:
                n = (v - df) / (mx - df)
            else:
                n = 0.0
            coords.append(n)
            self.axes.append(tag)
        if 'avar' in self.t:
            a = self.t['avar'][0]
            p = a + 8
            for k in range(len(coords)):
                cnt = struct.unpack_from('>H', b, p)[0]
                maps = [struct.unpack_from('>hh', b, p + 2 + 4 * j) for j in range(cnt)]
                p += 2 + 4 * cnt
                v = coords[k]
                for j in range(1, len(maps)):
                    f0, t0 = maps[j - 1][0] / 16384, maps[j - 1][1] / 16384
                    f1, t1 = maps[j][0] / 16384, maps[j][1] / 16384
                    if f0 <= v <= f1:
                        coords[k] = t0 if f1 == f0 else t0 + (v - f0) / (f1 - f0) * (t1 - t0)
                        break
        return coords

    def _gvar_deltas(self, gid, npts, pts_xy, endpts):
        """Return list of (dx,dy) for npts+4 points (incl. phantom points)."""
        b = self.b
        g = self.t['gvar'][0]
        (major, minor, axis_count, shared_count, shared_off, glyph_count, flags,
         data_off) = struct.unpack_from('>HHHHIHHI', b, g)
        long_off = flags & 1
        if long_off:
            o0, o1 = struct.unpack_from('>II', b, g + 20 + 4 * gid)
        else:
            o0, o1 = struct.unpack_from('>HH', b, g + 20 + 2 * gid)
            o0 *= 2; o1 *= 2
        total = [[0.0, 0.0] for _ in range(npts + 4)]
        if o1 == o0:
            return total
        gd = g + data_off + o0

        def shared_tuple(i):
            return [v / 16384 for v in struct.unpack_from('>%dh' % axis_count, b, g + shared_off + 2 * axis_count * i)]

        tvc, doff = struct.unpack_from('>HH', b, gd)
        count = tvc & 0x0FFF
        p = gd + 4
        serial = gd + doff
        hdrs = []
        for _ in range(count):
            dsize, tidx = struct.unpack_from('>HH', b, p)
            p += 4
            if tidx & 0x8000:
                peak = [v / 16384 for v in struct.unpack_from('>%dh' % axis_count, b, p)]
                p += 2 * axis_count
            else:
                peak = shared_tuple(tidx & 0x0FFF)
            start = end = None
            if tidx & 0x4000:
                start = [v / 16384 for v in struct.unpack_from('>%dh' % axis_count, b, p)]
                p += 2 * axis_count
                end = [v / 16384 for v in struct.unpack_from('>%dh' % axis_count, b, p)]
                p += 2 * axis_count
            hdrs.append((dsize, tidx, peak, start, end))

        def read_points(q):
            n = b[q]; q += 1
            if n & 0x80:
                n = ((n & 0x7F) << 8) | b[q]; q += 1
            if n == 0:
                return None, q
            pts = []
            last = 0
            while len(pts) < n:
                c = b[q]; q += 1
                run = (c & 0x7F) + 1
                for _ in range(run):
                    if c & 0x80:
                        d = struct.unpack_from('>H', b, q)[0]; q += 2
                    else:
                        d = b[q]; q += 1
                    last += d
                    pts.append(last)
            return pts, q

        def read_deltas(q, n):
            out = []
            while len(out) < n:
                c = b[q]; q += 1
                run = (c & 0x3F) + 1
                if c & 0x80:
                    out.extend([0] * run)
                elif c & 0x40:
                    out.extend(struct.unpack_from('>%dh' % run, b, q)); q += 2 * run
                else:
                    out.extend(struct.unpack_from('>%db' % run, b, q)); q += run
            return out, q

        shared_pts = None
        if tvc & 0x8000:
            shared_pts, serial = read_points(serial)
        allpts = npts + 4
        for dsize, tidx, peak, start, end in hdrs:
            q0 = serial
            serial += dsize
            # scalar
            s = 1.0
            for k, c in enumerate(self.coords):
                pk = peak[k]
                if pk == 0:
                    continue
                if c == 0:
                    s = 0; break
                if start is not None:
                    st, en = start[k], end[k]
                    if c < st or c > en:
                        s = 0; break
                    if c < pk:
                        s *= (c - st) / (pk - st)
                    elif c > pk:
                        s *= (en - c) / (en - pk)
                else:
                    if (c < 0) != (pk < 0) or abs(c) > abs(pk):
                        s = 0; break
                    s *= c / pk
            if s == 0:
                continue
            q = q0
            if tidx & 0x2000:
                pts, q = read_points(q)
            else:
                pts = shared_pts
            if pts is None:
                pts = list(range(allpts))
            xs, q = read_deltas(q, len(pts))
            ys, q = read_deltas(q, len(pts))
            d = [None] * allpts
            for i, pi in enumerate(pts):
                if pi < allpts:
                    d[pi] = (xs[i], ys[i])
            if len(pts) < allpts:
                d = self._iup(d, pts_xy, endpts)
            for i in range(allpts):
                if d[i] is not None:
                    total[i][0] += d[i][0] * s
                    total[i][1] += d[i][1] * s
        return total

    @staticmethod
    def _iup(d, pts, endpts):
        out = list(d)
        start = 0
        for end in endpts:
            idx = [i for i in range(start, end + 1) if d[i] is not None]
            if not idx:
                for i in range(start, end + 1):
                    out[i] = (0, 0)
            elif len(idx) == 1:
                for i in range(start, end + 1):
                    if d[i] is None:
                        out[i] = d[idx[0]]
            else:
                n = len(idx)
                for k in range(n):
                    a = idx[k]; c = idx[(k + 1) % n]
                    i = a + 1
                    while True:
                        if i > end:
                            i = start
                        if i == c:
                            break
                        res = []
                        for ax in (0, 1):
                            pa, pc, pi = pts[a][ax], pts[c][ax], pts[i][ax]
                            da, dc = d[a][ax], d[c][ax]
                            lo, hi = (pa, pc) if pa <= pc else (pc, pa)
                            dlo, dhi = (da, dc) if pa <= pc else (dc, da)
                            if pa == pc:
                                res.append(da if da == dc else 0)
                            elif pi <= lo:
                                res.append(dlo)
                            elif pi >= hi:
                                res.append(dhi)
                            else:
                                res.append(dlo + (dhi - dlo) * (pi - lo) / (hi - lo))
                        out[i] = tuple(res)
                        i += 1
            start = end + 1
        for i in range(len(out)):
            if out[i] is None:
                out[i] = (0, 0)
        return out

    # ---------- glyf ----------
    def _glyph_range(self, gid):
        lo = self.t['loca'][0]
        if self.loca_long:
            a, e = struct.unpack_from('>II', self.b, lo + 4 * gid)
        else:
            a, e = struct.unpack_from('>HH', self.b, lo + 2 * gid)
            a *= 2; e *= 2
        return self.t['glyf'][0] + a, e - a

    def points(self, gid, depth=0):
        """Return (points[(x,y,on)], endpts) with variations applied."""
        b = self.b
        o, ln = self._glyph_range(gid)
        if ln == 0:
            return [], []
        nc = struct.unpack_from('>h', b, o)[0]
        if nc < 0:
            pts, ends = [], []
            p = o + 10
            while True:
                fl, cg = struct.unpack_from('>HH', b, p); p += 4
                if fl & 1:
                    a1, a2 = struct.unpack_from('>hh', b, p); p += 4
                else:
                    a1, a2 = struct.unpack_from('>bb', b, p); p += 2
                ma, mb, mc, md = 1.0, 0.0, 0.0, 1.0
                if fl & 8:
                    ma = md = struct.unpack_from('>h', b, p)[0] / 16384; p += 2
                elif fl & 0x40:
                    ma, md = [v / 16384 for v in struct.unpack_from('>hh', b, p)]; p += 4
                elif fl & 0x80:
                    ma, mb, mc, md = [v / 16384 for v in struct.unpack_from('>hhhh', b, p)]; p += 8
                cp, ce = self.points(cg, depth + 1)
                base = len(pts)
                for (x, y, on) in cp:
                    pts.append((ma * x + mc * y + a1, mb * x + md * y + a2, on))
                ends.extend(e + base for e in ce)
                if not fl & 0x20:
                    break
            return pts, ends
        ends = list(struct.unpack_from('>%dH' % nc, b, o + 10))
        npts = ends[-1] + 1 if ends else 0
        p = o + 10 + 2 * nc
        il = struct.unpack_from('>H', b, p)[0]
        p += 2 + il
        flags = []
        while len(flags) < npts:
            f = b[p]; p += 1
            flags.append(f)
            if f & 8:
                r = b[p]; p += 1
                flags.extend([f] * r)
        xs, ys = [], []
        v = 0
        for f in flags:
            if f & 2:
                d = b[p]; p += 1
                v += d if f & 0x10 else -d
            elif not f & 0x10:
                v += struct.unpack_from('>h', b, p)[0]; p += 2
            xs.append(v)
        v = 0
        for f in flags:
            if f & 4:
                d = b[p]; p += 1
                v += d if f & 0x20 else -d
            elif not f & 0x20:
                v += struct.unpack_from('>h', b, p)[0]; p += 2
            ys.append(v)
        pts = [(xs[i], ys[i], flags[i] & 1) for i in range(npts)]
        if self.coords and any(self.coords) and 'gvar' in self.t:
            d = self._gvar_deltas(gid, npts, [(x, y) for x, y, _ in pts], ends)
            pts = [(pts[i][0] + d[i][0], pts[i][1] + d[i][1], pts[i][2]) for i in range(npts)]
        return pts, ends

    def contours(self, gid):
        pts, ends = self.points(gid)
        out = []
        start = 0
        for end in ends:
            c = pts[start:end + 1]
            start = end + 1
            if len(c) < 2:
                continue
            # expand implied on-curve points
            n = len(c)
            seq = []
            for i in range(n):
                p, q = c[i], c[(i + 1) % n]
                seq.append(p)
                if not p[2] and not q[2]:
                    seq.append(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, 1))
            # rotate to start on an on-curve point
            k = next((i for i, p in enumerate(seq) if p[2]), None)
            if k is None:
                continue
            seq = seq[k:] + seq[:k]
            segs = []
            i = 0
            m = len(seq)
            while i < m:
                p0 = seq[i]
                p1 = seq[(i + 1) % m]
                if p1[2]:
                    segs.append(((p0[0], p0[1]), (p1[0], p1[1]), (p1[0], p1[1])))  # line as {p1,p2,p2}
                    i += 1
                else:
                    p2 = seq[(i + 2) % m]
                    segs.append(((p0[0], p0[1]), (p1[0], p1[1]), (p2[0], p2[1])))
                    i += 2
            segs = [s for s in segs if s[0] != s[2] or s[0] != s[1]]
            if segs:
                out.append(segs)
        return out


def get_font(path, wght=None):
    return Font(path, wght)


if __name__ == '__main__':
    import sys, zlib
    f = get_font(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else None)
    text = sys.argv[3] if len(sys.argv) > 3 else '한글가A'
    # rasterize glyphs with even-odd-free nonzero winding scanline to a PNG for visual check
    S = 96
    W = S * len(text)
    img = bytearray(W * S)
    for ci, ch in enumerate(text):
        g = f.glyph_index(ord(ch))
        segs = [s for c in f.contours(g) for s in c]
        lines = []
        for (p0, p1, p2) in segs:
            for k in range(8):
                t0, t1 = k / 8, (k + 1) / 8
                def ev(t):
                    return ((1 - t) ** 2 * p0[0] + 2 * t * (1 - t) * p1[0] + t * t * p2[0],
                            (1 - t) ** 2 * p0[1] + 2 * t * (1 - t) * p1[1] + t * t * p2[1])
                lines.append((ev(t0), ev(t1)))
        sc = S / f.upem
        for py in range(S):
            y = (S - 1 - py + 0.5) / sc + f.descender
            for px in range(S):
                x = (px + 0.5) / sc
                w = 0
                for (a, c) in lines:
                    if (a[1] <= y) != (c[1] <= y):
                        xi = a[0] + (y - a[1]) / (c[1] - a[1]) * (c[0] - a[0])
                        if xi > x:
                            w += 1 if c[1] > a[1] else -1
                if w:
                    img[py * W + ci * S + px] = 255
    raw = b''.join(b'\0' + bytes(img[r * W:(r + 1) * W]) for r in range(S))
    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', W, S, 8, 0, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')
    out = sys.argv[4] if len(sys.argv) > 4 else 'ttf_test.png'
    open(out, 'wb').write(png)
    print('wrote', out, 'axes coords', f.coords)
