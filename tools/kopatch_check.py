"""Check which state the game's cakes are in before installing / after restoring the Korean patch.

usage: python -I kopatch_check.py <game folder> <manifest.tsv>
For every file the patch replaces, extracts it from the installed cake and compares its SHA-256 with the
original (column orig_sha256) and the patched file (column new_sha256).
Exit code 0 = every file is original (safe to install), 2 = every file is already patched,
1 = mixed / unknown (different game version or partial install).
"""
import sys, os, csv, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cakelib import Cake
from oodle import Oodle


def main():
    game, manifest = sys.argv[1], sys.argv[2]
    rows = list(csv.DictReader(open(manifest, encoding='utf-8-sig'), delimiter='\t'))
    oodle = Oodle(os.path.join(game, 'oo2core_9_win64.dll'))
    state = {'orig': 0, 'new': 0, 'other': 0}
    cakes = {}
    for r in rows:
        cake = r['cake']
        if cake not in cakes:
            cakes[cake] = Cake(os.path.join(game, 'bakedfile%s.cak' % cake))
            if not all(x is not False for x in cakes[cake].crc_ok):
                print('bakedfile%s.cak: TOC checksum error' % cake); return 1
        c = cakes[cake]
        e = c.lookup(r['asset'])
        if e is None:
            print('missing in bakedfile%s.cak: %s' % (cake, r['asset'])); state['other'] += 1; continue
        h = hashlib.sha256(c.extract(e, oodle)).hexdigest()
        s = 'orig' if h == r['orig_sha256'] else ('new' if h == r['new_sha256'] else 'other')
        state[s] += 1
        if s == 'other':
            print('unexpected content: bakedfile%s.cak %s' % (cake, r['asset']))
    for c in cakes.values():
        c.close()
    print('original=%d patched=%d other=%d (of %d)' % (state['orig'], state['new'], state['other'], len(rows)))
    if state['orig'] == len(rows):
        return 0
    if state['new'] == len(rows):
        return 2
    return 1


if __name__ == '__main__':
    sys.exit(main())
