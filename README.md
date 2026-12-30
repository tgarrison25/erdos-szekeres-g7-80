# A certified SAT computation toward g(7) ≤ 80

We want to know how many points in the plane force a convex 7-gon. Let g(7) be the least number of points, no three on a
line, that always contain 7 points in convex position. Erdős and Szekeres conjectured that g(n) = 2^(n-2) + 1 [1], so g(7)
should be 33. The values g(4) = 5, g(5) = 9 and g(6) = 17 [2] are known, and g(7) is the first open case.

80 is not the best bound. Schroeder announced g(7) ≤ 81 [3] in September 2026, and in December 2026 Uyar announced 72 [4],
Rey González 69 [5], and Grenfell et al. 56 [6]. None of these is refereed yet. We want to push this method as far as it can
go.

**If our reduction and encoding are sound, g(7) ≤ 80.** We cut 80 points into blocks and ask a SAT solver for a
configuration with no convex 7-gon. We call the formula 4H+, and it is unsatisfiable. The run took 33,160 CPU-hours on
HiPerGator over eight days, and every step has an LRAT proof that was checked when it was made. The full write-up is
[paper/g7_writeup.pdf](paper/g7_writeup.pdf).

## The blocks

Choose an extremal point (the apex), sort the other points by angle around it, and cut them into consecutive blocks. A
block of 17 points holds a convex hexagon, and a block of 7 holds a 4-cup or a 4-cap. We keep one of these from each block
and throw away the rest.

![80 points cut into nine blocks around the apex](docs/blocks.png)

4H+ has nine blocks: two single points, two hexagons, a 4-cup or 4-cap, two more hexagons, and two single points. This
uses 1 + 1 + 17 + 17 + 7 + 17 + 17 + 1 + 1 = 79 points and the apex, so 80. We keep 33 of them. If 33 points like this
always contain a convex 7-gon, then so do any 80 points.

A cup bends away from the apex and a cap bends toward it. A 6-cup is not allowed, because together with the apex it is
already a convex 7-gon.

![A 4-cup, a 4-cap, and the apex with a 6-cup](docs/cups.png)

## Results

| Run | Bound | CPU-hours | Wall time | Outcome |
|---|---|---|---|---|
| 6 hexagons (test bed) | 103 | 25,994 | 9 days | certified UNSAT |
| **4H+** | **80** | **33,160** | **8 days** | **certified UNSAT** |

The search for 4H+ starts from 131,072 top cubes, one for each way to choose the shapes of the five larger blocks. It ends
with 1,486,683 leaves and 44,348 splits, and never goes deeper than level 6.

## Methods

**1. Encoding.** We use Heule and Scheucher's signotope encoding [7] with cup and cap chains and a reflection break. For
every three points there is one variable, which says whether they turn left or right. The apex is moved to a standard
position first, as in the Lean formalization of their proof [8]. The formula has 33 points, 70,304 variables and 603,098
clauses.

**2. Splitting.** First we split on the shapes of the blocks. Every piece then gets 20 minutes. If it doesn't finish, we
split it on 6 more variables near the middle, and its children inherit the short clauses that the solver has already
learned.

**3. Proofs.** For every leaf and every split, CaDiCaL [9] gives an LRAT proof, and a separate program (`frat-rs` [10])
checks it at once. So a mistake in the solver or in our splitting would be caught.

## What worked

| Idea | Effect |
|---|---|
| Spread hexagon | The 1st, 3rd and 5th points of the blocks also hold a hexagon, since there are at least 17 of them. We add this as extra clauses, and it links the blocks. |
| Splitting on the shapes of the blocks | The slowest child is 5× faster than with lookahead. It resolved 8 of 8 stuck pieces, against 0 of 24. |
| Heule–Scheucher window split below that | Better than lookahead below the top. |
| 20-minute cap, children inherit clauses of at most 5 literals | 1.61× over a 1-hour cap. |
| A cup/cap block | About 6× cheaper than our previous best formula. |
| Heule and Scheucher's CaDiCaL options | 21.5% less CPU. |

## What did not work

- **Lookahead cubes (`march_cu`).** We started with these. On the four nodes where both finished, they took 209.8
  CPU-hours against 27.7 for the block-shape split.
- **Other formulas.** Our first formula, with 6 pentagons, is satisfiable: the solver finds an abstract configuration with
  no convex 7-gon in 4 seconds. 33 points without any blocks is hopeless, at 3.9 × 10^5 CPU-hours or more. Seven pentagons
  are also well above 4H+.
- **Ruling out configurations that can't be drawn.** A solution of the formula doesn't have to come from real points. We
  tried to remove the ones that don't, but the loop did not converge, and this eliminated 0 of 1,074 cubes.
- **Changing the encoding.** Preprocessing did nothing, SBVA gave about 5%, extra triangle clauses made no real
  difference (3-7%), and a second spread hexagon was 2-8× worse.
- **Splitting the last hard pieces more.** Every split adds pieces, so we only do it to fill idle cores. When we raced a
  piece against its children, the piece won 109 times and the children 7.
- **Reusing clauses between cubes.** This gave about 1.06×.

## Why we think this is right

The reduction and the encoding are not formalized, so this is what you have to trust. Everything we can check agrees:

- **The formula.** `encoder/build_formula.sh` writes the formula and the top cubes from scratch, and they match the ones
  we solved.
- **The tree.** `verify/check_tree.py` shares no code with the solver. It checks that the leaves cover the whole formula
  and that the log has an accepted proof for every step.
- **The proofs.** We solved a few random leaves again on a different computer, and got the same proofs byte for byte.
- **Known values.** The same encoding gives g(5) = 9 and g(6) = 17.

The proofs are too large to include. We checked about 1.5 million leaf proofs when they were made and kept only their
sha256. The other 1%, and the proofs of all the splits, are about 260 GB. The log leaves out one file of 2,636 old records.
Those cubes had been carried over from another run, and we solved all of them again. CaDiCaL is deterministic, so anyone can make a
proof again and compare it.

### Please let us know if you find a mistake

If you find a problem with the reduction, the encoding, or any leaf, please let us know by opening an issue. You can check
the tree yourself. Download `results.tar.xz` (73 MB) from the Releases page into `certificate/`, then:

```bash
cd certificate
xz -dk base_ax4.cnf.xz top.icnf.xz
mkdir -p results tree
tar -xJf results.tar.xz -C results --strip-components=1
tar -xJf tree.tar.xz -C tree --strip-components=1
python3 ../verify/check_tree.py results tree top.icnf base_ax4.cnf
```

This takes 1 to 2 minutes and 3 GB of memory. To solve 5 random leaves again and compare their proofs with ours:

```bash
python3 ../verify/recheck_leaves.py results top.icnf base_ax4.cnf ../solver/bin/cadical "../solver/bin/frat-rs lratchk" --n 5
```

Each leaf needs up to 7 GB of memory. This needs the build below.

## Build

```bash
bash encoder/build_formula.sh   # writes the formula and compares it, 15 seconds
bash solver/build.sh            # CaDiCaL and frat-rs, at the versions we used
bash solver/demo.sh             # the whole pipeline on g(6) ≤ 17, about a minute
```

You need Linux, Python 3, `xz`, a C++ compiler and Rust.

| Path | What it is |
|---|---|
| `encoder/sat_apex.py` | the signotope encoding with the apex |
| `encoder/formula.py` | the blocks of 4H+ and the spread hexagon |
| `encoder/make_ax4.py` | drops implied clauses; the solver ran on this 459,258-clause subset |
| `encoder/top_cubes.py` | the 131,072 top cubes |
| `solver/c3.py` | the coordinator: solves, splits, and checks every proof |
| `solver/splitbits.py` | the window split |
| `verify/` | the two checkers |
| `certificate/` | the formulas, the top cubes, the split files, and the final audit |
| `docs/` | the figures and their script |
| `SHA256SUMS` | hashes of the certificate and of `results.tar.xz` |

## References

1. P. Erdős and G. Szekeres, "A combinatorial problem in geometry," *Compositio Mathematica*, vol. 2, pp. 463-470, 1935.
2. G. Szekeres and L. Peters, "Computer solution to the 17-point Erdős-Szekeres problem," *ANZIAM Journal*, vol. 48,
   pp. 151-164, 2006.
3. M. Schroeder, "Erdős–Szekeres: Upper Bounds for Convex Heptagons and Octagons," Zenodo, 2026.
   https://doi.org/10.5281/zenodo.22842891
4. A. Uyar, "Seventy-Two Points Force a Convex Heptagon," Zenodo, 2026. https://doi.org/10.5281/zenodo.25128413
5. C. Rey González, "Sixty-Nine Points Force a Convex Heptagon," Zenodo, 2026. https://doi.org/10.5281/zenodo.25603488
6. M. Grenfell, W. Klopp, J. R. Brisbourne, D. Askey, L. Ubbiali, J. McStay, J. Klopp, L. Köbis, and L. Koebis, "Every 56
   Points Contain a Convex Heptagon," preprint, 2026. https://github.com/macklpgr/convex-heptagon-56
7. M. J. H. Heule and M. Scheucher, "Happy Ending: An Empty Hexagon in Every Set of 30 Points," *Tools and Algorithms for
   the Construction and Analysis of Systems*, Springer, 2024. https://arxiv.org/abs/2403.00737
8. B. Subercaseaux, W. Nawrocki, J. Gallicchio, C. Codel, M. Carneiro, and M. J. H. Heule, "Formal Verification of the
   Empty Hexagon Number," *Interactive Theorem Proving*, LIPIcs, vol. 309, pp. 35:1-35:19, 2024.
   https://arxiv.org/abs/2403.17370
9. A. Biere, T. Faller, K. Fazekas, M. Fleury, N. Froleyks, and F. Pollitt, "CaDiCaL 2.0," *Computer Aided Verification*,
   Lecture Notes in Computer Science, vol. 14681, pp. 133-152, Springer, 2024.
10. S. Baek, M. Carneiro, and M. J. H. Heule, "A Flexible Proof Format for SAT Solver-Elaborator Communication," *Tools and
   Algorithms for the Construction and Analysis of Systems*, pp. 59-75, Springer, 2021.

## Credits

I created the pipeline and had Claude write the code.

Thomas Garrison, University of Florida
