"""Build the Korean patch files from the installed game's own files (no game data is shipped with the patch).

usage: python -I kobuild.py <game dir> <patch root> <out dir>
Reads   <game>/bakedfile{03,01,62}.cak            original string tables, font packs and the donor font
        <patch root>/data/manifest.tsv            cake, asset, kind, weight, orig_sha256, new_sha256
        <patch root>/data/ko_{03,01}.jsonl        [row index, string id, Korean text] for every translated row
        <patch root>/data/charset.txt, fonts.tsv  Hangul font character set / expected font hashes
        <patch root>/fonts/NotoSansKR-VF.ttf      Noto Sans KR variable font (SIL OFL 1.1)
Writes  <out dir>/payload/<cake>/<asset> and <out dir>/manifest.tsv (cake, asset, local, orig_sha256, new_sha256)
Every input taken from the game is checked against orig_sha256 and every output against new_sha256,
so the files built here are byte-identical to the ones the patch was tested with.
"""
import sys, os, csv, json, hashlib, struct, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from cakelib import Cake
from oodle import Oodle
import fntm
import build_hangul_slug as bhs

MANGLED = 0x100
DONOR = 'UI/Assets/Slug/Fonts/proximanova-regular.slug'
WEIGHTS = {'regular': (400, 'Regular'), 'medium': (500, 'Medium'), 'bold': (700, 'Bold'), 'black': (900, 'Black')}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def read_sdb(b):
    fmt, count = struct.unpack_from('<II', b, 0)
    rows = []
    for n in range(count):
        off, size, gid = struct.unpack_from('<III', b, 8 + 12 * n)
        raw = bytearray(b[off:off + size])
        if fmt == MANGLED:
            key = (off & 0xFF) ^ 0xCD
            for i, v in enumerate(raw):
                raw[i] = v ^ key
                key = v
        rows.append([gid, raw.decode('utf-8')])
    return fmt, rows


def write_sdb(fmt, rows):
    count = len(rows)
    head = bytearray(struct.pack('<II', fmt, count))
    body = bytearray()
    pos = 8 + 12 * count
    for gid, text in rows:
        enc = bytearray(text.encode('utf-8'))
        if fmt == MANGLED:
            key = (pos & 0xFF) ^ 0xCD
            for i, v in enumerate(enc):
                c = v ^ key
                enc[i] = c
                key = c
        head += struct.pack('<III', pos, len(enc), gid)
        body += enc + b'\0'
        pos += len(enc) + 1
    return bytes(head + body)


class Game:
    def __init__(self, game):
        self.game = game
        self.oodle = Oodle(os.path.join(game, 'oo2core_9_win64.dll'))
        self.cakes = {}

    def get(self, cake, asset):
        if cake not in self.cakes:
            self.cakes[cake] = Cake(os.path.join(self.game, 'bakedfile%s.cak' % cake))
        c = self.cakes[cake]
        e = c.lookup(asset)
        if e is None:
            raise SystemExit('게임 파일에 없음: bakedfile%s.cak %s' % (cake, asset))
        return c.extract(e, self.oodle)


def main():
    game, root, out = sys.argv[1], sys.argv[2], sys.argv[3]
    data = os.path.join(root, 'data')
    rows = list(csv.DictReader(open(os.path.join(data, 'manifest.tsv'), encoding='utf-8'), delimiter='\t'))
    g = Game(game)
    result = []

    def emit(r, blob):
        if sha(blob) != r['new_sha256']:
            raise SystemExit('만든 파일이 예상과 다릅니다: %s %s' % (r['cake'], r['asset']))
        local = os.path.join('payload', r['cake'], *r['asset'].split('/'))
        dst = os.path.join(out, local)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, 'wb') as f:
            f.write(blob)
        result.append((r['cake'], r['asset'], dst, r['orig_sha256'], r['new_sha256']))

    def original(r):
        blob = g.get(r['cake'], r['asset'])
        if sha(blob) != r['orig_sha256']:
            raise SystemExit('게임 파일이 이 패치가 만든 버전과 다릅니다: bakedfile%s.cak %s' % (r['cake'], r['asset']))
        return blob

    # ---- string tables
    for r in (r for r in rows if r['kind'] == 'sdb'):
        fmt, srows = read_sdb(original(r))
        with open(os.path.join(data, 'ko_%s.jsonl' % r['cake']), encoding='utf-8') as f:
            for line in f:
                idx, gid, text = json.loads(line)
                if srows[idx][0] != int(gid, 16):
                    raise SystemExit('문자열 ID 불일치: %s #%d' % (r['cake'], idx))
                srows[idx][1] = text
        emit(r, write_sdb(fmt, srows))
        print('string table bakedfile%s: %d rows' % (r['cake'], len(srows)))

    # ---- Hangul fonts (built from Noto Sans KR; metric-tag layout and decoration texels from the game's own font)
    donor = os.path.join(out, 'donor.slug')
    with open(donor, 'wb') as f:
        f.write(g.get('62', DONOR))
    expect = dict(l.split('\t') for l in open(os.path.join(data, 'fonts.tsv'), encoding='utf-8').read().split('\n') if l)
    fonts = {}
    for w, (wght, style) in WEIGHTS.items():
        p = os.path.join(out, 'notosanskr-%s.slug' % w)
        bhs.build(argparse.Namespace(out=p, ttf=os.path.join(root, 'fonts', 'NotoSansKR-VF.ttf'), wght=wght,
                                     name='Noto Sans KR', style=style, chars=os.path.join(data, 'charset.txt'),
                                     ks2350=True, donor=donor, scale=1.0))
        fonts[w] = open(p, 'rb').read()
        if sha(fonts[w]) != expect[w]:
            raise SystemExit('한글 글꼴 생성 결과가 예상과 다릅니다: %s' % w)
    ids = {w: fntm.asset_id('UI/Assets/Slug/Fonts/notosanskr-%s.slug' % w) for w in WEIGHTS}

    # ---- font packs: Hangul font goes in at fallback position 1, right after the primary font
    for r in (r for r in rows if r['kind'] == 'pack'):
        ents = fntm.parse_pack(original(r))
        w = r['weight']
        emit(r, fntm.build_pack([ents[0], (ids[w], fonts[w])] + ents[1:]))
    print('font packs:', sum(1 for r in rows if r['kind'] == 'pack'))

    for c in g.cakes.values():
        c.close()
    with open(os.path.join(out, 'manifest.tsv'), 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, delimiter='\t', lineterminator='\n')
        w.writerow(['cake', 'asset', 'local', 'orig_sha256', 'new_sha256'])
        w.writerows(result)
    print('built', len(result), 'files')


if __name__ == '__main__':
    main()
