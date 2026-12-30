#!/usr/bin/env python3
"""splitbits.py: the split c3 makes inline when a capped piece has no prepared tree/NID.icnf. config.json:
"splitter": {"module": ".../splitbits.py", "n": 33, "wd": 6}. Order, each family used once the one before is used up:
  window  the next WD Heule-Scheucher window bits (windowfile.kids, the real function)
  gap     the next 6 gap bits o(a, a+1, a+3) (gapfile.gapkids, the real function)
  wide    the next 6 unfixed o(a, a+1, a+k), k = 4, 5, ... (same centre-outward order as the gap bits), then any
          unfixed orientation variable, all 64 assignments
Every family's children cover the piece (window drops only assignments the formula refutes by unit propagation; gap
and wide keep all assignments); c3 certifies each cover with a checked proof as usual. Returns (None, None) only when
every orientation variable is fixed."""
import itertools, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import windowfile                                    # imports cleanly with no RUN N WD on the command line
import gapfile
WIDE = 6
_ALL = {}


def wide_order(n):
    if n not in _ALL:
        out, seen = [], set()
        for k in range(4, n - 1):
            for v in gapfile.gap_order(n, k):
                if v not in seen:
                    seen.add(v); out.append(v)
        out += [i + 1 for i in range(len(list(itertools.combinations(range(2, n + 1), 3)))) if i + 1 not in seen]
        _ALL[n] = out
    return _ALL[n]


def split_with_kind(cube, n, wd=6):
    ks = windowfile.kids(cube, n, wd)
    if ks is not None:
        return ks, 'window'
    ks = gapfile.gapkids(cube, n)
    if ks is not None:
        return ks, 'gap'
    fixed = {abs(l) for l in cube}
    g = [v for v in wide_order(n) if v not in fixed][:WIDE]
    if not g:
        return None, None
    return [[v if b else -v for v, b in zip(g, bits)] for bits in itertools.product((True, False), repeat=len(g))], 'wide'


def split(cube, n, wd=6):
    return split_with_kind(cube, n, wd)[0]
