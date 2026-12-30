#!/usr/bin/env python3
"""formula.py OUT.cnf: the 4H+ formula. 33 points: the apex (point 1) and the blocks below, left to right, with no
convex 7-gon. The signotope axioms, the ban on convex 7-gons and the reflection break are in sat_apex.py. Here:
  - each hexagon block is in convex position;
  - the 4-point block is a 4-cup or a 4-cap (all four of its orientations are equal);
  - the spread points (the 1st, 3rd and 5th point of every block) contain a convex hexagon. There are at least
    ES(6) = 17 of them, so this is implied; it links the blocks."""
import itertools, sys
from sat_apex import ApexEncoder

SIZES = (1, 1, 6, 6, 4, 6, 6, 1, 1)          # S S H H C H H S S; the word is a palindrome, as the reflection break needs
CUPCAP = 4                                   # index of the cup/cap block


class Formula(ApexEncoder):
    def __init__(self):
        assert SIZES == SIZES[::-1]
        super().__init__(1, sum(SIZES), 7)

    def equal(self, x, y):
        self.add(x, -y); self.add(-x, y)

    def block_points(self):
        s = 2
        for k in SIZES:
            yield list(range(s, s + k))
            s += k

    def blocks(self):
        for i, pts in enumerate(self.block_points()):
            for p, q, r, t in itertools.combinations(pts, 4):     # p < q < r < t in convex position
                self.equal(self.o(p, q, r), self.o(p, q, t))
                self.equal(self.o(p, r, t), self.o(q, r, t))
            if i == CUPCAP:
                p, q, r, t = pts
                self.equal(self.o(p, q, r), self.o(p, r, t))

    def some_convex(self, pts, m):
        """some convex m-gon among pts: a p-cup and a q-cap with the same leftmost point l and rightmost point r,
        p + q = m + 2 (q = 2: an m-cup alone; p = 2: an m-cap alone)"""
        reach = {}

        def chain(sign, l, h, i, k):                # true only if a k-chain from l ends with h, i
            if (sign, l, h, i, k) in reach:
                return reach[sign, l, h, i, k]
            v = reach[sign, l, h, i, k] = self.new()
            if k == 3:
                self.add(-v, sign * self.o(l, h, i))
            else:
                ys = []
                for g in pts:
                    if l < g < h:
                        y = self.new()
                        self.add(-y, chain(sign, l, g, h, k - 1))
                        self.add(-y, sign * self.o(g, h, i))
                        ys.append(y)
                self.add(-v, *ys)
            return v
        found = []
        for l, r in itertools.combinations(pts, 2):
            inner = [h for h in pts if l < h < r]
            if len(inner) < m - 2:
                continue
            for p in range(2, m + 1):
                s = self.new()
                for sign, k in ((1, p), (-1, m + 2 - p)):
                    if k >= 3:
                        self.add(-s, *[chain(sign, l, h, r, k) for h in inner])
                found.append(s)
        self.add(*found)


if __name__ == '__main__':
    e = Formula(); e.build()
    spread = [p for pts in e.block_points() for p in pts[0::2][:3]]
    assert len(spread) >= 17
    e.some_convex(spread, 6)
    with open(sys.argv[1], 'w') as f:
        f.write('c 4H+: apex + blocks of sizes %s, no convex 7-gon; spread points %s\n' % (SIZES, spread))
        f.write('p cnf %d %d\n' % (e.nv, len(e.cl)))
        f.writelines(' '.join(map(str, c)) + ' 0\n' for c in e.cl)
    print('%s: %d variables, %d clauses' % (sys.argv[1], e.nv, len(e.cl)))
