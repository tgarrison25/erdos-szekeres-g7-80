#!/usr/bin/env python3
"""Heule-Scheucher-style cubes for the DIRECT apex formula with n points (own implementation).

Splits on t_a = o(a,a+1,a+2) over a window of L consecutive a's centred on the first lex pair,
exactly like the package's cubes_t.py (checked against its output on n = 33, 36, 37), but computed
from n alone, without reading the formula. A window assignment is dropped when it has
  * 4 consecutive TRUE  (6-cup, a convex 7-gon with the apex),
  * 5 consecutive FALSE (7-cap),
  * a violated lex prefix (reflection break: t_a >= t_b on the pairs, read outward from the middle);
the formula refutes all three by unit propagation, so the kept cubes cover it.
Orientation variable of (a,b,c), 2 <= a < b < c <= n, is its lexicographic rank + 1.

usage: direct_cubes.py n L OUT.cubes       (writes "a lits 0" lines; prints the cube count)
"""
import itertools, sys


def t_vars(n):
    want = {(a, a + 1, a + 2): a for a in range(2, n - 1)}
    t = {}
    for i, c in enumerate(itertools.combinations(range(2, n + 1), 3)):
        if c in want:
            t[want[c]] = i + 1
    return t


def lex_pairs(n):
    a, b, pairs = -(-n // 2) - 1, n // 2 + 1, []
    while a >= 2 and b <= n - 2:
        pairs.append((a, b)); a -= 1; b += 1
    return pairs


def setup(n, L):
    t, pairs = t_vars(n), lex_pairs(n)
    c0 = pairs[0][0]
    window = list(range(c0 - L // 2 + 1, c0 + L // 2 + 1))
    assert all(a in t for a in window), 'window too long'
    wpairs = [(a, b) for a, b in pairs if a in window and b in window]
    return t, window, wpairs


def kept(bits, window, wpairs):
    """True if this window assignment survives the three drop rules."""
    L = len(bits)
    if any(all(bits[i:i + 4]) for i in range(L - 3)) or any(not any(bits[i:i + 5]) for i in range(L - 4)):
        return False
    s = dict(zip(window, bits))
    for a, b in wpairs:
        if s[a] != s[b]:
            return s[a]
    return True


def cubes(n, L):
    t, window, wpairs = setup(n, L)
    return [[t[a] if b else -t[a] for a, b in zip(window, bits)]
            for bits in itertools.product((True, False), repeat=L) if kept(bits, window, wpairs)]


def random_cubes(n, L, k, seed):
    """k distinct cubes drawn uniformly from the full split at depth L (rejection sampling)."""
    import random
    t, window, wpairs = setup(n, L)
    rng, out, seen = random.Random(seed), [], set()
    while len(out) < k:
        bits = tuple(rng.random() < 0.5 for _ in range(L))
        if bits not in seen and kept(bits, window, wpairs):
            seen.add(bits)
            out.append([t[a] if b else -t[a] for a, b in zip(window, bits)])
    return out


if __name__ == '__main__':
    n, L, path = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    cs = cubes(n, L)
    with open(path, 'w') as f:
        for c in cs:
            f.write('a ' + ' '.join(map(str, c)) + ' 0\n')
    print(len(cs))
