"""Gates of the tree walk (g3_tree.h, g3_tree_search.py).

  python3 g3_tree_gate.py draws CASE.txt CASE.g3 --k K --draws N [--seed S] [--support T] OUT
      the draws' g3_draw structs, as g3_twin tree/meta and the kernel read them
  python3 g3_tree_gate.py affine CASE.txt --k K --draws N --outcomes DIR [--support T] > AFFINE.jsonl
      per draw, from the affine walk's verdict of every candidate (g3_search.py --outcomes): the legal
      candidates' hits, fail histogram and verdict hash, the filtered count and every legal hit
  python3 g3_tree_gate.py redsim G3TREE.jsonl REDSIMTREE.jsonl
      G3's tree lines against redsim's (probe --walk tree), draw by draw: every field but simulated (G3
      reruns a node to its branching frame where redsim snapshots every step), seconds and G3's own
      (nodes, backend, to_redsim), and the draw's fewer lines in order
  python3 g3_tree_gate.py compare CASE.txt TREE.jsonl AFFINE.jsonl [--support T]
      the tree walk against the affine walk, draw by draw: covered + filtered = space, the filtered count,
      hits, fail histogram and verdict hash equal, and the tree's hit patterns, expanded to their legal
      completions, the affine walk's legal hits exactly (the tree line needs --keep-hits past its patterns)
"""
import argparse
import json
import os
import struct
import sys

import numpy as np
import g3case
import g3support
from g3draw import Draw, ProbeCase
from g3_tree_search import VPASS, VREFUSED, completions

M64 = np.uint64((1 << 64) - 1)


def np_mix(z):
    z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return z ^ (z >> np.uint64(31))


def np_vhash(idx, code):
    with np.errstate(over='ignore'):
        return np_mix((idx ^ (code * np.uint64(0xD6E8FEB86659FD93))) + np.uint64(0x9E3779B97F4A7C15))


def cmd_draws(a):
    pc = ProbeCase(a.case_txt)
    case, _, _ = g3case.load_case(a.case_g3)
    table = g3support.load_table(a.support) if a.support else None
    with open(a.out, 'wb') as f:
        for d in range(a.first, a.first + a.draws):
            dr = Draw(pc, a.k, d, a.seed)
            f.write(struct.pack('<i', d) + g3support.Support(table, dr.cmd_of, len(pc.alpha), (a.k, a.seed, d), [pc.cmds[i][0] for i in dr.cmd_of]).pack(case, dr.cmd_of))


def cmd_affine(a):
    pc = ProbeCase(a.case_txt)
    A = len(pc.alpha)
    table = g3support.load_table(a.support) if a.support else None
    for d in range(a.first, a.first + a.draws):
        dr = Draw(pc, a.k, d, a.seed)
        sup = g3support.Support(table, dr.cmd_of, A, (a.k, a.seed, d), [pc.cmds[i][0] for i in dr.cmd_of])
        out = np.fromfile(os.path.join(a.outcomes, f'{a.k}_{d}.bin'), np.int16)
        if len(out) != dr.space: raise SystemExit(f'draw {d}: {len(out)} outcomes, space {dr.space}')
        if dr.space >= 1 << 31: raise SystemExit('affine: exhaustive draws below 2^31 candidates only')
        idx = (np.arange(dr.space, dtype=np.uint64) * np.uint64(dr.mul) + np.uint64(dr.add)) % np.uint64(dr.space)
        L = np.empty((dr.space, a.k), np.uint8)
        for j in range(a.k): L[:, j] = (idx // np.uint64(A ** j)) % np.uint64(A)
        legal = sup.legal_mask(L)
        if (out[legal] == -2).any(): raise SystemExit(f'draw {d}: the affine outcomes hold flagged candidates; resolve them first')
        code = np.where(out == -1, np.uint64(VPASS), np.where(out == -3, np.uint64(VREFUSED), out.astype(np.int64).clip(0).astype(np.uint64)))
        vh = int(np_vhash(idx[legal], code[legal]).sum(dtype=np.uint64))
        hist = np.bincount(out[legal & (out >= 0)].astype(np.int64), minlength=a.nrows + 1)
        hit_idx = sorted(int(x) for x in idx[legal & (out == -1)])
        print(json.dumps({'draw': d, 'space': dr.space, 'filtered': int((~legal).sum()), 'hits': len(hit_idx), 'refused': int((legal & (out == -3)).sum()),
                          'fail_tick': hist.tolist(), 'verdict_hash': vh, 'hit_idx': hit_idx}, separators=(',', ':')), flush=True)


def cmd_compare(a):
    pc = ProbeCase(a.case_txt)
    A = len(pc.alpha)
    table = g3support.load_table(a.support) if a.support else None
    tree = {r['draw']: r for r in (json.loads(x) for x in open(a.tree)) if 'walk' in r}
    aff = {r['draw']: r for r in (json.loads(x) for x in open(a.affine))}
    bad = []
    hits = hitpat = 0
    for d, r in sorted(tree.items()):
        f = aff.get(d)
        why = []
        if f is None: why.append('no affine line')
        else:
            if r['covered'] + r['filtered'] + r['refused'] != r['space']: why.append('covered + filtered + refused != space')
            for key in ('space', 'filtered', 'hits', 'refused', 'verdict_hash'):
                if r.get(key) != f[key]: why.append(f'{key} {r.get(key)} != {f[key]}')
            if r['fail_tick'][:len(f['fail_tick'])] != f['fail_tick'][:len(r['fail_tick'])] or any(r['fail_tick'][len(f['fail_tick']):]) or any(f['fail_tick'][len(r['fail_tick']):]):
                why.append('fail_tick')
            if r['hit_patterns'] > len(r['hit_list']): why.append('hit_list cut: rerun with a larger --keep-hits')
            else:
                dr = Draw(pc, r['k'], d, r['seed'])
                sup = g3support.Support(table, dr.cmd_of, A, (r['k'], r['seed'], d), [pc.cmds[i][0] for i in dr.cmd_of])
                got = []
                for letters, n in zip(r['hit_list'], r['hit_counts']):
                    doms = [sup.domain(letters, h) if l < 0 else 0 for h, l in enumerate(letters)]
                    full = completions(sup, letters, doms)
                    if len(full) != n: why.append(f'pattern {letters}: {len(full)} completions, count {n}')
                    for c in full:
                        got.append(sum(x * A ** j for j, x in enumerate(c)))
                if sorted(got) != f['hit_idx']: why.append(f'hit set: {len(got)} against {len(f["hit_idx"])}')
                hits += len(got)
                hitpat += len(r['hit_list'])
        if why: bad.append((d, why))
    print(f'{len(tree)} draws, {sum(r["space"] for r in tree.values())} candidates, {sum(r["filtered"] for r in tree.values())} filtered, '
          f'{hits} hits from {hitpat} patterns; {len(bad)} draws differ' + (f': {bad[:3]}' if bad else ''))
    sys.exit(1 if bad else 0)


def cmd_redsim(a):
    def read(path):
        lines, fewer, cur = {}, {}, []
        for x in open(path):
            r = json.loads(x)
            if 'fewer' in r: cur.append(r['fewer'])
            elif 'walk' in r:
                lines[r['draw']] = {k: v for k, v in r.items() if k not in ('simulated', 'seconds', 'nodes', 'backend', 'to_redsim')}
                fewer[r['draw']] = cur
                cur = []
        return lines, fewer
    g, gf = read(a.g3)
    r, rf = read(a.redsim)
    bad = []
    for d in sorted(set(g) | set(r)):
        if d not in g or d not in r: bad.append((d, 'missing'))
        elif g[d] != r[d]: bad.append((d, [k for k in set(g[d]) | set(r[d]) if g[d].get(k) != r[d].get(k)]))
        elif gf[d] != rf[d]: bad.append((d, 'fewer'))
    print(f'{len(g)} draws against redsim\'s {len(r)}: {sum(x["leaves"] for x in g.values())} leaves, '
          f'{sum(x["covered"] for x in g.values())} covered, {sum(x["filtered"] for x in g.values())} filtered, '
          f'{sum(x["hits"] for x in g.values())} hits; {len(bad)} draws differ' + (f': {bad[:5]}' if bad else ''))
    sys.exit(1 if bad else 0)


ap = argparse.ArgumentParser()
sub = ap.add_subparsers(dest='cmd', required=True)
p = sub.add_parser('draws')
p.add_argument('case_txt'); p.add_argument('case_g3'); p.add_argument('out')
p.add_argument('--k', type=int, required=True); p.add_argument('--draws', type=int, required=True)
p.add_argument('--first', type=int, default=0); p.add_argument('--seed', type=int, default=1); p.add_argument('--support')
p = sub.add_parser('affine')
p.add_argument('case_txt'); p.add_argument('--k', type=int, required=True); p.add_argument('--draws', type=int, required=True)
p.add_argument('--first', type=int, default=0); p.add_argument('--seed', type=int, default=1); p.add_argument('--support')
p.add_argument('--outcomes', required=True); p.add_argument('--nrows', type=int, default=160)
p = sub.add_parser('redsim')
p.add_argument('g3'); p.add_argument('redsim')
p = sub.add_parser('compare')
p.add_argument('case_txt'); p.add_argument('tree'); p.add_argument('affine'); p.add_argument('--support')
a = ap.parse_args()
{'draws': cmd_draws, 'affine': cmd_affine, 'compare': cmd_compare, 'redsim': cmd_redsim}[a.cmd](a)
