#!/usr/bin/env python3
"""Certified cube-and-conquer for one CNF, on cluster nodes or any Linux machine . Any CNF and
cube file work. This is the coordinator that ran 4H+; its settings there are in this folder's README.md.

The search tree. Node ids: r = the whole formula, r.5 = its 6th top-level cube, r.5.3 = that cube's 4th child, ...
  level 1 (the top-level cubes)   split at once with march_cu -d 4         --caps split,7200,28800 --depth 4,2
  level 2                         CaDiCaL for at most 7200 CPU s, else split with march_cu -d 2
  level 3 and deeper              at most 28800 CPU s (8 h), else split with -d 2
The last cap and depth repeat at every deeper level, so no piece runs longer than 8 h. A cap can also count conflicts (5000c); 0 is no cap.
Every UNSAT answer is certified: CaDiCaL writes an ASCII LRAT proof, frat-rs lratchk checks it right away, and the
proof is kept gzipped. Every split is certified too: the node plus the negations of its children must be UNSAT (its
"cover", proved and checked the same way), so the leaves cover the whole formula; the root's cover certifies the
top-level cubes. A SAT answer stops every coordinator once its model is checked against the formula; it is saved.
Inherited clauses (2026-11-20, config.json inherit_len > 0): a capped solve's cut LRAT proof is checked step by step,
and its short clauses still undeleted at the cap (lemmas, kept as <id>.lemmas.cnf.gz in the store) are added to its
children's solves; every step whose formula held them is logged lem=<sha>, and audit and recheck trace it back.

The run directory is shared by every coordinator working on it (e.g. two SLURM jobs on two accounts):
  config.json, base.cnf      fixed by init (with the proof store, --store); caps, depth, keep_leaf and shallow_first
                             in config.json may change later: coordinators read them again every --reload seconds
  solve_base (optional)      config.json's solve_base + solve_base_sha256 (2026-11-13): coordinators started after it
                             is set solve, split and cover against that file in the run directory, which must hold only
                             clauses of base.cnf (checked at start), and log base=<sha> on what they certify; audit and
                             recheck use each step's own formula. STOP saying "drain-base" drains only older ones.
  tree/<id>.icnf             the children of each split node (r.icnf = the top-level cubes)
  results/<host>_<pid>.csv   one append-only file per coordinator: time,id,event,status,cpu_s,wall_s,info
  claims/<id>                a node being worked on (created with O_EXCL; stale ones are cleared at start)
  proofs/<r.N>/<id>.<event>.lrat.gz   the kept proofs (or the --store given at init); with keep_leaf (config.json,
                             default 1) below 1, only that fixed share of leaf proofs is kept and the rest are checked
                             and logged by sha256 (covers and refused proofs are always kept)
  models/, failed/           SAT models with their checks; refused proofs' checker logs
  SAT, STOP                  flags: a model was found (everything stops) / start no new pieces
A killed coordinator loses only the pieces it was running: start it again and it carries on. A first SIGTERM drains
(solvers and cubers stop at once, checks and gzips under way finish), a second kills everything. Failures that are
not the node's fault never make it stuck: a tool that cannot run stops the coordinator (preflight before anything is
claimed, exit 3), a killed checker or a full disk only means a retry; a node is stuck after three errors or a third
refused proof, and `reset` gives it a fresh start once the cause is fixed. Exit status 0, or 2 if nodes are stuck.

  c3.py init RUN --cnf base.cnf --top top.icnf [--caps split,7200,28800] [--depth 4,2] [--store DIR]
  c3.py work RUN [--workers N] [--hours H] [--bin DIR] [--scratch DIR] [--min-free GB] [--gzip-level N]
                 [--shallow-first] [--reload S]
  c3.py status RUN                 progress per level, CPU by kind, proof storage, the oldest running pieces
  c3.py audit RUN                  the verdict: UNSAT only when the root and every node below it are certified
  c3.py calibrate RUN --cubes inputs/calib.icnf [--workers N]   this machine's time against the laptop's
  c3.py recheck RUN [--sample N] [--checker CMD]   check kept proofs again from the store alone
  c3.py reset RUN NODE ... | --stuck   a fresh start for nodes stuck by a problem since fixed
  c3.py unclaim RUN [--all]        clear stale claims (--all: every claim; only with no coordinator running)
Python 3.6+ (HiPerGator's RHEL 9 python3 is 3.9), standard library only.
"""
import argparse, collections, errno, gzip, hashlib, json, os, resource, shutil, signal, socket, subprocess, sys
import threading, time
# 2026-11-14: no core files. march_cu dumps a ~2.4 GB core at every CPU cap (SIGXCPU from prlimit); 855 of them
# (220 GB) filled the disk and crashed a coordinator. Children (solvers, march, checkers) inherit this limit.
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = socket.gethostname().split('.')[0]
PID = os.getpid()
JOB = os.environ.get('SLURM_JOB_ID', '')
SOFT = threading.Event()            # start no new pieces (--hours, the STOP file, a full disk, a first signal)
DRAIN = threading.Event()           # a first SIGTERM/SIGINT: solvers and cubers are killed, checks and gzips finish
HARD = threading.Event()            # kill everything now (a second signal, a SAT answer)
FATAL = threading.Event()           # a tool cannot run on this machine: stop, exit 3
KIDS, KLOCK = set(), threading.Lock()
NOCAP = ('seconds', 0)
QUEUE_S = 30                        # 2026-11-23: seconds a coordinator hands out one walk's sorted open list
Ev = collections.namedtuple('Ev', 'time id event status cpu wall info')


class Interrupted(Exception):
    """this piece stops here and logs nothing: the coordinator is stopping"""


class Fatal(Exception):
    """a tool cannot run here (missing, not executable, a missing library, the wrong CPU): stop everything rather than
    blame the nodes (each would fail the same way and go stuck)"""


def say(*a):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)


def rm(*paths):
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


def key(nid):
    return tuple(int(x) for x in nid.split('.')[1:])


def read_cubes(path):
    with open(path) as f:
        return [[int(x) for x in l.split()[1:-1]] for l in f if l.startswith('a ')]


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def proc_start(pid):
    """a process's start time (clock ticks after boot), so a reused PID is never taken for a dead coordinator"""
    try:
        with open('/proc/%d/stat' % pid) as f:
            return f.read().rsplit(')', 1)[1].split()[19]
    except (OSError, IndexError, ValueError):
        return None


def job_dead(job):
    """True if the SLURM job is gone, False if it is still queued or running, None if squeue cannot tell"""
    try:
        r = subprocess.run(['squeue', '-h', '-j', job, '-o', '%T'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode == 0:
        return not r.stdout.strip()
    return True if 'Invalid job id' in r.stderr else None


def parse_caps(s):
    caps = []
    for x in s.split(','):
        x = x.strip().lower()
        if x == 'split':
            caps.append(('split', 0))
        elif x.endswith('c'):
            caps.append(('conflicts', int(float(x[:-1]))))
        else:
            caps.append(('seconds', int(float(x.rstrip('s')))))
    return caps


def cap_for(caps, level):
    return caps[min(level, len(caps)) - 1] if level >= 1 else ('split', 0)


def parse_depths(s):
    """'4,2': march_cu -d 4 at level 1, -d 2 below (the last repeats); a bare int is every level's"""
    ds = [int(x) for x in str(s).split(',')]
    if not ds or min(ds) < 1:
        raise ValueError('bad --depth %s' % s)
    return ds


def depth_for(depths, level):
    return depths[min(max(level, 1), len(depths)) - 1]


def exitcode(st):
    return -os.WTERMSIG(st) if os.WIFSIGNALED(st) else os.WEXITSTATUS(st)


def kill_kids(solvers_only=False):
    with KLOCK:
        for p in list(KIDS):
            if solvers_only and is_checker(p.args):
                continue
            try:
                p.kill()
            except OSError:
                pass


def is_checker(cmd):
    return os.path.basename(cmd[0]) == 'frat-rs'


def run_cmd(cmd, cap, out_path, stats=None):
    """cmd with stdout and stderr to out_path. A CPU-seconds cap is set with prlimit (hard limit 30 s later); a conflicts
    cap is the caller's flag; core dumps are off (a solver killed at its CPU cap would dump GBs). Returns (exit code or
    -signal, CPU seconds, wall seconds); stats (a dict) gets the peak memory, 'rss_mb'. Raises Fatal if the tool cannot
    run at all (exit 126/127, illegal instruction)."""
    t0 = time.time()
    with open(out_path, 'w') as out:
        try:
            p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT)
        except OSError as e:
            raise Fatal('%s cannot be started: %s' % (cmd[0], e))
        with KLOCK:
            KIDS.add(p)
        if HARD.is_set() or (DRAIN.is_set() and not is_checker(cmd)):
            p.kill()
        limits = [(resource.RLIMIT_CORE, (0, 0))]
        if cap[0] == 'seconds' and cap[1]:
            limits.append((resource.RLIMIT_CPU, (cap[1], cap[1] + 30)))
        for lim, val in limits:
            try:
                resource.prlimit(p.pid, lim, val)
            except OSError:
                pass
        _, st, ru = os.wait4(p.pid, 0)
        p.returncode = exitcode(st)
        with KLOCK:
            KIDS.discard(p)
    if p.returncode in (126, 127) or p.returncode == -signal.SIGILL:
        try:
            msg = open(out_path, errors='replace').read(300).strip()
        except OSError:
            msg = ''
        raise Fatal('%s failed to run (exit %d)%s' % (cmd[0], p.returncode, ': ' + msg if msg else ''))
    if stats is not None:
        stats['rss_mb'] = ru.ru_maxrss / 1024.0            # Linux: kilobytes
    return p.returncode, ru.ru_utime + ru.ru_stime, time.time() - t0


def classify(rc, cpu, cap):
    if rc == 20:
        return 'unsat'
    if rc == 10:
        return 'sat'
    if cap[1] and ((cap[0] == 'conflicts' and rc == 0) or (cap[0] == 'seconds' and cpu >= 0.9 * cap[1])):
        return 'cap'
    return 'error'


def size_of(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def has_empty_clause(path):
    """the LRAT proof derives the empty clause (a line '<id> 0 <hints> 0'): belt and braces on top of lratchk"""
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        f.seek(max(0, size - 65536))
        lines = f.read().decode('ascii', 'replace').splitlines()
    if size > 65536:
        lines = lines[1:]                          # the first line may be cut
    return any(len(t) > 1 and t[1] == '0' for t in (l.split() for l in lines))


def check_model(cnf, out):
    """does the solver's model (v lines) satisfy every clause of cnf? returns (ok, clauses checked)"""
    val = set()
    with open(out) as f:
        for l in f:
            if l.startswith('v '):
                val.update(int(x) for x in l.split()[1:] if x != '0')
    n = 0
    with open(cnf) as f:
        for l in f:
            if not l.strip() or l[0] in 'cp':
                continue
            n += 1
            if not any(int(x) in val for x in l.split()[:-1]):
                return False, n
    return True, n


def keep(src, dst, level=6):
    """gzip src to dst (via a temporary name, so a crash never leaves a cut file under dst), delete src. Returns
    (bytes kept, seconds). On real LRAT (laptop, 2026-10-28): level 6 13 MB/s, 4.17x; level 3 21 MB/s, 3.56x;
    level 1 41 MB/s, 3.13x; a proof grows about 0.5 MB per solving second. A failure leaves no temporary file."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = '%s.%s_%d.tmp' % (dst, HOST, PID)
    t0 = time.time()
    try:
        with open(src, 'rb') as fi, gzip.open(tmp, 'wb', compresslevel=level) as fo:
            shutil.copyfileobj(fi, fo, 1 << 20)
        os.replace(tmp, dst)
    except BaseException:
        rm(tmp)
        raise
    rm(src)
    return os.path.getsize(dst), time.time() - t0


def cubes_sha(cubes):
    """a short hash of a list of cubes: certified with each cover, checked by audit against the tree file"""
    return hashlib.sha256(''.join(' '.join(map(str, c)) + '\n' for c in cubes).encode()).hexdigest()[:16]


def sampled(nid, share):
    """a fixed share of node ids, the same on every coordinator and every rerun: the leaves whose proofs are kept when
    config.json has keep_leaf below 1 (2026-11-01: the store was full; the rest are checked and logged by sha256)"""
    return share >= 1 or int(hashlib.sha256(nid.encode()).hexdigest()[:8], 16) < share * 2 ** 32


def find_bins(d):
    d = d or os.path.join(HERE, 'bin')
    bins = {n: os.path.join(d, n) for n in ('cadical', 'march_cu', 'frat-rs')}
    missing = [p for n, p in bins.items() if not os.access(p, os.X_OK) and n != 'march_cu']   # only the mock tests use it
    if missing:
        sys.exit('missing solver binaries (run build.sh, or give --bin DIR): ' + ', '.join(missing))
    return bins


class Base:
    """the formula, held once: writes it plus unit clauses (a cube) plus negated cubes (a cover) to a file"""
    def __init__(self, path):
        with open(path) as f:
            lines = f.read().splitlines()
        h = next(i for i, l in enumerate(lines) if l.startswith('p '))
        self.nv, self.nc = int(lines[h].split()[2]), int(lines[h].split()[3])
        self.body = ''.join(l + '\n' for l in lines[h + 1:] if l.strip() and not l.startswith('c'))

    def write(self, path, units=(), negs=(), extra=''):
        """extra: inherited clauses as DIMACS lines (2026-11-20), after the cube and the negated cubes"""
        with open(path, 'w') as f:
            f.write('p cnf %d %d\n' % (self.nv, self.nc + len(units) + len(negs) + extra.count('\n')))
            f.write(self.body)
            f.write(''.join('%d 0\n' % u for u in units))
            f.write(''.join(' '.join(str(-u) for u in c) + ' 0\n' for c in negs))
            f.write(extra)

    def keys(self):
        """its clauses, each as a sorted tuple of literals"""
        return {tuple(sorted(int(x) for x in l.split()[:-1])) for l in self.body.splitlines()}


def subset_base(run, path, full=None):
    """(tag, Base) for a formula that pieces may be solved against instead of base.cnf (AX4:
    base.cnf without the 4 signotope clauses per 4-tuple that are resolvents of the
    other 4, 1.28x on 12 pieces). It must hold only clauses of base.cnf, over the same variables: then a proof that it
    plus a cube (plus negated children) is UNSAT also proves that of base.cnf. Checked here, every time it is loaded.
    Proofs against it are logged with its tag, base=<first 16 hex of its sha256>, which recheck and audit look up."""
    full = full or Base(os.path.join(run, 'base.cnf'))
    sub = Base(path)
    if sub.nv != full.nv:
        raise ValueError('%s has %d variables, base.cnf %d' % (os.path.basename(path), sub.nv, full.nv))
    extra = sub.keys() - full.keys()
    if extra:
        raise ValueError('%s has %d clauses not in base.cnf, e.g. %s' % (
            os.path.basename(path), len(extra), ' '.join(map(str, min(extra))) + ' 0'))
    return 'base=' + sha256(path)[:16], sub


def tagged_bases(run, tags):
    """{tag: Base} for the tags proofs were logged with: '' is base.cnf; base=<sha> is the run directory's .cnf file
    with that sha256, checked to be a subset of base.cnf (subset_base). ValueError for a tag no file matches."""
    full = Base(os.path.join(run, 'base.cnf'))
    out = {'': full}
    want = set(tags) - {''}
    for fn in sorted(os.listdir(run)) if want else ():
        p = os.path.join(run, fn)
        if fn.endswith('.cnf') and fn != 'base.cnf' and os.path.isfile(p) and 'base=' + sha256(p)[:16] in want:
            tag, b = subset_base(run, p, full)
            out[tag] = b
    if want - set(out):
        raise ValueError('no .cnf file in %s has the sha256 of %s' % (run, ' '.join(sorted(want - set(out)))))
    return out


def stop_flag(run):
    """the STOP file: start no new pieces. One whose first word is drain-base (2026-11-13) is for coordinators started
    before solve_base: they read only that the file exists and drain (their running pieces finish, then they exit);
    coordinators from then on read it and carry on. A STOP file that cannot be read stops everyone."""
    p = os.path.join(run, 'STOP')
    try:
        with open(p) as f:
            return f.read().split()[:1] != ['drain-base']
    except FileNotFoundError:
        return False
    except OSError:
        return True


def tag_of(info):
    """the formula a VERIFIED step was checked against: '' (base.cnf) or the base=<sha> among its info's tags (the
    fields after the sixth)"""
    return next((x for x in info.split()[6:] if x.startswith('base=')), '')


def lem_of(info):
    """2026-11-20: the sha (16 hex) of the parent's inherited clauses a step's formula included (tag lem=<sha>), or ''"""
    return next((x[4:] for x in info.split()[6:] if x.startswith('lem=')), '')


def partial_ok(rc, out):
    """a capped solve's cut LRAT proof passed frat-rs lratchk step by step: lratchk checks every addition in order and
    stops at the first that fails ("Unit propagation stuck" or another panic); one that passes them all ends with the
    single panic "did not find empty clause" (exit 101). Seen on HPG 2026-11-20 with a real 2-min proof (passes)
    and the same proof with one literal flipped mid-way (refused at that step)."""
    try:
        with open(out, errors='replace') as f:
            t = f.read()
    except OSError:
        return False
    return rc == 0 or (rc == 101 and t.count('panicked') == 1 and 'did not find empty clause' in t)


def cut_last_line(path):
    """drop a last line the solver was killed while writing"""
    size = os.path.getsize(path)
    with open(path, 'rb+') as f:
        pos = size
        while pos > 0:
            n = min(1 << 20, pos)
            f.seek(pos - n)
            k = f.read(n).rfind(b'\n')
            if k >= 0:
                f.truncate(pos - n + k + 1)
                return
            pos -= n
        f.truncate(0)


def extract_lemmas(proof, maxlen, nv):
    """the clauses a (cut) LRAT proof added with 1..maxlen literals, all over variables 1..nv, and had not deleted by
    its end, as sorted DIMACS lines. Each was checked (partial_ok), so each is implied by the formula the proof was
    checked against. Deterministic: recheck derives the same text (and sha) again from a kept proof."""
    keep = {}
    with open(proof, 'rb') as f:
        for line in f:
            p = line.split(None, maxlen + 2)
            if len(p) < 2:
                continue
            if p[1] == b'd':
                for x in line.split()[2:-1]:
                    keep.pop(x, None)
                continue
            try:
                z = p.index(b'0', 1, maxlen + 2)
            except ValueError:
                continue                                # more than maxlen literals
            if z > 1:
                lits = sorted(int(x) for x in p[1:z])
                if abs(lits[0]) <= nv and abs(lits[-1]) <= nv:
                    keep[p[0]] = tuple(lits)
    return ''.join(' '.join(map(str, c)) + ' 0\n' for c in sorted(set(keep.values())))


def read_lemmas(path, sha):
    """an inherited-clause file (gzipped DIMACS), checked against the sha16 it was logged with: its clause lines"""
    with gzip.open(path, 'rt') as f:
        t = f.read()
    if hashlib.sha256(t.encode()).hexdigest()[:16] != sha:
        raise ValueError('%s does not match its sha %s' % (path, sha))
    return ''.join(l + '\n' for l in t.splitlines() if l and not l.startswith(('p', 'c')))


def lemma_file(store, nid):
    return os.path.join(store, '.'.join(nid.split('.')[:2]), nid + '.lemmas.cnf.gz')


class State:
    """the tree and every event, read incrementally from the run directory"""
    def __init__(self, run, caps):
        self.run, self.caps, self.pos, self.ev, self.kids = run, caps, {}, collections.defaultdict(list), {}
        self.bad = set()

    def refresh(self):
        d = os.path.join(self.run, 'results')
        for fn in sorted(os.listdir(d)):
            if not fn.endswith('.csv'):
                continue
            with open(os.path.join(d, fn), 'rb') as f:
                f.seek(self.pos.get(fn, 0))
                data = f.read()
            end = data.rfind(b'\n') + 1                # a line being written is read next time
            self.pos[fn] = self.pos.get(fn, 0) + end
            for line in data[:end].decode('utf-8', 'replace').splitlines():
                p = line.split(',', 6)
                if p[0] == 'time' or not line.strip():
                    continue
                try:                                    # one bad line (a crash, a hand edit) is skipped, not fatal
                    self.ev[p[1]].append(Ev(float(p[0]), p[1], p[2], p[3], float(p[4]), float(p[5]), p[6]))
                except (ValueError, IndexError):
                    if (fn, line) not in self.bad:
                        self.bad.add((fn, line))
                        say('ignoring a malformed line in results/%s: %r' % (fn, line[:100]))

    def evs(self, nid):
        """the node's events since its last reset (c3.py reset), so a node can be given a fresh start"""
        e = self.ev.get(nid, ())
        resets = [x.time for x in e if x.event == 'reset']
        return [x for x in e if x.time > max(resets)] if resets else e

    def children(self, nid):
        if nid not in self.kids:
            path = os.path.join(self.run, 'tree', nid + '.icnf')
            if not os.path.exists(path):
                return None
            self.kids[nid] = read_cubes(path)
        return self.kids[nid]

    def has(self, nid, event, *status):
        return any(e.event == event and e.status in status for e in self.evs(nid))

    def whole(self, nid):
        """its own cube is certified UNSAT whole (2026-11-10, the cap race): its subtree is not needed"""
        return self.has(nid, 'leaf', 'VERIFIED')

    def split_ok(self, nid):
        return nid == 'r' or self.has(nid, 'split', 'ok')

    def state(self, nid):
        """done | sat | stuck | cover (its split is in, the cover is not) | split | solve"""
        evs = self.evs(nid)
        if self.has(nid, 'leaf', 'VERIFIED') or self.has(nid, 'cover', 'VERIFIED'):
            return 'done'
        if self.has(nid, 'solve', 'sat') or self.has(nid, 'cover', 'sat'):
            return 'sat'
        if any(e.status == 'FAILED' for e in evs) or sum(
                e.status == 'error' or (e.event == 'cover' and e.status == 'cap') for e in evs) >= 3:
            return 'stuck'
        if nid == 'r' or self.has(nid, 'split', 'ok', 'refuted'):
            return 'cover'
        if cap_for(self.caps, nid.count('.'))[0] == 'split' or self.has(nid, 'solve', 'cap'):
            return 'split'
        return 'solve'

    def walk(self):
        stack = ['r']
        while stack:
            nid = stack.pop()
            yield nid
            if self.split_ok(nid) and not self.whole(nid):     # 2026-11-10: nothing below a node certified whole
                n = len(self.children(nid) or ())
                stack.extend('%s.%d' % (nid, k) for k in range(n - 1, -1, -1))

    def cube(self, nid):
        lits, cur = [], 'r'
        for k in nid.split('.')[1:]:
            lits += self.children(cur)[int(k)]
            cur += '.' + k
        return lits

    def resolved(self):
        """{node: True when it and everything under it is certified}"""
        res = {}
        for nid in sorted(self.walk(), key=lambda n: -n.count('.')):    # children before parents
            ok = self.state(nid) == 'done'
            if ok and self.split_ok(nid) and not self.whole(nid):
                kids = self.children(nid) or ()
                ok = all(res.get('%s.%d' % (nid, k), False) for k in range(len(kids)))
            res[nid] = ok
        return res


def load_splitter(spec):
    """config.json "splitter": {"module": PATH, "n": N, "wd": WD} -> (module, N, WD), or None if not configured.
    The module's split_with_kind(cube, n, wd) returns (child cubes, kind) or (None, None) when no bit is left."""
    if not spec:
        return None
    import importlib.util
    path = spec['module']
    sys.path.insert(0, os.path.dirname(os.path.abspath(path)))
    m = importlib.util.spec_from_file_location('c3_splitter', path)
    mod = importlib.util.module_from_spec(m)
    m.loader.exec_module(mod)
    if hasattr(mod, 'configure'):                   # 2026-12-10: the whole spec (e.g. capsplit.py's "word")
        mod.configure(spec)
    return mod, int(spec['n']), int(spec.get('wd', 6))


class Coordinator:
    def __init__(self, a):
        self.run = a.run
        self.cfg = json.load(open(os.path.join(self.run, 'config.json')))
        self.caps, self.depths = parse_caps(self.cfg['caps']), parse_depths(self.cfg['depth'])
        base = os.path.join(self.run, 'base.cnf')
        if sha256(base) != self.cfg['base_sha256']:
            sys.exit('base.cnf does not match config.json (sha256): refusing to run')
        self.full, self.base_tag = Base(base), ''       # full: a SAT model is checked against base.cnf itself
        self.base = self.full
        sb = self.cfg.get('solve_base')                 # 2026-11-13: pieces solved against a subset of base.cnf
        if sb:
            p = os.path.join(self.run, sb)
            if not os.path.isfile(p) or sha256(p) != self.cfg.get('solve_base_sha256'):
                sys.exit('%s (solve_base) is missing or does not match config.json (sha256): refusing to run' % sb)
            try:
                self.base_tag, self.base = subset_base(self.run, p, self.full)
            except ValueError as e:
                sys.exit('solve_base: %s: refusing to run' % e)
        self.bins = find_bins(a.bin)
        self.store = store_of(self.run, self.cfg)
        if a.store and os.path.abspath(a.store) != self.store:
            sys.exit('this run keeps its proofs in %s (config.json, set at init); --store %s differs' % (
                self.store, a.store))
        self.scratch = os.path.join(a.scratch or os.environ.get('TMPDIR') or '/tmp', 'c3_%s_%d' % (HOST, PID))
        os.makedirs(self.scratch, exist_ok=True)
        self.results = os.path.join(self.run, 'results', '%s_%d.csv' % (HOST, PID))
        if size_of(self.results):                       # the same host and pid after a reboot: seal a cut last line
            with open(self.results, 'rb+') as f:
                f.seek(-1, 2)
                if f.read(1) != b'\n':
                    f.write(b'\n')
        self.claims = os.path.join(self.run, 'claims')
        self.state = State(self.run, self.caps)
        self.lock, self.loglock, self.mine = threading.Lock(), threading.Lock(), set()
        self.deadline = time.time() + a.hours * 3600 if a.hours else None
        self.workers, self.pause = a.workers, a.poll
        self.min_free, self.gzip_level = a.min_free * 1e9, a.gzip_level
        self.shallow_flag = a.shallow_first             # 2026-10-31: the shallowest pieces have the longest chains
        self.shallow = bool(self.cfg.get('shallow_first', self.shallow_flag))
        self.keep_leaf = float(self.cfg.get('keep_leaf', 1.0))     # 2026-11-01: the share of leaf proofs kept
        self.allow_march = os.environ.get('C3_ALLOW_MARCH') == '1'   # 2026-12-07: mock tests only; never in runs
        self.splitter = load_splitter(self.cfg.get('splitter'))   # inline window/gap/wide split
        if self.splitter is None and not self.allow_march:
            sys.exit('config.json has no "splitter" (block/window/gap split module) and march_cu is never used: '
                     'refusing to run')
        self.inherit = int(self.cfg.get('inherit_len', 0))         # 2026-11-20: inherited clauses (0 = off)
        self.keep_lemmas = float(self.cfg.get('keep_lemmas', self.keep_leaf))   # the share of their proofs kept
        self.reload_every, self.reloaded = a.reload, time.time()   # 2026-11-01: config.json read again while running
        self.focus = self.read_focus(self.cfg)          # 2026-11-10: pieces under these nodes first
        self.queue, self.queue_time, self.queue_busy, self.queue_had = [], 0.0, False, False   # take()'s list

    def read_focus(self, cfg):
        f = cfg.get('focus')
        if not f:
            return set()
        try:
            return set(open(f).read().split())
        except OSError as e:
            say('focus file %s unreadable (%s): no focus' % (f, e))
            return set()

    def in_focus(self, nid):
        if not self.focus:
            return False
        parts = nid.split('.')
        return any('.'.join(parts[:i]) in self.focus for i in range(2, len(parts) + 1))

    # bookkeeping
    def low_disk(self):
        """(where, GB free) if the scratch or the proof store has less than --min-free GB free, else None. A full disk
        would make every piece fail (and nodes go stuck); this stops in time instead. Group quotas are not seen here."""
        for where, d in (('scratch', self.scratch), ('proof store', self.store)):
            while d and not os.path.isdir(d):
                d = os.path.dirname(d)
            try:
                free = shutil.disk_usage(d).free
            except OSError:
                continue
            if free < self.min_free:
                return where, free / 1e9
        return None

    def log(self, nid, event, status, cpu=0.0, wall=0.0, info=''):
        line = '%.3f,%s,%s,%s,%.1f,%.1f,%s\n' % (time.time(), nid, event, status, cpu, wall, info.replace('\n', ' '))
        with self.loglock, open(self.results, 'a') as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

    def tmp(self, nid, ext):
        return os.path.join(self.scratch, '%s.%s' % (nid, ext))

    def interrupted(self, rc=0):
        """stop here, logging nothing, if this coordinator is stopping: always after HARD; after DRAIN if the tool was
        killed (a solver or cuber killed for draining, or anything scancel signalled). A finished tool's answer counts."""
        if rc < 0 and not (HARD.is_set() or DRAIN.is_set()):
            time.sleep(2)                               # scancel signals every process: give our own handler a moment
        if HARD.is_set() or (DRAIN.is_set() and rc < 0):
            raise Interrupted

    def flags(self):
        if os.path.exists(os.path.join(self.run, 'SAT')):
            HARD.set()
        if stop_flag(self.run) or (self.deadline and time.time() > self.deadline):
            SOFT.set()
        return SOFT.is_set() or HARD.is_set()

    def claim(self, nid):
        try:
            fd = os.open(os.path.join(self.claims, nid), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        os.write(fd, json.dumps({'host': HOST, 'pid': PID, 'start': proc_start(PID), 'job': JOB,
                                 'time': time.time()}).encode())
        os.close(fd)
        return True

    def unclaim(self, nid):
        rm(os.path.join(self.claims, nid))
        self.mine.discard(nid)

    def clear_stale(self):
        """remove the claims of coordinators that are gone. On this host: the pid's start time differs (whatever the
        job: several coordinators may share one, as in the two-coordinator test). On another host: the same SLURM job
        (a requeued job's earlier run) or a job squeue no longer knows"""
        n, me, jobs = 0, proc_start(PID), {}
        for nid in os.listdir(self.claims):
            p = os.path.join(self.claims, nid)
            try:
                c = json.load(open(p))
            except (OSError, ValueError):               # cut short by a crash while being written, or just removed
                try:
                    if time.time() - os.path.getmtime(p) > 300:
                        rm(p)
                        n += 1
                except OSError:
                    pass
                continue
            if c.get('host') == HOST and c.get('pid') == PID and c.get('start') == me:
                continue                                # ours
            job = c.get('job')
            if c.get('host') == HOST:                   # 2026-10-29: the same-job rule here cleared live claims of a
                gone = proc_start(c.get('pid', 0)) != c.get('start')    # second coordinator in one HiPerGator job
            else:
                if job and job not in jobs:             # one squeue call per job, not per claim
                    jobs[job] = job == JOB or job_dead(job) is True
                gone = bool(job) and jobs[job]
            if gone:
                rm(p)
                n += 1
        if n:
            say('cleared %d stale claim%s' % (n, 's' * (n != 1)))

    # choosing work
    def reload(self):
        """caps, depth, keep_leaf and shallow_first from config.json again, every --reload seconds (2026-11-01: so they
        can change while the burst jobs run, with no restart); a config.json that does not parse changes nothing"""
        self.reloaded = time.time()
        try:
            cfg = json.load(open(os.path.join(self.run, 'config.json')))
            kl = float(cfg.get('keep_leaf', 1.0))
            new = (parse_caps(cfg['caps']), parse_depths(cfg['depth']), kl,
                   bool(cfg.get('shallow_first', self.shallow_flag)), int(cfg.get('inherit_len', 0)),
                   float(cfg.get('keep_lemmas', kl)))
        except Exception as e:
            say('config.json not reloaded (%s: %s): keeping caps %s' % (type(e).__name__, e, self.cfg['caps']))
            return
        old, self.cfg = (self.caps, self.depths, self.keep_leaf, self.shallow, self.inherit, self.keep_lemmas), cfg
        if new != old:
            self.caps, self.depths, self.keep_leaf, self.shallow, self.inherit, self.keep_lemmas = new
            self.state.caps = self.caps
            say('config reloaded: caps %s, depth %s, keep_leaf %g, %s pieces first, inherited clauses %s' % (
                cfg['caps'], cfg['depth'], self.keep_leaf, 'shallowest' if self.shallow else 'deepest',
                'up to %d literals (proofs kept %g)' % (self.inherit, self.keep_lemmas) if self.inherit else 'off'))
        nf = self.read_focus(cfg)
        if nf != self.focus:
            self.focus = nf
            say('focus reloaded: %d nodes' % len(nf))

    def take(self):
        """(node, kind) claimed for this worker; 'wait' if everything open is claimed by someone else; None if done"""
        with self.lock:
            if self.reload_every and time.time() - self.reloaded >= self.reload_every:
                self.reload()
            if self.flags():
                return None
            low = self.low_disk()
            if low:
                if self.mine:                           # its running pieces free scratch when they finish
                    return 'wait'
                say('stopping: only %.0f GB free on the %s (--min-free %.0f GB); make room, then start again' % (
                    low[1], low[0], self.min_free / 1e9))
                SOFT.set()
                return None
            self.state.refresh()
            # 2026-11-23: the sorted open list is built by one walk and handed out for up to QUEUE_S seconds (a walk of
            # a ~800k-node tree per take starved a run: ~25 of 288 cores busy). A node from the list is taken only
            # if its claim succeeds and its state, read again, is unchanged, so a stale list never hands out the wrong
            # work. New nodes (splits since) wait for the next walk; covers are taken at once (see split()).
            if not self.queue or time.time() - self.queue_time > QUEUE_S:
                claimed = set(os.listdir(self.claims))
                todo = []
                for nid in self.state.walk():
                    s = self.state.state(nid)
                    if s in ('cover', 'split', 'solve') and nid not in claimed:
                        d = nid.count('.')
                        todo.append(((0,) if s == 'cover' else (1, 0 if self.in_focus(nid) else 1,
                                                                 d if self.shallow else -d), key(nid), nid, s))
                self.queue = [(nid, s) for _, _, nid, s in sorted(todo, reverse=True)]   # pop() = first in order
                self.queue_time = time.time()
                self.queue_busy = any(self.state.state(n) in ('cover', 'split', 'solve') for n in claimed)
                self.queue_had = bool(todo)
            while self.queue:                           # covers first, then the deepest (smallest) pieces (or shallowest)
                nid, s = self.queue.pop()
                if self.claim(nid):
                    self.state.refresh()                # someone may have finished it since we looked
                    if self.state.state(nid) == s:
                        self.mine.add(nid)
                        return nid, s
                    self.unclaim(nid)
            if time.time() - self.queue_time > 2:       # list used up: walk again on the next take
                self.queue_time = 0
                return 'wait'
            return 'wait' if self.queue_had or self.queue_busy else None   # a stale claim on a finished node keeps
                                                        # no one waiting

    def worker(self, i):
        while not self.flags():
            try:
                t = self.take()
            except Exception as e:                      # e.g. a file vanishing under us: look again later
                say('worker %d: choosing work failed: %s: %s' % (i, type(e).__name__, e))
                time.sleep(self.pause)
                continue
            if t is None:
                break
            if t == 'wait':
                time.sleep(self.pause)
                continue
            nid, kind = t
            try:
                if kind == 'cover':
                    self.cover(nid)
                elif kind == 'split':
                    self.split(nid)
                elif self.solve(nid, cap_for(self.caps, nid.count('.'))) == 'cap':
                    self.split(nid)                     # cube while solving: split it straight away
            except Interrupted:
                pass
            except Fatal as e:                          # not the node's fault: stop this coordinator
                say('stopping: %s' % e)
                FATAL.set()
                SOFT.set()
            except Exception as e:                      # report it and keep the worker going
                say('%s %s: %s: %s' % (nid, kind, type(e).__name__, e))
                self.log(nid, kind, 'error', 0, 0, 'python %s: %s' % (type(e).__name__, e))
            finally:
                self.unclaim(nid)

    # the three kinds of work
    def solve(self, nid, cap):
        cnf, proof, out = self.tmp(nid, 'cnf'), self.tmp(nid, 'lrat'), self.tmp(nid, 'out')
        extra, lem = self.parent_lemmas(nid)
        self.base.write(cnf, self.state.cube(nid), extra=extra)
        cmd = [self.bins['cadical'], '-q', '--lrat=true', '--binary=false']
        if cap[0] == 'conflicts' and cap[1]:
            cmd += ['-c', str(cap[1])]
        stats = {}
        try:
            rc, cpu, wall = run_cmd(cmd + [cnf, proof], cap, out, stats)
            self.interrupted(rc)
            st, why = classify(rc, cpu, cap), ''
            if st == 'sat' and not self.found_sat(nid, 'solve', cnf, out):
                st, why = 'error', ', said SAT but its model fails'
            self.log(nid, 'solve', st, cpu, wall, 'rss %.0f MB, proof %.0f MB%s%s%s' % (
                stats['rss_mb'], size_of(proof) / 1e6, ', exit %d' % rc if st == 'error' else '', why,
                ', %d inherited clauses' % extra.count('\n') if lem else ''))
            say('%s solve: %s, %.0f s' % (nid, st, cpu))
            if st == 'unsat':
                self.certify(nid, 'leaf', cnf, proof, lem=lem)
            elif st == 'cap' and self.inherit and size_of(proof):
                try:
                    self.lemmas(nid, cnf, proof, out, lem)
                except (Interrupted, Fatal):
                    raise
                except Exception as e:                  # its children are solved without them: nothing is lost
                    say('%s lemmas: %s: %s' % (nid, type(e).__name__, e))
                    self.log(nid, 'lemmas', 'skipped', 0, 0, 'python %s: %s' % (type(e).__name__, e))
            return st
        finally:
            rm(cnf, proof, out)

    def parent_lemmas(self, nid):
        """Inherited clauses (2026-11-20): the clauses its parent's capped solve derived
        and checked (lemmas), as DIMACS lines, and the tag lem=<sha> its own steps are logged with; none for a level-1
        piece, a parent without them or a file that fails its sha (then it is solved without them: still sound)"""
        if nid.count('.') < 2:
            return '', ''
        par = nid.rsplit('.', 1)[0]
        with self.lock:
            self.state.refresh()
            evs = [e for e in self.state.evs(par) if e.event == 'lemmas' and e.status == 'VERIFIED']
        if not evs:
            return '', ''
        sha = evs[-1].info.split()[5].split('=')[1].split(':')[0]
        try:
            return read_lemmas(lemma_file(self.store, par), sha), 'lem=' + sha
        except (OSError, ValueError, EOFError) as e:
            say('%s: its parent\'s inherited clauses cannot be read (%s): solved without them' % (nid, e))
            return '', ''

    def lemmas(self, nid, cnf, proof, out, lem):
        """2026-11-20 inherited clauses (levels 1 + 2: 20-min cap with clauses 30.9 h against 45.5 h for
        production). A capped solve's LRAT proof, cut at its last whole line, is checked step by step (partial_ok); its
        clauses of at most inherit_len literals over the formula's variables, undeleted at the cap, are then implied by
        the formula plus this cube (plus its own parent's clauses, themselves checked the same way), so its children's
        solves add them. Kept: the clause file, always (children and rechecks read it); the proof for a keep_lemmas
        share, else its sha256. Logged: lemmas VERIFIED, info <proof file | sha256:h> raw kept checker_MB gzip_s
        lemmas=<sha16>:<clauses>:<maxlen> [tags]; refused: lemmas refused (children solved without them)."""
        t0 = time.time()
        cut_last_line(proof)
        text = extract_lemmas(proof, self.inherit, self.base.nv)
        ext = time.time() - t0
        size, chk, stats = os.path.getsize(proof), self.tmp(nid, 'lchk'), {}
        rc, cpu, wall = run_cmd([self.bins['frat-rs'], 'lratchk', cnf, proof], NOCAP, chk, stats)
        self.interrupted(rc)
        tags = ''.join(' ' + t for t in (self.base_tag, lem) if t)
        if not partial_ok(rc, chk):
            if rc >= 0:
                os.makedirs(os.path.join(self.run, 'failed'), exist_ok=True)
                shutil.copy(chk, os.path.join(self.run, 'failed', '%s.lemmas.chk' % nid))
            rm(chk)
            self.log(nid, 'lemmas', 'refused', cpu + ext, wall + ext, 'check exit %d, proof %d bytes%s' % (rc, size, tags))
            say('%s lemmas: *** refused by the checker (exit %d) ***: children solved without them' % (nid, rc))
            return
        rm(chk)
        n, sha = text.count('\n'), hashlib.sha256(text.encode()).hexdigest()[:16]
        dst = lemma_file(self.store, nid)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = '%s.%s_%d.tmp' % (dst, HOST, PID)
        with gzip.open(tmp, 'wt', compresslevel=self.gzip_level) as f:
            f.write(text)
        os.replace(tmp, dst)
        t1 = time.time()
        if sampled(nid, self.keep_lemmas):
            gz, gzs = keep(proof, dst[:-len('.cnf.gz')] + '.lrat.gz', self.gzip_level)
            ref = os.path.relpath(dst[:-len('.cnf.gz')] + '.lrat.gz', self.store)
        else:
            ref, gz = 'sha256:' + sha256(proof), 0
        gzs = time.time() - t1
        self.log(nid, 'lemmas', 'VERIFIED', cpu + ext + gzs, wall + ext + gzs, '%s %d %d %.0f %.1f lemmas=%s:%d:%d%s' % (
            ref, size, gz, stats['rss_mb'], gzs, sha, n, self.inherit, tags))
        say('%s lemmas: VERIFIED, %d clauses for its children (extract %.0f s, check %.0f s, proof %.0f MB)' % (
            nid, n, ext, cpu, size / 1e6))

    def split(self, nid):
        path = os.path.join(self.run, 'tree', nid + '.icnf')
        d = depth_for(self.depths, nid.count('.'))
        how = 'file reused'
        if not os.path.exists(path) and not self.allow_march:
            # 2026-12-07: with no prepared file, make the window/gap/wide split here, inline, and never call march_cu
            mod, n, wd = self.splitter
            ks, kind = mod.split_with_kind(self.state.cube(nid), n, wd)
            if ks is None:                              # every orientation variable fixed: solve the piece outright
                self.log(nid, 'split', 'none', 0, 0, 'no unfixed split bits left')
                self.solve(nid, NOCAP)
                return
            tmp = '%s.%s_%d.tmp' % (path, HOST, PID)
            with open(tmp, 'w') as f:
                f.write('c c3 inline: %s split, %d cubes\n' % (kind, len(ks)))
                f.write(''.join('a ' + ' '.join(map(str, k)) + ' 0\n' for k in ks))
            try:
                os.link(tmp, path)                      # never overwrites a file a split loop wrote meanwhile
                how = '%s inline' % kind
            except FileExistsError:
                pass
            finally:
                rm(tmp)
        if os.path.exists(path):                        # prepared by a split loop, or made before a crash
            kids = read_cubes(path)
            if not self.has_split(nid):
                self.log(nid, 'split', 'ok' if kids else 'refuted', 0, 0,
                         '%d cubes, -d %d (%s)' % (len(kids), d, how))
        else:
            cnf, out, tmp = self.tmp(nid, 'cnf'), self.tmp(nid, 'march'), '%s.%s_%d.tmp' % (path, HOST, PID)
            self.base.write(cnf, self.state.cube(nid))
            try:
                rc, cpu, wall = run_cmd([self.bins['march_cu'], cnf, '-d', str(d), '-o', tmp],
                                        ('seconds', self.cfg['march_cap']), out)
                self.interrupted(rc)
                kids = read_cubes(tmp) if rc == 0 and os.path.exists(tmp) else []
                if rc == 10 or any(not k for k in kids):    # march_cu says satisfiable, or will not split (an
                    self.log(nid, 'split', 'sat?' if rc == 10 else 'none', cpu, wall,   # empty cube): solve it
                             'march_cu exit %d%s' % (rc, '' if rc == 10 else ', an empty cube'))   # outright
                    self.solve(nid, NOCAP)
                    return
                if rc not in (0, 20):
                    self.log(nid, 'split', 'error', cpu, wall, 'march_cu exit %d' % rc)
                    return
                if not kids:                            # refuted by the lookahead: the cover proves the node itself
                    open(tmp, 'w').close()
                os.replace(tmp, path)
                self.log(nid, 'split', 'ok' if kids else 'refuted', cpu, wall, '%d cubes, -d %d' % (len(kids), d))
                say('%s split: %d cubes (-d %d), %.0f s' % (nid, len(kids), d, cpu))
            finally:
                rm(cnf, out, tmp)
        self.state.kids[nid] = kids
        self.queue_time = 0                             # new pieces: take() walks again (deepest first stays true)
        self.cover(nid)

    def has_split(self, nid):
        with self.lock:                                 # State is shared by the workers: refresh under the lock
            self.state.refresh()
            return self.state.has(nid, 'split', 'ok', 'refuted')

    def cover(self, nid):
        """the node plus the negation of each child is UNSAT: its children cover it"""
        kids = self.state.children(nid) or []
        cnf, proof, out = self.tmp(nid, 'cnf'), self.tmp(nid, 'lrat'), self.tmp(nid, 'out')
        self.base.write(cnf, self.state.cube(nid), kids)
        cap = ('seconds', self.cfg['cover_cap'])
        stats = {}
        try:
            rc, cpu, wall = run_cmd([self.bins['cadical'], '-q', '--lrat=true', '--binary=false', cnf, proof], cap, out,
                                    stats)
            self.interrupted(rc)
            st, why = classify(rc, cpu, cap), ''
            if st == 'unsat':
                self.certify(nid, 'cover', cnf, proof, cpu, wall, cubes_sha(kids))
            else:
                if st == 'sat' and not self.found_sat(nid, 'cover', cnf, out):   # a model no child contains
                    st, why = 'error', ', said SAT but its model fails'
                self.log(nid, 'cover', st, cpu, wall, 'rss %.0f MB%s%s' % (
                    stats['rss_mb'], ', exit %d' % rc if st == 'error' else '', why))
                say('%s cover: %s, %.0f s' % (nid, st, cpu))
        finally:
            rm(cnf, proof, out)

    def check_failures(self, nid, event):
        with self.lock:
            self.state.refresh()
            return sum(e.event == event and e.status in ('error', 'FAILED') and e.info.startswith('check failed')
                       for e in self.state.evs(nid))

    def certify(self, nid, event, cnf, proof, cpu0=0.0, wall0=0.0, kids_sha='-', lem=''):
        """check an UNSAT answer's LRAT proof with frat-rs, keep it gzipped, log VERIFIED. A killed checker (out of
        memory, scancel) is an error to retry, not a verdict. A refused proof is kept as .FAILED and logged as an error
        (the node is solved again: a proof cut short by a full disk passes the next time); the third refusal of the same
        node is FAILED (CaDiCaL is deterministic, so a real bug repeats) and the node is stuck until `c3.py reset`."""
        size, chk, stats = os.path.getsize(proof), self.tmp(nid, 'chk'), {}
        rc, cpu, wall = run_cmd([self.bins['frat-rs'], 'lratchk', cnf, proof], NOCAP, chk, stats)
        self.interrupted(rc)
        if rc < 0:
            rm(chk)
            self.log(nid, event, 'error', cpu0 + cpu, wall0 + wall, 'checker killed by signal %d (memory?)' % -rc)
            return
        ok = rc == 0 and has_empty_clause(proof)
        tag = ''.join(' ' + t for t in (self.base_tag, lem) if t)   # 2026-11-13: checked against solve_base, not
                                                        # base.cnf; 2026-11-20: plus the parent's inherited clauses
        if ok and event == 'leaf' and not sampled(nid, self.keep_leaf):  # checked: only its sha256 is kept
            t0 = time.time()
            h = sha256(proof)
            hs = time.time() - t0
            rm(chk, proof)
            self.log(nid, event, 'VERIFIED', cpu0 + cpu + hs, wall0 + wall + hs,   # info as below, the hash for a file
                     'sha256:%s %d 0 %.0f %.1f -%s' % (h, size, stats['rss_mb'], hs, tag))
            say('%s %s: VERIFIED (check %.0f s, proof %.0f MB, kept as sha256 only)' % (nid, event, cpu, size / 1e6))
            return
        top = '.'.join(nid.split('.')[:2])
        dst = os.path.join(self.store, top, '%s.%s%s.lrat.gz' % (nid, event, '' if ok else '.FAILED'))
        try:
            gz, gzs = keep(proof, dst, self.gzip_level)
        except OSError as e:
            if e.errno in (errno.ENOSPC, errno.EDQUOT):     # the store is full: stop taking pieces, blame no node
                say('stopping: the proof store is full (%s); make room or raise the quota, then start again' % e)
                SOFT.set()
                raise Interrupted
            raise
        if not ok:
            os.makedirs(os.path.join(self.run, 'failed'), exist_ok=True)
            shutil.copy(chk, os.path.join(self.run, 'failed', '%s.%s.chk' % (nid, event)))
        rm(chk)
        if ok:
            self.log(nid, event, 'VERIFIED', cpu0 + cpu + gzs, wall0 + wall + gzs,   # info: proof file, raw bytes,
                     '%s %d %d %.0f %.1f %s%s' % (os.path.relpath(dst, self.store), size, gz, stats['rss_mb'], gzs,
                                                  kids_sha, tag))   # kept bytes, checker MB, gzip s, the covered
        else:                                                       # cubes' hash, the formula (if not base.cnf)
            st = 'FAILED' if self.check_failures(nid, event) >= 2 else 'error'
            self.log(nid, event, st, cpu0 + cpu + gzs, wall0 + wall + gzs, 'check failed (exit %d), proof kept as %s%s' % (
                rc, os.path.relpath(dst, self.store), tag))
        say('%s %s: %s (check %.0f s, gzip %.0f s, proof %.0f MB, kept %.0f MB)' % (
            nid, event, 'VERIFIED' if ok else '*** check failed ***', cpu, gzs, size / 1e6, gz / 1e6))

    def found_sat(self, nid, how, cnf, out):
        """a SAT answer counts only if its model satisfies the CNF it came from (the formula, the cube and, for a cover,
        the negated children); then it is saved and flagged before anything is logged, and everything stops"""
        ok, n = check_model(cnf, out)
        if ok and self.base is not self.full:           # solved against solve_base: the model must satisfy base.cnf
            full = cnf + '.full'                        # too (the formula itself, with the same cube and children)
            self.full.write(full, self.state.cube(nid), (self.state.children(nid) or []) if how == 'cover' else ())
            ok, n = check_model(full, out)
            rm(full)
        if not ok:
            say('%s %s: the solver said SAT but its model fails clause %d: not believed' % (nid, how, n))
            return False
        d = os.path.join(self.run, 'models')
        os.makedirs(d, exist_ok=True)
        shutil.copy(out, os.path.join(d, '%s.%s.out' % (nid, how)))
        msg = '%s %s: model satisfies all %d clauses of the formula plus the cube%s\n' % (
            nid, how, n, ' (and the negated children)' * (how == 'cover'))
        with open(os.path.join(d, '%s.%s.check' % (nid, how)), 'w') as f:
            f.write(msg)
        with open(os.path.join(self.run, 'SAT'), 'a') as f:
            f.write(msg)
        say('*** SAT *** ' + msg.strip())
        HARD.set()
        kill_kids()
        return True

    def progress(self):
        while not self.done.wait(600):
            try:
                st = State(self.run, self.caps)
                st.refresh()
                c = collections.Counter(st.state(n) for n in st.walk())
                say('progress: %s; %d running here' % (', '.join('%s %d' % kv for kv in sorted(c.items())),
                                                      len(self.mine)))
                self.clear_stale()
            except Exception as e:                      # never let the claim cleaner die
                say('progress: %s: %s' % (type(e).__name__, e))

    def preflight(self):
        """before claiming anything: each tool runs and answers right on a tiny formula, and the proof store takes a
        file. A broken tool or store otherwise turns every node it touches stuck within minutes."""
        d = os.path.join(self.scratch, 'preflight')
        os.makedirs(d, exist_ok=True)
        cnf, sat, proof, out = [os.path.join(d, n) for n in ('u.cnf', 's.cnf', 'u.lrat', 'out')]
        with open(cnf, 'w') as f:
            f.write('p cnf 2 4\n1 2 0\n-1 2 0\n1 -2 0\n-1 -2 0\n')
        with open(sat, 'w') as f:
            f.write('p cnf 3 2\n1 2 3 0\n-1 -2 0\n')
        try:
            rc, _, _ = run_cmd([self.bins['cadical'], '-q', '--lrat=true', '--binary=false', cnf, proof], NOCAP, out)
            if rc != 20 or not has_empty_clause(proof):
                raise Fatal('cadical answered %d (not 20, UNSAT) or wrote no proof on a 2-variable test' % rc)
            rc, _, _ = run_cmd([self.bins['frat-rs'], 'lratchk', cnf, proof], NOCAP, out)
            if rc != 0:
                raise Fatal('frat-rs refused a correct 2-variable proof (exit %d)' % rc)
            if self.allow_march:                        # runs never call march_cu at all
                rc, _, _ = run_cmd([self.bins['march_cu'], sat, '-d', '1', '-o', os.path.join(d, 'cubes')], NOCAP, out)
                if rc not in (0, 10, 20):
                    raise Fatal('march_cu exit %d on a 3-variable test' % rc)
            else:
                ks, _ = self.splitter[0].split_with_kind([], self.splitter[1], self.splitter[2])
                if not ks:
                    raise Fatal('the splitter made no split of the empty cube')
            os.makedirs(self.store, exist_ok=True)
            probe = os.path.join(self.store, '.write_test_%s_%d' % (HOST, PID))
            with open(probe, 'w') as f:
                f.write('ok\n')
            rm(probe)
        except OSError as e:
            raise Fatal('the proof store %s is not writable: %s' % (self.store, e))
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def on_signal(self, sig, frame):
        if not DRAIN.is_set():
            say('signal %d: draining: solvers and cubers killed, checks and gzips under way finish (again: kill all)'
                % sig)
            DRAIN.set()
            SOFT.set()
            kill_kids(solvers_only=True)
        else:
            say('signal %d again: killing everything' % sig)
            HARD.set()
            kill_kids()

    def go(self):
        """run the workers; exit status 0 (finished, or stopped as asked), 2 (stuck nodes need `c3.py reset`), 3 (a tool
        or the proof store does not work here)"""
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, self.on_signal)
        try:
            self.preflight()
        except Fatal as e:
            shutil.rmtree(self.scratch, ignore_errors=True)
            if DRAIN.is_set() or HARD.is_set():         # a signal killed a preflight tool: stopped, not broken
                say('stopped during the preflight, nothing started')
                return 0
            say('preflight failed, nothing started: %s' % e)
            return 3
        self.clear_stale()
        say('coordinator on %s, pid %d%s: %d workers, run %s, proofs to %s' % (
            HOST, PID, ', job ' + JOB if JOB else '', self.workers, self.run, self.store))
        free = shutil.disk_usage(self.scratch).free / 1e9
        if free < 15 * self.workers:
            say('note: %.0f GB free on the scratch; a proof can reach ~15 GB before its 8 h cap, so %d workers may need '
                'up to %.0f GB (--scratch elsewhere, or fewer workers)' % (free, self.workers, 15 * self.workers))
        self.done = threading.Event()
        def guarded(i):                                 # 2026-12-11 (after a filesystem outage): a worker thread that dies is a
            try:                                        # fatal error for the coordinator, never a silent lost core
                if i == 0 and os.environ.get('C3_TEST_WORKER_DIES'):
                    raise RuntimeError('test: worker dies')
                self.worker(i)
            except BaseException as e:
                say('stopping: worker %d died: %s: %s' % (i, type(e).__name__, e))
                FATAL.set()
                SOFT.set()
        threads = [threading.Thread(target=guarded, args=(i,), daemon=True) for i in range(self.workers)]
        threading.Thread(target=self.progress, daemon=True).start()
        for t in threads:
            t.start()
        fatal_at, drain = None, float(self.cfg.get('fatal_drain', 600))
        while any(t.is_alive() for t in threads):
            for t in threads:
                t.join(1)
            if FATAL.is_set() and not HARD.is_set():    # 2026-12-11: after a tool failure, drain at most fatal_drain
                fatal_at = fatal_at or time.time()      # seconds (an uncapped solve held one core for 4.5 h)
                if time.time() - fatal_at > drain:
                    say('stopping: workers still busy %.0f s after a fatal error; killing them' % drain)
                    HARD.set()
                    kill_kids()
        self.done.set()
        for nid in list(self.mine):
            self.unclaim(nid)
        shutil.rmtree(self.scratch, ignore_errors=True)
        self.state.refresh()
        stuck = [n for n in self.state.walk() if self.state.state(n) == 'stuck']
        why = 'SAT found' if os.path.exists(os.path.join(self.run, 'SAT')) else 'a tool failed' if FATAL.is_set() \
            else 'stopped' if HARD.is_set() or SOFT.is_set() else 'nothing left to do'
        say('coordinator exiting: %s%s' % (why, '; %d stuck node%s (c3.py status; c3.py reset RUN --stuck once the cause '
                                                 'is fixed): %s' % (len(stuck), 's' * (len(stuck) != 1),
                                                                    ' '.join(stuck[:10])) if stuck else ''))
        return 3 if FATAL.is_set() else 2 if stuck else 0


# commands
def cmd_init(a):
    run = a.run
    try:
        parse_caps(a.caps), parse_depths(a.depth)
    except ValueError as e:
        sys.exit('bad --caps or --depth: %s' % e)
    if os.path.exists(os.path.join(run, 'config.json')):
        sys.exit('%s already has a run (config.json); use another directory' % run)
    for d in ('tree', 'results', 'claims', 'proofs'):
        os.makedirs(os.path.join(run, d), exist_ok=True)
    shutil.copy(a.cnf, os.path.join(run, 'base.cnf'))
    shutil.copy(a.top, os.path.join(run, 'tree', 'r.icnf'))
    b, tops = Base(os.path.join(run, 'base.cnf')), read_cubes(os.path.join(run, 'tree', 'r.icnf'))
    if not tops or any(not c or max(abs(x) for x in c) > b.nv for c in tops):
        sys.exit('bad top-level cubes: none, an empty one, or a variable beyond %d' % b.nv)
    cfg = dict(caps=a.caps, depth=a.depth, cover_cap=a.cover_cap, march_cap=a.march_cap,
               store=os.path.abspath(a.store) if a.store else None,
               base_sha256=sha256(os.path.join(run, 'base.cnf')), base=os.path.abspath(a.cnf), vars=b.nv,
               clauses=b.nc, top=os.path.abspath(a.top), top_cubes=len(tops), created=time.strftime('%Y-%m-%d %H:%M'),
               host=HOST)
    with open(os.path.join(run, 'config.json'), 'w') as f:
        json.dump(cfg, f, indent=1)
    print('run %s: %d variables, %d clauses, %d top-level cubes, caps %s, march_cu -d %s, proofs to %s' % (
        run, b.nv, b.nc, len(tops), a.caps, a.depth, store_of(run, cfg)))


def store_of(run, cfg):
    """where this run keeps its proofs: fixed at init (--store), so work, audit and recheck all look in one place"""
    return os.path.abspath(cfg.get('store') or os.path.join(run, 'proofs'))


def cmd_work(a):
    c = Coordinator(a)
    keeper = os.path.join(a.run, 'keeper.sh')       # 2026-11-23: the run's helper keeper (windowfile, flip, governor),
    if os.path.isfile(keeper):                      # one per coordinator; it elects one owner among the live jobs
        try:
            subprocess.Popen(['bash', keeper, os.path.abspath(a.run)], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            say('started %s' % keeper)
        except OSError as e:
            say('keeper not started: %s' % e)
    rc = c.go()
    # 2026-12-11 (after a filesystem outage): config.json "reexec_on_fatal": S
    # makes a coordinator that stopped on a fatal error (exit 3, not a signal) wait S seconds and start over in place
    # (same process, same job), at most 12 times in a row, so a passing filesystem outage does not cost the job.
    wait, n = float(c.cfg.get('reexec_on_fatal', 0)), int(os.environ.get('C3_REEXEC_N', '0'))
    if rc == 3 and wait > 0 and not DRAIN.is_set() and n < 12:
        say('restarting in %.0f s after the fatal error (restart %d of at most 12)' % (wait, n + 1))
        time.sleep(wait)
        os.environ['C3_REEXEC_N'] = str(n + 1)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    sys.exit(rc)


def summarize(run):
    cfg = json.load(open(os.path.join(run, 'config.json')))
    st = State(run, parse_caps(cfg['caps']))
    st.refresh()
    return cfg, st


def read_claims(run):
    out, d = {}, os.path.join(run, 'claims')
    for n in os.listdir(d):
        try:
            out[n] = json.load(open(os.path.join(d, n)))
        except (OSError, ValueError):                   # just taken and not written yet, or just released
            pass
    return out


def cmd_status(a):
    cfg, st = summarize(a.run)
    claimed = read_claims(a.run)
    rows = collections.defaultdict(collections.Counter)
    for nid in st.walk():
        s = st.state(nid)
        rows[nid.count('.')]['running' if nid in claimed else s] += 1
        rows[nid.count('.')]['nodes'] += 1
    res = st.resolved()
    tops = [n for n in res if n.count('.') == 1]
    cols = ['nodes', 'done', 'running', 'solve', 'split', 'cover', 'stuck', 'sat']
    print('run %s (caps %s, march_cu -d %s): root %s, top-level cubes finished %d of %d' % (
        a.run, cfg['caps'], cfg['depth'], 'certified' if res.get('r') else 'open', sum(res[n] for n in tops),
        len(tops)))
    print('level ' + ''.join('%9s' % c for c in cols))
    for lv in sorted(rows):
        print('%5d ' % lv + ''.join('%9d' % rows[lv][c] for c in cols))
    cpu = collections.Counter()
    kept = files = 0
    for evs in st.ev.values():
        for e in evs:
            cpu['%s %s' % (e.event, e.status)] += e.cpu
            if e.status == 'VERIFIED':
                kept += int(e.info.split()[2])
                files += 1
    print('CPU hours: ' + ', '.join('%s %.1f' % (k, v / 3600) for k, v in sorted(cpu.items())) +
          '; total %.1f' % (sum(cpu.values()) / 3600))
    print('proofs kept: %d files, %.2f GB gzipped' % (files, kept / 1e9))
    now = time.time()
    for nid, c in sorted(claimed.items(), key=lambda kv: kv[1].get('time', now))[:5]:
        print('running %s for %.1f h on %s%s' % (nid, (now - c.get('time', now)) / 3600, c.get('host'),
                                                  ' (job %s)' % c['job'] if c.get('job') else ''))
    if cfg.get('solve_base'):
        print('pieces solved against %s (a subset of base.cnf) by coordinators started since it was set' %
              cfg['solve_base'])
    for flag in ('SAT', 'STOP'):
        if os.path.exists(os.path.join(a.run, flag)):
            print('%s flag is set%s' % (flag, ': ' + open(os.path.join(a.run, flag)).read().strip() if flag == 'SAT'
                                        else ' (coordinators start no new pieces)' if stop_flag(a.run) else
                                        ' (drain-base: only coordinators started before solve_base stop)'))


def cmd_audit(a):
    cfg, st = summarize(a.run)
    if sha256(os.path.join(a.run, 'base.cnf')) != cfg['base_sha256']:
        sys.exit('RESULT invalid: base.cnf does not match config.json')
    tags = collections.Counter(tag_of(e.info) for evs in st.ev.values() for e in evs if e.status == 'VERIFIED')
    try:                                                # 2026-11-13: each formula proofs were checked against is a
        bases = tagged_bases(a.run, tags)               # subset of base.cnf (or base.cnf itself)
    except ValueError as e:
        sys.exit('RESULT invalid: %s' % e)
    res, nodes = st.resolved(), list(st.walk())
    states = collections.Counter(st.state(n) for n in nodes)
    store = os.path.abspath(a.store) if a.store else store_of(a.run, cfg)
    missing, bad, hashed, inherited = 0, [], 0, 0
    for nid in nodes:       # every certified step: its proof is kept; each split file holds the very cubes its cover
        evs = st.evs(nid)   # was certified with (hash) and as many as were split off
        for e in evs:
            if e.status == 'VERIFIED' and e.info.startswith('sha256:'):     # keep_leaf: checked, only the hash kept
                hashed += 1
            elif e.status == 'VERIFIED' and not os.path.exists(os.path.join(store, e.info.split()[0])):
                missing += 1
        kids = st.children(nid) or [] if st.split_ok(nid) or st.has(nid, 'split', 'refuted') else None
        for e in evs:
            f = e.info.split()
            if e.event == 'split' and e.status == 'ok' and f[0].isdigit() and int(f[0]) != len(kids or ()):
                bad.append(nid)
            if e.event == 'cover' and e.status == 'VERIFIED' and len(f) > 5 and f[5] != cubes_sha(kids or []):
                bad.append(nid)
            h = lem_of(e.info) if e.status == 'VERIFIED' else ''
            if h:               # 2026-11-20: its formula held its parent's inherited clauses: they must be certified
                inherited += 1  # (the parent's lemmas step VERIFIED with that sha) and their file kept
                par = nid.rsplit('.', 1)[0]
                if not any(x.event == 'lemmas' and x.status == 'VERIFIED' and x.info.split()[5].startswith(
                        'lemmas=%s:' % h) for x in st.evs(par)):
                    bad.append(nid)
                elif not os.path.exists(lemma_file(store, par)):
                    missing += 1
    leaves = sum(st.has(n, 'leaf', 'VERIFIED') for n in nodes)
    if inherited:
        print('steps whose formula held their parent\'s inherited clauses (each checked against a certified lemmas '
              'step): %d' % inherited)
    splits = sum(st.split_ok(n) and n != 'r' for n in nodes)
    print('nodes %d: %s; proofs in %s' % (len(nodes), ', '.join('%s %d' % kv for kv in sorted(states.items())), store))
    if len(bases) > 1:
        print('steps checked against: base.cnf %d; %s' % (tags[''], '; '.join(
            '%s %d (%d of base.cnf\'s %d clauses, checked a subset)' % (t, tags[t], bases[t].nc, bases[''].nc)
            for t in sorted(bases) if t)))
    print('certified: root cover %s, %d leaves, %d splits; proof files missing: %d; leaf proofs kept as sha256 only: '
          '%d; split files changed: %d%s' % ('yes' if st.state('r') == 'done' else 'no', leaves, splits, missing, hashed,
                                             len(set(bad)), ' (%s)' % ' '.join(sorted(set(bad))[:10]) if bad else ''))
    if os.path.exists(os.path.join(a.run, 'SAT')):
        models = open(os.path.join(a.run, 'SAT')).read().strip().splitlines()
        print('RESULT SAT: %d model%s, checked against the formula, in %s; the first: %s' % (
            len(models), 's' * (len(models) != 1), os.path.join(a.run, 'models'), models[0]))
    elif res.get('r') and not missing and not bad:
        print('RESULT UNSAT: the root cover and all %d leaves and %d splits below it are certified by checked LRAT '
              'proofs (%s)' % (leaves, splits, 'all kept' if not hashed else
                               'all kept but %d leaf proofs, checked when made and kept as sha256 only' % hashed))
    else:
        stuck = [n for n in nodes if st.state(n) == 'stuck']
        print('RESULT not final' + (': stuck %s' % ', '.join(stuck[:20]) if stuck else ''))


def cmd_reset(a):
    """give nodes a fresh start: only their events after this count (a node stuck because of a problem since fixed: a
    broken tool, a full disk, a killed checker). Refuses nodes a coordinator is working on."""
    cfg, st = summarize(a.run)
    known = set(st.walk())
    nodes = [n for n in st.walk() if st.state(n) == 'stuck'] if a.stuck else a.nodes
    if not nodes:
        sys.exit('nothing to reset (name nodes, or --stuck)')
    unknown = [n for n in nodes if n not in known]
    busy = [n for n in nodes if n in set(os.listdir(os.path.join(a.run, 'claims')))]
    if unknown or busy:
        sys.exit('not reset: %s%s' % ('not in the tree: %s ' % ' '.join(unknown) if unknown else '',
                                      'being worked on: %s' % ' '.join(busy) if busy else ''))
    with open(os.path.join(a.run, 'results', 'reset_%s_%d.csv' % (HOST, PID)), 'a') as f:
        for n in nodes:
            f.write('%.3f,%s,reset,ok,0.0,0.0,by hand (was %s)\n' % (time.time(), n, st.state(n)))
    print('reset %d node%s: %s' % (len(nodes), 's' * (len(nodes) != 1), ' '.join(nodes[:20])))


def cmd_calibrate(a):
    """solve known cubes (inputs/calib.icnf: 'c calib NAME SECONDS' before each cube) with the certified pipeline"""
    run = a.run
    base, bins = Base(os.path.join(run, 'base.cnf')), find_bins(a.bin)
    scratch = os.path.join(a.scratch or os.environ.get('TMPDIR') or '/tmp', 'c3cal_%s_%d' % (HOST, PID))
    os.makedirs(scratch, exist_ok=True)
    todo, name = [], None
    for l in open(a.cubes):
        if l.startswith('c calib '):
            name, secs = l.split()[2], float(l.split()[3])
        elif l.startswith('a ') and name:
            todo.append((name, secs, [int(x) for x in l.split()[1:-1]]))
            name = None
    model = next((l.split(':', 1)[1].strip() for l in open('/proc/cpuinfo') if l.startswith('model name')), '?')
    out, lock = [], threading.Lock()

    def one():
        while True:
            with lock:
                if not todo:
                    return
                name, secs, cube = todo.pop(0)
            cnf, proof, o, chk = ['%s/%s.%s' % (scratch, name, e) for e in ('cnf', 'lrat', 'out', 'chk')]
            base.write(cnf, cube)
            s1, s2 = {}, {'rss_mb': 0}
            rc, cpu, wall = run_cmd([bins['cadical'], '-q', '--lrat=true', '--binary=false', cnf, proof], NOCAP, o, s1)
            mb = size_of(proof) / 1e6
            rc2, cpu2, _ = run_cmd([bins['frat-rs'], 'lratchk', cnf, proof], NOCAP, chk, s2) if rc == 20 else \
                (-1, 0, 0)
            ok = rc == 20 and rc2 == 0 and has_empty_clause(proof)
            gzb, gzs = keep(proof, proof + '.gz', a.gzip_level) if ok else (0, 0.0)    # what keeping it costs
            rm(cnf, proof, proof + '.gz', o, chk)
            with lock:
                out.append((name, secs, cpu, cpu2, 'VERIFIED' if ok else 'exit %d/%d' % (rc, rc2), s1['rss_mb'],
                            s2['rss_mb'], mb, gzs, gzb))
                say('%s: %.0f s + check %.0f s + gzip %.0f s (laptop kissat %.0f s) %s; peak %.0f / %.0f MB, proof '
                    '%.0f MB' % (name, cpu, cpu2, gzs, secs, out[-1][4], s1['rss_mb'], s2['rss_mb'], mb))

    first = todo[0] if todo else None
    threads = [threading.Thread(target=one) for _ in range(min(a.workers, len(todo)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    split = ''
    if first:                                           # what one split costs: march_cu and the cover's proof
        depth = parse_depths(json.load(open(os.path.join(run, 'config.json')))['depth'])[-1]   # deep pieces' split
        cnf, icnf, o, proof = ['%s/split.%s' % (scratch, e) for e in ('cnf', 'icnf', 'out', 'lrat')]
        base.write(cnf, first[2])
        rc, mcpu, _ = run_cmd([bins['march_cu'], cnf, '-d', str(depth), '-o', icnf], NOCAP, o)
        kids = read_cubes(icnf) if rc == 0 and os.path.exists(icnf) else []
        if rc != 0 or not kids or any(not k for k in kids):
            split = 'split of %s: march_cu -d %d %.1f s, exit %d, %s' % (
                first[0], depth, mcpu, rc, 'no split (an empty cube)' if kids else 'no cubes')
        else:
            base.write(cnf, first[2], kids)
            rc2, ccpu, _ = run_cmd([bins['cadical'], '-q', '--lrat=true', '--binary=false', cnf, proof], NOCAP, o)
            rc3, kcpu, _ = run_cmd([bins['frat-rs'], 'lratchk', cnf, proof], NOCAP, o) if rc2 == 20 else (-1, 0, 0)
            split = 'split of %s: march_cu -d %d %.1f s, %d cubes; cover %.1f s + check %.1f s, %s' % (
                first[0], depth, mcpu, len(kids), ccpu, kcpu,
                'VERIFIED' if rc2 == 20 and rc3 == 0 and has_empty_clause(proof) else 'exit %d/%d' % (rc2, rc3))
    shutil.rmtree(scratch, ignore_errors=True)
    print('\n%s (%s), %d cubes' % (HOST, model, len(out)))
    print('%-8s %10s %10s %8s %7s %7s %9s %9s %9s  %s' % ('cube', 'laptop s', 'here s', 'check s', 'gzip s', 'ratio',
                                                         'solve MB', 'check MB', 'proof MB', 'status'))
    for name, secs, cpu, cpu2, st, m1, m2, mb, gzs, gzb in sorted(out):
        print('%-8s %10.0f %10.0f %8.0f %7.0f %7.2f %9.0f %9.0f %9.0f  %s' % (
            name, secs, cpu, cpu2, gzs, (cpu + cpu2 + gzs) / secs, m1, m2, mb, st))
    tl, th = sum(r[1] for r in out), sum(r[2] + r[3] + r[8] for r in out)
    print('total: laptop kissat %.0f s, here CaDiCaL + LRAT + check + gzip %.0f s: %.2f of the laptop time' % (
        tl, th, th / tl))
    print('solve only (CaDiCaL + LRAT here / kissat on the laptop): %.2f; give this to t3.py estimate --ratio' % (
        sum(r[2] for r in out) / tl))
    if out:
        ts, tc, tg, tm = (sum(r[i] for r in out) for i in (2, 3, 8, 7))
        print('of the solve time: check %.1f%%, gzip -%d %.1f%% (%.0f MB/s, %.2fx); peak memory: solver %.0f MB, '
              'checker %.0f MB; proof %.2f MB per solving second' % (
                  100 * tc / max(ts, 1), a.gzip_level, 100 * tg / max(ts, 1), tm / max(tg, 1e-9),
                  tm * 1e6 / max(sum(r[9] for r in out), 1), max(r[5] for r in out), max(r[6] for r in out),
                  tm / max(ts, 1)))
    if split:
        print(split)
    new = not os.path.exists(os.path.join(run, 'calibration.csv'))
    with open(os.path.join(run, 'calibration.csv'), 'a') as f:
        if new:
            f.write('time,host,cpu,cube,laptop_s,solve_s,check_s,status,solve_mb,check_mb,proof_mb,gzip_s,gzip_level,'
                    'kept_mb\n')
        for name, secs, cpu, cpu2, st, m1, m2, mb, gzs, gzb in sorted(out):
            f.write('%s,%s,"%s",%s,%.1f,%.1f,%.1f,%s,%.0f,%.0f,%.1f,%.1f,%d,%.1f\n' % (
                time.strftime('%Y-%m-%d %H:%M'), HOST, model, name, secs, cpu, cpu2, st, m1, m2, mb, gzs,
                a.gzip_level, gzb / 1e6))


def cmd_recheck(a):
    """check kept proofs again from the store alone: rebuild each CNF from base.cnf and the tree, gunzip the proof,
    run the checker (frat-rs lratchk, or --checker, e.g. a verified checker such as cake_lpr) on it"""
    cfg, st = summarize(a.run)
    store = os.path.abspath(a.store) if a.store else store_of(a.run, cfg)
    frat = find_bins(a.bin)['frat-rs']
    checker = a.checker.split() if a.checker else [frat, 'lratchk']
    items = [(nid, e) for nid in st.walk() for e in st.evs(nid) if e.status == 'VERIFIED']
    try:                                                # 2026-11-13: each proof against the formula it was made with
        bases = tagged_bases(a.run, {tag_of(e.info) for _, e in items})
    except ValueError as e:
        sys.exit('recheck: %s' % e)
    hashed = sum(e.info.startswith('sha256:') for _, e in items)          # keep_leaf: no file to check again
    items = [(nid, e) for nid, e in items if not e.info.startswith('sha256:')]
    gone = [(nid, e) for nid, e in items if not os.path.exists(os.path.join(store, e.info.split()[0]))]
    for nid, e in gone:
        say('%s %s: proof file missing: %s' % (nid, e.event, os.path.join(store, e.info.split()[0])))
    items = [x for x in items if x not in gone]
    if a.sample:
        __import__('random').Random(a.seed).shuffle(items)
        items = items[:a.sample]
    scratch = os.path.join(a.scratch or os.environ.get('TMPDIR') or '/tmp', 'c3re_%s_%d' % (HOST, PID))
    os.makedirs(scratch, exist_ok=True)
    tally, lock = collections.Counter(), threading.Lock()

    def one(i):
        while True:
            with lock:
                if not items:
                    return
                nid, e = items.pop()
            cnf, proof, out = ['%s/%d.%s' % (scratch, i, x) for x in ('cnf', 'lrat', 'out')]
            kids = (st.children(nid) or []) if e.event == 'cover' else ()
            f = e.info.split()
            if e.event == 'cover' and len(f) > 5 and f[5] != cubes_sha(kids):
                with lock:
                    tally['FAILED'] += 1
                    say('%s cover: FAILED on recheck: tree/%s.icnf is not the file its cover certified' % (nid, nid))
                continue
            h, why = lem_of(e.info), ''         # 2026-11-20: the formula held the parent's inherited clauses
            try:
                extra = read_lemmas(lemma_file(store, nid.rsplit('.', 1)[0]), h) if h else ''
            except (OSError, ValueError, EOFError) as x:
                with lock:
                    tally['FAILED'] += 1
                    say('%s %s: FAILED on recheck: its parent\'s inherited clauses: %s' % (nid, e.event, x))
                continue
            b = bases[tag_of(e.info)]
            b.write(cnf, st.cube(nid), kids, extra=extra)
            with gzip.open(os.path.join(store, f[0]), 'rb') as fi, open(proof, 'wb') as fo:
                shutil.copyfileobj(fi, fo, 1 << 20)
            if e.event == 'lemmas':             # a cut proof: every step checks (frat-rs), and it yields the very
                rc, cpu, _ = run_cmd([frat, 'lratchk', cnf, proof], NOCAP, out)    # clauses its children were given
                sha, n, ml = f[5].split('=')[1].split(':')
                text = extract_lemmas(proof, int(ml), b.nv)
                good = partial_ok(rc, out) and hashlib.sha256(text.encode()).hexdigest()[:16] == sha
                try:
                    good = good and read_lemmas(lemma_file(store, nid), sha) is not None
                except (OSError, ValueError, EOFError) as x:
                    good, why = False, ': its clause file: %s' % x
            else:
                rc, cpu, _ = run_cmd(checker + [cnf, proof], NOCAP, out)
                good = rc == 0 and has_empty_clause(proof)
            rm(cnf, proof, out)
            with lock:
                tally['VERIFIED' if good else 'FAILED'] += 1
                if not good:
                    say('%s %s: FAILED on recheck (exit %d)%s' % (nid, e.event, rc, why))

    threads = [threading.Thread(target=one, args=(i,)) for i in range(a.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    shutil.rmtree(scratch, ignore_errors=True)
    print('rechecked %d kept proofs with %s: %d VERIFIED, %d FAILED, %d missing, %d kept as sha256 only (proofs in %s)'
          % (sum(tally.values()), ' '.join(checker), tally['VERIFIED'], tally['FAILED'], len(gone), hashed, store))
    sys.exit(1 if tally['FAILED'] or gone else 0)


def cmd_unclaim(a):
    d = os.path.join(a.run, 'claims')
    if a.all:
        for n in os.listdir(d):
            rm(os.path.join(d, n))
        print('all claims cleared')
    else:
        c = Coordinator.__new__(Coordinator)
        c.claims = d
        c.clear_stale()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd')
    p = sub.add_parser('init')
    p.add_argument('run')
    p.add_argument('--cnf', required=True)
    p.add_argument('--top', required=True, help='top-level cubes (.icnf)')
    p.add_argument('--caps', default='split,7200,28800',
                   help='per level from 1, the last repeats: split | CPU seconds | Nc conflicts (0: no cap)')
    p.add_argument('--depth', default='4,2', help='march_cu -d per level from 1, the last repeats')
    p.add_argument('--cover-cap', type=int, default=28800, help='CPU seconds for a cover proof (0: none); like every '
                   'other piece, at most 8 h; three capped tries make the node stuck')
    p.add_argument('--store', help='where the kept proofs go, for good (default RUN/proofs), e.g. /archive/g7')
    p.add_argument('--march-cap', type=int, default=3600, help='CPU seconds for a march_cu split')
    for name in ('work', 'calibrate'):
        p = sub.add_parser(name)
        p.add_argument('run')
        p.add_argument('--workers', type=int, default=int(os.environ.get('SLURM_CPUS_PER_TASK', os.cpu_count() or 1)))
        p.add_argument('--bin', help='directory with cadical, march_cu, frat-rs (default: bin/ next to c3.py)')
        p.add_argument('--scratch', help='local disk for CNFs and proofs being checked (default: $TMPDIR or /tmp)')
        p.add_argument('--gzip-level', type=int, default=6, choices=range(1, 10),
                       help='gzip level for kept proofs: 6 = 4.2x at ~4%% of solve time, 1 = 3.1x at ~1%%')
        if name == 'work':
            p.add_argument('--hours', type=float, default=0, help='start no new pieces after this many hours')
            p.add_argument('--store', help='where kept proofs go (default: RUN/proofs)')
            p.add_argument('--poll', type=float, default=30, help='seconds between looks when everything is claimed')
            p.add_argument('--min-free', type=float, default=50,
                           help='GB that must stay free on the scratch and the proof store to start a piece')
            p.add_argument('--shallow-first', action='store_true',
                           help='take the shallowest (biggest) pieces first, not the deepest: they head the longest '
                                'chains of caps and splits, so starting them early shortens the end of a run '
                                '(shallow_first in config.json, when set, wins)')
            p.add_argument('--reload', type=float, default=120,
                           help='seconds between reads of config.json for caps, depth, keep_leaf and shallow_first, '
                                'so they can change while running (0: read once, at start)')
        else:
            p.add_argument('--cubes', default=os.path.join(HERE, 'inputs', 'calib.icnf'))
    p = sub.add_parser('recheck')
    p.add_argument('run')
    p.add_argument('--sample', type=int, default=0, help='only this many proofs, drawn at random (0: all)')
    p.add_argument('--seed', default='recheck')
    p.add_argument('--workers', type=int, default=int(os.environ.get('SLURM_CPUS_PER_TASK', os.cpu_count() or 1)))
    p.add_argument('--checker', help='checker command; the CNF and the proof are appended (default: frat-rs lratchk)')
    for o in ('--bin', '--scratch', '--store'):
        p.add_argument(o)
    for name in ('status', 'audit', 'unclaim'):
        p = sub.add_parser(name)
        p.add_argument('run')
        if name == 'audit':
            p.add_argument('--store')
        if name == 'unclaim':
            p.add_argument('--all', action='store_true')
    p = sub.add_parser('reset')
    p.add_argument('run')
    p.add_argument('nodes', nargs='*', help='node ids, e.g. r.5.3')
    p.add_argument('--stuck', action='store_true', help='every stuck node')
    a = ap.parse_args()
    if not a.cmd:
        ap.print_help()
        sys.exit(1)
    a.run = os.path.abspath(a.run)
    globals()['cmd_' + a.cmd](a)


if __name__ == '__main__':
    main()
