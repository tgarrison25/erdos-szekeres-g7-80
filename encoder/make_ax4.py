#!/usr/bin/env python3
"""make_ax4.py SRC DST N: SRC without the 4 implied signotope
clauses per 4-tuple of points 2..N (orientation variable of triple (a,b,c) = its lex rank + 1 among points 2..N).
Per 4-tuple a<b<c<d with x = (abc, abd, acd, bcd), the 8 clauses forbid +-+ and -+- on each sub-triple of x. Kept:
sub-triples (0,1,2) and (0,2,3) (Heule-Scheucher's 4); dropped: (0,1,3) and (1,2,3), each the resolvent of two kept
clauses on the middle variable, e.g. (-x0 x1 -x2) and (-x0 x2 -x3) give (-x0 x1 -x3). Asserts: every kept clause is
present, exactly 4 x C(N-1,4) lines are dropped, and the output is SRC's clauses minus those (a subset of SRC)."""
import hashlib, itertools, math, sys
src, dst, N = sys.argv[1], sys.argv[2], int(sys.argv[3])
TRI = {t: i + 1 for i, t in enumerate(itertools.combinations(range(2, N + 1), 3))}
need, drop = set(), set()
for p, q, r, s in itertools.combinations(range(2, N + 1), 4):
    x = (TRI[(p, q, r)], TRI[(p, q, s)], TRI[(p, r, s)], TRI[(q, r, s)])
    for (i, j, k), to in (((0, 1, 2), need), ((0, 2, 3), need), ((0, 1, 3), drop), ((1, 2, 3), drop)):
        to.add(tuple(sorted((-x[i], x[j], -x[k]))))
        to.add(tuple(sorted((x[i], -x[j], x[k]))))
lines = open(src).read().splitlines()
h = next(i for i, l in enumerate(lines) if l.startswith('p '))
nv, nc = map(int, lines[h].split()[2:4])
out, seen, n = [], set(), 0
for l in lines[h + 1:]:
    if not l.strip() or l.startswith('c'):
        continue
    t = tuple(sorted(int(v) for v in l.split()[:-1]))
    if len(t) == 3 and t in drop:
        n += 1
        continue
    if len(t) == 3 and t in need:
        seen.add(t)
    out.append(l)
want = 4 * math.comb(N - 1, 4)
assert n == want, 'dropped %d, expected %d' % (n, want)
assert seen == need, '%d kept signotope clauses missing' % len(need - seen)
assert len(out) == nc - n, (len(out), nc, n)
with open(dst, 'w') as f:
    f.write('p cnf %d %d\n' % (nv, len(out)))
    f.write('\n'.join(out) + '\n')
print('%s: %d of %d clauses (dropped %d = 4 x C(%d,4)); all %d kept signotope clauses present; sha256 %s' % (
    dst, len(out), nc, n, N - 1, len(need), hashlib.sha256(open(dst, 'rb').read()).hexdigest()))
