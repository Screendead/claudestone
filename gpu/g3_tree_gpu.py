"""The tree walk's GPU backend (g3_search.py --walk tree --backend gpu): g3_tree.h's nodes, one per thread.

A draw is walked depth-first by batches: the deepest level with nodes waiting gives the next batch of up
to --records nodes, in the walk's canonical order; a node that branches leaves its frame-start snapshot in
that level's pool and its children (one per letter of the touched hole's domain, in letter order) become
the next level's waiting nodes. A pool is only rewritten once every node below it is done, so memory is
k pools of --records snapshots, whatever the draw's size. Counters are integer sums and the hit and
flagged leaves are sorted by their path, so the result is the twin's to the byte.

Also `meta`: the metamorphic gate (g3_meta_test) as the twin's `meta` mode runs it, one test per thread."""
import os
import sys
import time

import cudaenv  # noqa: F401
import cupy as cp
import numpy as np
import g3case
import g3support
from g3_tree_search import DrawResult, Leaf

HERE = os.path.dirname(os.path.abspath(__file__))
MAXK = 16
DW = g3support.DW
NOLET = 255
FAIL, PASS, FLAGGED, BRANCH = 0, 1, 2, 3
C_NODES, C_LEAVES, C_BRANCHES, C_FRAMES, C_COVERED, C_FLAGGED, C_VHASH, C_NOUT, C_ERR = range(9)

KERNEL = r'''
#include "g3_tree.h"
typedef struct { g3_meta m; g3_snap s; } g3_rec;
typedef struct { int kind, hole; unsigned int dom[G3_DW]; } g3_res;
typedef struct { unsigned long long n; int kind, pad; g3_meta m; } g3_leafout;

extern "C" __global__ void sizes(int *out) {
  out[0] = (int)sizeof(g3_rec); out[1] = (int)sizeof(g3_res); out[2] = (int)sizeof(g3_leafout); out[3] = (int)sizeof(g3_draw);
  out[4] = (int)sizeof(g3_mres);
}

// The root: every hole pending. cnt[0]: its legal completions; cnt[1]: 1 if its snapshot fits.
extern "C" __global__ void tree_root(const g3_case *C, const unsigned short *ground, const g3_draw *D, g3_rec *root,
                                     unsigned long long *cnt) {
  g3_level L;
  L.ndirty = -1;
  unsigned char pend[G3_MAXK];
  for (int j = 0; j < G3_MAXK; j++) pend[j] = G3_NOLET;
  g3_begin_holes(&L, C, ground, D, pend);
  g3_meta_root(&root->m, D);
  cnt[0] = g3_count(&root->m, D);
  cnt[1] = (unsigned long long)g3_snap_save(&L, &root->s);
}

G3_FN void leaf_out(unsigned long long *cnt, g3_leafout *outs, int kind, unsigned long long n, const g3_meta *m) {
  unsigned long long i = atomicAdd(cnt + 7, 1ULL);
  outs[i].n = n; outs[i].kind = kind; outs[i].pad = 0; outs[i].m = *m;
}

// Node i: parents[par[i]] with hole[i] given let[i] (the root: hole 255). As the twin's tree_node.
extern "C" __global__ void tree_run(const g3_case *C, const unsigned short *ground, const g3_draw *D, const g3_rec *parents,
                                    g3_rec *recs, const int *par, const unsigned char *hole, const unsigned char *let, int n, int hash,
                                    g3_res *res, unsigned long long *cnt, unsigned long long *hist, g3_leafout *outs) {
  g3_level L;
  L.ndirty = -1;
  for (int i = blockIdx.x * blockDim.x + threadIdx.x; i < n; i += gridDim.x * blockDim.x) {
    res[i].kind = -1;
    const g3_rec *P = &parents[par[i]];
    g3_meta m = P->m;
    int h = hole[i] == G3_NOLET ? -1 : hole[i];
    if (h >= 0) g3_assign(&m, D, h, let[i]);
    unsigned long long nn = g3_count(&m, D);
    g3_snap_load(&L, &P->s, ground);
    if (h >= 0) g3_place_letter(&L, C, D, h, let[i]);
    int row = -1, hl = -1, fr = 0, f0 = L.frame;
    int r = g3_node_run(&L, C, D, -1, &row, &hl, &fr);
    atomicAdd(cnt + 0, 1ULL);
    atomicAdd(cnt + 3, (unsigned long long)(L.frame - f0));
    atomicAdd(cnt + (r == G3_BRANCH ? 2 : 1), 1ULL);
    if (r == G3_FAIL) {
      atomicAdd(hist + row, nn); atomicAdd(cnt + 4, nn);
      if (hash) atomicAdd(cnt + 6, g3_leaf_hash(&m, D, (unsigned long long)row));
      continue;
    }
    if (r == G3_PASS) {
      atomicAdd(cnt + 4, nn);
      if (hash) atomicAdd(cnt + 6, g3_leaf_hash(&m, D, G3_VPASS));
      if (nn) leaf_out(cnt, outs, G3_PASS, nn, &m);
      continue;
    }
    if (r == G3_FLAGGED) { atomicAdd(cnt + 5, nn); if (nn) leaf_out(cnt, outs, G3_FLAGGED, nn, &m); continue; }
    if (hl < 0 || m.let[hl] != G3_NOLET) { atomicExch(cnt + 8, 1ULL); continue; }
    g3_snap_load(&L, &P->s, ground);
    if (h >= 0) g3_place_letter(&L, C, D, h, let[i]);
    int r2 = g3_node_run(&L, C, D, fr, &row, &hl, &fr);
    if (r2 != G3_STOPPED || L.flags) { atomicExch(cnt + 8, 2ULL); continue; }
    atomicAdd(cnt + 3, (unsigned long long)fr);
    if (!g3_snap_save(&L, &recs[i].s)) { atomicAdd(cnt + 5, nn); if (nn) leaf_out(cnt, outs, G3_FLAGGED, nn, &m); continue; }
    recs[i].m = m;
    res[i].kind = G3_BRANCH;
    res[i].hole = hl;
    for (int w = 0; w < G3_DW; w++) res[i].dom[w] = m.dom[hl][w];
  }
}

// The twin's meta mode: test t on draw t mod ndraw.
extern "C" __global__ void meta(const g3_case *C, const unsigned short *ground, const g3_draw *D, int ndraw, long long n,
                                unsigned long long seed, g3_mres *out) {
  g3_level L;
  L.ndirty = -1;
  for (long long t = (long long)blockIdx.x * blockDim.x + threadIdx.x; t < n; t += (long long)gridDim.x * blockDim.x)
    g3_meta_test(&L, C, ground, &D[t % ndraw], g3_mix(seed ^ (unsigned long long)t * G3_GOLDEN), &out[t]);
}
'''

RES = np.dtype([('kind', '<i4'), ('hole', '<i4'), ('dom', '<u4', DW)])
LEAF = np.dtype([('n', '<u8'), ('kind', '<i4'), ('pad', '<i4'), ('let', 'u1', MAXK), ('path', 'u1', MAXK), ('depth', '<i4'),
                 ('dom', '<u4', (MAXK, DW))], align=True)
MRES = np.dtype([('hash', '<u8'), ('outcome', '<i2'), ('flags', '<u2'), ('frames', '<i2'), ('diffs', '<u2')])


def build(case, dims, ground, block, blocks_per_sm):
    """The module, the case and ground on the device, and the launch shape."""
    head = g3case.source(dims, 'local', [f'G3_MAXK {MAXK}', 'G3_TREE 1'])
    src = head + KERNEL.replace('#include "g3_tree.h"', open(os.path.join(HERE, 'g3_tree.h')).read())
    t0 = time.perf_counter()
    mod = cp.RawModule(code=src, options=('-std=c++14',))
    mod.compile()
    dt = time.perf_counter() - t0
    d_sz = cp.zeros(5, cp.int32)
    mod.get_function('sizes')((1,), (1,), (d_sz,))
    sz = [int(x) for x in d_sz.get()]
    if sz[1] != RES.itemsize or sz[2] != LEAF.itemsize or sz[3] != g3support.draw_dtype().itemsize or sz[4] != MRES.itemsize:
        raise SystemExit(f'g3_tree_gpu: struct sizes {sz} differ from the host dtypes')
    stack = max(mod.get_function(f).local_size_bytes for f in ('tree_root', 'tree_run', 'meta')) + 32768
    cp.cuda.runtime.deviceSetLimit(0, stack)
    if cp.cuda.runtime.deviceGetLimit(0) < stack: raise SystemExit('stack limit')
    d_case = cp.asarray(np.frombuffer(bytes(case), np.uint8))
    d_ground = cp.asarray(ground)
    d_level = cp.zeros(int(_level_size(mod)), cp.uint8)
    d_flag = cp.zeros(1, cp.int32)
    mod.get_function('reference')((1,), (1,), (d_case, d_ground, d_level, d_flag))
    cp.cuda.Device().synchronize()
    if int(d_flag.get()[0]): raise SystemExit('the original door is flagged on the GPU')
    props = cp.cuda.runtime.getDeviceProperties(0)
    grid = props['multiProcessorCount'] * blocks_per_sm
    print(f"g3_tree_gpu: {props['name'].decode()}, rec {sz[0]} B, launches of {grid} x {block}, "
          f"local {mod.get_function('tree_run').local_size_bytes} B, compile {dt:.1f} s", file=sys.stderr)
    return mod, d_case, d_ground, sz[0], grid


def _level_size(mod):
    d = cp.zeros(1, cp.int32)
    mod.get_function('level_size')((1,), (1,), (d,))
    return int(d.get()[0])


class Gpu:
    def __init__(self, a, case, dims, ground):
        for a_ in case.alpha[:case.nalpha]:
            if a_ == 0xFFFF: raise SystemExit('tree: a letter G3 has no code for would be covered unrun; refused')
        cells = list(case.cmd_cell[:case.ncmd])
        if len(set(cells)) != len(cells): raise SystemExit('tree: two build commands set one cell')
        self.a, self.case = a, case
        self.block = a.tree_block
        self.mod, self.d_case, self.d_ground, self.rec, self.grid = build(case, dims, ground, a.tree_block, a.blocks_per_sm)
        self.run_k = self.mod.get_function('tree_run')
        self.B = a.records
        self.k = a.k
        self.pools = [cp.zeros(self.B * self.rec, cp.uint8) for _ in range(a.k)]
        self.d_root = cp.zeros(self.rec, cp.uint8)
        self.d_res = cp.zeros(self.B, RES)
        self.d_outs = cp.zeros(self.B, LEAF)
        self.d_cnt = cp.zeros(9, cp.uint64)
        self.d_hist = cp.zeros(case.nrows + 1, cp.uint64)
        self.nrows = case.nrows

    def run(self, draws):
        return {d: self.walk(packed) for d, packed in draws}

    def walk(self, packed):
        a, B, A = self.a, self.B, self.case.nalpha
        d_draw = cp.asarray(np.frombuffer(packed, np.uint8))
        k = int(np.frombuffer(packed[:4], np.int32)[0])
        cnt = self.d_cnt
        cnt.fill(0)
        self.d_hist.fill(0)
        self.mod.get_function('tree_root')((1,), (1,), (self.d_case, self.d_ground, d_draw, self.d_root, cnt))
        root_n, fits = (int(x) for x in cnt[:2].get())
        if not fits: raise SystemExit('tree: the build alone has more cells than a snapshot holds (G3_SNAPC)')
        cnt.fill(0)
        r = DrawResult()
        r.filtered = A ** k - root_n
        r.complete = True
        leaves = []
        # waiting[d]: nodes with d letters given, as (parent slot, hole, letter) arrays from a cursor
        waiting = [None] * (k + 1)
        waiting[0] = [np.zeros(1, np.int32), np.full(1, NOLET, np.uint8), np.full(1, NOLET, np.uint8), 0]
        deadline = time.time() + a.draw_seconds if a.draw_seconds else None
        while True:
            d = max((i for i in range(k + 1) if waiting[i] is not None and waiting[i][3] < len(waiting[i][0])), default=None)
            if d is None: break
            if deadline and time.time() > deadline:
                r.complete = False
                break
            par, hole, let, cur = waiting[d]
            n = min(B, len(par) - cur)
            waiting[d][3] = cur + n
            parents = self.d_root if d == 0 else self.pools[d - 1]
            recs = self.pools[d] if d < k else self.d_root
            cnt[C_NOUT] = 0
            grid = min(self.grid, (n + self.block - 1) // self.block)
            self.run_k((grid,), (self.block,), (self.d_case, self.d_ground, d_draw, parents, recs, cp.asarray(par[cur:cur + n]),
                                                 cp.asarray(hole[cur:cur + n]), cp.asarray(let[cur:cur + n]), np.int32(n),
                                                 np.int32(1 if a.verdict_hash else 0), self.d_res, cnt, self.d_hist, self.d_outs))
            c = cnt.get()
            if c[C_ERR]: raise SystemExit(f'tree: kernel error {int(c[C_ERR])} (1: touched a cell that is not a pending hole; '
                                          '2: the rerun to the branching frame did not stop clean)')
            if c[C_NOUT]: leaves.append(self.d_outs[:int(c[C_NOUT])].get())
            res = self.d_res[:n].get()
            br = np.nonzero(res['kind'] == BRANCH)[0]
            if len(br):
                dom = res['dom'][br]
                m = ((dom[:, :, None] >> np.arange(32, dtype=np.uint32)) & 1).reshape(len(br), DW * 32)[:, :A].astype(bool)
                bi, li = np.nonzero(m)
                waiting[d + 1] = [br[bi].astype(np.int32), res['hole'][br][bi].astype(np.uint8), li.astype(np.uint8), 0]
        c = [int(x) for x in cnt.get()]
        r.nodes, r.leaves, r.branches, r.frames = c[C_NODES], c[C_LEAVES], c[C_BRANCHES], c[C_FRAMES]
        r.covered, r.flagged, r.vhash = c[C_COVERED], c[C_FLAGGED], c[C_VHASH]
        r.hist = [int(x) for x in self.d_hist.get()[:self.nrows]]
        out = np.concatenate(leaves) if leaves else np.zeros(0, LEAF)
        keys = [tuple(o['path'][:o['depth']]) for o in out]
        for i in sorted(range(len(out)), key=keys.__getitem__):
            o = out[i]
            letters = [-1 if x == NOLET else int(x) for x in o['let'][:k]]
            doms = [sum(int(w) << (32 * j) for j, w in enumerate(o['dom'][h])) if letters[h] < 0 else 0 for h in range(k)]
            r.out.append(Leaf('hit' if o['kind'] == PASS else 'flag', int(o['n']), letters, doms))
        return r


def meta_main(argv):
    """meta CASE.g3 DRAWS.bin N SEED OUT [--block B]: the twin's `meta` output, from the GPU."""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('case_g3'); ap.add_argument('draws'); ap.add_argument('n', type=int); ap.add_argument('seed', type=lambda s: int(s, 0))
    ap.add_argument('out'); ap.add_argument('--block', type=int, default=64); ap.add_argument('--blocks-per-sm', type=int, default=4)
    a = ap.parse_args(argv)
    case, dims, ground = g3case.load_case(a.case_g3)
    mod, d_case, d_ground, _, grid = build(case, dims, ground, a.block, a.blocks_per_sm)
    raw = open(a.draws, 'rb').read()
    dt = np.dtype([('d', '<i4'), ('s', g3support.draw_dtype())])
    draws = np.frombuffer(raw, dt)
    d_draws = cp.asarray(np.ascontiguousarray(draws['s']).view(np.uint8))
    d_out = cp.zeros(a.n, MRES)
    t0 = time.perf_counter()
    mod.get_function('meta')((grid,), (a.block,), (d_case, d_ground, d_draws, np.int32(len(draws)), np.int64(a.n), np.uint64(a.seed), d_out))
    res = d_out.get()
    dt = time.perf_counter() - t0
    res.tofile(a.out)
    touched = int((res['outcome'] == -3).sum())
    v = res['outcome'] != -3
    print(f"meta: {a.n} tests, {touched} touched a pending hole, {int(v.sum())} verdicts with pending holes, "
          f"{int(res['diffs'][v].sum())} completions differ ({int((res['diffs'][v] > 0).sum())} tests), {dt:.1f} s")


if __name__ == '__main__':
    if sys.argv[1:2] == ['meta']: meta_main(sys.argv[2:])
    else: raise SystemExit('usage: g3_tree_gpu.py meta CASE.g3 DRAWS.bin N SEED OUT')
