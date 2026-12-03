"""Replace files inside an existing WWE 2K25 cake (FDIR v9.3) while keeping
everything else (entry order, hashes, tombstone entries, flags, _textures.tdb,
header type, TOC encryption + CRCs, per-file data mangling) exactly as the
original.

New file data is Oodle-compressed (game's own oo2core_9_win64.dll, Kraken) in
the same chunk size as the original entry and appended at the end of the cake.
If the TOC grows (more chunks), the first data blobs that sit right after the
TOC are copied to the end as well (re-mangled for their new offset).

usage:
  cakepatch.py build  --orig <orig.cak> --out <dir or file> [--key HEX] [--plain-toc] [--level N]
                      --replace <game/path>=<local file> [--replace ...]
  cakepatch.py inplace --cake <cake> [--key HEX] --backup <file> --replace ...   (modifies <cake>!)
  cakepatch.py restore --cake <cake> --backup <file>

The output cake MUST keep the original file name (bakedfileNN.cak): the game
derives the TOC/data keys from the name.
"""
import sys, os, struct, argparse, json, hashlib, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cakelib import (Cake, SECTOR, xorcrc_encrypt, file_mangling_key_v93, file_data_encrypt,
                     file_data_decrypt)
from oodle import Oodle, KRAKEN


def build_blob(e, data, oodle, level):
    if not data:
        raise ValueError('empty replacement not supported: ' + e.path)
    if e.compressed:
        if e.sectors_per_chunk == 0:
            raise ValueError('compressed entry without chunk size: ' + e.path)
        csz = e.sectors_per_chunk * SECTOR
        parts, ends, tot = [], [], 0
        for i in range(0, len(data), csz):
            raw = data[i:i + csz]
            comp = oodle.compress(raw, KRAKEN, level)
            if len(comp) >= len(raw):  # reader treats chunk == raw size as stored
                comp = raw
            # self-check
            if comp is not raw and oodle.decompress(comp, len(raw)) != raw:
                raise RuntimeError('oodle roundtrip failed')
            parts.append(comp)
            tot += len(comp)
            ends.append(tot)
        return b''.join(parts), ends
    return bytes(data), [len(data)]


def serialize_toc(c, new_entries, lut_flags):
    """Return (header_info_plain(0x54 bytes) builder, list of plain sections)."""
    s0 = b''.join(struct.pack('<QI', h, fl) for h, fl in c.dir_lut)
    s1 = b''.join(struct.pack('<QI', h, lut_flags.get(h, fl)) for h, fl in c.file_lut)
    s2 = b''.join(e.pack() for e in new_entries) + c.files_tail
    s3 = c.sec_plain[3]
    s4 = c.sec_plain[4]
    return [s0, s1, s2, s3, s4]


def layout(secs):
    offs = []
    p = 0x5C
    for i, s in enumerate(secs):
        offs.append(p)
        p += len(s)
        if i < len(secs) - 1:
            p = (p + 3) & ~3
    return offs, p


def encode_toc(c, secs, offs, toc_end, nchunks, encrypt):
    out = bytearray(toc_end)
    hdr = bytearray(open(c.path, 'rb').read(8))
    flags = c.hflags
    if not encrypt:
        flags &= 0x7FFF
    struct.pack_into('<H', hdr, 6, flags)
    out[0:8] = hdr
    crcs = []
    for s, o in zip(secs, offs):
        b = bytearray(s)
        if encrypt:
            crc = xorcrc_encrypt(b, c.key)
        else:
            crc = 1
        crcs.append(crc)
        out[o:o + len(b)] = b
    vals = [c.nfiles, c.ndirs, nchunks]
    for s, crc, o in zip(secs, crcs, offs):
        vals += [len(s), crc, o]
    vals += [c.pad1, c.pad2, toc_end]
    info = bytearray(struct.pack('<21I', *vals))
    if encrypt:
        xorcrc_encrypt(info, c.key)
    out[8:0x5C] = info
    return bytes(out)


def plan(c, replacements, oodle, level, encrypt_toc):
    """Compute new entries. Returns (entries, lut_flags, blobs[(entry_index, bytes_plain)], toc bytes builder)."""
    import copy
    entries = []
    for e in c.files:
        n = copy.copy(e)
        n.chunks = list(e.chunks)
        entries.append(n)
    lut_flags = {}
    new_blobs = {}
    for gp, local in replacements:
        e = c.lookup(gp)
        if e is None:
            raise KeyError('not in cake: ' + gp)
        data = open(local, 'rb').read()
        blob, ends = build_blob(e, data, oodle, level)
        n = entries[e.index]
        n.comp_size = len(blob)
        n.exp_size = len(data)
        n.chunks = ends
        new_blobs[e.index] = blob
        from cakelib import fnv64i
        h = fnv64i(e.path)
        lut_flags[h] = e.index & 0x7FFFFFFF  # clear 'empty' bit, it has data now
        print('replace %-60s idx=%d es %X->%X cs %X->%X chunks %d->%d' % (
            e.path, e.index, e.exp_size, n.exp_size, e.comp_size, n.comp_size, len(e.chunks), len(n.chunks)))
    nchunks = sum(len(n.chunks) for n in entries)
    secs = serialize_toc(c, entries, lut_flags)
    offs, toc_end = layout(secs)
    # relocate any original blob overlapping the new TOC area
    reloc = []
    for e in c.files:
        if e.index in new_blobs or e.comp_size == 0:
            continue
        stored = e.chunks[-1] if e.chunks else e.comp_size
        if e.offset < toc_end:
            reloc.append(e.index)
    print('nchunks %d->%d, toc_end %X->%X, relocating %d leading blobs' % (c.nchunks, nchunks, c.toc_size, toc_end, len(reloc)))
    return entries, lut_flags, new_blobs, reloc, nchunks


def write_appended(c, fout, start, entries, new_blobs, reloc):
    """Append blobs at 'start'; set offsets; mangle. fout positioned anywhere."""
    pos = start
    fout.seek(pos)
    for idx in reloc:
        e = c.files[idx]
        plain = bytearray(c.read_raw(e))  # decrypted
        n = entries[idx]
        n.offset = pos
        if n.encrypted & 1:
            k = file_mangling_key_v93(c.key, n.comp_size, n.offset)
            file_data_encrypt(plain, k, n.comp_size)
        fout.write(plain)
        pos += len(plain)
    for idx, blob in new_blobs.items():
        n = entries[idx]
        n.offset = pos
        b = bytearray(blob)
        if n.encrypted & 1:
            k = file_mangling_key_v93(c.key, n.comp_size, n.offset)
            file_data_encrypt(b, k, n.comp_size)
        fout.write(b)
        pos += len(b)
    return pos


def finalize_toc(c, fout, entries, lut_flags, nchunks, encrypt):
    secs = serialize_toc(c, entries, lut_flags)
    offs, toc_end = layout(secs)
    toc = encode_toc(c, secs, offs, toc_end, nchunks, encrypt)
    fout.seek(0)
    fout.write(toc)
    return toc_end


def parse_repl(lst):
    out = []
    for r in lst:
        gp, local = r.split('=', 1)
        out.append((gp.replace('\\', '/'), local))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=['build', 'inplace', 'restore'])
    ap.add_argument('--orig')
    ap.add_argument('--out')
    ap.add_argument('--cake')
    ap.add_argument('--backup')
    ap.add_argument('--key')
    ap.add_argument('--plain-toc', action='store_true')
    ap.add_argument('--level', type=int, default=4)
    ap.add_argument('--oodle')
    ap.add_argument('--replace', action='append', default=[])
    a = ap.parse_args()

    if a.mode == 'restore':
        meta_len = struct.unpack('<I', open(a.backup, 'rb').read(4))[0]
        with open(a.backup, 'rb') as bf:
            bf.seek(4)
            meta = json.loads(bf.read(meta_len))
            head = bf.read()
        assert hashlib.sha1(head).hexdigest() == meta['head_sha1']
        with open(a.cake, 'r+b') as f:
            f.seek(0)
            f.write(head)
            f.truncate(meta['orig_size'])
        print('restored', a.cake, 'to', meta['orig_size'], 'bytes')
        return

    key = int(a.key, 16) if a.key else None
    oodle = Oodle(a.oodle)
    repl = parse_repl(a.replace)
    encrypt = not a.plain_toc

    if a.mode == 'build':
        out = a.out
        if os.path.isdir(out):
            out = os.path.join(out, os.path.basename(a.orig))
        if os.path.basename(out).lower() != os.path.basename(a.orig).lower():
            print('WARNING: output name differs from original; keys are name-derived!')
        c = Cake(a.orig, key=key)
        assert all(x is not False for x in c.crc_ok), 'bad key / corrupted TOC'
        entries, lut_flags, new_blobs, reloc, nchunks = plan(c, repl, oodle, a.level, encrypt)
        orig_size = os.path.getsize(a.orig)
        with open(a.orig, 'rb') as fi, open(out, 'wb') as fo:
            shutil.copyfileobj(fi, fo, 16 << 20)
        with open(out, 'r+b') as fo:
            end = write_appended(c, fo, orig_size, entries, new_blobs, reloc)
            toc_end = finalize_toc(c, fo, entries, lut_flags, nchunks, encrypt)
            fo.truncate(end)
        print('wrote', out, 'size', end, 'toc_end %X' % toc_end)
        c.close()
    else:  # inplace
        c = Cake(a.cake, key=key)
        assert all(x is not False for x in c.crc_ok), 'bad key / corrupted TOC'
        if os.path.exists(a.backup):
            raise SystemExit('backup exists; restore first or remove it: ' + a.backup)
        entries, lut_flags, new_blobs, reloc, nchunks = plan(c, repl, oodle, a.level, encrypt)
        orig_size = os.path.getsize(a.cake)
        secs = serialize_toc(c, entries, lut_flags)
        _, toc_end = layout(secs)
        with open(a.cake, 'rb') as f:
            head = f.read(max(toc_end, c.toc_size))
        meta = json.dumps({'orig_size': orig_size, 'head_sha1': hashlib.sha1(head).hexdigest(),
                           'cake': os.path.basename(a.cake)}).encode()
        with open(a.backup, 'wb') as bf:
            bf.write(struct.pack('<I', len(meta)) + meta + head)
        c.f.close()
        c.f = open(a.cake, 'rb')
        with open(a.cake, 'r+b') as fo:
            end = write_appended(c, fo, orig_size, entries, new_blobs, reloc)
            fo.flush()
            toc_end = finalize_toc(c, fo, entries, lut_flags, nchunks, encrypt)
        print('patched in place', a.cake, 'new size', end, 'backup', a.backup)
        c.close()


if __name__ == '__main__':
    main()
