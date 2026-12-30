#!/usr/bin/env python3
"""gapfile.py RUN N WD (2026-12-02, split bed 21:05: once the HS window is used up, split on "gap" orientation bits
instead of march_cu). For every piece of RUN being solved (claimed, no split file yet) whose HS window is used up
(windowfile.kids() is None -- the REAL function, imported), writes tree/NID.icnf with the next 6 gap bits
o(a,a+1,a+3) not fixed by the piece, in the window's order (outward from the first lex pair), all 64 assignments: a
complete cover (c3 certifies it as usual when it reuses the file). Never overwrites. A piece with no gap bits left gets
no file: c3 splits it with march_cu. Run it next to windowfile.py's loop (window first, gap bits after)."""
import itertools, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import windowfile                                    # parses RUN N WD from sys.argv, like this script
from windowfile import c3, kids, RUN, N
from direct_cubes import lex_pairs
GD = 6
_ORD = {}


def gap_order(n, k=3):
    """the orientation variables o(x, x+1, x+k), x outward from the first lex pair (k = 3: the gap bits)"""
    if (n, k) not in _ORD:
        tri = {t: i + 1 for i, t in enumerate(itertools.combinations(range(2, n + 1), 3))}
        c0 = lex_pairs(n)[0][0]
        _ORD[n, k] = [tri[(x, x + 1, x + k)] for x in sorted(range(2, n + 1 - k), key=lambda x: (abs(x - c0 - 0.5), x))]
    return _ORD[n, k]


def gapkids(cube, n=None, gd=GD):
    fixed = {abs(l) for l in cube}
    g = [v for v in gap_order(N if n is None else n) if v not in fixed][:gd]
    if not g:
        return None
    return [[v if b else -v for v, b in zip(g, bits)] for bits in itertools.product((True, False), repeat=len(g))]


def main():
    cfg = c3.json.load(open(os.path.join(RUN, 'config.json')))
    st = c3.State(RUN, c3.parse_caps(cfg['caps'])); st.refresh()
    made = had = win = none = 0
    for nid in c3.read_claims(RUN):
        if nid == 'r' or st.state(nid) not in ('solve', 'split'):
            continue
        path = os.path.join(RUN, 'tree', nid + '.icnf')
        if os.path.exists(path):
            had += 1
            continue
        cube = st.cube(nid)
        if kids(cube) is not None:                   # the window still applies: windowfile.py's job
            win += 1
            continue
        ks = gapkids(cube)
        if ks is None:
            none += 1
            continue
        tmp = '%s.gf_%d.tmp' % (path, os.getpid())
        with open(tmp, 'w') as f:
            f.write('c gapfile: next %d gap bits o(a,a+1,a+3), %d cubes\n' % (len(ks[0]), len(ks)))
            f.write(''.join('a ' + ' '.join(map(str, k)) + ' 0\n' for k in ks))
        try:
            os.link(tmp, path)
            made += 1
        except FileExistsError:
            had += 1
        os.remove(tmp)
    print(time.strftime('%F %T'), 'gap split files written %d, already had a file %d, window still applies %d, gap bits used up (march) %d'
          % (made, had, win, none), flush=True)


if __name__ == '__main__':
    main()
