"""The plane machine: the game's tick, restricted to one plane of cells and a small alphabet,
as a boolean circuit (docs/research/door_synthesis.md).

A tick is resolved in the order the game resolves it: scheduled ticks one at a time in their
queue order, then block events one at a time in queue order (events queued by an event run
later in the same tick), then moving blocks landing one at a time in the order they were
made. Each of those is a slot: one action and the neighbour and shape updates it sends, in
the game's depth-first order. Everything queued carries a key (phase, slot, place in the
action's update sequence), and the next action is the pending one with the least key.

`step` maps the state at the end of a tick to the state at the end of the next, plus named
`forbid` literals: a run with one true is refused, never guessed. With bools for the design
the step is evaluated; with variables it emits CNF.
"""

from .circuit import And, Ite, MoreThanOne, Not, Or, Xor, bv, bv_inc, bv_pick, select_min

VEC = ((-1, 0), (1, 0), (0, -1), (0, 1))
DN = "WEDU"
FACING = {"W": "west", "E": "east", "D": "down", "U": "up"}
D_, U_ = 2, 3

SOLIDS = ("ST", "QZ")
OBS = tuple("O" + d for d in DN)
PIST = tuple(f"P{d}{s}" for s in "01" for d in DN)
HEADS = tuple(f"H{d}{s}" for s in "01" for d in DN)
REPS = tuple(f"R{d}{n}" for d in DN for n in "1234")  # facing (its input side), delay
CMPS = tuple("C" + d for d in DN)  # comparators in compare mode, every signal 0 or 15
DIODES = REPS + CMPS
KINDS = ("AIR",) + SOLIDS + ("OB", "RB", "NB", "TD") + OBS + ("OS",) + PIST + DIODES + HEADS + ("MV",)
DESIGN_KINDS = ("AIR",) + SOLIDS + ("OB", "RB", "NB", "TD") + OBS + ("OS",) + PIST + tuple(k for k in DIODES if k[1] in "WE")
STURDY = SOLIDS + ("OB", "RB", "NB", "OS") + OBS  # what a repeater stands on (a retracted piston too)
MOVABLE = SOLIDS + ("RB",) + OBS + PIST
PAY = MOVABLE + ("HD0", "HD1")
INS = ("iH", "iD", "iB")
BASEDRUM = SOLIDS + ("OB",) + OBS + ("OS",)

# A key, least significant first: place in the action (c2, direction, distance along a pushed
# line, stage), slot, phase.
C2, DIRB, SUBB, DISTB, STAGEB, SLOTB, PHASEB, DLYB, PRIOB = 4, 2, 2, 4, 3, 4, 3, 2, 2
CB = C2 + DIRB + SUBB + DISTB + STAGEB
SHAPES = 2  # sub: where one cell's removal updates and its shape updates share a stage, shapes come last
KB = CB + SLOTB + PHASEB + DLYB + PRIOB
DC = tuple(f"dc{i}" for i in range(4))
NORMAL = 3  # a tick's priority field: 0 extremely high, 1 very high, 2 high, 3 normal
MKB = DISTB + SLOTB
TK0 = tuple(f"t0_{i}" for i in range(KB))
TK = tuple(f"t_{i}" for i in range(KB))
EK = tuple(f"e_{i}" for i in range(KB))
MK = tuple(f"mk{i}" for i in range(MKB))
# Phases of a scheduled tick's key (ticks due together were scheduled two ticks before) and of an event's.
T_FX, T_S, T_E, T_B, T_I = 0, 1, 2, 3, 4
E_B, E_I, E_FX, E_S, E_E = 0, 1, 2, 3, 4


def opp(d):
    return d ^ 1


def nb(p, d, n=1):
    return (p[0] + VEC[d][0] * n, p[1] + VEC[d][1] * n)


def code(stage, dirn=0, c2=0, dist=None, sub=0):
    return bv(c2, C2) + bv(dirn, DIRB) + bv(sub, SUBB) + (dist or bv(0, DISTB)) + bv(stage, STAGEB)


def with_c2(bits, c2):
    return bv(c2, C2) + bits[C2:]


def key(codebits, slot, phase, dly=None, prio=None):
    """An event's key, or a scheduled tick's: among ticks due together the higher priority
    runs first, then the one scheduled earlier (the longer delay), then phase, slot and place."""
    return codebits + bv(slot, SLOTB) + bv(phase, PHASEB) + (dly or bv(3, DLYB)) + (prio or bv(NORMAL, PRIOB))


class Lay:
    """Derived predicates of one layout."""

    def __init__(self, cells, flat=False):
        self.c = cells
        self.flat = flat
        self.memo = {}

    def b(self, p, name):
        c = self.c.get(p)
        if c is None:
            return name == "AIR"
        return c.get(name, False)

    def _m(self, k, f):
        r = self.memo.get(k)
        if r is None:
            r = self.memo[k] = f()
        return r

    def any(self, p, kinds):
        return Or(*[self.b(p, k) for k in kinds])

    def cond(self, p):
        return self._m(("c", p), lambda: self.any(p, ("ST", "QZ", "OB", "NB")))

    def pushable(self, p):
        return self._m(("pu", p), lambda: Or(self.any(p, SOLIDS + ("RB",) + OBS), And(Not(self.b(p, "ext")), self.any(p, PIST))))

    def exotic(self, p):
        return self._m(("ex", p), lambda: self.any(p, ("NB", "TD", "OS") + DIODES))

    def rep(self, p, f):
        return self._m(("r", p, f), lambda: Or(*[self.b(p, f"R{DN[f]}{n}") for n in "1234"]))

    def diode(self, p, f):
        return Or(self.rep(p, f), self.b(p, "C" + DN[f]))

    def emit(self, p, d):
        """The observer, repeater or comparator at p puts out power towards p+d."""
        return And(Or(self.b(p, "O" + DN[opp(d)]), self.diode(p, opp(d))), self.b(p, "on"))

    def strong(self, p):
        def f():
            c = self.cond(p)
            if c is False:
                return False
            return And(c, Or(*[self.emit(nb(p, d), opp(d)) for d in range(4)]))
        return self._m(("s", p), f)

    def sig(self, p, d):
        n = nb(p, d)
        return self._m(("g", p, d), lambda: Or(self.emit(n, opp(d)), self.strong(n), self.b(n, "RB")))

    def nsig(self, p):
        return self._m(("n", p), lambda: Or(*[self.sig(p, d) for d in range(4)]))

    def pw(self, p, f):
        def g():
            here = Or(self.b(p, "qc"), *[self.sig(p, d) for d in range(4) if d != f])
            if self.flat:
                return here
            up = nb(p, U_)
            return Or(here, *[self.sig(up, d) for d in (0, 1, U_)], And(self.b(up, "OS"), self.b(up, "fx")))
        return self._m(("pw", p, f), g)

    def free(self, p, f):
        """A push entering p in direction f succeeds."""
        def g():
            if p not in self.c:
                return False
            a = self.b(p, "AIR")
            if a is True:
                return True
            pu = self.pushable(p)
            if pu is False:
                return a
            return Or(a, And(pu, self.free(nb(p, f), f)))
        return self._m(("f", p, f), g)

    def exo(self, p, f):
        """A push entering p in direction f meets a block the machine does not move."""
        def g():
            if p not in self.c:
                return False
            e = self.exotic(p)
            if e is True:
                return True
            pu = self.pushable(p)
            if pu is False:
                return e
            return Or(e, And(pu, self.exo(nb(p, f), f)))
        return self._m(("x", p, f), g)

    def mvx(self, p, f):
        """p holds a block still being pushed in direction f."""
        return And(self.b(p, "MV"), self.b(p, "md" + DN[f]), self.b(p, "mext"))

    def ins(self, p):
        """The instrument a note block over p reads: (basedrum, bass); else harp."""
        return self.any(p, BASEDRUM), self.b(p, "NB")


def initial(design):
    """design: {cell: {kind: lit}}. Strict placement: nothing powered, pending or moving, and
    a note block keeps the instrument it is placed with (an instrument bit beside its kind; harp if none)."""
    out = {}
    for p, kinds in design.items():
        c = {k: v for k, v in kinds.items() if v is not False}
        if kinds.get("NB", False) is not False and not any(k in kinds for k in INS):
            c["iH"] = kinds["NB"]
        out[p] = c
    return out


def step(cells, ext, ring=(), slots=(10, 10, 10), pre=(), flat=False, trace=None):
    """One tick. cells: {cell: {bit: lit}}; ext: {OS cell: lit}, that cell's fixture repeater
    changing in this tick, in the order the repeaters tick; pre: what commands did since the
    last tick, in order: ("set", cell, kind) a setblock with its updates, ("qc", cell, on) power
    reaching that cell's piston from outside the plane with no update, ("upd", cell) a neighbour
    update from outside the plane. flat: the plane lies flat
    (directions west, east, north, south; nothing above it is in the plane). Returns
    (cells', forbids) with forbids a list of (name, cell, lit). trace: a list that gets, for a
    run on bools, (phase, slot, acting cells, the state after that action) per action."""
    F = []
    P = list(cells)

    def forbid(name, p, lit):
        if lit is not False:
            F.append((name, p, lit))

    def bits(c, names):
        return [c.get(n, False) for n in names]

    def setbits(c, names, lit, new):
        for n, x in zip(names, new):
            v = Ite(lit, x, c.get(n, False))
            if v is False:
                c.pop(n, None)
            else:
                c[n] = v

    def schedule(c, lit, keybits, delay):
        """A tick pending on c (a copy of a cell): due after `delay` ends of tick."""
        c["d1"] = Or(c.get("d1", False), lit)
        setbits(c, TK, lit, keybits)
        setbits(c, DC, lit, delay if isinstance(delay, list) else bv(delay, 4))

    def cascade(new, nem, sem, nself, tphase, ephase, slot, in_b=False, between=False):
        """The updates of one action on the layout it left. nem[c]: [(lit, stage, dist, sub)],
        c's neighbours get a neighbour update; sem[c]: [(lit, stage, dist)], shape updates (c
        changed); nself[c]: [(lit, stage, dist, dir, sub)], c itself gets a neighbour update.
        Stages are the action's own order; `between`: the action is a command between ticks."""
        L = Lay(new, flat)
        out = dict(new)
        u1 = {}
        nself_norm = {p: [(x + (0,))[:5] for x in v if x[0] is not False] for p, v in nself.items()}
        for p in P:
            cands = list(nself_norm.get(p, ()))
            for d in range(4):
                for x in nem.get(nb(p, opp(d)), ()):
                    if x[0] is not False:
                        cands.append((x[0], x[1], x[2], d, x[3] if len(x) > 3 else 0))
            if not cands:
                continue
            relevant = L.any(p, PIST + ("NB", "TD") + DIODES)
            if relevant is False:
                continue
            by = {}
            for x in cands:
                by.setdefault((x[1], x[4]), []).append(x)
            # Along a pushed line a stage's updates are ordered by distance; a cell beside the
            # line touches one cell of it, so two such updates at once would need comparing.
            for stage in {k[0] for k in by}:
                along = [Or(*[x[0] for x in cands if x[1] == stage and x[2] is not None and x[3] == d]) for d in range(4)]
                forbid("update-geometry", p, And(relevant, MoreThanOne(along)))
            earlier, pairs, stages, sels = False, [], [], []
            for k in sorted(by):
                here = False
                for (lit, stage, dist, d, sub) in by[k]:
                    sel = And(lit, Not(earlier), Not(here))
                    pairs.append((sel, code(stage, d, 0, dist, sub)))
                    sels.append((stage, sub, d, sel, dist, p if (lit, stage, dist, d, sub) in nself_norm.get(p, ()) else nb(p, opp(d))))
                    here = Or(here, lit)
                stages.append((k[0], And(here, Not(earlier))))
                earlier = Or(earlier, here)
            u1[p] = (earlier, bv_pick(pairs, CB), stages, sels)
        # Note blocks and trapdoors follow their power when updated.
        tog = {}
        for p, (anyu, _, _, _) in u1.items():
            nt = L.any(p, ("NB", "TD"))
            if nt is False:
                continue
            want, on = L.nsig(p), new[p].get("on", False)
            upd = And(nt, anyu)
            tog[p] = And(upd, Xor(on, want))
            out[p] = {**out[p], "on": Ite(upd, want, on)}
        # A note block re-reads its instrument on a shape update from above or below.
        ich = {}
        for q in () if flat else P:
            isn = L.b(q, "NB")
            if isn is False:
                continue
            src = sorted([(lit, stage, dist, dd) for dd, c in ((U_, nb(q, D_)), (D_, nb(q, U_))) for (lit, stage, dist) in sem.get(c, ()) if lit is not False], key=lambda x: x[1])
            if not src:
                continue
            d, b = L.ins(nb(q, D_))
            want = {"iH": And(Not(d), Not(b)), "iD": d, "iB": b}
            stale = And(isn, Or(*[Xor(out[q].get(k, False), want[k]) for k in INS]))
            earlier, pairs, stages = False, [], []
            for (lit, stage, dist, dd) in src:
                pairs.append((And(lit, Not(earlier)), code(stage, dd, 0, dist, SHAPES)))
                stages.append((stage, And(stale, lit, Not(earlier))))
                earlier = Or(earlier, lit)
            ich[q] = (And(stale, earlier), bv_pick(pairs, CB), stages)
            out[q] = {**out[q], **{k: Ite(And(isn, earlier), want[k], out[q].get(k, False)) for k in INS}}
        for q in () if flat else P:
            isn = L.b(q, "NB")
            deep = Or(*[Or(tog.get(c, False), ich.get(c, (False,))[0]) for c in (nb(q, D_), nb(q, U_))])
            if isn is False or deep is False:
                continue
            d, b = L.ins(nb(q, D_))
            forbid("instrument-deep", q, And(isn, deep, Or(Xor(out[q].get("iD", False), d), Xor(out[q].get("iB", False), b))))
        # Observers see a change in the cell they face: the first one in the action's order.
        seen = {}

        def first_change(w):
            """(any, shape change first, instrument first, power first, code without the watcher's side)."""
            if w not in seen:
                entries = [(stage, 0, lit, code(stage, 0, 0, dist, SHAPES)) for (lit, stage, dist) in sem.get(w, ()) if lit is not False]
                entries += [(stage, 1, lit, ich[w][1]) for stage, lit in ich[w][2]] if w in ich else []
                if tog.get(w, False) is not False:
                    entries += [(stage, 2, And(tog[w], sel), u1[w][1]) for stage, sel in u1[w][2]]
                entries = sorted([e for e in entries if e[2] is not False], key=lambda e: e[:2])
                for stage in {e[0] for e in entries}:
                    here = [Or(*[e[2] for e in entries if e[0] == stage and e[1] == k]) for k in (0, 1, 2)]
                    forbid("watch-order", w, MoreThanOne([Or(here[0], here[1]), here[2]]))
                    forbid("watch-order", w, MoreThanOne([e[2] for e in entries if e[0] == stage and e[1] < 2]))
                earlier, pairs, kinds = False, [], [False, False, False]
                for (_, k, lit, b_) in entries:
                    sel = And(lit, Not(earlier))
                    pairs.append((sel, b_))
                    kinds[k] = Or(kinds[k], sel)
                    earlier = Or(earlier, lit)
                seen[w] = (earlier, kinds, bv_pick(pairs, CB))
            return seen[w]

        for y in P:
            c = out[y]
            picks = []
            for f in range(4):
                ky = c.get("O" + DN[f], False)
                if ky is False:
                    continue
                dw = opp(f)
                anyc, (shape, instr, power), base = first_change(nb(y, f))
                # Between ticks nothing is drained yet, and the tick falls due one tick sooner.
                s_ = And(ky, anyc, Not(c.get("on", False)), Not(c.get("d1", False)), Not(c.get("d0", False)) if between else True)
                if s_ is False:
                    continue
                c2 = [Or(And(instr, x), And(power, z)) for x, z in zip(bv(9 + dw, C2), bv(5 + dw, C2))]
                side = [Or(x, And(shape, z)) for x, z in zip(base[C2:C2 + DIRB], bv(dw, DIRB))]
                picks.append((s_, c2 + side + base[C2 + DIRB:]))
            if picks:
                c = dict(c)
                schedule(c, Or(*[x[0] for x in picks]), key(bv_pick(picks, CB), slot, tphase), 1 if between else 2)
                out[y] = c
        # Pistons and repeaters check their power when updated.
        for p in P:
            c = out[p]
            ispist = any(c.get(k, False) is not False for k in PIST)
            isrep = any(c.get(k, False) is not False for k in DIODES)
            if not (ispist or isrep):
                continue
            # Its updates in the action's order: its own, and those a note block beside it
            # sends when it toggles. (stage, sub, side, lit, code, the cell whose update it is)
            ups = [(stage, sub, d, sel, code(stage, d, 0, dist, sub), src) for (stage, sub, d, sel, dist, src) in u1.get(p, (0, 0, 0, ()))[3]]
            for d in range(4):
                m = nb(p, opp(d))
                t = And(tog.get(m, False), L.b(m, "NB"))
                if t is not False:
                    ups += [(stage, sub, dm, And(t, sel), code(stage, dm, 1 + d, dist, sub), src) for (stage, sub, dm, sel, dist, src) in u1[m][3]]
            ups = sorted([u for u in ups if u[3] is not False], key=lambda u: u[:3])
            if not ups:
                continue
            anyu = Or(*[u[3] for u in ups])
            for k in {u[:2] for u in ups}:
                # Two cells of a pushed line updating in one stage are ordered along the line.
                forbid("check-order", p, MoreThanOne([Or(*[u[3] for u in ups if u[:2] == k and u[5] == src]) for src in {u[5] for u in ups if u[:2] == k}]))

            def first_code():
                earlier, pairs = False, []
                for u in ups:
                    pairs.append((And(u[3], Not(earlier)), u[4]))
                    earlier = Or(earlier, u[3])
                return bv_pick(pairs, CB)

            for f in range(4) if isrep else ():
                rf, cf = L.rep(p, f), c.get("C" + DN[f], False)
                if rf is False and cf is False:
                    continue
                on = c.get("on", False)
                front = nb(p, opp(f))
                ahead = Or(*[L.diode(front, f2) for f2 in range(4) if f2 != opp(f)])
                want = And(Or(rf, cf), anyu, Xor(on, L.sig(p, f)), Not(c.get("d0", False)), Not(c.get("d1", False)))
                if want is False:
                    continue
                # delay 2n for a repeater's delay n, 2 for a comparator; its priority by what it
                # faces and, for a repeater, whether it is turning off
                kn = [Or(c.get(f"R{DN[f]}1", False), cf)] + [c.get(f"R{DN[f]}{n}", False) for n in "234"]
                prio = [Or(And(rf, Not(ahead), on), And(cf, Not(ahead))), Or(And(rf, Not(ahead), Not(on)), cf)]
                c = dict(c)
                schedule(c, want, key(first_code(), slot, tphase, bv_pick([(k, bv(3 - i, DLYB)) for i, k in enumerate(kn)], DLYB), prio),
                         bv_pick([(k, bv(2 * (i + 1) - (1 if between else 0), 4)) for i, k in enumerate(kn)], 4))
                out[p] = c
            if not ispist:
                continue
            qx, q1, q2 = False, False, False
            for f in range(4):
                isp = Or(c.get(f"P{DN[f]}0", False), c.get(f"P{DN[f]}1", False))
                if isp is False:
                    continue
                pw, ext_ = L.pw(p, f), c.get("ext", False)
                wx = And(isp, anyu, Not(ext_), pw)
                forbid("exotic", p, And(wx, L.exo(nb(p, f), f)))
                qx = Or(qx, And(wx, L.free(nb(p, f), f)))
                r = And(isp, anyu, ext_, Not(pw))
                t = nb(p, f, 2)
                two = And(L.mvx(t, f), Not(L.b(t, "mB"))) if in_b else L.mvx(t, f)
                q1 = Or(q1, And(r, Not(two)))
                q2 = Or(q2, And(r, two))
            ex, e1, e2 = c.get("eX", False), c.get("e1", False), c.get("e2", False)
            nx, n1, n2 = And(qx, Not(ex)), And(q1, Not(e1)), And(q2, Not(e2))
            newev = Or(nx, n1, n2)
            if newev is False:
                continue
            forbid("two-events", p, And(newev, Or(ex, e1, e2)))
            c = dict(c)
            c["eX"], c["e1"], c["e2"] = Or(ex, nx), Or(e1, n1), Or(e2, n2)
            setbits(c, EK, newev, key(first_code(), slot, ephase))
            out[p] = c
        return out

    cur = cells

    # ---------------- commands since the last tick ----------------
    for i, action in enumerate(pre):
        if action[0] == "qc":
            cur = {**cur, action[1]: {**cur[action[1]], "qc": action[2]}}
            continue
        if action[0] == "upd":
            cur = cascade(cur, {}, {}, {action[1]: [(True, 0, None, 0)]}, T_I, E_I, i, between=True)
            continue
        _, p, kind = action
        new = {**cur, p: {kind: True}}
        cur = cascade(new, {p: [(True, 1, None)]}, {p: [(True, 0, None)]}, {}, T_I, E_I, i, between=True)

    # ---------------- fixtures, then scheduled ticks ----------------
    for i, (p, lit) in enumerate(ext.items()):
        lit = And(lit, cur[p].get("OS", False))
        if lit is False:
            continue
        c = dict(cur[p])
        c["fx"] = Xor(c.get("fx", False), lit)
        schedule(c, And(lit, Not(c.get("on", False)), Not(c.get("d1", False))), key(code(0), i, T_FX), 2)
        cur = cascade({**cur, p: c}, {p: [(lit, 0, None)]}, {}, {}, T_FX, E_FX, i)
        if trace is not None:
            trace.append(("F", i, [p], dict(cur)))

    for j in range(slots[0] + 1):
        act, have, tie = select_min([(p, c.get("d0", False), bits(c, TK0)) for p, c in cur.items() if c.get("d0", False) is not False])
        if j == slots[0]:
            forbid("S-slots", None, have)
            break
        if have is False:
            break
        forbid("S-tie", None, tie)
        L = Lay(cur, flat)
        new, nself, nem, sem, after = dict(cur), {}, {}, {}, []
        for x, a in act.items():
            if a is False:
                continue
            c = dict(cur[x])
            on = c.get("on", False)
            isobs = Or(c.get("OS", False), *[c.get(k, False) for k in OBS])
            flip = And(a, isobs)
            if flip is not False:
                # An observer: shape updates, its own next tick, then the cell behind it.
                sem.setdefault(x, []).append((flip, 0, None))
                for f in range(4):
                    k = c.get("O" + DN[f], False)
                    if k is not False:
                        nself.setdefault(nb(x, opp(f)), []).append((And(a, k), 2, None, 0))
                        nem.setdefault(nb(x, opp(f)), []).append((And(a, k), 3, None))
                after.append((x, And(flip, Not(on)), key(code(1), j, T_S), 2))
            for f in range(4):
                rf = L.rep(x, f)
                if rf is False and c.get("C" + DN[f], False) is False:
                    continue
                # A repeater: the cell in front, that cell's neighbours, shape updates, and a
                # tick to turn off again where its input has already gone.
                should = L.sig(x, f)
                off, on_ = And(a, rf, on, Not(should)), And(a, rf, Not(on))
                chg = Or(off, on_)
                flip = Or(flip, chg)
                nself.setdefault(nb(x, opp(f)), []).append((chg, 0, None, 0))
                nem.setdefault(nb(x, opp(f)), []).append((chg, 1, None))
                sem.setdefault(x, []).append((chg, 2, None))
                for i, n in enumerate("1234"):
                    after.append((x, And(on_, Not(should), c.get(f"R{DN[f]}{n}", False)), key(code(3), j, T_S, bv(3 - i, DLYB), bv(1, PRIOB)), 2 * (i + 1)))
                # A comparator takes its input's state, and updates the cell in front even when
                # that changes nothing.
                cf = And(a, c.get("C" + DN[f], False))
                if cf is not False:
                    chg = And(cf, Xor(on, should))
                    flip = Or(flip, chg)
                    nself.setdefault(nb(x, opp(f)), []).append((chg, 0, None, 0))
                    nem.setdefault(nb(x, opp(f)), []).append((chg, 1, None))
                    sem.setdefault(x, []).append((chg, 2, None))
                    nself.setdefault(nb(x, opp(f)), []).append((cf, 3, None, 0))
                    nem.setdefault(nb(x, opp(f)), []).append((cf, 4, None))
            c["on"] = Xor(on, flip)
            c["d0"] = And(c["d0"], Not(a))
            new[x] = c
        cur = cascade(new, nem, sem, nself, T_S, E_S, j)
        for x, lit, k, delay in after:
            lit = And(lit, Not(cur[x].get("d1", False)))
            if lit is not False:
                c = dict(cur[x])
                schedule(c, lit, k, delay)
                cur[x] = c
        if trace is not None:
            trace.append(("S", j, [p for p, a in act.items() if a is True], dict(cur)))

    # ---------------- block events ----------------
    for j in range(slots[1] + 1):
        items = [(p, Or(c.get("eX", False), c.get("e1", False), c.get("e2", False)), bits(c, EK)) for p, c in cur.items()]
        act, have, tie = select_min(items)
        if j == slots[1]:
            forbid("E-slots", None, have)
            break
        if have is False:
            break
        forbid("E-tie", None, tie)
        L = Lay(cur, flat)
        xe, xr, pull, fin, hmv, rem = {}, {}, {}, {}, {}, {}
        for p, a in act.items():
            if a is False:
                continue
            c = cur[p]
            for f in range(4):
                k1 = c.get(f"P{DN[f]}1", False)
                isp = Or(c.get(f"P{DN[f]}0", False), k1)
                if isp is False:
                    continue
                pw, ext_ = L.pw(p, f), c.get("ext", False)
                ax = And(a, c.get("eX", False), isp, Not(ext_), pw)
                forbid("exotic", p, And(ax, L.exo(nb(p, f), f)))
                xe[(p, f)] = And(ax, L.free(nb(p, f), f))
                r = And(a, Or(c.get("e1", False), c.get("e2", False)), isp, ext_, Not(pw))
                xr[(p, f)] = r
                h, two = nb(p, f), nb(p, f, 2)
                sr, mv2 = And(r, k1), L.mvx(two, f)
                hm = L.b(h, "MV")
                forbid("exotic", p, And(sr, c.get("e1", False), L.exotic(two)))
                forbid("E-head", p, And(sr, mv2, Not(hm)))
                pull[(p, f)] = And(sr, c.get("e1", False), Not(mv2), L.pushable(two))
                fin[(p, f)] = And(sr, mv2)
                hmv[(p, f)] = And(r, hm)
                rem[(p, f)] = And(r, Not(pull[(p, f)]), Not(fin[(p, f)]), Not(hm))
        drvm, distm = {}, {}

        def drv(p, f):
            k = (p, f)
            if k in drvm:
                return drvm[k]
            r = xe.get(k, False)
            pu = L.pushable(p) if p in cur else False
            if pu is not False:
                r = Or(r, And(pu, drv(nb(p, opp(f)), f)))
            drvm[k] = r
            return r

        def inc(q, f):
            return drv(nb(q, opp(f)), f)

        def pushed(p, f):
            pu = L.pushable(p) if p in cur else False
            return False if pu is False else And(pu, inc(p, f))

        def dist(q, f):
            """How many cells of the pushed line lie beyond q."""
            k = (q, f)
            if k not in distm:
                n = nb(q, f)
                more = inc(n, f) if n in cur else False
                distm[k] = bv(0, DISTB) if more is False else [And(more, x) for x in bv_inc(dist(n, f))]
            return distm[k]

        new, nself, nem, sem = {}, {}, {}, {}

        def emit(table, c, entry):
            if entry[0] is not False:
                table.setdefault(c, []).append(entry)

        def unlit(q, c, lit, stage, dq):
            """A lit observer with its tick still pending is taken from q: the cell behind it
            and that cell's neighbours are updated."""
            live = And(lit, c.get("on", False), c.get("d1", False))
            for d in range(4):
                emit(nself, nb(q, opp(d)), (And(live, c.get("O" + DN[d], False)), stage, dq, 0, 0))
                emit(nem, nb(q, opp(d)), (And(live, c.get("O" + DN[d], False)), stage, dq, 1))

        def lands(q, c, lit, stage, phase):
            """An observer set down at q (c: the moving cell). Unlit it schedules its tick and
            the cell is updated as any landing; lit it goes dark and updates only the cell
            behind it and that cell's neighbours. Returns (the usual updates happen, tick scheduled)."""
            isobs = Or(*[c.get("mO" + d, False) for d in DN])
            lit_ = And(lit, isobs, c.get("mon", False))
            for d in range(4):
                emit(nself, nb(q, opp(d)), (And(lit_, c.get("mO" + DN[d], False)), stage, None, 0, 0))
                emit(nem, nb(q, opp(d)), (And(lit_, c.get("mO" + DN[d], False)), stage, None, 1))
            return And(lit, Not(lit_)), And(lit, isobs, Not(c.get("mon", False)))

        for q in P:
            c = cur[q]
            a = act.get(q, False)
            if a is not False:
                c = {**c, "eX": And(c.get("eX", False), Not(a)), "e1": And(c.get("e1", False), Not(a)), "e2": And(c.get("e2", False), Not(a))}
            xe_q = Or(*[xe.get((q, f), False) for f in range(4)])
            xr_f = [xr.get((q, f), False) for f in range(4)]
            inc_f = [inc(q, f) for f in range(4)]
            head = [xr.get((nb(q, opp(f)), f), False) for f in range(4)]
            two_pull = [pull.get((nb(q, opp(f), 2), f), False) for f in range(4)]
            two_fin = [fin.get((nb(q, opp(f), 2), f), False) for f in range(4)]
            head_pull = [pull.get((nb(q, opp(f)), f), False) for f in range(4)]
            over = Or(*xr_f, *inc_f, *head, *two_pull, *two_fin)
            if over is False and xe_q is False:
                new[q] = c
                continue
            keep = Not(over)
            n = {}

            def put(k, lit):
                if lit is not False:
                    n[k] = Or(n.get(k, False), lit)

            for k, v in c.items():
                put(k, And(keep, v))
            put("ext", xe_q)
            emit(nem, q, (xe_q, 3, None))
            emit(sem, q, (xe_q, 4, None))
            for f in range(4):
                r = nb(q, opp(f))
                x = xr_f[f]
                if x is not False:
                    put("MV", x); put("md" + DN[f], x); put("msrc", x); put("mN", x)
                    for s in "01":
                        put(f"mP{DN[f]}{s}", And(x, c.get(f"P{DN[f]}{s}", False)))
                    emit(nem, q, (x, 2, None))
                    emit(sem, q, (x, 3, None))
                x = inc_f[f]
                if x is not False:
                    put("MV", x); put("md" + DN[f], x); put("mext", x); put("mN", x)
                    isarm = xe.get((r, f), False)
                    put("msrc", isarm)
                    for s in "01":
                        put("mHD" + s, And(isarm, L.b(r, f"P{DN[f]}{s}")))
                    body = And(x, Not(isarm))
                    for k in MOVABLE:
                        put("m" + k, And(body, L.b(r, k)))
                    put("mon", And(body, L.b(r, "on"), L.any(r, OBS)))
                    dq = dist(q, f)
                    unlit(q, c, x, 0, dq)
                    for i in range(DISTB):
                        put(MK[i], And(x, dq[i]))
                    for i, bit in enumerate(bv(j, SLOTB)):
                        put(MK[DISTB + i], And(x, bit))
                    emit(sem, q, (x, 0, dq))
                    emit(nem, q, (isarm, 2, None))
                    emit(nem, q, (pushed(q, f), 1, dq))
                elif pushed(q, f) is not False:
                    emit(nem, q, (pushed(q, f), 1, dist(q, f)))
                hp = head_pull[f]
                if hp is not False:
                    put("MV", hp); put("md" + DN[f], hp); put("mN", hp)
                    for k in MOVABLE:
                        put("m" + k, And(hp, L.b(nb(q, f), k)))
                    put("mon", And(hp, L.b(nb(q, f), "on"), L.any(nb(q, f), OBS)))
                    put(MK[0], hp)
                    for i, bit in enumerate(bv(j, SLOTB)):
                        put(MK[DISTB + i], And(hp, bit))
                    emit(sem, q, (hp, 4, None))
                if head[f] is not False:
                    put("AIR", And(head[f], Not(head_pull[f])))
                    emit(nem, q, (hmv.get((r, f), False), 0, None))
                    emit(sem, q, (hmv.get((r, f), False), 1, None))
                    emit(nem, q, (rem.get((r, f), False), 4, None))
                    emit(sem, q, (rem.get((r, f), False), 5, None))
                put("AIR", two_pull[f])
                if two_pull[f] is not False:
                    unlit(q, c, two_pull[f], 5, None)
                emit(sem, q, (two_pull[f], 5, None))
                emit(nem, q, (two_pull[f], 6, None))
                tf = two_fin[f]
                if tf is not False:
                    for k in MOVABLE:
                        put(k, And(tf, c.get("m" + k, False)))
                    usual, tick = lands(q, c, tf, 4, T_E)
                    put("d1", tick)
                    for nm, bit in zip(TK + DC, key(code(4), j, T_E) + bv(2, 4)):
                        put(nm, And(tick, bit))
                    emit(nself, q, (And(tf, Or(*[c.get("m" + k, False) for k in PIST])), 4, None, 0))
                    emit(nem, q, (usual, 5, None))
                    emit(sem, q, (usual, 6, None))
                if xr_f[f] is not False:
                    for i, bit in enumerate(bv(j, SLOTB)):
                        put(MK[DISTB + i], And(xr_f[f], bit))
            new[q] = {k: v for k, v in n.items() if v is not False}
        cur = cascade(new, nem, sem, nself, T_E, E_E, j)
        if trace is not None:
            trace.append(("E", j, [p for p, a in act.items() if a is True], dict(cur)))

    # ---------------- moving blocks land ----------------
    for j in range(slots[2] + 1):
        act, have, tie = select_min([(p, And(c.get("MV", False), c.get("mB", False)), bits(c, MK)) for p, c in cur.items() if c.get("mB", False) is not False])
        if j == slots[2]:
            forbid("B-slots", None, have)
            break
        if have is False:
            break
        forbid("B-tie", None, tie)
        L = Lay(cur, flat)
        new, nself, nem, sem = dict(cur), {}, {}, {}

        def emit(table, c, entry):
            if entry[0] is not False:
                table.setdefault(c, []).append(entry)

        for p, a in act.items():
            if a is False:
                continue
            c = cur[p]
            n = {}
            for k, v in c.items():
                n[k] = And(Not(a), v) if (k == "MV" or k.startswith("m")) else v
            for k in MOVABLE:
                n[k] = Or(n.get(k, False), And(a, c.get("m" + k, False)))
            for d in range(4):
                for s in "01":
                    hd = And(a, c.get("mHD" + s, False), c.get("md" + DN[d], False))
                    n[f"H{DN[d]}{s}"] = Or(n.get(f"H{DN[d]}{s}", False), hd)
                    base = nb(p, opp(d))
                    forbid("B-head", p, And(hd, Not(And(L.b(base, f"P{DN[d]}{s}"), L.b(base, "ext")))))
            isobs = Or(*[c.get("mO" + d, False) for d in DN])
            lit_ = And(a, isobs, c.get("mon", False))
            for d in range(4):
                emit(nself, nb(p, opp(d)), (And(lit_, c.get("mO" + DN[d], False)), 0, None, 0, 0))
                emit(nem, nb(p, opp(d)), (And(lit_, c.get("mO" + DN[d], False)), 0, None, 1))
            tick = And(a, isobs, Not(c.get("mon", False)))
            if tick is not False:
                n["d1"] = Or(n.get("d1", False), tick)
                for nm, bit in zip(TK + DC, key(code(0), j, T_B) + bv(2, 4)):
                    n[nm] = Ite(tick, bit, n.get(nm, False))
            new[p] = {k: v for k, v in n.items() if v is not False}
            emit(nself, p, (And(a, Or(*[c.get("m" + k, False) for k in PIST])), 0, None, 0))
            emit(nem, p, (And(a, Not(lit_)), 1, None))
            emit(sem, p, (And(a, Not(lit_)), 2, None))
        cur = cascade(new, nem, sem, nself, T_B, E_B, j, in_b=True)
        if trace is not None:
            trace.append(("B", j, [p for p, a in act.items() if a is True], dict(cur)))

    # ---------------- end of tick ----------------
    out = {}
    for p, c in cur.items():
        d1 = c.get("d1", False)
        if d1 is not False:
            c = dict(c)
            left, borrow = [], True
            for nm in DC:
                x = c.get(nm, False)
                left.append(Xor(x, borrow))
                borrow = And(Not(x), borrow)
            due = And(d1, Not(Or(*left)))
            setbits(c, DC, d1, left)
            setbits(c, TK0, due, [c.get(nm, False) for nm in TK])
            c["d0"], c["d1"] = Or(c.get("d0", False), due), And(d1, Not(due))
        if flat:
            # A repeater powered from the side by another is locked: not modelled.
            for f in range(4):
                rf = Or(*[c.get(f"R{DN[f]}{n}", False) for n in "1234"])
                for sd in (2, 3) if f < 2 else (0, 1):
                    side = cur.get(nb(p, sd), {})
                    forbid("locked", p, And(rf, side.get("on", False), Or(side.get("C" + DN[sd], False), *[side.get(f"R{DN[sd]}{n}", False) for n in "1234"])))
        if not flat and any(c.get(k, False) is not False for k in DIODES):
            below = cur.get(nb(p, D_), {})
            forbid("support", p, And(Or(*[c.get(k, False) for k in DIODES]),
                                     Not(Or(*[below.get(k, False) for k in STURDY], And(Not(below.get("ext", False)), Or(*[below.get(k, False) for k in PIST]))))))
        if c.get("MV", False) is not False:
            c = dict(c)
            c["mB"] = And(c["MV"], c.get("mA", False))
            c["mA"] = And(c["MV"], c.get("mN", False))
            c["mN"] = False
        out[p] = {k: v for k, v in c.items() if v is not False}
    for p in ring:
        forbid("escape", p, Not(out[p].get("AIR", False)))
    return out, F


def frame(cells):
    """A concrete state as {cell: canonical tuple}, comparable with ref.Ref.frame."""
    out = {}
    for p, c in cells.items():
        kind = [k for k in KINDS if c.get(k) is True]
        assert len(kind) == 1, (p, c)
        k = kind[0]
        if k == "NB":
            out[p] = (k, bool(c.get("on")), [i for i in INS if c.get(i)][0])
        elif k == "TD" or k in OBS or k == "OS" or k in DIODES:
            out[p] = (k, bool(c.get("on")))
        elif k in PIST:
            out[p] = (k, bool(c.get("ext")))
        elif k == "MV":
            pay = [x for x in PAY if c.get("m" + x)]
            d = [x for x in DN if c.get("md" + x)]
            assert len(pay) == 1 and len(d) == 1, (p, c)
            out[p] = (k, pay[0] + ("*" if c.get("mon") else ""), d[0], bool(c.get("mext")), bool(c.get("msrc")), 0.5 if c.get("mB") else 0.0)
        else:
            out[p] = (k,)
    return out
