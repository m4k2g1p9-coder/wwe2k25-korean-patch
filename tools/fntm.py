#!/usr/bin/env python3
"""
fntm.py - WWE 2K25 Slug font-pack ('FNTM') reader / writer.  Standard library only.

Pack layout (little endian, no alignment, no padding, no checksum over the pack):
    char[4] 'FNTM'
    u32     count
    count x { u64 id ; u32 size ; u8 font[size] }      # font = complete single 'guls' .slug file, byte-identical
    id = FNV-1a 64 of the lower-case asset path with '/' separators, e.g. 'ui/assets/slug/fonts/jaliarabic-bold.slug'
    Entry order = fallback order (entry 0 = primary font).

Commands:
  fntm.py list    <pack.slug>
  fntm.py extract <pack.slug> <outdir>
  fntm.py rebuild <pack.slug> <out.slug>                        # parse + re-emit, reports byte identity
  fntm.py append  <pack.slug> <font.slug> <assetpath> <out.slug> [--index N]
                  # insert a 'guls' font (default: at the end of the fallback chain)
  fntm.py verify  <samples dir>                                 # rebuild every pack + check every id against
                                                                # FNV-1a64(path of the identical single file)
  fntm.py hash    <assetpath>
"""
import sys, os, struct, glob, hashlib

MAGIC = b'FNTM'


def fnv1a64(data: bytes) -> int:
    h = 0xcbf29ce484222325
    for c in data:
        h = ((h ^ c) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return h


def asset_id(path: str) -> int:
    """ID used in packs: FNV-1a 64 over the lower-cased, '/'-separated asset path (ASCII)."""
    return fnv1a64(path.replace('\\', '/').lower().encode('ascii'))


def parse_pack(d: bytes):
    if d[:4] != MAGIC:
        raise ValueError('not an FNTM pack')
    count = struct.unpack_from('<I', d, 4)[0]
    o = 8
    ents = []
    for _ in range(count):
        fid, size = struct.unpack_from('<QI', d, o)
        blob = d[o + 12:o + 12 + size]
        if len(blob) != size: raise ValueError('truncated entry')
        ents.append((fid, blob))
        o += 12 + size
    if o != len(d):
        raise ValueError('trailing bytes after last entry: %d' % (len(d) - o))
    return ents


def build_pack(ents) -> bytes:
    out = bytearray(MAGIC + struct.pack('<I', len(ents)))
    for fid, blob in ents:
        if blob[:4] != b'guls': raise ValueError('entry is not a guls font')
        out += struct.pack('<QI', fid, len(blob)) + blob
    return bytes(out)


def font_name(blob):
    # NAME / SNAM strings via the tag table (body offsets +16)
    try:
        B = 16
        ntag, toff = struct.unpack_from('<II', blob, B + 4)
        res = {}
        for i in range(ntag):
            tg, v = struct.unpack_from('<4sI', blob, B + toff + i * 8)
            tg = tg[::-1]
            if tg in (b'NAME', b'SNAM'):
                o = B + toff + i * 8 + v
                res[tg] = blob[o:blob.index(b'\0', o)].decode('utf-8', 'replace')
        return '%s %s' % (res.get(b'NAME', '?'), res.get(b'SNAM', ''))
    except Exception:
        return '?'


def main(a):
    if len(a) < 3:
        print(__doc__); return 1
    cmd = a[1]
    if cmd == 'hash':
        v = asset_id(a[2]); print('%016x  (u32 lo=%08x hi=%08x)' % (v, v & 0xFFFFFFFF, v >> 32)); return 0
    if cmd == 'list':
        d = open(a[2], 'rb').read()
        for i, (fid, blob) in enumerate(parse_pack(d)):
            print('[%d] id=%016x size=%d  %s' % (i, fid, len(blob), font_name(blob)))
        return 0
    if cmd == 'extract':
        d = open(a[2], 'rb').read(); os.makedirs(a[3], exist_ok=True)
        for i, (fid, blob) in enumerate(parse_pack(d)):
            p = os.path.join(a[3], '%02d_%016x.slug' % (i, fid))
            open(p, 'wb').write(blob); print(p)
        return 0
    if cmd == 'rebuild':
        d = open(a[2], 'rb').read()
        r = build_pack(parse_pack(d))
        open(a[3], 'wb').write(r)
        print('rebuilt %s -> %s : %s' % (a[2], a[3], 'BYTE-IDENTICAL' if r == d else 'DIFFERENT'))
        return 0 if r == d else 2
    if cmd == 'append':
        d = open(a[2], 'rb').read(); font = open(a[3], 'rb').read(); path = a[4]; out = a[5]
        idx = None
        if '--index' in a: idx = int(a[a.index('--index') + 1])
        if font[:4] != b'guls': raise SystemExit('font is not a guls file')
        ents = parse_pack(d)
        fid = asset_id(path)
        if any(e[0] == fid for e in ents): raise SystemExit('id already present in pack')
        if idx is None: ents.append((fid, font))
        else: ents.insert(idx, (fid, font))
        r = build_pack(ents)
        open(out, 'wb').write(r)
        print('wrote %s : %d fonts, %d bytes, new id %016x for %r' % (out, len(ents), len(r), fid, path))
        # self check
        assert parse_pack(r)[idx if idx is not None else -1][1] == font
        return 0
    if cmd == 'verify':
        root = a[2]
        singles = {}
        for p in glob.glob(os.path.join(root, '**', '*.slug'), recursive=True):
            b = open(p, 'rb').read()
            if b[:4] == b'guls':
                rel = p.replace('\\', '/')
                k = rel.lower().find('/ui/assets/')
                singles.setdefault(hashlib.md5(b).hexdigest(), []).append(rel[k + 1:])
        npk = okb = idok = idn = 0
        for p in sorted(glob.glob(os.path.join(root, '**', '*.slug'), recursive=True)):
            d = open(p, 'rb').read()
            if d[:4] != MAGIC: continue
            npk += 1
            ents = parse_pack(d)
            same = build_pack(ents) == d
            okb += same
            print('%-75s %d fonts  rebuild=%s' % (os.path.relpath(p, root), len(ents), 'IDENTICAL' if same else 'DIFF'))
            for i, (fid, blob) in enumerate(ents):
                cands = singles.get(hashlib.md5(blob).hexdigest(), [])
                hit = [c for c in cands if asset_id(c) == fid]
                idn += 1; idok += bool(hit)
                print('    [%d] %016x %-28s single-file match=%s  id==fnv1a64(path): %s' % (
                    i, fid, font_name(blob), cands[:1] or '-', hit[0] if hit else 'NO'))
        print('packs: %d, byte-identical rebuilds: %d ; entries: %d, ids explained by FNV-1a64(path): %d' % (npk, okb, idn, idok))
        return 0
    print(__doc__); return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
