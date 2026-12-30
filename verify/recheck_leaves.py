#!/usr/bin/env python3
"""recheck_leaves.py LOGDIR TOP.icnf BASE_AX4.cnf CADICAL LRATCHECK [--n 5] [--seed 1] [--max-seconds 60] [--jobs 4]
Redo random level-1 leaves of 4H+ from nothing: write formula + top cube, let CaDiCaL 3.0.0 refute it with an ASCII LRAT
proof, have the checker accept it (command: LRATCHECK CNF PROOF, e.g. "frat-rs lratchk"), and compare the proof's sha256
with the one in the log. The run called CaDiCaL with OPTS below (the options of Heule and Scheucher, TACAS 2024), and
CaDiCaL is deterministic, so with the same version and options the hashes agree; a proof the checker accepts is a valid
refutation either way. Only leaves solved against BASE_AX4 are drawn. --max-seconds: only leaves whose logged solve took
at most this long."""
import argparse, concurrent.futures as cf, hashlib, os, random, shlex, subprocess, tempfile
OPTS = ['--sat', '--reducetarget=10', '--forcephase', '--phase=0']   # harmless twice, if CADICAL is build.sh's wrapper
a = argparse.ArgumentParser(); [a.add_argument(x) for x in ('logs', 'top', 'base', 'cadical', 'check')]
a.add_argument('--n', type=int, default=5); a.add_argument('--seed', type=int, default=1)
a.add_argument('--max-seconds', type=float, default=60); a.add_argument('--jobs', type=int, default=4); a = a.parse_args()
cubes = [l.split()[1:-1] for l in open(a.top) if l.startswith('a ')]
L = open(a.base).read().splitlines(keepends=True); h = next(i for i, l in enumerate(L) if l.startswith('p '))
nv, nc, body = int(L[h].split()[2]), int(L[h].split()[3]), ''.join(l for l in L[h + 1:] if l[0] != 'c')
tag = 'base=' + hashlib.sha256(open(a.base, 'rb').read()).hexdigest()[:16]
cpu, sha = {}, {}
for fn in os.listdir(a.logs):
    for line in open(os.path.join(a.logs, fn)):
        p = line.rstrip('\n').split(',', 6)
        if len(p) == 7 and p[1].count('.') == 1:
            if p[2:4] == ['solve', 'unsat']: cpu[p[1]] = float(p[4])
            elif p[2:4] == ['leaf', 'VERIFIED'] and p[6].startswith('sha256:') and tag in p[6].split(): sha[p[1]] = p[6].split()[0][7:]
pool = sorted(n for n in sha if 1 < cpu.get(n, 0) <= a.max_seconds)
pick = random.Random(a.seed).sample(pool, min(a.n, len(pool)))


def redo(n):
    with tempfile.TemporaryDirectory() as d:
        c = cubes[int(n[2:])]; cnf, prf = d + '/f.cnf', d + '/p.lrat'
        with open(cnf, 'w') as f:
            f.write('p cnf %d %d\n' % (nv, nc + len(c)) + body + ''.join(x + ' 0\n' for x in c))
        r = subprocess.run([a.cadical] + OPTS + ['-q', '--lrat=true', '--binary=false', cnf, prf], stdout=subprocess.DEVNULL).returncode
        k = subprocess.run(shlex.split(a.check) + [cnf, prf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        got = hashlib.sha256(open(prf, 'rb').read()).hexdigest()
    return n, r == 20, k == 0, got == sha[n]


print('%d level-1 leaves in range; redoing %d' % (len(pool), len(pick)), flush=True)
ok = True
with cf.ThreadPoolExecutor(a.jobs) as ex:
    for n, u, k, s in ex.map(redo, pick):
        ok &= u and k; print(n, 'UNSAT' if u else 'NOT UNSAT', '| proof accepted' if k else '| proof REFUSED', '| sha256 same as logged' if s else '| sha256 differs', flush=True)
raise SystemExit(not ok)
