#!/usr/bin/env python3
"""Canonical-position ("apex") CNF for  T'(m,k) >= J.

Step A':  take any set of N = 1 + m*ES(k) points, pick an extremal point p, sort the
other N-1 points by angle around p, cut them into m consecutive blocks of ES(k)
points, and keep one convex k-gon from each block.  After the canonical projective
map (Lean formalisation of Heule-Scheucher, Sec. 5) the kept points are x-sorted,
the blocks are consecutive in x, and every orientation o(p,a,b), a<b, is +.

Labels:  point 1 = p (apex);  points 2..n, n = 1+m*k, x-sorted;
         block g = {2+g*k, ..., 1+(g+1)*k} is a convex k-gon.
All o(1,a,b) are TRUE, so they are omitted (every axiom through point 1 is satisfied).

UNSAT  =>  every set of 1 + m*ES(k) points contains a convex J-gon,
           i.e.  g(J) <= 1 + m*ES(k).

Clauses
  (1) signotope axioms on {2..n}, all 8 per 4-tuple
  (2) block convexity: a<b<c<d in a block  ->  o_abc = o_abd  and  o_acd = o_bcd
  (3) convex J-gons through the apex = apex + (J-1)-cup  ->  ban (J-1)-cups
  (4) pure J-caps                                         ->  ban J-caps
  (5) mixed convex J-gons: leftmost l, rightmost r, cup of length p and cap of
      length q from l to r, p+q = J+2, 3 <= p <= J-2, 3 <= q <= J-1
      (anchored chain vars A/B, existentials EA/EB, plus the valid monotonicity
       EA[l,r,p] -> EA[l,r,p-1]: drop an interior point of a cup)
  (6) lexicographic reflection break on t_a = o(a,a+1,a+2)   (HS eq. 20, Lean eq. 7)
      x-reflection + relabelling maps block g to block m-1-g, so it is sound here.
All chain variables are one-directional (Plaisted-Greenbaum): sound for UNSAT.
"""
import sys, itertools, json, os


class ApexEncoder:
    def __init__(self, m, k, J=7, lex=True):
        self.m, self.k, self.J, self.lex = m, k, J, lex
        self.n = 1 + m * k
        self.nv = 0
        self.cl = []
        self.O = {}
        # allocate orientation variables first, in lexicographic order (predictable ids)
        for a, b, c in itertools.combinations(range(2, self.n + 1), 3):
            self.O[(a, b, c)] = self.new()
        self.U, self.V, self.A, self.B, self.EA, self.EB, self.E = {}, {}, {}, {}, {}, {}, {}

    def new(self):
        self.nv += 1
        return self.nv

    def o(self, a, b, c):
        return self.O[(a, b, c)]

    def get(self, d, key):
        if key not in d:
            d[key] = self.new()
        return d[key]

    def add(self, *lits):
        self.cl.append(lits)

    def tvar(self, a):                      # t_a = o(a, a+1, a+2)
        return self.o(a, a + 1, a + 2)

    # ---------------------------------------------------------------
    def axioms(self):
        trip = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]
        for a, b, c, d in itertools.combinations(range(2, self.n + 1), 4):
            x = (self.o(a, b, c), self.o(a, b, d), self.o(a, c, d), self.o(b, c, d))
            for i, j, k in trip:            # forbid + - + and - + - on every sub-triple
                self.add(-x[i], x[j], -x[k])
                self.add(x[i], -x[j], x[k])

    def blocks(self):
        for g in range(self.m):
            pts = range(2 + g * self.k, 2 + (g + 1) * self.k)
            for a, b, c, d in itertools.combinations(pts, 4):
                p, q = self.o(a, b, c), self.o(a, b, d)
                self.add(p, -q); self.add(-p, q)
                p, q = self.o(a, c, d), self.o(b, c, d)
                self.add(p, -q); self.add(-p, q)

    def pure_chain_ban(self, store, sign, L):
        """ban pure chains of length L (sign=+1 cups / -1 caps); non-anchored chains."""
        n = self.n
        lit = (lambda v: v) if sign > 0 else (lambda v: -v)
        for i in range(2, n + 1):
            for r in range(i + 1, n + 1):
                for h in range(2, i):
                    self.add(-lit(self.o(h, i, r)), self.get(store, (i, r, 3)))
        for s in range(4, L):
            for h, i, r in itertools.combinations(range(2, n + 1), 3):
                self.add(-self.get(store, (h, i, s - 1)), -lit(self.o(h, i, r)), self.get(store, (i, r, s)))
        for h, i, r in itertools.combinations(range(2, n + 1), 3):   # length L reached -> conflict
            self.add(-self.get(store, (h, i, L - 1)), -lit(self.o(h, i, r)))

    def mixed(self):
        n, J = self.n, self.J
        P = J - 2            # longest cup used in a mixed split (longer cups are banned)
        Q = J - 1            # longest cap used in a mixed split (J-caps banned separately)
        for l in range(2, n + 1):
            for i in range(l + 1, n + 1):
                for r in range(i + 1, n + 1):
                    self.add(-self.o(l, i, r), self.get(self.A, (l, i, r, 3)))
                    self.add(self.o(l, i, r), self.get(self.B, (l, i, r, 3)))
        for l, h, i, r in itertools.combinations(range(2, n + 1), 4):
            ohir = self.o(h, i, r)
            for p in range(4, P + 1):
                self.add(-self.get(self.A, (l, h, i, p - 1)), -ohir, self.get(self.A, (l, i, r, p)))
            for q in range(4, Q + 1):
                self.add(-self.get(self.B, (l, h, i, q - 1)), ohir, self.get(self.B, (l, i, r, q)))
        for (l, i, r, p), v in list(self.A.items()):
            self.add(-v, self.get(self.EA, (l, r, p)))
        for (l, i, r, q), v in list(self.B.items()):
            self.add(-v, self.get(self.EB, (l, r, q)))
        for (l, r, p), v in list(self.EA.items()):     # monotonicity (valid: drop an interior point)
            if p > 3 and (l, r, p - 1) in self.EA:
                self.add(-v, self.EA[(l, r, p - 1)])
        for (l, r, q), v in list(self.EB.items()):
            if q > 3 and (l, r, q - 1) in self.EB:
                self.add(-v, self.EB[(l, r, q - 1)])
        for l in range(2, n + 1):
            for r in range(l + 2, n + 1):
                for p in range(3, P + 1):
                    q = J + 2 - p
                    if 3 <= q <= Q and (l, r, p) in self.EA and (l, r, q) in self.EB:
                        self.add(-self.EA[(l, r, p)], -self.EB[(l, r, q)])

    def lex_pairs(self):
        n = self.n
        a0 = -(-n // 2) - 1          # ceil(n/2) - 1
        b0 = n // 2 + 1              # floor(n/2) + 1
        pairs = []
        a, b = a0, b0
        while a >= 2 and b <= n - 2:
            pairs.append((a, b)); a -= 1; b += 1
        return pairs                 # compare t_a (left half, read outward) >= t_b

    def lexbreak(self):
        prev = None                  # e_0 = TRUE
        pairs = self.lex_pairs()
        for idx, (a, b) in enumerate(pairs):
            X, Y = self.tvar(a), self.tvar(b)
            pre = [] if prev is None else [-prev]
            self.add(*pre, X, -Y)                       # equal so far -> not (X=F, Y=T)
            if idx < len(pairs) - 1:
                e = self.get(self.E, idx + 1)
                self.add(*pre, -X, -Y, e)
                self.add(*pre, X, Y, e)
                prev = e

    def build(self):
        self.axioms()
        self.blocks()
        self.pure_chain_ban(self.U, +1, self.J - 1)     # apex + (J-1)-cup
        self.pure_chain_ban(self.V, -1, self.J)         # J-cap
        self.mixed()
        if self.lex:
            self.lexbreak()

    def write(self, prefix):
        with open(prefix + ".cnf", "w") as f:
            f.write(f"c canonical-apex encoding: {self.m} convex {self.k}-gons + apex, forbid convex {self.J}-gon\n")
            f.write(f"c points 1..{self.n}; point 1 = apex (all o(1,a,b) TRUE, omitted); points 2..{self.n} x-sorted\n")
            f.write(f"c UNSAT => g({self.J}) <= 1 + {self.m}*ES({self.k})\n")
            f.write(f"c orientation var id of (a,b,c), 2<=a<b<c<={self.n}: lexicographic rank + 1 (ids 1..{len(self.O)})\n")
            f.write(f"p cnf {self.nv} {len(self.cl)}\n")
            for c in self.cl:
                f.write(" ".join(map(str, c)) + " 0\n")
        meta = dict(m=self.m, k=self.k, J=self.J, n=self.n, n_vars=self.nv, n_clauses=len(self.cl),
                    n_orient=len(self.O), lex=self.lex, lex_pairs=self.lex_pairs(),
                    t_vars={a: self.tvar(a) for a in range(2, self.n - 1)})
        json.dump(meta, open(prefix + "_meta.json", "w"), indent=1)
        return meta


if __name__ == "__main__":
    m, k = int(sys.argv[1]), int(sys.argv[2])
    J = int(sys.argv[3]) if len(sys.argv) > 3 else 7
    prefix = sys.argv[4] if len(sys.argv) > 4 else f"apex_{m}x{k}_J{J}"
    e = ApexEncoder(m, k, J)
    e.build()
    meta = e.write(prefix)
    print(f"{m} convex {k}-gons + apex: n={e.n} points, vars={e.nv:,}, clauses={len(e.cl):,}, "
          f"size={os.path.getsize(prefix + '.cnf')/1e6:.1f} MB")
