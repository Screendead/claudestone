"""g3_search.py --walk tree: the exact pruned tree walk over each draw's holes (g3_tree.h), on the GPU or
on the CPU twin, with redsim's semantics and line (probe --walk tree).

A draw's holes start pending. A node runs until a verdict, a flag or its first access to a pending hole,
where it branches: one child per letter of that hole still legal, each resuming from the start of the
frame of that access. A verdict with holes still pending stands for all their legal completions (support
legality: g3support.py), counted exactly. A flagged leaf's legal completions go to redsim's
`probe --positions`, as the affine walk's flagged candidates do, up to --max-expand per leaf (beyond it the
draw stops with an error: nothing is dropped or guessed).

Per draw: {"fewer": ...} lines for the listed hit patterns (--keep-hits) whose completion with the most air
removes a block,
then the draw's line: redsim's tree line (walk, k, draw, seed, alphabet, slots, original, space,
support, complete, covered, filtered, hits, refused, hit_patterns, hit_list, hit_counts, fail_tick,
simulated, leaves, branches, fewer_skipped, seconds, verdict_hash with --verdict-hash), plus nodes and
to_redsim; a stopped draw has complete false and its resume point, a resumed one `resumed`; with
--unresolved, `unresolved` counts flagged builds left undecided. `simulated` counts G3 frames run (an input
setblock is a frame of its own), reruns to a branching frame included; redsim counts steps."""
import json
import os
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np
import g3case
import g3support
from g3draw import Draw, ProbeCase

VPASS, VREFUSED = 1 << 32, 2 << 32
M64 = (1 << 64) - 1


def mix(z):
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M64
    return z ^ (z >> 31)


def vhash(idx, code):
    return mix(((idx ^ (code * 0xD6E8FEB86659FD93)) + 0x9E3779B97F4A7C15) & M64)


class Leaf:
    __slots__ = ('kind', 'count', 'letters', 'doms')

    def __init__(self, kind, count, letters, doms):
        self.kind, self.count, self.letters, self.doms = kind, count, letters, doms


class DrawResult:
    """A backend's walk of one draw: counters, the fail histogram and the hit and flagged leaves in the
    walk's canonical order."""
    def __init__(self):
        self.nodes = self.leaves = self.branches = self.frames = self.covered = self.filtered = self.flagged = self.vhash = 0
        self.hist = []
        self.out = []
        self.complete = True
        self.resume = None
        self.extra_hits = self.extra_patterns = 0


def parse_twin(text, a):
    res, cur = {}, None
    words_per_dom = g3support.DW
    for line in text.splitlines():
        w = line.split()
        if w[0] == 'draw':
            cur = DrawResult()
            kv = dict(zip(w[2::2], (int(x) for x in w[3::2])))
            for f in ('nodes', 'leaves', 'branches', 'frames', 'covered', 'filtered', 'flagged', 'vhash'): setattr(cur, f, kv[f])
            res[int(w[1])] = cur
        elif w[0] == 'hist': cur.hist = [int(x) for x in w[1:]]
        elif w[0] in ('hit', 'flag'):
            n = int(w[1])
            rest = w[2:]
            k = len(rest) // (1 + words_per_dom)
            letters = [int(x) for x in rest[:k]]
            doms = []
            for j in range(k):
                ws = rest[k + j * words_per_dom:k + (j + 1) * words_per_dom]
                doms.append(sum(int(x, 16) << (32 * i) for i, x in enumerate(ws)))
            cur.out.append(Leaf(w[0], n, letters, doms))
        elif w[0] == 'end': cur = None
        else: raise SystemExit(f'twin: {line}')
    return res


class Redsim:
    """probe --positions, started on the first flagged leaf."""
    def __init__(self, a):
        self.a, self.p = a, None

    def ask(self, draw, positions):
        if not positions: return []
        if self.p is None:
            argv = [self.a.probe, self.a.case_txt, '--k', str(self.a.k), '--seed', str(self.a.seed), '--positions', '--threads', str(self.a.threads)]
            self.p = subprocess.Popen(argv + (['--every'] if self.a.every else []), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.p.stdin.write(''.join(f'{draw} {p}\n' for p in positions) + '\n')
        self.p.stdin.flush()
        res = []
        for _ in positions:
            line = self.p.stdout.readline()
            if not line: raise SystemExit('probe --positions ended early')
            res.append(line.split()[2])
        return res


def completions(sup, letters, doms):
    """The legal completions of a leaf's pending holes, hole 0 outermost (redsim's Support::each)."""
    k = len(letters)
    cur = list(letters)
    out = []

    def go(h):
        if h == k:
            if sup.legal(cur): out.append(list(cur))
            return
        if letters[h] >= 0: return go(h + 1)
        for l in range(sup.a):
            if doms[h] >> l & 1:
                cur[h] = l
                go(h + 1)
        cur[h] = -1
    go(0)
    return out


def most_air(sup, letters, doms, air, original):
    full = []
    for h, l in enumerate(letters):
        if l >= 0: full.append(l)
        elif air >= 0 and doms[h] >> air & 1: full.append(air)
        elif doms[h] >> original[h] & 1: full.append(original[h])
        else:
            c = [x for x in range(sup.a) if doms[h] >> x & 1]
            if not c: return None
            full.append(c[0])
    return full if sup.legal(full) else None


class Twin:
    def __init__(self, a, case_g3):
        self.a, self.case_g3 = a, case_g3

    def run(self, draws):
        """draws: [(draw, packed g3_draw)] -> {draw: DrawResult}"""
        with tempfile.NamedTemporaryFile('wb', suffix='.bin', delete=False) as f:
            for d, packed in draws: f.write(struct.pack('<i', d) + packed)
            path = f.name
        try:
            argv = [self.a.twin, 'tree', self.a.case_g3, path, str(self.a.twin_threads)] + (['hash'] if self.a.verdict_hash else [])
            text = subprocess.run(argv, check=True, stdout=subprocess.PIPE, text=True).stdout
        finally:
            os.unlink(path)
        return parse_twin(text, self.a)


def main(a, out):
    pc = ProbeCase(a.case_txt)
    case, dims, ground = g3case.load_case(a.case_g3)
    if case.nalpha != len(pc.alpha) or case.ncmd != len(pc.cmds):
        raise SystemExit(f'{a.case_g3} is not compiled from {a.case_txt}')
    A = len(pc.alpha)
    if A ** a.k >= 1 << 64: raise SystemExit(f'tree walk: |alphabet|^k = {A}^{a.k} is past 64 bits')
    if a.budget is not None: raise SystemExit('the tree walk takes no --budget: a draw is one unit')
    table = g3support.load_table(a.support) if a.support else None
    if a.backend == 'twin': backend = Twin(a, a.case_g3)
    else:
        import g3_tree_gpu
        backend = g3_tree_gpu.Gpu(a, case, dims, ground)
    redsim = Redsim(a)
    nrows = case.nrows
    t_all = time.perf_counter()
    total_cov = 0
    if a.backend == 'twin' and (a.resume or a.cap_nodes or a.draw_seconds or a.split_depth): raise SystemExit('stops and resumes are the GPU backend\'s')
    draws = list(range(a.first, a.first + a.draws))
    batch = a.twin_batch if a.backend == 'twin' else 1
    for i in range(0, len(draws), batch):
        if a.seconds and time.time() - a.t_start > a.seconds: break
        group = draws[i:i + batch]
        started = time.time()
        meta = {}
        packed = []
        for d in group:
            dr = Draw(pc, a.k, d, a.seed, a.every)
            sup = g3support.Support(table, dr.cmd_of, A, (a.k, a.seed, d), [pc.cmds[i][0] for i in dr.cmd_of])
            meta[d] = (dr, sup)
            packed.append((d, sup.pack(case, dr.cmd_of)))
        results = backend.run(packed)
        for d in group:
            dr, sup = meta[d]
            r = results[d]
            total_cov += r.covered
            line = finish(a, pc, dr, sup, r, redsim, nrows, out, started)
            print(line, file=out, flush=True)
    dt = time.perf_counter() - t_all
    print(f'g3_search tree ({a.backend}): {total_cov} covered (filtered not counted) in {dt:.1f} s, {total_cov / max(dt, 1e-9):.4g}/s', file=sys.stderr)


def finish(a, pc, dr, sup, r, redsim, nrows, out, started):
    """Resolves a draw's flagged leaves on redsim and formats its lines."""
    A = len(pc.alpha)
    hist = list(r.hist) + [0] * (nrows + 1 - len(r.hist))
    hits, refused, to_redsim, unresolved = r.extra_hits, 0, 0, 0
    vh = r.vhash
    hit_list = []
    covered = r.covered
    for leaf in r.out:
        if leaf.doms is None:
            leaf.doms = [sup.domain(leaf.letters, h) if l < 0 else 0 for h, l in enumerate(leaf.letters)]
        if leaf.kind == 'hit':
            hits += leaf.count
            hit_list.append(leaf)
            continue
        if a.unresolved:
            unresolved += leaf.count
            continue
        full = completions(sup, leaf.letters, leaf.doms)
        if len(full) != leaf.count: raise SystemExit(f'draw {dr.draw}: a flagged leaf counts {leaf.count}, enumerates {len(full)}')
        if len(full) > a.max_expand: raise SystemExit(f'a flagged leaf with {len(full)} legal completions, past --max-expand {a.max_expand}: '
                                                      'redsim has no tree mode here to take it; nothing dropped, the draw stops')
        pos = [dr.position(c) for c in full]
        to_redsim += len(pos)
        for c, ans in zip(full, redsim.ask(dr.draw, pos)):
            idx = 0
            for x in reversed(c): idx = idx * A + x
            if ans == 'works':
                hits += 1
                covered += 1
                hit_list.append(Leaf('hit', 1, c, [0] * len(c)))
                if a.verdict_hash: vh = (vh + vhash(idx, VPASS)) & M64
            elif ans == 'refused':
                refused += 1
                if a.verdict_hash: vh = (vh + vhash(idx, VREFUSED)) & M64
            else:
                hist[int(ans)] += 1
                covered += 1
                if a.verdict_hash: vh = (vh + vhash(idx, int(ans))) & M64
    fewer, skipped = [], 0
    original = [pc.alpha.index(pc.cmds[i][1]) for i in dr.cmd_of]
    for h in hit_list[:a.keep_hits]:
        full = most_air(sup, h.letters, h.doms, pc.air, original)
        if full is None:
            skipped += 1
            continue
        removed = sum(1 for x in full if x == pc.air)
        if not removed: continue
        cells = [[*pc.cmds[ci][0], pc.alpha[x]] for ci, x, o in zip(dr.cmd_of, full, original) if x != o]
        fewer.append({'fewer': {'k': a.k, 'seed': a.seed, 'draw': dr.draw, 'pos': dr.position(full), 'removed': removed, 'cells': cells,
                                'walk': 'tree'}})
    for f in fewer: print(json.dumps(f, separators=(',', ':')), file=out)
    rec = {'walk': 'tree', 'k': a.k, 'draw': dr.draw, 'seed': a.seed, 'alphabet': A,
           'slots': [list(pc.cmds[i][0]) for i in dr.cmd_of], 'original': original, 'space': dr.space,
           'support': a.support is not None, 'complete': r.complete, 'covered': covered, 'filtered': r.filtered, 'hits': hits,
           'refused': refused, 'hit_patterns': len(hit_list) + r.extra_patterns,
           'hit_list': [h.letters for h in hit_list[:a.keep_hits]], 'hit_counts': [h.count for h in hit_list[:a.keep_hits]],
           'fail_tick': hist, 'simulated': r.frames, 'leaves': r.leaves, 'branches': r.branches, 'fewer_skipped': skipped}
    if not a.no_seconds: rec['seconds'] = round(time.time() - started, 3)
    if a.verdict_hash: rec['verdict_hash'] = vh
    if unresolved:
        rec['complete'] = False
        rec['unresolved'] = unresolved
    if not r.complete: rec['stopped'] = True
    if r.resume is not None: rec['resume'] = r.resume
    if a.resume: rec['resumed'] = [int(x) for x in a.resume.split(',')]
    rec.update({'nodes': r.nodes, 'to_redsim': to_redsim})
    if rec['complete'] and not a.resume and covered + r.filtered + refused != dr.space:
        raise SystemExit(f'draw {dr.draw}: covered {covered} + filtered {r.filtered} + refused {refused} is not the space {dr.space}')
    return json.dumps(rec, separators=(',', ':'))

