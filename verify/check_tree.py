#!/usr/bin/env python3
"""check_tree.py LOGDIR TREEDIR TOP.icnf BASE_AX4.cnf  (about a minute, 3 GB; standard library only, shares no code
with solver/c3.py). Checks that the event log certifies the whole search tree of 4H+:
  - starting at the root, every node is a leaf with a checked refutation, or is split; every split has a checked cover
    proof (node + "no child" is unsatisfiable) whose recorded hash equals the hash of the child cubes in TREEDIR;
  - every step that used clauses inherited from its parent (lem=HASH) has a parent whose own clause list with that hash
    was checked; every step used the formula BASE_AX4.cnf (its sha256 is in the log).
It trusts the log's word VERIFIED: that each LRAT proof passed frat-rs when it was made. To test that word, redo any
leaves you like with recheck_leaves.py. Exit status 0 only if everything holds."""
import collections, hashlib, os, sys

logs, tree, top, base = sys.argv[1:5]
want = 'base=' + hashlib.sha256(open(base, 'rb').read()).hexdigest()[:16]


def cubes(path):
    return [l.split()[1:-1] for l in open(path) if l.startswith('a ')]


def cubes_hash(cs):
    return hashlib.sha256(''.join(' '.join(c) + '\n' for c in cs).encode()).hexdigest()[:16]


reset, steps = {}, collections.defaultdict(list)        # steps[node] = (time, event, base ok, own clause hash / cover hash, lem)
for fn in sorted(os.listdir(logs)):
    for line in open(os.path.join(logs, fn)):
        p = line.rstrip('\n').split(',', 6)
        if len(p) != 7 or p[0] == 'time':
            continue
        t, node, event, status, info = float(p[0]), p[1], p[2], p[3], p[6]
        if event == 'reset':
            reset[node] = max(t, reset.get(node, 0))
        elif status == 'VERIFIED':
            f = info.split()
            lem = next((x[4:] for x in f if x.startswith('lem=')), '')
            own = f[5].split('=')[1].split(':')[0] if event == 'lemmas' else f[5] if event == 'cover' else ''
            steps[node].append((t, event, want in f, own, lem))

bad, count, stack = [], collections.Counter(), ['r']
good = lambda n, e: [s for s in steps.get(n, ()) if s[1] == e and s[0] > reset.get(n, 0) and s[2]]


def lem_ok(node, s):
    return not s[4] or any(x[3] == s[4] for x in good(node.rsplit('.', 1)[0], 'lemmas'))


while stack:
    n = stack.pop(); depth = n.count('.')
    if any(lem_ok(n, s) for s in good(n, 'leaf')):
        count['leaves'] += 1; count['level %d' % depth] += 1
        continue
    path = top if n == 'r' else os.path.join(tree, n + '.icnf')
    if not os.path.exists(path):
        bad.append(n + ': no refutation and no split'); continue
    cs = cubes(path); h = cubes_hash(cs)
    if not any(s[3] == h and lem_ok(n, s) for s in good(n, 'cover')):
        bad.append(n + ': its split has no checked cover'); continue
    if any(s[4] for s in good(n, 'lemmas')) and not any(lem_ok(n, s) for s in good(n, 'lemmas')):
        bad.append(n + ': its clause list rests on an unchecked one'); continue
    count['splits'] += 1; count['level %d' % depth] += 1
    stack.extend('%s.%d' % (n, i) for i in range(len(cs)))
print('formula', want[5:], '|', ', '.join('%s %d' % kv for kv in sorted(count.items())))
print('\n'.join(bad[:20]))
print('RESULT: every branch is closed' if not bad else 'RESULT: %d problems' % len(bad))
sys.exit(bool(bad))
