"""Support legality for the tree walk, per draw, as redsim's probe has it (probe --walk tree): every block
with a canSurvive survives where the build puts it, judged on the whole placed build. A draw's holes get a
domain each (the letters the fixed blocks allow, its own survival on them and theirs on it) and pair
constraints (the block in hole `dep` survives only on some letters of hole `sup`).

The case-level table says, for each build command and each state it may hold (its own; every letter, for a
slot), whether the block survives in the original build and which slot, if any, its survival reads, with
the letters of that slot it survives on. `load_table` reads it as redsim writes it; without one there is no
filtering (every letter legal).

Also the C struct g3_draw of g3_tree.h, packed for the twin and the kernel."""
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


class Table:
    """entry[(cmd, letter)] for slots and entry[(cmd, None)] for every command's own state:
    (survives in the original build, slot command its survival reads or None, letters of that slot it
    survives on as an int mask)."""
    def __init__(self, nalpha, entry):
        self.nalpha, self.entry = nalpha, entry


def load_table(path, nalpha):
    """Lines `own CMD OK READ MASK` and `letter CMD LETTER OK READ MASK` (READ -1: no slot; MASK hex)."""
    entry = {}
    for line in open(path):
        w = line.split()
        if not w or w[0].startswith('#'): continue
        if w[0] == 'own': entry[(int(w[1]), None)] = (w[2] == '1', None if w[3] == '-1' else int(w[3]), int(w[4], 16))
        elif w[0] == 'letter': entry[(int(w[1]), int(w[2]))] = (w[3] == '1', None if w[4] == '-1' else int(w[4]), int(w[5], 16))
        else: raise SystemExit(f'support table: {line.strip()}')
    return Table(nalpha, entry)


class Support:
    """A draw's constraints: unary[h] (int masks) and pairs [(dep, sup, ok rows per dep letter)]."""
    def __init__(self, table, cmd_of, nalpha):
        self.a, self.k = nalpha, len(cmd_of)
        full = (1 << nalpha) - 1
        self.unary = [full] * self.k
        self.pairs = {}
        if table is None: return
        hole = {c: h for h, c in enumerate(cmd_of)}
        for h, c in enumerate(cmd_of):
            for l in range(nalpha):
                ok, rd, row = table.entry[(c, l)]
                if rd in hole:
                    self.pairs.setdefault((h, hole[rd]), [full] * nalpha)[l] = row
                elif not ok:
                    self.unary[h] &= ~(1 << l)
        for (c, l), (ok, rd, row) in table.entry.items():
            if l is None and c not in hole and rd in hole:
                self.unary[hole[rd]] &= row
        self.pairs = {p: r for p, r in self.pairs.items() if any(x != full for x in r)}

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
