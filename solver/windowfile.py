#!/usr/bin/env python3
"""windowfile.py RUN N WD [--dry] [--test K]: the Heule-Scheucher (HS) window split.
For every piece of RUN being solved (claimed, no split file yet), writes tree/NID.icnf with the next WD HS window bits
t_a = o(a,a+1,a+2) (the window grows outward from the first lex pair, direct_cubes.setup; a piece whose cube fixes m
window bits gets window length m+WD), dropping assignments with 4 TRUE / 5 FALSE in a row or a violated lex prefix
(direct_cubes.kept: the formula refutes those by unit propagation, so the kept cubes cover the piece -- c3 certifies
the cover as usual when it reuses the file). Never overwrites. A piece whose window is used up gets no file: c3 splits
it with march_cu.
--test K: the cover check on K random top cubes at levels 1 and 2 (base + cube + no child must be UNSAT), no files."""
import itertools, os, random, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import c3
from direct_cubes import setup, kept


def _argv():
    """RUN N WD from the command line (scripts that import this module set sys.argv first); None when absent, so the
    module imports cleanly anywhere (2026-12-07: splitbits.py / c3's inline split pass n and wd explicitly)"""
    a = [x for x in sys.argv[1:] if not x.startswith('--')]
    try:
        return a[0], int(a[1]), int(a[2])
    except (IndexError, ValueError):
        return None, None, None


RUN, N, WD = _argv()
T = setup(N, 2)[0] if N else None                       # kept for importers that read wf.T / wf.TV (bits1.py)
TV = set(T.values()) if N else None
_TV = {}


def window_vars(n):
    if n not in _TV:
        _TV[n] = set(setup(n, 2)[0].values())
    return _TV[n]


def kids(cube, n=None, wd=None):
    n = N if n is None else n
    wd = WD if wd is None else wd
    TV = window_vars(n)
    fixed = {abs(l): l > 0 for l in cube if abs(l) in TV}
    try:
        t, win, wp = setup(n, len(fixed) + wd)
    except AssertionError:                              # window used up
        return None
    if any(t[a] not in fixed for a in setup(n, len(fixed))[1]):   # fixed bits are not the window prefix: no window split
        return None
    new = [a for a in win if t[a] not in fixed]
    out = []
    for bits in itertools.product((True, False), repeat=len(new)):
        s = dict(zip(new, bits))
        full = tuple(s[a] if a in s else fixed[t[a]] for a in win)
        if kept(full, win, wp):
            out.append([t[a] if s[a] else -t[a] for a in new])
    return out



def main():   # 2026-11-19: guarded so splittime.py can import kids() (the real function, not a copy)
    cfg = c3.json.load(open(os.path.join(RUN, 'config.json')))
    st = c3.State(RUN, c3.parse_caps(cfg['caps'])); st.refresh()

    if '--test' in sys.argv:                                # cover check: base + cube + (no child) must be UNSAT
        K = int(sys.argv[sys.argv.index('--test') + 1])
        L = open(os.path.join(RUN, cfg['base'])).read().splitlines(keepends=True); hp = next(j for j, l in enumerate(L) if l.startswith('p '))
        V, C0 = map(int, L[hp].split()[2:4]); BODY = ''.join(l for l in L[hp + 1:] if not l.startswith('c ')); del L
        rng = random.Random(17)
        tops = [c3.read_cubes(os.path.join(RUN, cfg['top']))[i] for i in rng.sample(range(cfg['top_cubes']), K)]
        for i, top in enumerate(tops):
            k1 = kids(top); k2top = top + rng.choice(k1); k2 = kids(k2top)
            for lev, cube, ks in ((1, top, k1), (2, k2top, k2)):
                f = '/tmp/wf_test_%d.cnf' % os.getpid()
                with open(f, 'w') as g:
                    g.write('p cnf %d %d\n' % (V, C0 + len(cube) + len(ks))); g.write(BODY)
                    g.write(''.join('%d 0\n' % l for l in cube)); g.write(''.join(' '.join(str(-l) for l in k) + ' 0\n' for k in ks))
                t0 = time.time(); rc = subprocess.run([os.path.join(HERE, 'bin', 'cadical'), '-q', f]).returncode
                print('top %d level %d: %d children, cover %s in %.1f s' % (i, lev, len(ks), {20: 'UNSAT', 10: 'SAT'}.get(rc, rc),
                      time.time() - t0), flush=True)
                os.remove(f)
        sys.exit()

    claims = c3.read_claims(RUN)
    made = none = had = 0
    for nid in claims:
        if nid == 'r' or st.state(nid) not in ('solve', 'split'):   # 2026-11-23: also capped pieces already in march (loop was dead)
            continue
        path = os.path.join(RUN, 'tree', nid + '.icnf')
        if os.path.exists(path):
            had += 1
            continue
        ks = kids(st.cube(nid))
        if ks is None:
            none += 1
            continue
        if '--dry' in sys.argv:
            made += 1
            continue
        tmp = '%s.wf_%d.tmp' % (path, os.getpid())
        with open(tmp, 'w') as f:
            f.write('c windowfile: next %d HS window bits, %d cubes\n' % (WD, len(ks)))
            f.write(''.join('a ' + ' '.join(map(str, k)) + ' 0\n' for k in ks))
        try:
            os.link(tmp, path)
            made += 1
        except FileExistsError:
            had += 1
        os.remove(tmp)
    print(time.strftime('%F %T'), 'window split files written %d, already had a file %d, window used up (march) %d' % (made, had, none), flush=True)


if __name__ == '__main__':
    main()
