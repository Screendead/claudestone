"""The rounds machine: a cheaper, conservative encoding of the same tick as machine.py, for wide searches.

Scheduled ticks run together and block events run in rounds (an event queued by a round runs
in the next); wherever the order inside a phase or a round could matter and is not one of a
few known cases, a `forbid` literal is raised instead. A run it accepts is a run of the game
(checked against redsim like machine.py's, 900 random walls without a mismatch), but it
refuses designs machine.py admits, has no repeaters, comparators, redstone blocks or moved
observers, and its UNSAT is for its own smaller class. About a fifth of machine.py's
variables per tick. Same interface: initial, step(cells, ext, ring), frame.
"""

from .circuit import And, Ite, MoreThanOne, Not, Or, Xor

W_, E_, D_, U_ = range(4)
VEC = ((-1, 0), (1, 0), (0, -1), (0, 1))
DN = "WEDU"
FACING = {"W": "west", "E": "east", "D": "down", "U": "up"}

SOLIDS = ("ST", "QZ")
OBS = tuple("O" + d for d in DN)
PIST = tuple(f"P{d}{s}" for s in "01" for d in DN)
HEADS = tuple(f"H{d}{s}" for s in "01" for d in DN)
KINDS = ("AIR",) + SOLIDS + ("OB", "NB", "TD") + OBS + ("OS",) + PIST + HEADS + ("MV",)
DESIGN_KINDS = ("AIR",) + SOLIDS + ("OB", "NB", "TD") + OBS + ("OS",) + PIST
PAY = SOLIDS + PIST + ("HD0", "HD1")
ORIG = ("gX", "gS", "gW", "gA", "gE", "gB")
INS = ("iH", "iD", "iB")
BASEDRUM = SOLIDS + ("OB",) + OBS + ("OS",)
ROUNDS = 3


def opp(d):
    return d ^ 1


def nb(p, d, n=1):
    return (p[0] + VEC[d][0] * n, p[1] + VEC[d][1] * n)


class Lay:
    """Derived predicates of one layout."""

    def __init__(self, cells):
        self.c = cells
        self.memo = {}

    def b(self, p, name):
        c = self.c.get(p)
        if c is None:
            return name == "AIR"
        return c.get(name, False)

    def _m(self, key, f):
        r = self.memo.get(key)
        if r is None:
            r = self.memo[key] = f()
        return r

    def cond(self, p):
        return self._m(("c", p), lambda: Or(*[self.b(p, k) for k in ("ST", "QZ", "OB", "NB")]))

    def pushable(self, p):
        return self._m(("pu", p), lambda: Or(self.b(p, "ST"), self.b(p, "QZ"), And(Not(self.b(p, "ext")), Or(*[self.b(p, k) for k in PIST]))))

    def exotic(self, p):
        return self._m(("ex", p), lambda: Or(*[self.b(p, k) for k in ("NB", "TD", "OS") + OBS]))

    def emit(self, p, d):
        """The observer at p puts out power towards p+d."""
        return And(self.b(p, "O" + DN[opp(d)]), self.b(p, "on"))

    def strong(self, p):
        def f():
            c = self.cond(p)
            if c is False:
                return False
            return And(c, Or(*[self.emit(nb(p, d), opp(d)) for d in range(4)]))
        return self._m(("s", p), f)

    def sig(self, p, d):
        n = nb(p, d)
        return self._m(("g", p, d), lambda: Or(self.emit(n, opp(d)), self.strong(n)))

    def nsig(self, p):
        return self._m(("n", p), lambda: Or(*[self.sig(p, d) for d in range(4)]))

    def pw(self, p, f):
        up = nb(p, U_)
        return self._m(("pw", p, f), lambda: Or(*[self.sig(p, d) for d in range(4) if d != f], *[self.sig(up, d) for d in (W_, E_, U_)],
                                                 And(self.b(up, "OS"), self.b(up, "fx"))))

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
        return Or(*[self.b(p, k) for k in BASEDRUM]), self.b(p, "NB")


def initial(design):
    """design: {cell: {kind: lit}}. Strict placement: nothing powered, pending or moving."""
    out = {}
    for p, kinds in design.items():
        c = {k: v for k, v in kinds.items() if v is not False}
        if kinds.get("NB", False) is not False and not any(k in kinds for k in INS):
            c["iH"] = kinds["NB"]
        out[p] = c
    return out


def _before(a, ca, da, b, cb, db):
    """Whether the observer tick due now at a (facing da) runs before the one at b: only where known."""
    def g(c, k):
        return c.get(k, False)
    aS = Or(g(ca, "gS"), g(ca, "gW"), g(ca, "gA"))
    bS = Or(g(cb, "gS"), g(cb, "gW"), g(cb, "gA"))
    out = [And(g(ca, "gX"), Not(g(cb, "gX"))), And(aS, Or(g(cb, "gE"), g(cb, "gB"))), And(g(ca, "gE"), g(cb, "gB"))]
    if da is not None and nb(a, da) == b:
        out.append(And(g(ca, "gW"), g(cb, "gS")))
    if da is not None and db is not None and nb(a, da) == nb(b, db):
        w = nb(a, da)
        if opp(da) < opp(db):  # a = w + VEC[opp(da)]: shape updates go W, E, D, U from w
            out.append(And(g(ca, "gW"), g(cb, "gW")))
    return Or(*out)


def step(cells, ext, ring=()):
    """One tick. cells: {cell: {bit: lit}}; ext: {cell: lit}, an OS cell's fixture changing
    this tick. Returns (cells', forbids) with forbids a list of (name, cell, lit)."""
    F = []
    P = list(cells)

    def forbid(name, p, lit):
        if lit is not False:
            F.append((name, p, lit))

    def g(p, k):
        c = cells.get(p)
        return c.get(k, False) if c else (k == "AIR")

    # ---------------- S: scheduled ticks ----------------
    isobs = {p: Or(*[g(p, k) for k in OBS + ("OS",)]) for p in P}
    due = {p: And(isobs[p], g(p, "d0")) for p in P}
    fxt = {p: And(g(p, "OS"), ext.get(p, False)) for p in P}
    c1, cA = {}, {}
    for p in P:
        if due[p] is False and fxt[p] is False:
            c1[p] = cA[p] = cells[p]
        else:
            c1[p] = {**cells[p], "on": Xor(g(p, "on"), due[p]), "fx": Xor(g(p, "fx"), fxt[p])}
            cA[p] = {**cells[p], "on": And(g(p, "on"), Not(due[p])), "fx": And(g(p, "fx"), Not(fxt[p]))}
    L0, L1, LA = Lay(cells), Lay(c1), Lay(cA)

    def facing_of(p):
        """[(d, lit)] for an observer at p facing in-plane direction d."""
        return [(d, g(p, "O" + DN[d])) for d in range(4)]

    isnt = {p: Or(g(p, "NB"), g(p, "TD")) for p in P}
    nt_tog = {}
    for p in P:
        if isnt[p] is False:
            nt_tog[p] = False
            continue
        n0, n1 = L0.nsig(p), L1.nsig(p)
        nt_tog[p] = And(isnt[p], Xor(g(p, "on"), n1))
        forbid("S-nt-transient", p, And(isnt[p], n0, n1, Not(LA.nsig(p))))

    def fix_ins(cs_, lay, base):
        """Note blocks re-read their instrument (from the block below) when the cell above or
        below changes; a change of instrument is itself such a change for a note block next
        in the column. One pass up and one down reach the fixed point: cells', {cell: changed}."""
        ich, outc = {q: False for q in P}, dict(cs_)
        col = sorted(P, key=lambda q: q[1])
        for q in col + col[::-1]:
            isn = lay.b(q, "NB")
            if isn is False:
                continue
            below, above = nb(q, D_), nb(q, U_)
            ch = Or(base.get(below, False), ich.get(below, False), base.get(above, False), ich.get(above, False))
            if ch is False:
                continue
            d, b = lay.ins(below)
            want = {"iH": And(Not(d), Not(b)), "iD": d, "iB": b}
            old = outc[q]
            ich[q] = Or(ich[q], And(isn, ch, Or(*[Xor(old.get(k, False), want[k]) for k in INS])))
            outc[q] = {**old, **{k: Ite(ch, want[k], old.get(k, False)) for k in INS}}
        return outc, ich

    insS, ichS = fix_ins(cells, L1, {p: Or(due[p], nt_tog[p]) for p in P})

    evx, ev1, ev2 = {}, {}, {}
    UPS, NBU = {}, {}
    for p in P:
        evx[p], ev1[p], ev2[p] = g(p, "eX"), g(p, "e1"), g(p, "e2")
        if all(g(p, k) is False for k in PIST):
            continue
        # What sends this cell a neighbour update in this phase: observers toggling, and a
        # fixture repeater: (cell, its state for _before, facing, lit, turns on, back cell, side).
        ups = []
        for d in range(4):
            x = nb(p, d)
            if x in cells:
                ups.append((x, cells[x], d, And(due[x], g(x, "O" + DN[d])), Not(g(x, "on")), None, d))
                ups.append((x, {"gX": True}, None, fxt[x], Not(g(x, "fx")), "fx", d))
            b = nb(p, d)
            for d2 in range(4):
                x = nb(b, d2)
                if d2 != opp(d) and x in cells:
                    ups.append((x, cells[x], d2, And(due[x], g(x, "O" + DN[d2])), Not(g(x, "on")), b, d))
        ups = [u for u in ups if u[3] is not False]
        nbu = Or(*[nt_tog.get(nb(p, d), False) for d in range(4)])
        any_upd = Or(nbu, *[u[3] for u in ups])
        UPS[p], NBU[p] = ups, nbu
        # Sources that power it only by quasi-connectivity through a block, so never update it.
        up = nb(p, U_)
        qcs = []
        for d3 in (W_, E_, U_):
            c3 = nb(up, d3)
            for d4 in range(4):
                x = nb(c3, d4)
                if d4 != opp(d3) and x in cells:
                    lit = And(due[x], g(x, "O" + DN[d4]), L0.cond(c3))
                    if lit is not False:
                        qcs.append((x, cells[x], d4, lit, Not(g(x, "on"))))
        for f in range(4):
            isp = Or(g(p, f"P{DN[f]}0"), g(p, f"P{DN[f]}1"))
            if isp is False:
                continue
            ext_ = g(p, "ext")
            p0, p1, pA = L0.pw(p, f), L1.pw(p, f), LA.pw(p, f)
            rise, fall, hi, lo = And(Not(p0), p1), And(p0, Not(p1)), And(p0, p1), And(Not(p0), Not(p1))
            forbid("S-pw-transient", p, And(isp, hi, Not(pA), any_upd))
            ss = []
            for (x, cx, dx, lit, on_, b, d) in ups:
                suff = (d == U_) if b == "fx" else (d != f) if b is None else Or(d == U_, And(L0.cond(b), d != f))
                ss.append(And(lit, on_, suff))
            ss_rise = Or(*ss)
            late_yes = Or(*[And(r[3], r[4], z[3], _before(r[0], r[1], r[2], z[0], z[1], z[2])) for r in qcs for z in ups])
            late_no = And(Not(nbu), *[Or(Not(And(r[3], r[4])), Not(z[3]), _before(z[0], z[1], z[2], r[0], r[1], r[2])) for r in qcs for z in ups])
            forbid("S-rise-order", p, And(isp, Not(ext_), rise, Not(ss_rise), any_upd, Not(late_yes), Not(late_no)))
            q_ext = Or(And(hi, any_upd), And(rise, Or(ss_rise, late_yes)))
            qc_fall = Or(*[And(r[3], Not(r[4])) for r in qcs])
            f_yes = Or(*[And(u[3], *[Or(Not(And(r[3], Not(r[4]))), _before(r[0], r[1], r[2], u[0], u[1], u[2])) for r in qcs]) for u in ups])
            f_no = And(Not(nbu), *[Or(Not(u[3]), *[And(r[3], Not(r[4]), _before(u[0], u[1], u[2], r[0], r[1], r[2])) for r in qcs]) for u in ups])
            forbid("S-fall-order", p, And(isp, ext_, fall, qc_fall, any_upd, Not(f_yes), Not(f_no)))
            q_ret = Or(And(lo, any_upd), And(fall, Or(Not(qc_fall), f_yes)))
            want_x = And(isp, Not(ext_), q_ext)
            forbid("S-exotic", p, And(want_x, L0.exo(nb(p, f), f)))
            evx[p] = Or(evx[p], And(want_x, L0.free(nb(p, f), f)))
            r = And(isp, ext_, q_ret)
            two = L0.mvx(nb(p, f, 2), f)
            ev1[p] = Or(ev1[p], And(r, Not(two)))
            ev2[p] = Or(ev2[p], And(r, two))

    # Two extend events where one piston stands in the other's way: which was queued first.
    # (b, f): [the piston ahead at b+f goes first, the one behind at b goes first].
    stack = {}
    for b in P:
        for f in range(4):
            a = nb(b, f)
            if a not in UPS or b not in UPS or Or(g(b, f"P{DN[f]}0"), g(b, f"P{DN[f]}1")) is False:
                continue
            xa, xb = g(a, "eX"), g(b, "eX")
            quiet = And(Not(NBU[a]), Not(NBU[b]))
            a1 = And(quiet, *[Or(Not(ua[3]), Not(ub[3]), _before(ua[0], ua[1], ua[2], ub[0], ub[1], ub[2])) for ua in UPS[a] for ub in UPS[b]])
            b1 = And(quiet, *[Or(Not(ua[3]), Not(ub[3]), _before(ub[0], ub[1], ub[2], ua[0], ua[1], ua[2])) for ua in UPS[a] for ub in UPS[b]])
            stack[(b, f)] = (Or(And(xa, Not(xb)), And(Not(xa), Not(xb), a1)), Or(And(xb, Not(xa)), And(Not(xa), Not(xb), b1)))

    # Observers: toggle, then what the phase schedules.
    cs = {}
    sched = {}  # p: (lit, {origin: lit}) for a tick 2 ticks on
    for p in P:
        c = cells[p]
        new = dict(c)
        for k in ("eX", "e1", "e2"):
            new.pop(k, None)
        if isobs[p] is not False:
            on0, d0, d1 = g(p, "on"), g(p, "d0"), g(p, "d1")
            chg_obs, chg_nt, chg_x, w_cell, w_d = False, False, ext.get(p, False), None, None
            for d, lit in facing_of(p):
                if lit is False:
                    continue
                w = nb(p, d)
                if w not in cells:
                    continue
                chg_obs = Or(chg_obs, And(lit, due[w]))
                chg_nt = Or(chg_nt, And(lit, Or(nt_tog[w], ichS[w])))
            chg_x = And(g(p, "OS"), chg_x)
            # Order against the watched observer's own tick, where this one has a tick due too.
            bef_me, bef_w = False, False
            for d, lit in facing_of(p):
                w = nb(p, d)
                if lit is False or w not in cells or due[w] is False:
                    continue
                for dw, wl in facing_of(w) + [(None, g(w, "OS"))]:
                    if wl is False:
                        continue
                    bef_me = Or(bef_me, And(lit, wl, _before(p, c, d, w, cells[w], dw)))
                    bef_w = Or(bef_w, And(lit, wl, _before(w, cells[w], dw, p, c, d)))
            off_tick, on_tick = And(due[p], on0), And(due[p], Not(on0))
            forbid("S-off-order", p, And(off_tick, chg_obs, Not(bef_me), Not(bef_w)))
            forbid("S-off-nt", p, And(off_tick, chg_nt))
            idle = And(Not(due[p]), Not(on0), Not(d1))
            s_w = Or(And(off_tick, chg_obs, bef_me), And(idle, chg_obs), And(on_tick, chg_obs, bef_w))
            s_a = Or(And(idle, chg_nt, Not(chg_obs)), And(on_tick, Or(chg_nt, And(chg_obs, Not(bef_w), Not(bef_me))), Not(chg_x)))
            s_x = And(Or(idle, on_tick), chg_x)
            s_s = And(on_tick, Not(chg_x), Not(chg_nt), Or(Not(chg_obs), And(bef_me, Not(bef_w))))
            forbid("S-two-causes", p, MoreThanOne([s_w, s_a, s_x, s_s]))
            lit = Or(s_w, s_a, s_x, s_s)
            new["on"] = Xor(on0, due[p])
            new["d0"] = False
            new["fx"] = Xor(g(p, "fx"), fxt[p])
            sched[p] = (lit, {"gW": s_w, "gA": s_a, "gX": s_x, "gS": s_s})
        if isnt[p] is not False:
            new["on"] = Or(And(isobs[p], new.get("on", False)), And(isnt[p], L1.nsig(p)))
        if g(p, "NB") is not False:
            for k in INS:
                new[k] = insS[p].get(k, False)
        cs[p] = new

    # ---------------- E: block events ----------------
    changed = {p: False for p in P}
    cur = cs
    for rnd in range(ROUNDS + 1):
        L = Lay(cur)
        xe, xr, sret, pull, fin, raw = {}, {}, {}, {}, {}, {}
        acts = []
        for p in P:
            if evx[p] is False and ev1[p] is False and ev2[p] is False:
                continue
            for f in range(4):
                k0, k1 = L.b(p, f"P{DN[f]}0"), L.b(p, f"P{DN[f]}1")
                isp = Or(k0, k1)
                if isp is False:
                    continue
                pw, ext_ = L.pw(p, f), L.b(p, "ext")
                a = And(isp, evx[p], Not(ext_), pw)
                forbid("E-exotic", p, And(a, L.exo(nb(p, f), f)))
                raw[(p, f)] = And(a, L.free(nb(p, f), f))
                forbid("E-two-retracts", p, And(isp, ev1[p], ev2[p]))
                r = And(isp, ext_, Or(ev1[p], ev2[p]), Not(pw))
                xr[(p, f)] = r
                sr = And(r, k1)
                sret[(p, f)] = sr
                two = nb(p, f, 2)
                mv2 = L.mvx(two, f)
                forbid("E-exotic", p, And(sr, ev1[p], L.exotic(two)))
                pull[(p, f)] = And(sr, ev1[p], Not(mv2), L.pushable(two))
                fin[(p, f)] = And(sr, mv2)
                acts.append(r)
        for (p, f), lit in raw.items():
            # A piston ahead that fires first is extended, so this one is blocked; fired
            # second it has been pushed away and its own event is dropped.
            a, back = nb(p, f), [(nb(p, opp(f2)), f2) for f2 in range(4)]
            ahead = Or(*[raw.get((a, f2), False) for f2 in range(4)])
            a1, b1 = stack.get((p, f), (False, False)) if rnd == 0 else (False, False)
            forbid("E-stack-order", p, And(lit, ahead, Not(a1), Not(b1)))
            lost = And(ahead, a1)
            for (q, f2) in back:
                behind = raw.get((q, f2), False)
                if behind is not False:
                    lost = Or(lost, And(behind, (stack.get((q, f2), (False, False)) if rnd == 0 else (False, False))[1]))
            xe[(p, f)] = And(lit, Not(lost))
            acts.append(xe[(p, f)])
        if rnd == ROUNDS:
            forbid("E-rounds", None, Or(*acts))
            break
        if all(a is False for a in acts):
            break
        multi = MoreThanOne(acts)
        drvm = {}

        def drv(p, f):
            key = (p, f)
            if key in drvm:
                return drvm[key]
            r = xe.get(key, False)
            pu = L.pushable(p) if p in cur else False
            if pu is not False:
                r = Or(r, And(pu, drv(nb(p, opp(f)), f)))
            drvm[key] = r
            return r

        def pushed(p, f):
            pu = L.pushable(p) if p in cur else False
            return False if pu is False else And(pu, drv(nb(p, opp(f)), f))

        new, touched, src = {}, {}, {}
        for q in P:
            c = cur[q]
            xe_q = Or(*[xe.get((q, f), False) for f in range(4)])
            xr_f = [xr.get((q, f), False) for f in range(4)]
            inc = [drv(nb(q, opp(f)), f) for f in range(4)]
            head = [xr.get((nb(q, opp(f)), f), False) for f in range(4)]
            two_s = [sret.get((nb(q, opp(f), 2), f), False) for f in range(4)]
            roles = [xe_q] + xr_f + inc + head + two_s
            if all(r is False for r in roles):
                new[q] = c
                touched[q] = False
                continue
            forbid("E-touch", q, MoreThanOne(roles))
            two_pull = [pull.get((nb(q, opp(f), 2), f), False) for f in range(4)]
            two_fin = [fin.get((nb(q, opp(f), 2), f), False) for f in range(4)]
            head_pull = [pull.get((nb(q, opp(f)), f), False) for f in range(4)]
            act_two = Or(*two_pull, *two_fin)
            anyrole = Or(xe_q, *xr_f, *inc, *head, act_two)
            keep = Not(Or(*xr_f, *inc, *head, act_two))
            n = {}

            def put(k, lit):
                if lit is not False:
                    n[k] = Or(n.get(k, False), lit)

            for k, v in c.items():
                if k in ("mN",):
                    put(k, And(keep, v))
                elif k == "ext":
                    put(k, Or(And(keep, v), xe_q))
                else:
                    put(k, And(keep, v))
            put("ext", xe_q)
            for f in range(4):
                r = nb(q, opp(f))
                # this piston retracts: its base moves in place
                if xr_f[f] is not False:
                    put("MV", xr_f[f]); put("md" + DN[f], xr_f[f]); put("msrc", xr_f[f]); put("mN", xr_f[f])
                    for s in "01":
                        put(f"mP{DN[f]}{s}", And(xr_f[f], c.get(f"P{DN[f]}{s}", False)))
                # something is pushed in from r
                if inc[f] is not False:
                    put("MV", inc[f]); put("md" + DN[f], inc[f]); put("mext", inc[f]); put("mN", inc[f])
                    isarm = xe.get((r, f), False)
                    put("msrc", isarm)
                    for s in "01":
                        put("mHD" + s, And(isarm, L.b(r, f"P{DN[f]}{s}")))
                    body = And(inc[f], Not(isarm))
                    for k in SOLIDS + PIST:
                        put("m" + k, And(body, L.b(r, k)))
                # this is the head cell of a retracting piston at r
                if head_pull[f] is not False:
                    hp = head_pull[f]
                    put("MV", hp); put("md" + DN[f], hp); put("mN", hp)
                    for k in SOLIDS + PIST:
                        put("m" + k, And(hp, L.b(nb(q, f), k)))
                put("AIR", And(head[f], Not(head_pull[f])))
                put("AIR", two_pull[f])
                if two_fin[f] is not False:
                    for k in SOLIDS + PIST:
                        put(k, And(two_fin[f], c.get("m" + k, False)))
            new[q] = n
            touched[q] = anyrole
        for q in P:
            head_upd = Or(*[And(xr.get((nb(q, opp(f)), f), False), Or(L.b(q, "MV"), Not(pull.get((nb(q, opp(f)), f), False)))) for f in range(4)])
            src[q] = Or(*[xe.get((q, f), False) for f in range(4)], *[xr.get((q, f), False) for f in range(4)],
                        *[pushed(q, f) for f in range(4)], *[xe.get((nb(q, opp(f)), f), False) for f in range(4)], head_upd,
                        *[Or(pull.get((nb(q, opp(f), 2), f), False), fin.get((nb(q, opp(f), 2), f), False)) for f in range(4)])
        L2 = Lay(new)
        tog = {}
        for q in P:
            nt = Or(L2.b(q, "NB"), L2.b(q, "TD"))
            if nt is False:
                tog[q] = False
                continue
            want = L2.nsig(q)
            tog[q] = And(nt, Xor(new[q].get("on", False), want))
            new[q] = {**new[q], "on": Ite(nt, want, new[q].get("on", False))}
        new, ich = fix_ins(new, L2, {q: Or(touched[q], tog[q]) for q in P})
        tog = {q: Or(tog[q], ich[q]) for q in P}
        L2 = Lay(new)
        nx, n1, n2 = {}, {}, {}
        for q in P:
            changed[q] = Or(changed[q], touched[q], tog[q])
            nx[q] = n1[q] = n2[q] = False
            upd = Or(*[Or(src.get(nb(q, d), False), tog.get(nb(q, d), False)) for d in range(4)], *[fin.get((nb(q, opp(f), 2), f), False) for f in range(4)])
            forbid("E-blocked-then-free", q, Or(*[And(evx[q], L.b(q, f"P{DN[f]}{s}"), Not(L.b(q, "ext")), L.pw(q, f), Not(L.free(nb(q, f), f)), L2.free(nb(q, f), f)) for f in range(4) for s in "01"]))
            if upd is False:
                continue
            acting = Or(*[xe.get((q, f), False) for f in range(4)], *[xr.get((q, f), False) for f in range(4)])
            for f in range(4):
                isp = Or(L2.b(q, f"P{DN[f]}0"), L2.b(q, f"P{DN[f]}1"))
                if isp is False:
                    continue
                pw, ext_ = L2.pw(q, f), L2.b(q, "ext")
                fr = L2.free(nb(q, f), f)
                forbid("E-check-order", q, And(multi, upd, isp, Not(acting), Or(Xor(pw, L.pw(q, f)), And(pw, Not(ext_), Xor(fr, L.free(nb(q, f), f))))))
                a = And(isp, upd, Not(ext_), pw)
                forbid("E-exotic", q, And(a, L2.exo(nb(q, f), f)))
                nx[q] = Or(nx[q], And(a, fr))
                r = And(isp, upd, ext_, Not(pw))
                two = L2.mvx(nb(q, f, 2), f)
                n1[q] = Or(n1[q], And(r, Not(two)))
                n2[q] = Or(n2[q], And(r, two))
        evx, ev1, ev2 = nx, n1, n2
        cur = new

    # Observers a change in this phase schedules.
    def watch_sched(cellsin, chg, origin, pending):
        for p in P:
            if isobs[p] is False:
                continue
            c = cellsin[p]
            seen = Or(*[And(lit, chg.get(nb(p, d), False)) for d, lit in facing_of(p)])
            if seen is False:
                continue
            lit0, og = pending.get(p, (False, {}))
            add = And(isobs[p], seen, Not(c.get("on", False)), Not(c.get("d1", False)), Not(lit0))
            og = dict(og)
            og[origin] = add
            pending[p] = (Or(lit0, add), og)

    watch_sched(cur, changed, "gE", sched)

    # ---------------- B: moving blocks land ----------------
    LB0 = Lay(cur)
    lander = {p: And(LB0.b(p, "MV"), LB0.b(p, "mB")) for p in P}
    post = {}
    for p in P:
        la = lander[p]
        c = cur[p]
        if la is False:
            post[p] = c
            continue
        n = {}
        for k, v in c.items():
            if not (k == "MV" or k.startswith("m")):
                n[k] = v
            else:
                n[k] = And(Not(la), v)
        for k in SOLIDS + PIST:
            n[k] = Or(n.get(k, False), And(la, c.get("m" + k, False)))
        for d in range(4):
            for s in "01":
                n[f"H{DN[d]}{s}"] = Or(n.get(f"H{DN[d]}{s}", False), And(la, c.get("mHD" + s, False), c.get("md" + DN[d], False)))
        post[p] = {k: v for k, v in n.items() if v is not False}
    LB1 = Lay(post)
    togB = {}
    for q in P:
        nt = Or(LB1.b(q, "NB"), LB1.b(q, "TD"))
        if nt is False:
            togB[q] = False
            continue
        want = LB1.nsig(q)
        togB[q] = And(nt, Xor(post[q].get("on", False), want))
        post[q] = {**post[q], "on": Ite(nt, want, post[q].get("on", False))}
    post, ich = fix_ins(post, LB1, {q: Or(lander[q], togB[q]) for q in P})
    togB = {q: Or(togB[q], ich[q]) for q in P}
    LB1 = Lay(post)
    out = {}
    for q in P:
        c = dict(post[q])
        near = [lander.get(nb(q, d), False) for d in range(4)]
        landpist = And(lander[q], Or(*[LB1.b(q, k) for k in PIST]))
        upd = Or(*near, landpist, *[togB.get(nb(q, d), False) for d in range(4)])
        if upd is not False:
            ring2 = [lander.get((q[0] + dx, q[1] + dy), False) for dx in range(-2, 3) for dy in range(-2, 3) if abs(dx) + abs(dy) == 2]
            ex, e1, e2 = False, False, False
            for f in range(4):
                isp = Or(LB1.b(q, f"P{DN[f]}0"), LB1.b(q, f"P{DN[f]}1"))
                if isp is False:
                    continue
                p0, p1 = LB0.pw(q, f), LB1.pw(q, f)
                r0, r1 = LB0.free(nb(q, f), f), LB1.free(nb(q, f), f)
                ext_ = LB1.b(q, "ext")
                same = And(Not(Xor(p0, p1)), Or(ext_, Not(p1), Not(Xor(r0, r1))))
                far = []
                k, x = 3, nb(q, f, 3)
                while x in cur:
                    far.append(lander[x])
                    k += 1
                    x = nb(q, f, k)
                single = And(Not(MoreThanOne(near + [lander[q]])), Not(Or(*ring2, *far)))
                forbid("B-order", q, And(isp, upd, Not(same), Not(single)))
                a = And(isp, upd, Not(ext_), p1)
                forbid("B-exotic", q, And(a, LB1.exo(nb(q, f), f)))
                ex = Or(ex, And(a, r1))
                r = And(isp, upd, ext_, Not(p1))
                t = nb(q, f, 2)
                two = And(LB1.mvx(t, f), Not(LB1.b(t, "mB")))
                e1 = Or(e1, And(r, Not(two)))
                e2 = Or(e2, And(r, two))
            for k, v in (("eX", ex), ("e1", e1), ("e2", e2)):
                if v is not False:
                    c[k] = v
        out[q] = c
    chB = {p: Or(lander[p], togB[p]) for p in P}
    watch_sched(post, chB, "gB", sched)

    # ---------------- end of tick ----------------
    for p in P:
        c = out[p]
        if isobs[p] is not False:
            lit, og = sched.get(p, (False, {}))
            d1 = c.get("d1", False)
            c["d0"] = d1
            c["d1"] = lit
            for k in ORIG:
                c[k] = Ite(lit, og.get(k, False), c.get(k, False))
        if c.get("MV", False) is not False:
            c["mB"] = And(c.get("MV"), c.get("mA", False))
            c["mA"] = And(c.get("MV"), c.get("mN", False))
            c["mN"] = False
        out[p] = {k: v for k, v in c.items() if v is not False}
    for p in ring:
        forbid("escape", p, Not(out[p].get("AIR", False)))
    return out, F


def frame(cells):
    """A concrete state as {cell: canonical tuple}, comparable with ref.frame."""
    out = {}
    for p, c in cells.items():
        kind = [k for k in KINDS if c.get(k) is True]
        assert len(kind) == 1, (p, c)
        k = kind[0]
        if k == "NB":
            out[p] = (k, bool(c.get("on")), [i for i in INS if c.get(i)][0])
        elif k == "TD" or k in OBS or k == "OS":
            out[p] = (k, bool(c.get("on")))
        elif k in PIST:
            out[p] = (k, bool(c.get("ext")))
        elif k == "MV":
            pay = [x for x in PAY if c.get("m" + x)]
            d = [x for x in DN if c.get("md" + x)]
            assert len(pay) == 1 and len(d) == 1, (p, c)
            out[p] = (k, pay[0], d[0], bool(c.get("mext")), bool(c.get("msrc")), 0.5 if c.get("mB") else 0.0)
        else:
            out[p] = (k,)
    return out
