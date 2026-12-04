"""The door screen on the GPU: one annealing chain per thread, the whole model from door.h and g1.h
(the CPU twins door_twin.c and doorlib.c compile the same text).

  python3 door_gpu.py verify N --iters I --geo W H M   chains 0..N-1, I iterations each, writes
                                                       door_gpu_<W>x<H>.bin (door_twin's records)
  python3 door_gpu.py search --geo W H M --seconds S [--seed X] [--miss A --hit B]
      every chain anneals; each hit that enters the frontier is printed as a HIT line (its JSON),
      progress as RATE lines; door_frontier_<W>x<H>_<seed>.json is rewritten as it goes.
      --miss 0 --hit 0 restarts every iteration: independent random candidates.
  --phase P --settle S: phases of P ticks, toggles and events in the first P - S (default 16 and P / 4).
  --mat K: the doorway's blocks in fresh candidates: 0 stone, 1 slime, 2 honey, 3 one per candidate,
      4 one per cell (door.h's door_geo). --deep: seeded candidates get two-stage pullers (door_deep).
      Both default to 0, the chains as before; either one, if set, is in the output names.
  --drive: score firing candidates as the driver commands of a flat harness case (every hit placeable).
  --from CAND.json [--perturb K]: every restart starts from this candidate (door.py's JSON, its geo
      used in place of --geo and --phase) after K random moves; a firing candidate then mutates by
      compaction moves. Output names gain _seeded.

A candidate is one evaluation, annealing steps and restarts included. Launches are sized to stay
near --launch-ms (the card drives the desktop's display)."""
import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import argparse, json, time
import numpy as np
import cudaenv  # noqa: F401
import cupy as cp

ap = argparse.ArgumentParser()
ap.add_argument('mode', choices=['verify', 'search'])
ap.add_argument('n', type=float, nargs='?', default=1 << 14)
ap.add_argument('--geo', type=int, nargs=3, default=[2, 2, 4])
ap.add_argument('--iters', type=int, default=256)
ap.add_argument('--seconds', type=float, default=60)
ap.add_argument('--seed', type=lambda x: int(x, 0), default=0x5EED)
ap.add_argument('--miss', type=int, default=1000)
ap.add_argument('--hit', type=int, default=8000)
ap.add_argument('--block', type=int, default=128)
ap.add_argument('--chains', type=int, default=0, help='chains in a search (0: 16 blocks per SM); fewer chains go deeper')
ap.add_argument('--launch-ms', type=float, default=50)
ap.add_argument('--every', type=float, default=30, help='seconds between RATE lines and frontier writes')
ap.add_argument('--phase', type=int, default=16)
ap.add_argument('--settle', type=int, default=None)
ap.add_argument('--mat', type=int, default=0, choices=range(5))
ap.add_argument('--deep', type=int, default=0, choices=range(2))
ap.add_argument('--from', dest='seed_cand')
ap.add_argument('--perturb', type=int, default=0)
ap.add_argument('--drive', action='store_true')
ap.add_argument('--out', default='.', help='directory for the .bin and frontier files')
a = ap.parse_args()
import door  # noqa: E402  (the candidate layout and its JSON; the twin's library is not built here)
seed_json = json.load(open(a.seed_cand)) if a.seed_cand else None
if seed_json:
    a.geo, a.phase = seed_json['geo'][:3], door.full(seed_json['geo'])[3]
    a.settle = a.phase - door.full(seed_json['geo'])[4]
    a.drive = a.drive or bool(door.full(seed_json['geo'])[5])
if a.settle is None:
    a.settle = a.phase // 4
W, H, M = a.geo
GEO = (W, H, M, a.phase, a.phase - a.settle, int(a.drive))
TAG = (f'{W}x{H}' + ('_seeded' if seed_json else '') + ('_drive' if a.drive else '') + (f'_p{a.phase}' if a.phase != 16 else '')
       + (f'_mat{a.mat}' if a.mat else '') + ('_deep' if a.deep else ''))
CAP = 1 << 15
NMET = 10  # energy, box, r0, c0, r1, c1, pistons, open_t, close_t, chain

src = '#define G1_FN __device__ static inline\n' + open('g1.h').read() + open('door.h').read().replace('#include "g1.h"', '') + r'''
extern "C" __global__ void sizes(int *o) { o[0] = sizeof(door_cand); o[1] = sizeof(door_chain); o[2] = sizeof(door_out); }
extern "C" __global__ void init(unsigned long long seed, unsigned long long id0, long long n, door_chain *ch) {
  long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) door_chain_init(&ch[i], seed, id0 + i);
}
extern "C" __global__ void step(int w, int h, int m, int phase, int cmdt, int drive, int mat, int deep, int miss, int hitlim, int perturb, const door_cand *seed,
                                int has_seed, door_chain *chains, long long i0, long long n, int iters,
                                door_cand *rec, int *met, unsigned int *nrec, unsigned int cap, unsigned long long *acc) {
  long long i = i0 + (long long)blockIdx.x * blockDim.x + threadIdx.x;  // chains i0..n-1
  unsigned long long ev = 0, hits = 0, found = 0, rs = 0;
  if (i < n) {
    const door_geo g = {w, h, m, phase, cmdt, drive, mat, deep};
    const door_lim L = {miss, hitlim, perturb};
    door_chain ch = chains[i];
    unsigned int e0 = ch.evals, h0 = ch.hits, f0 = ch.found, r0 = ch.restarts;
    for (int k = 0; k < iters; k++) {
      door_res r;
      if (door_chain_step(&g, &L, has_seed ? seed : 0, &ch, &r)) {
        unsigned int at = atomicAdd(nrec, 1u);
        if (at < cap) {
          rec[at] = ch.cur;
          int v[10] = {r.energy, r.box, r.r0, r.c0, r.r1, r.c1, r.pistons, r.open_t, r.close_t, (int)i};
          for (int j = 0; j < 10; j++) met[at * 10 + j] = v[j];
        }
      }
    }
    chains[i] = ch;
    ev = ch.evals - e0; hits = ch.hits - h0; found = ch.found - f0; rs = ch.restarts - r0;
    atomicMin(acc + 4, (unsigned long long)ch.best);  // the lowest energy any chain has reached
  }
  for (int s = 16; s; s >>= 1) {
    ev += __shfl_xor_sync(0xffffffffu, ev, s); hits += __shfl_xor_sync(0xffffffffu, hits, s);
    found += __shfl_xor_sync(0xffffffffu, found, s); rs += __shfl_xor_sync(0xffffffffu, rs, s);
  }
  if ((threadIdx.x & 31) == 0) { atomicAdd(acc, ev); atomicAdd(acc + 1, hits); atomicAdd(acc + 2, found); atomicAdd(acc + 3, rs); }
}
extern "C" __global__ void out(const door_chain *ch, long long n, door_out *o) {
  long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x;
  if (i < n) door_out_of(&ch[i], &o[i]);
}'''
mod = cp.RawModule(code=src, options=('-std=c++11',))
k_sizes, k_init, k_step, k_out = (mod.get_function(f) for f in ('sizes', 'init', 'step', 'out'))
sz = cp.zeros(3, cp.int32); k_sizes((1,), (1,), (sz,)); CAND, CHAIN, OUT = (int(x) for x in sz.get())
props = cp.cuda.runtime.getDeviceProperties(0)
print(props['name'].decode(), 'SMs', props['multiProcessorCount'], 'regs', k_step.num_regs, 'local bytes',
      k_step.local_size_bytes, 'cand', CAND, 'chain', CHAIN)


def blocks(n):
    return ((n + a.block - 1) // a.block,)


class Chains:
    def __init__(self, n, seed):
        self.n = n
        self.ch = cp.zeros(n * CHAIN, cp.uint8)
        k_init(blocks(n), (a.block,), (np.uint64(seed), np.uint64(0), np.int64(n), self.ch))
        self.rec = cp.zeros(CAP * CAND, cp.uint8)
        self.met = cp.zeros(CAP * NMET, cp.int32)
        self.nrec = cp.zeros(1, cp.uint32)
        self.acc = cp.zeros(5, cp.uint64)
        self.acc[4] = 1 << 40
        self.seed = cp.asarray(np.frombuffer(bytes(door.from_json(seed_json)[1]), np.uint8)) if seed_json else cp.zeros(CAND, cp.uint8)

    def step(self, iters, lim, lo=0, hi=None):
        hi = self.n if hi is None else hi
        self.nrec.fill(0)
        k_step(blocks(hi - lo), (a.block,), (np.int32(W), np.int32(H), np.int32(M), np.int32(GEO[3]), np.int32(GEO[4]), np.int32(GEO[5]), np.int32(a.mat), np.int32(a.deep), np.int32(lim[0]),
                                             np.int32(lim[1]), np.int32(a.perturb), self.seed, np.int32(seed_json is not None), self.ch,
                                             np.int64(lo), np.int64(hi), np.int32(iters), self.rec, self.met, self.nrec, np.uint32(CAP), self.acc))
        cp.cuda.Device().synchronize()
        k = min(int(self.nrec.get()[0]), CAP)
        return int(self.nrec.get()[0]), self.rec[:k * CAND].get().reshape(k, CAND), self.met[:k * NMET].get().reshape(k, NMET)


if a.mode == 'verify':
    n = int(a.n)
    c = Chains(n, 0x5EED)
    done, per = 0, 16  # several launches, so a chain's state crosses launches as in a search
    while done < a.iters:
        k = min(per, a.iters - done); c.step(k, (a.miss, a.hit)); done += k
    o = cp.zeros(n * OUT, cp.uint8)
    k_out(blocks(n), (a.block,), (c.ch, np.int64(n), o))
    o.get().tofile(f'{a.out}/door_gpu_{TAG}.bin')
    acc = [int(x) for x in c.acc.get()]
    print(f'verify {TAG} m{M} phase {GEO[3]} cmdt {GEO[4]} mat {a.mat} deep {a.deep}: {n} chains x {a.iters} iterations; hit evaluations {acc[1]}, chains that hit {acc[2]}')
    sys.exit(0)

# ---- search -------------------------------------------------------------------------------------

n = a.chains or props['multiProcessorCount'] * 16 * a.block
c = Chains(n, a.seed)
lim = (a.miss, a.hit)
frontier = {}  # key -> entry; Pareto over (box, pistons, open_t + close_t)
seen = set()
geo = GEO
began = last = time.time()
iters, parts, part, longest, overflow = 1, 8, 0, 0.0, 0  # a launch steps one of `parts` slices of the chains


def key_of(d, r0, c0, r1, c1):
    rows = bytes(d.cell[r * 16 + col] for r in range(r0, r1 + 1) for col in range(c0, c1 + 1))
    rel = lambda x: (x // 16 - r0) * 64 + x % 16 - c0  # noqa: E731
    if d.fire:
        return (r1 - r0, c1 - c0, rows, tuple((d.ft[k], rel(d.fc[k]), d.fk[k]) for k in range(d.nf)))
    op, cl = door.schedules(d)
    return (r1 - r0, c1 - c0, rows, tuple((t, rel(x)) for t, x in op), tuple((t, rel(x)) for t, x in cl))


def dominated(p, q):  # q dominates p
    return all(x >= y for x, y in zip(p, q)) and p != q


def consider(cand_bytes, met):
    e, box, r0, c0, r1, c1, pistons, ot, ct, chain = (int(x) for x in met)
    pt = (box, pistons, ot + ct)
    if any(dominated(pt, f['point']) or f['point'] == pt for f in frontier.values()):
        return  # decided by its metrics alone: seeded chains send many records
    d = door.from_bytes(bytes(cand_bytes))
    k = key_of(d, r0, c0, r1, c1)
    if k in seen:
        return
    seen.add(k)
    entry = {'point': pt, 'box': box, 'bbox': [r0, c0, r1, c1], 'pistons': pistons, 'open_t': ot, 'close_t': ct,
             'found_s': round(time.time() - began, 1), 'seed': a.seed, 'chain': chain,
             'cand': door.to_json(geo, d), 'picture': door.picture(geo, d, (r0, c0, r1, c1)), 'commands': door.commands(d, geo)}
    for kk in [kk for kk, f in frontier.items() if dominated(f['point'], pt)]:
        del frontier[kk]
    frontier[k] = entry
    print('HIT ' + json.dumps({x: entry[x] for x in ('box', 'pistons', 'open_t', 'close_t', 'found_s', 'seed', 'cand')}))


def write():
    acc = [int(x) for x in c.acc.get()]
    out = {'geo': list(geo), 'mat': a.mat, 'deep': a.deep, 'seed': a.seed, 'lim': list(lim), 'from': a.seed_cand, 'perturb': a.perturb, 'chains': n, 'seconds': round(time.time() - began, 1),
           'evaluations': acc[0], 'hit_evaluations': acc[1], 'chains_hit': acc[2], 'restarts': acc[3], 'best_energy': acc[4],
           'overflow': overflow,
           'longest_launch_ms': round(longest * 1e3, 1),
           'frontier': sorted(frontier.values(), key=lambda f: f['point'])}
    with open(f'{a.out}/door_frontier_{TAG}_{a.seed:x}.json', 'w') as f:
        json.dump(out, f, indent=1)
    return acc


while time.time() - began < a.seconds:
    t0 = time.perf_counter()
    lo = n * part // parts
    total, recs, mets = c.step(iters, lim, lo, n * (part + 1) // parts)
    part = (part + 1) % parts
    dt = time.perf_counter() - t0
    longest = max(longest, dt)
    overflow += max(0, total - CAP)
    for b, m in zip(recs, mets):
        consider(b, m)
    target = a.launch_ms / 1e3
    if part == 0 and dt > target * 1.3:
        if iters > 1: iters = max(1, iters // 2)
        elif parts < 256: parts *= 2
    elif part == 0 and dt < target * 0.6:
        if parts > 1: parts //= 2
        else: iters = min(4096, iters * 2)
    if time.time() - last > a.every:
        last = time.time()
        acc = write()
        el = last - began
        print(f'RATE {el:.0f}s: {acc[0]:.4g} candidates, {acc[0] / el:.4g}/s; hit evaluations {acc[1]} '
              f'({acc[1] / max(acc[0], 1) * 1e9:.4g} per 1e9); chains that hit {acc[2]} ({acc[2] / max(acc[0], 1) * 1e9:.4g} per 1e9);'
              f' restarts {acc[3]}; best energy {acc[4]}; frontier {len(frontier)}; iters/launch {iters}, slices {parts}; longest launch {longest * 1e3:.1f} ms')
acc = write()
el = time.time() - began
print(f'DONE {TAG} m{M} seed {a.seed:#x}: {el:.0f}s, {acc[0]:.4g} candidates ({acc[0] / el:.4g}/s); hit evaluations {acc[1]} '
      f'({acc[1] / max(acc[0], 1) * 1e9:.4g} per 1e9); chains that hit {acc[2]} ({acc[2] / max(acc[0], 1) * 1e9:.4g} per 1e9);'
      f' frontier {[f["point"] for f in sorted(frontier.values(), key=lambda f: f["point"])]}; longest launch {longest * 1e3:.1f} ms')
