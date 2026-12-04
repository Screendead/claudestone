"""scripts.probe's searcher on the 3090: the same case, draws and per-draw JSON as redsim's `probe`
(redsim/src/bin/probe.rs), each candidate run by G3 (g3.h). A candidate G3 flags is run by redsim's
`probe --positions` on the CPU and counted as `probe` counts it, so none is dropped or guessed; a
draw's line is printed only once all of its flagged candidates are answered.

  python3 g3_search.py CASE.txt CASE.g3 --k K --draws D [--first D0] [--seed S] [--budget B]
                       [--every] [--keep-hits N] [--out FILE] [--seconds S] [--probe PATH] [--threads T]

CASE.txt is `scripts.probe case`'s file, CASE.g3 `g3ref compile`'s of it. The per-draw line has
probe's fields, `shard` 0 of 1, plus `backend` and `to_redsim` (candidates G3 flagged). Every hit
that puts air in a slot (a refill with fewer blocks) is also printed as its own {"fewer": ...} line.
--lane I/N (or I,J/N): only the draws d of the range with d % N + 1 among I, J; machines given different
lanes of one N share a step's draws with none run twice, and their logs merge (scripts.probe fit).
--seconds stops between draws once that much time has passed (a resident job's chunk).
--feed S: progress for tools/search_viz on stdout (even with --out): a {"feed":"unit"} line as each draw
starts (its slots and walk), then a {"feed":"tick"} line at most every S seconds (tools/search_viz/README.md).
--chunk: candidates per launch (default: one per resident thread). Candidates are made on the GPU
from the draw's walk: position base + i is digit-wise (s0 + i * mul) mod |alphabet|^k, s0 the
walk's index at base, which is probe's (mul * pos + add) mod space."""
import sys; sys.stdout.reconfigure(line_buffering=True)
import argparse, json, os, subprocess, time
import numpy as np
import g3case
from g3case import load_case

MAXK = 16
ap = argparse.ArgumentParser()
ap.add_argument('case_txt')
ap.add_argument('case_g3')
ap.add_argument('--k', type=int, required=True)
ap.add_argument('--draws', type=int, default=1)
ap.add_argument('--first', type=int, default=0)
ap.add_argument('--seed', type=int, default=1)
ap.add_argument('--budget', type=float)
ap.add_argument('--every', action='store_true')
ap.add_argument('--keep-hits', type=int, default=200)
ap.add_argument('--out')
ap.add_argument('--seconds', type=float, default=0)
ap.add_argument('--probe', default='./probe', help="redsim's probe binary, for what G3 flags")
ap.add_argument('--threads', type=int, default=2, help="probe's threads for flagged candidates")
ap.add_argument('--block', type=int, default=512)
ap.add_argument('--blocks-per-sm', type=int, default=16)
ap.add_argument('--chunk', type=int, default=0)
ap.add_argument('--lane', default='', help="this machine's share, I/N or I,J/N: only draws d with d %% N + 1 in I,J (tools/search_viz/README.md)")
ap.add_argument('--feed', type=float, default=0, help='seconds between progress lines on stdout (0: none)')
ap.add_argument('--cflags', default='', help="extra -D for g3.h as one --cflags=... word, e.g. --cflags=-DG3_MAXST=8 (forces flags, for the proof)")
ap.add_argument('--walk', choices=['affine', 'tree'], default='affine',
                help='tree: the exact pruned tree walk (g3_tree_search.py); affine: probe\'s walk, draw for draw')
ap.add_argument('--backend', choices=['gpu', 'twin'], default='gpu', help='tree walk: the 3090, or the CPU twin')
ap.add_argument('--twin', default='./g3_tree', help='tree walk on the twin: g3_twin.c built with -DG3_TREE -DG3_MAXK=16')
ap.add_argument('--twin-threads', type=int, default=1)
ap.add_argument('--twin-batch', type=int, default=64, help='draws per twin process')
ap.add_argument('--support', help="tree walk: redsim's support table for the case (g3support.py); none: every letter legal")
ap.add_argument('--verdict-hash', action='store_true', help="tree walk: probe's verdict hash over the legal candidates")
ap.add_argument('--no-seconds', action='store_true', help='tree walk: leave out seconds (kernel = twin by cmp)')
ap.add_argument('--max-expand', type=int, default=1000000, help="tree walk: a flagged leaf's completions sent to redsim, at most")
ap.add_argument('--outcomes', help="affine walk: write each draw's verdicts by walk position (int16: row, -1 works, -2 flagged, -3 refused; flagged ones as redsim answers) to DIR/K_DRAW.bin")
ap.add_argument('--records', type=int, default=65536, help='tree walk on the GPU: nodes per launch, and snapshots kept per depth')
ap.add_argument('--tree-block', type=int, default=128, help='tree walk on the GPU: threads per block')
ap.add_argument('--draw-seconds', type=float, default=0, help='tree walk on the GPU: stop each draw after this long (complete: false)')
ap.add_argument('--cap-nodes', type=int, default=0, help='tree walk on the GPU: stop each draw once this many nodes have run')
ap.add_argument('--split-depth', type=int, default=0, help='tree walk on the GPU: one node at a time above this depth, so a stop leaves a resume point')
ap.add_argument('--resume', help='tree walk on the GPU: the letters of a stopped draw\'s resume point (one draw)')
ap.add_argument('--unresolved', action='store_true', help="tree walk: leave flagged leaves unresolved (counted; the draw is not complete) instead of asking redsim")
a = ap.parse_args()
if a.lane:
    lanes, nlanes = a.lane.split('/')
    lanes = {int(i) - 1 for i in lanes.split(',')}
    todo = [d for d in range(a.first, a.first + a.draws) if d % int(nlanes) in lanes]
else:
    todo = list(range(a.first, a.first + a.draws))
if not 1 <= a.k <= MAXK: raise SystemExit(f'--k 1..{MAXK}')
out = open(a.out, 'a') if a.out else sys.stdout
t_start = time.time()
if a.walk == 'tree':
    import g3_tree_search
    a.t_start = t_start
    g3_tree_search.main(a, out)
    sys.exit(0)
import cudaenv  # noqa: F401
import cupy as cp


# ---- the probe case as probe.rs reads it: build commands, slots, alphabet --------------------------
def rel(w):
    return tuple(int(x.lstrip('~') or 0) for x in w)


cmds, slots, alpha = [], [], []
for line in open(a.case_txt):
    w = line.split()
    if not w: continue
    if w[0] == 'cmd': cmds.append((rel(w[2:5]), w[5]))
    elif w[0] == 'slot':
        p = rel(w[1:4])
        slots.append([i for i, c in enumerate(cmds) if c[0] == p][0])
        if w[4] not in alpha: alpha.append(w[4])
    elif w[0] == 'alpha' and w[1] not in alpha: alpha.append(w[1])
case, dims, ground = load_case(a.case_g3)
if case.nalpha != len(alpha) or case.ncmd != len(cmds):
    raise SystemExit(f'{a.case_g3} is not compiled from {a.case_txt}: alphabet {case.nalpha} / {len(alpha)}, commands {case.ncmd} / {len(cmds)}')
AIR = alpha.index('air') if 'air' in alpha else -1
A = len(alpha)
SPACE = A ** a.k


# ---- probe's draw: its RNG, slot choice and affine walk, in Python ints ----------------------------
M64 = (1 << 64) - 1


class Rng:
    def __init__(self, s): self.s = s & M64

    def next(self):
        self.s = (self.s + 0x9E3779B97F4A7C15) & M64
        z = self.s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M64
        return z ^ (z >> 31)

    def below(self, n): return (self.next() * n) >> 64


def gcd(x, y):
    while y: x, y = y, x % y
    return x


def draw_walk(draw):
    rng = Rng(a.seed ^ (a.k << 48) ^ ((draw * 0x2545F4914F6CDD1D) & M64))
    pool = list(range(len(slots)))
    if a.every:
        if a.k != 1: raise SystemExit('--every walks the slots one at a time')
        pool = [draw % len(slots)]
    chosen = []
    for _ in range(a.k):
        j = rng.below(len(pool))
        pool[j], pool[-1] = pool[-1], pool[j]
        chosen.append(pool.pop())
    cmd_of = sorted(slots[s] for s in chosen)
    mul = (rng.next() % max(SPACE, 1)) | 1
    while gcd(mul, SPACE) != 1: mul = (mul + 2) % max(SPACE, 2)
    add = rng.next() % max(SPACE, 1)
    return cmd_of, mul, add


def digits(x):
    d = []
    for _ in range(a.k): d.append(x % A); x //= A
    return d


# ---- the GPU ---------------------------------------------------------------------------------------
KERNEL = r'''
typedef struct { int k, a, air; unsigned char cmd[G3_MAXK]; unsigned short s0[G3_MAXK], mul[G3_MAXK]; } g3_walk;
// Candidate base + i of a draw: digit j of (s0 + i * mul) mod a^k is slot j's alphabet index.
extern "C" __global__ void search(const g3_case *C, const unsigned short *ground, const g3_walk *W, long long n,
                                  unsigned long long *hist, unsigned long long *cnt, unsigned long long *hits,
                                  unsigned int *flagged, short *outc) {
  g3_level L;
  L.ndirty = -1;
  for (long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x; i < n; i += (long long)gridDim.x * blockDim.x) {
    g3_cand c;
    c.k = W->k;
    unsigned long long carry = 0;
    unsigned int air = 0;
    for (int j = 0; j < W->k; j++) {
      unsigned long long v = W->s0[j] + (unsigned long long)i * W->mul[j] + carry;
      c.cmd[j] = W->cmd[j];
      c.alpha[j] = (unsigned char)(v % W->a);
      carry = v / W->a;
      if (c.alpha[j] == W->air) air |= 1u << j;
    }
    g3_out o;
    g3_probe_one(&L, C, ground, &c, &o);
    if (outc) outc[i] = o.outcome;
    if (o.outcome == -1) hits[atomicAdd(cnt, 1ULL)] = (unsigned long long)i << 16 | air;
    else if (o.outcome == -2) flagged[atomicAdd(cnt + 1, 1ULL)] = (unsigned int)i;
    else atomicAdd(hist + o.outcome, 1ULL);
  }
}'''
defines = [f'G3_MAXK {MAXK}'] + [d[2:].replace('=', ' ', 1) for d in a.cflags.split() if d.startswith('-D')]
t0 = time.perf_counter()
mod = cp.RawModule(code=g3case.source(dims, 'local', defines) + KERNEL, options=('-std=c++14',))
mod.compile()
t_compile = time.perf_counter() - t0
kern = mod.get_function('search')
d_size = cp.zeros(1, cp.int32)
mod.get_function('level_size')((1,), (1,), (d_size,))
LEVEL = int(d_size.get()[0])
stack = kern.local_size_bytes + 16384
cp.cuda.runtime.deviceSetLimit(0, stack)
if cp.cuda.runtime.deviceGetLimit(0) < stack: raise SystemExit('stack limit')
props = cp.cuda.runtime.getDeviceProperties(0)
GRID = props['multiProcessorCount'] * a.blocks_per_sm
CHUNK = a.chunk or GRID * a.block
d_case = cp.asarray(np.frombuffer(bytes(case), np.uint8))
d_ground = cp.asarray(ground)
d_level = cp.zeros(LEVEL, cp.uint8)
d_flag = cp.zeros(1, cp.int32)
mod.get_function('reference')((1,), (1,), (d_case, d_ground, d_level, d_flag))
cp.cuda.Device().synchronize()
if int(d_flag.get()[0]): raise SystemExit(f'the original door is flagged on the GPU: {int(d_flag.get()[0]):#x}')
del d_level
NROWS = case.nrows
d_hist = cp.zeros(NROWS + 1, cp.uint64)
d_cnt = cp.zeros(2, cp.uint64)
d_hits = cp.zeros(CHUNK, cp.uint64)
d_flagged = cp.zeros(CHUNK, cp.uint32)
d_outc = cp.zeros(CHUNK, cp.int16) if a.outcomes else None
if a.outcomes: os.makedirs(a.outcomes, exist_ok=True)
WALK = np.dtype([('k', '<i4'), ('a', '<i4'), ('air', '<i4'), ('cmd', 'u1', MAXK), ('s0', '<u2', MAXK), ('mul', '<u2', MAXK)])
print(f"g3_search: {props['name'].decode()}, k {a.k}, alphabet {A}, {len(slots)} slots, box {dims}, launches of {CHUNK} "
      f"({GRID} x {a.block}), regs {kern.num_regs}, local {kern.local_size_bytes} B, compile {t_compile:.1f} s", file=sys.stderr)


class Redsim:
    """probe --positions, started on the first flagged candidate."""
    def __init__(self): self.p = None

    def send(self, draw, positions):
        if not positions: return
        if self.p is None:
            argv = [a.probe, a.case_txt, '--k', str(a.k), '--seed', str(a.seed), '--positions', '--threads', str(a.threads)]
            self.p = subprocess.Popen(argv + (['--every'] if a.every else []), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.p.stdin.write(''.join(f'{draw} {p}\n' for p in positions) + '\n')
        self.p.stdin.flush()

    def answers(self, n):
        res = []
        for _ in range(n):
            line = self.p.stdout.readline()
            if not line: raise SystemExit('probe --positions ended early')
            res.append(line.split()[2])
        return res


redsim = Redsim()


def feed(kind, **kw):
    print(json.dumps({'feed': kind, **kw, 't': round(time.time(), 3)}, separators=(',', ':')), flush=True)


def run_draw(draw):
    started = time.time()
    cmd_of, mul, add = draw_walk(draw)
    total = SPACE if a.budget is None else min(int(a.budget), SPACE)
    hist = np.zeros(NROWS + 1, np.int64)
    first_hits = []   # (pos, digits): the first keep_hits hits by position, final
    nhits = refused = to_redsim = 0
    fewer = []
    pending = None    # a launch whose flagged candidates redsim is answering: (gpu hits, hits with air, flagged)

    def settle(p):
        nonlocal nhits, refused
        hpos, air_pos, fpos = p
        merged = list(hpos)
        fset = set(fpos)
        for pos, r in zip(fpos, redsim.answers(len(fpos))):
            if r == 'works': merged.append(pos)
            elif r == 'refused': refused += 1
            else: hist[int(r)] += 1
            if oc is not None: oc[pos] = -1 if r == 'works' else -3 if r == 'refused' else int(r)
        nhits += len(merged)
        merged.sort()
        for pos in merged:
            d = None
            if len(first_hits) < a.keep_hits:
                d = digits((mul * pos + add) % SPACE)
                first_hits.append((pos, d))
            if pos in air_pos or (AIR >= 0 and pos in fset):
                d = d or digits((mul * pos + add) % SPACE)
                if AIR in d: fewer.append((pos, d))

    oc = np.empty(total, np.int16) if a.outcomes else None
    w = np.zeros(1, WALK)
    w['k'], w['a'], w['air'] = a.k, A, AIR
    w['cmd'][0, :a.k] = cmd_of
    w['mul'][0, :a.k] = digits(mul)
    if a.feed:
        feed('unit', backend='g3', case=a.case_txt.rsplit('/', 1)[-1], k=a.k, draw=draw, seed=a.seed, alphabet=A,
             slots=[cmds[i][0] for i in cmd_of], original=[alpha.index(cmds[i][1]) for i in cmd_of], size=total,
             space=str(SPACE), mul=str(mul), add=str(add), first=a.first, draws=len(todo), index=todo.index(draw),
             lane=a.lane)
        fed = time.time()
    for base in range(0, total, CHUNK):
        n = min(CHUNK, total - base)
        w['s0'][0, :a.k] = digits((mul * base + add) % SPACE)
        d_cnt.fill(0)
        d_hist.fill(0)
        kern((GRID,), (a.block,), (d_case, d_ground, cp.asarray(w.view(np.uint8)), np.int64(n), d_hist, d_cnt, d_hits, d_flagged,
                                    d_outc if oc is not None else np.uint64(0)))
        if pending: settle(pending)
        if oc is not None: oc[base:base + n] = d_outc[:n].get()
        nh, nf = (int(x) for x in d_cnt.get())
        hist += d_hist.get().astype(np.int64)
        raw = d_hits[:nh].get()
        hpos = (raw >> np.uint64(16)).astype(np.int64) + base
        air_pos = set(hpos[(raw & np.uint64(0xFFFF)) != 0].tolist())
        fpos = sorted(int(x) + base for x in d_flagged[:nf].get())
        to_redsim += nf
        redsim.send(draw, fpos)
        pending = (hpos.tolist(), air_pos, fpos)
        if a.feed and time.time() - fed >= a.feed:
            feed('tick', draw=draw, done=base + n, simulated=base + n, covered=base + n, hits=nhits)
            fed = time.time()
    if pending: settle(pending)
    if oc is not None: oc.tofile(os.path.join(a.outcomes, f'{a.k}_{draw}.bin'))
    slots_s = ','.join('[{},{},{}]'.format(*cmds[i][0]) for i in cmd_of)
    orig = [alpha.index(cmds[i][1]) for i in cmd_of]
    rec = {'k': a.k, 'draw': draw, 'shard': 0, 'shards': 1, 'seed': a.seed, 'alphabet': A, 'slots': json.loads(f'[{slots_s}]'),
           'original': orig, 'space': SPACE, 'evaluated': total, 'complete': total == SPACE,
           'first_hit': first_hits[0][0] if first_hits else None, 'hits': nhits, 'refused': refused,
           'hit_list': [d for _, d in first_hits], 'fail_tick': hist.tolist(), 'seconds': round(time.time() - started, 3),
           'backend': 'g3', 'to_redsim': to_redsim}
    for pos, d in sorted(fewer):
        cells = [[*cmds[ci][0], alpha[x]] for ci, x in zip(cmd_of, d) if x != alpha.index(cmds[ci][1])]
        print(json.dumps({'fewer': {'k': a.k, 'seed': a.seed, 'draw': draw, 'pos': pos, 'removed': d.count(AIR), 'cells': cells}},
                         separators=(',', ':')), file=out, flush=True)
    print(json.dumps(rec, separators=(',', ':')), file=out, flush=True)
    return total


done = 0
t0 = time.perf_counter()
for draw in todo:
    if a.seconds and time.time() - t_start > a.seconds: break
    done += run_draw(draw)
dt = time.perf_counter() - t0
print(f'g3_search: {done} candidates in {dt:.1f} s, {done / max(dt, 1e-9):.4g}/s', file=sys.stderr)
