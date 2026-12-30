#!/usr/bin/env python3
"""Draws blocks.png (80 points, the apex and the nine blocks of 4H+, and the 33 points we keep) and cups.png."""
import math, random
import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon, Wedge

INK, MUTED, GREY, BLUE, ORANGE = '#0b0b0b', '#52514e', '#b9b8b2', '#2a78d6', '#eb6834'
BLOCKS = [('S', 1, 1), ('S', 1, 1), ('H', 17, 6), ('H', 17, 6), ('C', 7, 4), ('H', 17, 6), ('H', 17, 6), ('S', 1, 1), ('S', 1, 1)]
WIDTH = {'S': 7, 'H': 28, 'C': 20}                 # degrees
R0, R1 = 4.2, 10.2
rng = random.Random(4)
P = lambda deg, r: (r * math.cos(math.radians(deg)), r * math.sin(math.radians(deg)))
fig, ax = plt.subplots(figsize=(12, 6.9), dpi=160)
a = -90 - sum(WIDTH[k] for k, _, _ in BLOCKS) / 2
total = kept = 0
for i, (k, n, m) in enumerate(BLOCKS):
    w = WIDTH[k]; mid = a + w / 2
    ax.add_patch(Wedge((0, 0), R1 + .35, a, a + w, width=R1 + .35, fc='#f4f3ef' if i % 2 == 0 else '#ffffff', ec='#d9d8d2', lw=.8, zorder=0))
    cx, cy = P(mid, 7.3); keep = []
    if k == 'H':                                   # 6 points on an ellipse: a convex hexagon
        t0 = rng.uniform(0, 60)
        for j in range(6):
            t = math.radians(t0 + 60 * j + rng.uniform(-13, 13)); u, v = 1.25 * math.cos(t), 1.6 * math.sin(t)
            q = math.radians(mid); keep.append((cx + v * math.cos(q) - u * math.sin(q), cy + v * math.sin(q) + u * math.cos(q)))
        ax.add_patch(Polygon(keep, closed=True, fc=BLUE, alpha=.16, zorder=1)); ax.add_patch(Polygon(keep, closed=True, fill=False, ec=BLUE, lw=2, zorder=2))
    elif k == 'C':                                 # a 4-cup: bends away from the apex
        keep = [P(mid + d, r) for d, r in ((-7.3, 6.7), (-2.9, 7.75), (2.5, 7.85), (7.2, 6.8))]
        ax.plot(*zip(*keep), color=ORANGE, lw=2, zorder=2)
    else:
        keep = [P(mid, rng.uniform(6.2, 8.6))]
    rest = []; ring = list(zip(keep, keep[1:] + (keep[:1] if k == 'H' else []))) if len(keep) > 1 else []
    line = [(u[0] + (v[0] - u[0]) * t / 12, u[1] + (v[1] - u[1]) * t / 12) for u, v in ring for t in range(13)]   # stay off the lines
    while len(rest) < n - m:                       # the points we throw away
        q = P(rng.uniform(a + 1.6, a + w - 1.6), rng.uniform(R0, R1))
        if all(math.dist(q, z) > .5 for z in keep + rest) and all(math.dist(q, z) > .33 for z in line): rest.append(q)
    if rest: ax.scatter(*zip(*rest), s=20, color=GREY, zorder=3, lw=0)
    ax.scatter(*zip(*keep), s=48, color={'H': BLUE, 'C': ORANGE, 'S': INK}[k], zorder=4, ec='white', lw=1)
    x, y = P(mid, R1 + ({'H': 1.75, 'C': 1.25, 'S': .85}[k]))
    if k == 'S': ax.text(x, y, '1', ha='center', va='center', color=INK, fontsize=13)
    else: ax.text(x, y, '%d points\n%s' % (n, 'hexagon' if k == 'H' else '4-cup or 4-cap'), ha='center', va='center', color=INK, fontsize=13, linespacing=1.25)
    total += n; kept += m; a += w
assert (total + 1, kept + 1) == (80, 33)
ax.scatter([0], [0], s=110, color=INK, zorder=5); ax.text(.35, .3, 'apex', fontsize=14, color=INK, va='center')
ax.scatter([5.4], [.15], s=48, color=INK); ax.scatter([5.75], [.15], s=48, color=BLUE); ax.scatter([6.1], [.15], s=48, color=ORANGE)
ax.text(6.45, .15, '33 points we keep', fontsize=13, color=INK, va='center')
ax.scatter([5.75], [-.6], s=20, color=GREY); ax.text(6.45, -.6, '47 points we throw away', fontsize=13, color=INK, va='center')
ax.set_title('4H+: 80 points cut into nine blocks around the apex', fontsize=17, color=INK, loc='left', pad=10)
ax.set_aspect('equal'); ax.axis('off'); ax.autoscale_view(); ax.set_ylim(-12.1, 1)
fig.savefig('blocks.png', bbox_inches='tight', facecolor='white', pad_inches=.15)

# cups.png: a 4-cup, a 4-cap, and the apex with a 6-cup
fig, axs = plt.subplots(1, 3, figsize=(12, 3.9), dpi=160)
cup = lambda xs, d: [(x, d * .32 * (x - 2.5) ** 2) for x in xs]
for ax, pts, c, t in ((axs[0], cup((.7, 1.9, 3.2, 4.4), 1), ORANGE, '4-cup'), (axs[1], cup((.7, 1.9, 3.2, 4.4), -1), ORANGE, '4-cap'),
                      (axs[2], cup((0, .9, 1.9, 3.1, 4.1, 5), 1), BLUE, 'apex + 6-cup = convex 7-gon')):
    if len(pts) == 6:
        ax.add_patch(Polygon(pts + [(2.5, 3.6)], closed=True, fc=BLUE, alpha=.16)); ax.plot([pts[0][0], 2.5, pts[-1][0]], [pts[0][1], 3.6, pts[-1][1]], color=BLUE, lw=2, zorder=1)
        ax.scatter([2.5], [3.6], s=110, color=INK, zorder=5); ax.text(2.8, 3.72, 'apex', fontsize=13, color=INK, va='center')
    ax.plot(*zip(*pts), color=c, lw=2); ax.scatter(*zip(*pts), s=60, color=c, zorder=4, ec='white', lw=1)
    m = sum(y for _, y in pts) / len(pts); ax.set_title(t, fontsize=15, color=INK)
    ax.set_xlim(-.4, 5.6); ax.set_ylim(*((-.4, 4.1) if len(pts) == 6 else (m - 2.25, m + 2.25))); ax.set_aspect('equal'); ax.axis('off')
fig.savefig('cups.png', bbox_inches='tight', facecolor='white', pad_inches=.15)
