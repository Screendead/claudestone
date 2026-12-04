"""Support legality for the tree walk, per draw, as redsim's probe has it (probe --walk tree, the rule in
docs/research/door_compose.md): every block with a canSurvive survives where the build puts it, judged on
the whole placed build. A draw's holes get a domain each (the letters the fixed blocks allow: its own
survival on them and theirs on it) and pair constraints (the block in hole `dep` survives only on some
letters of hole `sup`). The constraints are redsim's own, read from `probe CASE --k K --draws D
--support-table`; without a table there is no filtering (every letter legal).

Also the C struct g3_draw of g3_tree.h, packed for the twin and the kernel."""
import json

import numpy as np

MAXK, MAXALPHA, MAXPAIR = 16, 96, 32
DW = (MAXALPHA + 31) // 32


def draw_dtype():
    return np.dtype([('k', '<i4'), ('nalpha', '<i4'), ('npair', '<i4'), ('cmd', '<i4', MAXK), ('cell', '<i4', MAXK),
                     ('unary', '<u4', (MAXK, DW)), ('dep', 'u1', MAXPAIR), ('sup', 'u1', MAXPAIR),
                     ('ok', '<u4', (MAXPAIR, MAXALPHA, DW)), ('okt', '<u4', (MAXPAIR, MAXALPHA, DW)),
                     ('cls', 'u1', (MAXK, MAXALPHA))])


def bits(mask):
    """An int bit mask as DW little-endian 32-bit words."""
    return [(mask >> (32 * w)) & 0xFFFFFFFF for w in range(DW)]


def load_table(path):
    """probe --support-table's lines: {(k, seed, draw): {'slots', 'unary', 'pairs'}}."""
    t = {}
    for line in open(path):
        if not line.strip(): continue
        r = json.loads(line)['support']
        t[(r['k'], r['seed'], r['draw'])] = r
    return t


class Support:
    """A draw's constraints: unary[h] (int masks) and pairs {(dep, sup): ok rows per dep letter}."""
    def __init__(self, table, cmd_of, nalpha, key=None, slots=None):
        self.a, self.k = nalpha, len(cmd_of)
        full = (1 << nalpha) - 1
        self.unary = [full] * self.k
        self.pairs = {}
        if table is None: return
        if key not in table: raise SystemExit(f'support table: no line for (k, seed, draw) {key}')
        r = table[key]
        if slots is not None and [list(x) for x in slots] != r['slots']: raise SystemExit(f'support table: draw {key} has other slots')
        self.unary = [int(u, 16) & full for u in r['unary']]
        for p in r['pairs']:
            if (p['dep'], p['sup']) in self.pairs: raise SystemExit('support table: a pair twice')
            self.pairs[(p['dep'], p['sup'])] = [int(x, 16) & full for x in p['ok']]

    def domain(self, letters, h):
        """Pending hole h's letters given the holes with letters (-1: pending)."""
        d = self.unary[h]
        for (dep, sup), rows in self.pairs.items():
            if dep == h and letters[sup] >= 0: d &= sum(1 << l for l in range(self.a) if rows[l] >> letters[sup] & 1)
            if sup == h and letters[dep] >= 0: d &= rows[letters[dep]]
        return d

    def legal(self, letters):
        return all(self.unary[h] >> l & 1 for h, l in enumerate(letters)) and \
            all(rows[letters[d]] >> letters[s] & 1 for (d, s), rows in self.pairs.items())

    def legal_mask(self, L):
        """L: (n, k) array of letters; a bool array, which rows are legal."""
        ok = np.ones(len(L), bool)
        for h in range(self.k):
            u = np.array([self.unary[h] >> l & 1 for l in range(self.a)], bool)
            ok &= u[L[:, h]]
        for (d, s), rows in self.pairs.items():
            m = np.array([[rows[x] >> y & 1 for y in range(self.a)] for x in range(self.a)], bool)
            ok &= m[L[:, d], L[:, s]]
        return ok

    def pack(self, case_g3, cmd_of):
        """The g3_draw struct: holes, domains, pairs and each hole's classes of alike letters."""
        if len(self.pairs) > MAXPAIR: raise SystemExit(f'support: {len(self.pairs)} pairs, G3_MAXPAIR {MAXPAIR}')
        r = np.zeros(1, draw_dtype())
        r['k'], r['nalpha'], r['npair'] = self.k, self.a, len(self.pairs)
        r['cmd'][0, :self.k] = cmd_of
        r['cell'][0, :self.k] = [case_g3.cmd_cell[c] for c in cmd_of]
        for h in range(self.k): r['unary'][0, h] = bits(self.unary[h])
        rows_of = [[] for _ in range(self.k)]
        for p, ((d, s), rows) in enumerate(sorted(self.pairs.items())):
            r['dep'][0, p], r['sup'][0, p] = d, s
            cols = [sum((rows[x] >> y & 1) << x for x in range(self.a)) for y in range(self.a)]
            for x in range(self.a): r['ok'][0, p, x] = bits(rows[x])
            for y in range(self.a): r['okt'][0, p, y] = bits(cols[y])
            rows_of[d].append(rows)
            rows_of[s].append(cols)
        for h in range(self.k):
            sig = {}
            for l in range(self.a):
                r['cls'][0, h, l] = sig.setdefault(tuple(rows[l] for rows in rows_of[h]), len(sig))
        return r.tobytes()
