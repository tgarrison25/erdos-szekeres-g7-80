#!/usr/bin/env python3
"""The 2^17 top cubes of 4H+: every shape of the four hexagon blocks (points 4-9, 10-15, 20-25, 26-31; the four signs
o(first, j, last)) and of the 4-cup/4-cap block (points 16-19; one sign o(16, 17, 19)), as an .icnf on stdout."""
import itertools
TRI = {t: i + 1 for i, t in enumerate(itertools.combinations(range(2, 34), 3))}
hexa = lambda f, l: [TRI[f, j, l] for j in range(f + 1, l)]
V = hexa(4, 9) + hexa(10, 15) + [TRI[16, 17, 19]] + hexa(20, 25) + hexa(26, 31)
print('c SSHHCHHSS block top: all shapes of the 4 hexagon blocks + the cup/cap block (17 variables)')
for bits in itertools.product((True, False), repeat=17):
    print('a ' + ' '.join(str(v if b else -v) for v, b in zip(V, bits)) + ' 0')
