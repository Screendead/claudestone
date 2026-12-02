"""The event encoding: a one-plane door as per-cell timelines of change entries, in CP-SAT.

Instead of every cell's state at every tick (machine.py), each cell has a short list of
entries, in order: a scheduled tick (S), a block event (E), a landing (B), the input flip
(F), its content replaced by another cell's piston (P), a note block or trapdoor following
its power (T). An entry carries one integer, its place in the run's order of actions,
pos = tick * 4R + phase * R + rank; the entries one action makes share its pos. The game's
queues are orders of stamps (pos of the cause, place in the cause's update cascade): for two
scheduled ticks, two block events or two landings, the earlier stamp runs first. What a
neighbour reads "as of" an action is found by comparing pos values. Rules and their stage
numbers are machine.py's; what is not encoded is infeasible (a refusal), never guessed.
"""

from .circuit import And, Circuit, Not, Or, Xor, use
from .machine import D_, DN, U_, nb, opp

SOL = ("ST", "QZ", "RB")
PK = tuple(f"P{d}{s}" for s in "01" for d in DN)
HK = tuple(f"H{d}{s}" for s in "01" for d in DN)
OBSK = tuple("O" + d for d in DN)
STATIC = ("OB", "NB", "TD") + OBSK + ("OS",)
CONTENT = ("AIR",) + SOL + PK + HK + ("MV",)
PAYK = SOL + PK + ("HD0", "HD1")
MOBILE = ("AIR",) + SOL + PK
MBITS = tuple("m" + k for k in PAYK) + tuple("md" + d for d in DN) + ("mext",)
CODES = 1 << 15
SHAPE = 2 << 6


def code(stage, dist=0, d=0, c2=0):
    return stage << 12 | dist << 8 | d << 4 | c2


class Gates(Circuit):
    """A Circuit whose AND gates are kept as gates, not clauses: CP-SAT takes each as two constraints."""

    def and_(self, xs):
        key = tuple(sorted(set(xs)))
        if len(key) == 1:
            return key[0]
        got = self._and.get(key)
        if got is None:
            if any(-x in key for x in key):
                return False
            got = self._and[key] = self.var()
        return got


class Model:
    def __init__(self, W, H, allowed, K, rise, fall, end, lmax=1, R=16, groups=False):
        self.W, self.H, self.allowed, self.K = W, H, allowed, K
        self.rise, self.fall, self.end, self.lmax, self.R = rise, fall, end, lmax, R
        self.TP = 4 * R
        self.POSMAX = (end + 1) * self.TP
        self.box = [(x, y) for y in range(1, H + 1) for x in range(1, W + 1)]
        self.inbox = set(self.box)
        self.c = use(Gates())
        self.ints, self.lins, self.groups, self.use_groups = [], [], {}, groups
        self.memo = {}
        self.count = {}

    # ------------------------------------------------------------ kernel
    def var(self):
        return self.c.var()

    def iv(self, lo, hi):
        self.ints.append((lo, hi))
        return len(self.ints) - 1

    def group(self, name):
        if not self.use_groups:
            return True
        g = self.groups.get(name)
        if g is None:
            g = self.groups[name] = self.var()
        return g

    def req(self, lit, name):
        if lit is True:
            return
        g = self.group(name)
        self.count[name] = self.count.get(name, 0) + 1
        if lit is False:
            self.c.clauses.append(() if g is True else (-g,))
        else:
            self.c.clauses.append((lit,) if g is True else (lit, -g))

    def clause(self, *lits):
        if not any(x is True for x in lits):
            self.c.clauses.append(tuple(x for x in lits if x is not False))

    def imp(self, a, b, name):
        self.req(Or(Not(a), b), name)

    def iff(self, a, b, name):
        self.req(Not(Xor(a, b)), name)

    def lin(self, enf, terms, lo, hi, name):
        """enf all true => lo <= sum(coef * int) <= hi (None: unbounded)."""
        enf = [e for e in enf if e is not True]
        if any(e is False for e in enf):
            return
        g = self.group(name)
        if g is not True:
            enf.append(g)
        self.count[name] = self.count.get(name, 0) + 1
        self.lins.append((enf, terms, lo, hi))

    def eq(self, enf, a, b, k, name):
        """a == b + k"""
        self.lin(enf, [(1, a), (-1, b)], k, k, name)

    def const(self, enf, a, k, name):
        self.lin(enf, [(1, a)], k, k, name)

    def exactly_one(self, lits, name):
        lits = [x for x in lits if x is not False]
        self.req(Or(*lits), name)
        for i, a in enumerate(lits):
            for b in lits[i + 1:]:
                self.req(Or(Not(a), Not(b)), name)

    # ------------------------------------------------------------ cells
    def capability(self):
        """cap[p]: the content kinds cell p can ever hold, by a fixpoint over pushes and pulls;
        self.dyn: the cells whose content can change at all."""
        cap = {p: {k for k in self.allowed[p] if k in MOBILE} for p in self.box}
        mob = {p for p in self.box if cap[p]}
        self.dyn = set()
        changed = True
        while changed:
            changed = False

            def add(p, ks):
                nonlocal changed
                if p in mob:
                    if p not in self.dyn or not set(ks) <= cap[p]:
                        changed = True
                    self.dyn.add(p)
                    cap[p] |= set(ks)

            for x in mob:
                for f in range(4):
                    for s in "01":
                        if f"P{DN[f]}{s}" not in cap[x]:
                            continue
                        add(x, ["MV"])
                        h, t = nb(x, f), nb(x, f, 2)
                        add(h, ["MV", f"H{DN[f]}{s}", "AIR"])
                        q = h
                        for j in range(1, self.lmax + 1):
                            if q not in mob or not (cap[q] & set(SOL + PK)):
                                break
                            n = nb(q, f)
                            add(q, ["MV", "AIR"])
                            add(n, {"MV"} | (cap[q] & set(SOL + PK)))
                            q = n
                        if s == "1" and t in mob and cap[t] & set(SOL + PK):
                            add(h, cap[t] & set(SOL + PK))
                            add(t, ["AIR"])
        return cap

    def make_cells(self):
        v = self.var
        self.cap = self.capability()
        self.kind, self.st, self.rec = {}, {}, {}
        for p in self.box:
            al = self.allowed[p]
            ks = {k: (True if len(al) == 1 else v()) for k in al}
            if len(al) > 1:
                self.exactly_one(list(ks.values()), "design")
            self.kind[p] = ks
            cap = self.cap[p]
            can_on = any(k in al for k in OBSK + ("OS", "NB", "TD"))
            s0 = {k: ks.get(k, False) for k in CONTENT + STATIC}
            s0.update({b: False for b in MBITS + ("on", "fx", "ext")})
            sts, recs = [s0], [None]
            for i in range(1, self.K[p] + 1):
                s = dict(s0)
                if p in self.dyn:
                    for k in cap:
                        s[k] = v()
                if "MV" in cap:
                    for b in MBITS:
                        s[b] = v()
                if cap & set(PK):
                    s["ext"] = v()
                if can_on:
                    s["on"] = v()
                if "OS" in al:
                    s["fx"] = v()
                types = {t: False for t in "FSEBPT"}
                if "OS" in al:
                    types["F"] = v()
                if any(k in al for k in OBSK + ("OS",)):
                    types["S"] = v()
                if any(k in al for k in ("NB", "TD")):
                    types["T"] = v()
                if cap & set(PK):
                    types["E"] = v()
                if "MV" in cap:
                    types["B"] = v()
                if p in self.dyn:
                    types["P"] = v()
                r = {"used": Or(*types.values()), "typ": types, "pos": self.iv(0, self.POSMAX), "tick": self.iv(0, self.end + 1),
                     "off": self.iv(0, self.TP - 1), "cpos": self.iv(0, self.POSMAX), "code": self.iv(0, CODES - 1),
                     "stamp": self.iv(0, self.POSMAX * CODES + CODES), "scode": self.iv(0, CODES - 1), "vis": False,
                     "ev": {e: (v() if types["E"] is not False else False) for e in "X12"}, "mk": self.iv(0, self.lmax + 1)}
                sts.append(s)
                recs.append(r)
            self.st[p], self.rec[p] = sts, recs

    def frame(self):
        R, TP = self.R, self.TP
        for p in self.box:
            for i in range(1, self.K[p] + 1):
                r, s, b = self.rec[p][i], self.st[p][i], self.st[p][i - 1]
                t, used = r["typ"], r["used"]
                self.lin([], [(1, r["pos"]), (-TP, r["tick"]), (-1, r["off"])], 0, 0, "pos")
                self.lin([], [(1, r["stamp"]), (-CODES, r["cpos"]), (-1, r["code"])], 0, 0, "stamp")
                self.const([Not(used)], r["pos"], self.POSMAX, "unused")
                self.lin([used], [(1, r["tick"])], 0, self.end, "horizon")
                if i > 1:
                    self.imp(used, self.rec[p][i - 1]["used"], "prefix")
                    self.lin([used], [(1, r["pos"]), (-1, self.rec[p][i - 1]["pos"])], 1, None, "increasing")
                ty = [x for x in t.values() if x is not False]
                for a in range(len(ty)):
                    for c in ty[a + 1:]:
                        self.req(Or(Not(ty[a]), Not(c)), "one-type")
                for ph, nm in enumerate("FSEB"):
                    self.lin([t[nm]], [(1, r["off"])], ph * R, 0 if nm == "F" else ph * R + R - 1, "phase")
                ks = self.kind[p]
                self.imp(t["S"], Or(*[ks.get(k, False) for k in OBSK + ("OS",)]), "type-kind")
                self.imp(t["F"], ks.get("OS", False), "type-kind")
                self.imp(t["T"], Or(ks.get("NB", False), ks.get("TD", False)), "type-kind")
                self.imp(Or(t["E"], t["B"], t["P"]), Or(*[ks.get(k, False) for k in MOBILE]), "type-kind")
                content_same = Or(Not(used), t["S"], t["T"], t["F"])
                for k in CONTENT + MBITS + ("ext",):
                    if s[k] is not b[k]:
                        self.imp(content_same, Not(Xor(s[k], b[k])), "frame")
                if s["on"] is not False:
                    self.iff(s["on"], Xor(b["on"], Or(t["S"], t["T"])), "on")
                if s["fx"] is not False:
                    self.iff(s["fx"], Xor(b["fx"], t["F"]), "fx")
                if p in self.dyn:
                    self.exactly_one([s[k] for k in CONTENT] + [ks.get(k, False) for k in STATIC], "one-content")
                for bname in MBITS:
                    self.imp(s[bname], s["MV"], "mv-bits")
                self.imp(s["ext"], Or(*[s[k] for k in PK]), "ext-piston")
                if s["MV"] is not False:
                    for grp in ([s["m" + k] for k in PAYK], [s["md" + d] for d in DN]):
                        self.imp(s["MV"], Or(*grp), "mv-one")
                        g2 = [x for x in grp if x is not False]
                        for a in range(len(g2)):
                            for c in g2[a + 1:]:
                                self.req(Or(Not(g2[a]), Not(c)), "mv-one")
                ev = [r["ev"][e] for e in "X12"]
                self.imp(t["E"], Or(*ev), "event-kind")
                for a in range(3):
                    self.imp(ev[a], t["E"], "event-kind")
                    for c in ev[a + 1:]:
                        self.req(Or(Not(ev[a]), Not(c)), "event-kind")

    # ------------------------------------------------------------ order and reads
    def le(self, u, v):
        """pos(u) <= pos(v), u and v entries (cell, index); index 0 is the placement."""
        if u[1] == 0:
            return True
        if v[1] == 0:
            return False
        if u[0] == v[0]:
            return u[1] <= v[1]
        k = (u, v)
        x = self.memo.get(k)
        if x is None:
            x = self.memo[k] = self.var()
            pu, pv = self.rec[u[0]][u[1]]["pos"], self.rec[v[0]][v[1]]["pos"]
            self.lin([x], [(1, pu), (-1, pv)], None, 0, "le")
            self.lin([Not(x)], [(1, pu), (-1, pv)], 1, None, "le")
        return x

    def lt(self, u, v):
        return Not(self.le(v, u))

    def sel(self, ref, r, j, after):
        """Entry j of cell r is its latest at or before (after) or strictly before (not after) entry ref."""
        x, i = ref
        if r == x:
            return j == (i if after else i - 1)
        k = ("sel", ref, r, j, after)
        got = self.memo.get(k)
        if got is None:
            f = (lambda jj: self.le((r, jj), ref)) if after else (lambda jj: self.lt((r, jj), ref))
            got = self.memo[k] = And(f(j), Not(f(j + 1)) if j < self.K[r] else True)
        return got

    def pred(self, r, j, name):
        k = ("pred", r, j, name)
        got = self.memo.get(k)
        if got is None:
            s = self.st[r][j]
            if name == "cond":
                got = Or(s["ST"], s["QZ"], s["OB"], s["NB"])
            elif name == "push":
                got = Or(s["ST"], s["QZ"], s["RB"], And(Not(s["ext"]), Or(*[s[x] for x in PK])))
            elif name == "exo":
                got = Or(s["NB"], s["TD"], s["OS"], *[s[x] for x in OBSK])
            elif name == "pist":
                got = Or(*[s[x] for x in PK])
            elif name == "stk":
                got = Or(*[s[x] for x in PK if x[2] == "1"])
            elif name == "osfx":
                got = And(s["OS"], s["fx"])
            elif name == "payP":
                got = Or(*[s["m" + x] for x in PK])
            elif name[:3] == "isp":
                got = Or(s[f"P{name[3]}0"], s[f"P{name[3]}1"])
            elif name[:4] == "emit":  # output towards direction name[4]
                got = And(s["O" + DN[opp(DN.index(name[4]))]], s["on"])
            elif name[:3] == "mvx":
                got = And(s["MV"], s["md" + name[3]], s["mext"])
            else:
                got = s[name]
            self.memo[k] = got
        return got

    def P(self, ref, r, name, after=True):
        """Predicate `name` of cell r as of entry ref (after it, or just before it)."""
        if r not in self.inbox:
            ring = 0 <= r[0] <= self.W + 1 and 0 <= r[1] <= self.H + 1
            return ring and name == "AIR"
        k = ("P", ref, r, name, after)
        got = self.memo.get(k)
        if got is None:
            vals = [self.pred(r, j, name) for j in range(self.K[r] + 1)]
            if all(x is vals[0] for x in vals) or r == ref[0]:
                got = vals[(ref[1] if after else ref[1] - 1) if r == ref[0] else 0]
            else:
                # one of the sel literals holds, so this defines the value
                got = self.var()
                for j in range(self.K[r] + 1):
                    sl = self.sel(ref, r, j, after)
                    self.clause(Not(sl), Not(vals[j]), got)
                    self.clause(Not(sl), vals[j], Not(got))
            self.memo[k] = got
        return got

    def strong(self, ref, n, after):
        c = self.P(ref, n, "cond", after)
        if c is False:
            return False
        return And(c, Or(*[self.P(ref, nb(n, d), "emit" + DN[opp(d)], after) for d in range(4)]))

    def sig(self, ref, p, d, after):
        k = ("sig", ref, p, d, after)
        got = self.memo.get(k)
        if got is None:
            n = nb(p, d)
            got = self.memo[k] = Or(self.P(ref, n, "emit" + DN[opp(d)], after), self.strong(ref, n, after), self.P(ref, n, "RB", after))
        return got

    def pw(self, ref, p, f, after):
        k = ("pw", ref, p, f, after)
        got = self.memo.get(k)
        if got is None:
            up = nb(p, U_)
            got = self.memo[k] = Or(*[self.sig(ref, p, d, after) for d in range(4) if d != f],
                                    *[self.sig(ref, up, d, after) for d in (0, 1, U_)], self.P(ref, up, "osfx", after))
        return got

    def line(self, ref, x, f, after):
        """A push from x in direction f as of ref: ({n: exactly n blocks then air}, it meets a block
        the encoding does not move, it is longer than lmax)."""
        k = ("line", ref, x, f, after)
        got = self.memo.get(k)
        if got is None:
            n_, run, exo = {}, True, False
            for n in range(self.lmax + 1):
                c = nb(x, f, n + 1)
                n_[n] = And(run, self.P(ref, c, "AIR", after))
                exo = Or(exo, And(run, self.P(ref, c, "exo", after)))
                run = And(run, self.P(ref, c, "push", after))
            got = self.memo[k] = (n_, exo, run)
        return got

    # ------------------------------------------------------------ pistons: an event runs, a block lands
    def execs(self):
        self.ex = {}
        for x in self.box:
            if not (self.cap[x] & set(PK)) and "MV" not in self.cap[x]:
                continue
            for i in range(1, self.K[x] + 1):
                r, s, b, a = self.rec[x][i], self.st[x][i], self.st[x][i - 1], (x, i)
                tE, tB = r["typ"]["E"], r["typ"]["B"]
                e = {"xe": False, "xr": False, "xe_fn": {f: {} for f in range(4)}, "r": {}, "hmv": {}, "rem": {}, "pull": {}, "fin": {}, "finP": {}}
                if tE is not False:
                    self.imp(tE, self.pred(x, i - 1, "pist"), "event-on-piston")
                    stk = self.pred(x, i - 1, "stk")
                    for f in range(4):
                        pf = self.pred(x, i - 1, "isp" + DN[f])
                        if pf is False:
                            continue
                        pw = self.pw(a, x, f, False)
                        ax = And(tE, r["ev"]["X"], pf, Not(b["ext"]), pw)
                        n_, exo, long_ = self.line(a, x, f, False)
                        self.req(Not(And(ax, exo)), "exotic")
                        self.req(Not(And(ax, long_)), "long-line")
                        for n, lit in n_.items():
                            if nb(x, f, n + 1) not in self.inbox:
                                self.req(Not(And(ax, lit)), "escape")
                            else:
                                e["xe_fn"][f][n] = And(ax, lit)
                        rf = And(tE, Or(r["ev"]["1"], r["ev"]["2"]), pf, b["ext"], Not(pw))
                        h, t = nb(x, f), nb(x, f, 2)
                        hm, mv2 = self.P(a, h, "MV", False), self.P(a, t, "mvx" + DN[f], False)
                        sr = And(rf, stk)
                        self.req(Not(And(sr, r["ev"]["1"], self.P(a, t, "exo", False))), "exotic")
                        self.req(Not(And(sr, mv2, Not(hm))), "E-head")
                        e["r"][f] = rf
                        e["pull"][f] = And(sr, r["ev"]["1"], Not(mv2), self.P(a, t, "push", False))
                        e["fin"][f] = And(sr, mv2)
                        e["finP"][f] = And(e["fin"][f], self.P(a, t, "payP", False))
                        e["hmv"][f] = And(rf, hm)
                        e["rem"][f] = And(rf, Not(e["pull"][f]), Not(e["fin"][f]), Not(hm))
                        # the base becomes a moving block carrying the piston
                        self.imp(rf, And(s["MV"], s["md" + DN[f]], Not(s["mext"])), "retract-base")
                        for k in PK:
                            self.imp(rf, Not(Xor(s["m" + k], b[k])), "retract-base")
                        self.const([rf], r["mk"], 0, "retract-base")
                    e["xe"] = Or(*[lit for f in range(4) for lit in e["xe_fn"][f].values()])
                    e["xr"] = Or(*e["r"].values())
                    same = And(tE, Not(e["xr"]))
                    for k in CONTENT + MBITS:
                        if s[k] is not b[k]:
                            self.imp(same, Not(Xor(s[k], b[k])), "event-keeps")
                    self.imp(tE, Not(Xor(s["ext"], And(Not(e["xr"]), Or(b["ext"], e["xe"])))), "event-ext")
                    self.const([e["xe"]], r["scode"], code(4) | SHAPE, "scode")
                    self.const([e["xr"]], r["scode"], code(3) | SHAPE, "scode")
                if tB is not False:
                    self.imp(tB, b["MV"], "landing")
                    for k in SOL + PK:
                        self.imp(tB, Not(Xor(s[k], b["m" + k])), "landing")
                    for d in range(4):
                        for sx in "01":
                            hd = And(b["mHD" + sx], b["md" + DN[d]])
                            self.imp(tB, Not(Xor(s[f"H{DN[d]}{sx}"], hd)), "landing")
                            base = nb(x, opp(d))
                            self.req(Not(And(tB, hd, Not(And(self.P(a, base, f"P{DN[d]}{sx}", False), self.P(a, base, "ext", False))))), "B-head")
                    self.imp(tB, And(Not(s["AIR"]), Not(s["MV"]), Not(s["ext"])), "landing")
                    pr = self.rec[x][i - 1]
                    if pr is None:
                        self.req(Not(tB), "landing")
                    else:
                        self.eq([tB], r["tick"], pr["tick"], 2, "landing-time")
                        self.eq([tB], r["cpos"], pr["pos"], 0, "landing-time")
                        self.eq([tB], r["code"], pr["mk"], 0, "landing-time")
                    self.const([tB], r["scode"], code(2) | SHAPE, "scode")
                if s["MV"] is not False:
                    # a moving block lands, unless a retraction takes it first
                    if i == self.K[x]:
                        self.req(Not(s["MV"]), "budget")
                    else:
                        nx = self.rec[x][i + 1]
                        self.imp(s["MV"], Or(nx["typ"]["B"], nx["typ"]["P"]), "mv-next")
                        self.lin([s["MV"], nx["typ"]["P"]], [(1, nx["tick"]), (-1, r["tick"])], None, 2, "mv-next")
                r["vis"] = Or(r["typ"]["S"], r["typ"]["T"], tB, r["typ"]["P"], e["xe"], e["xr"])
                self.const([r["typ"]["S"]], r["scode"], SHAPE, "scode")
                self.ex[a] = e
        for x in self.box:
            for i in range(1, self.K[x] + 1):
                r = self.rec[x][i]
                if (x, i) not in self.ex:
                    r["vis"] = Or(r["typ"]["S"], r["typ"]["T"])
                    self.const([r["typ"]["S"]], r["scode"], SHAPE, "scode")

    # ------------------------------------------------------------ observers and the input
    def observers(self):
        for y in self.box:
            ks, J = self.kind[y], self.K[y] // 2
            for f in range(4):
                kf = ks.get("O" + DN[f], False)
                if kf is False:
                    continue
                w, dw = nb(y, f), opp(f)
                wk = range(1, self.K[w] + 1) if w in self.inbox else ()
                if self.K[y] % 2:
                    self.imp(kf, Not(self.rec[y][self.K[y]]["used"]), "obs-pulse")
                for j in range(J + 1):
                    g = [And(self.rec[w][k]["used"], self.rec[w][k]["vis"], self.lt((y, 2 * j), (w, k))) for k in wk]
                    if j == J:
                        for x in g:
                            self.req(Or(Not(kf), Not(x)), "budget")
                        break
                    on, off = self.rec[y][2 * j + 1], self.rec[y][2 * j + 2]
                    self.imp(kf, Not(Xor(on["used"], Or(*g))), "obs-pulse")
                    self.imp(kf, Not(Xor(on["used"], off["used"])), "obs-pulse")
                    earlier = False
                    for k, gk in zip(wk, g):
                        sel = And(kf, gk, Not(earlier))
                        earlier = Or(earlier, gk)
                        wr = self.rec[w][k]
                        self.eq([sel], on["tick"], wr["tick"], 2, "obs-cause")
                        self.eq([sel], on["cpos"], wr["pos"], 0, "obs-cause")
                        self.eq([sel, Not(wr["typ"]["T"])], on["code"], wr["scode"], dw << 4, "obs-code")
                        self.eq([sel, wr["typ"]["T"]], on["code"], wr["scode"], 5 + dw, "obs-code")
                    u = And(kf, on["used"])
                    self.eq([u], off["tick"], on["tick"], 2, "obs-off")
                    # A change in the on-tick's own tick, before it runs, finds no tick pending and
                    # schedules the next one: the off-tick then takes that change's place in the queue.
                    rearmed = False
                    for k in wk:
                        wr = self.rec[w][k]
                        cand = And(u, wr["used"], wr["vis"], self.lt((w, k), (y, 2 * j + 1)))
                        if cand is False:
                            continue
                        ge = self.var()
                        self.lin([cand, ge], [(1, wr["tick"]), (-1, on["tick"])], 0, None, "obs-rearm")
                        self.lin([cand, Not(ge)], [(1, wr["tick"]), (-1, on["tick"])], None, -1, "obs-rearm")
                        first = And(cand, ge, Not(rearmed))
                        rearmed = Or(rearmed, And(cand, ge))
                        self.eq([first], off["cpos"], wr["pos"], 0, "obs-rearm")
                        self.eq([first, Not(wr["typ"]["T"])], off["code"], wr["scode"], dw << 4, "obs-rearm")
                        self.eq([first, wr["typ"]["T"]], off["code"], wr["scode"], 5 + dw, "obs-rearm")
                    own = And(u, Not(rearmed))
                    self.eq([own], off["cpos"], on["pos"], 0, "obs-off")
                    self.const([own], off["code"], code(1), "obs-off")

    def input(self):
        os_ = [self.kind[p].get("OS", False) for p in self.box]
        self.exactly_one(os_, "one-input")
        for p in self.box:
            k = self.kind[p].get("OS", False)
            if k is False:
                continue
            if self.K[p] < 6:
                self.req(Not(k), "budget")
                continue
            rs = self.rec[p]
            for i, (ty, tick) in enumerate((("F", self.rise), ("S", self.rise + 2), ("S", self.rise + 4),
                                            ("F", self.fall), ("S", self.fall + 2), ("S", self.fall + 4)), 1):
                self.imp(k, rs[i]["typ"][ty], "input")
                self.const([k], rs[i]["tick"], tick, "input")
                if ty == "S":
                    self.eq([k], rs[i]["cpos"], rs[i - 1]["pos"], 0, "input")
                    self.const([k], rs[i]["code"], 0 if rs[i - 1]["typ"]["F"] is not False and i in (2, 5) else code(1), "input")
            for i in range(7, self.K[p] + 1):
                self.imp(k, Not(rs[i]["used"]), "input")

    # ------------------------------------------------------------ what an action updates
    def emissions(self):
        self.em = {}
        for x in self.box:
            ks = self.kind[x]
            for i in range(1, self.K[x] + 1):
                t, out = self.rec[x][i]["typ"], []
                for f in range(4):
                    lit = And(t["S"], ks.get("O" + DN[f], False))
                    out.append(("nself", nb(x, opp(f)), lit, 2, 0))
                    out.append(("nem", nb(x, opp(f)), lit, 3, 0))
                out.append(("nem", x, t["F"], 0, 0))
                e = self.ex.get((x, i))
                if e:
                    out.append(("nem", x, e["xe"], 3, 0))
                    out.append(("nem", x, e["xr"], 2, 0))
                    for f in range(4):
                        for n, lit in e["xe_fn"][f].items():
                            out.append(("nem", nb(x, f), lit, 2, 0))
                            for j in range(1, n + 1):
                                out.append(("nem", nb(x, f, j), lit, 1, n + 1 - j))
                        if f in e["r"]:
                            h, t2 = nb(x, f), nb(x, f, 2)
                            out.append(("nem", h, e["hmv"][f], 0, 0))
                            out.append(("nem", h, e["rem"][f], 4, 0))
                            out.append(("nem", t2, e["pull"][f], 6, 0))
                            out.append(("nself", t2, e["finP"][f], 4, 0))
                            out.append(("nem", t2, e["fin"][f], 5, 0))
                    if t["B"] is not False:
                        out.append(("nself", x, And(t["B"], self.pred(x, i - 1, "payP")), 0, 0))
                        out.append(("nem", x, t["B"], 1, 0))
                out = [o for o in out if o[2] is not False]
                if out:
                    self.em[(x, i)] = out

    def same_action(self, L, u, a, name):
        self.imp(L, self.le(u, a), name)
        self.imp(L, self.le(a, u), name)

    def cascades(self):
        self.tlinks, self.elinks = {}, {}
        for a, ems in self.em.items():
            x, i = a
            ra = self.rec[x][i]
            cands = {}
            for order, (kind, c, lit, stage, dist) in enumerate(ems):
                if kind == "nself":
                    if c in self.inbox:
                        cands.setdefault(c, []).append((stage, 0, 0, order, lit, dist, c))
                else:
                    for d in range(4):
                        p = nb(c, d)
                        if p in self.inbox:
                            cands.setdefault(p, []).append((stage, 1, d, order, lit, dist, c))
            u1 = {}
            for p, cs in cands.items():
                cs.sort(key=lambda z: z[:4])
                earlier, sels = False, []
                for (stage, _, d, _, lit, dist, src) in cs:
                    sels.append((And(lit, Not(earlier)), stage, d, code(stage, dist, d), src))
                    earlier = Or(earlier, lit)
                u1[p] = (earlier, sels)
            # note blocks and trapdoors follow their power
            togs = {}
            for p, (anyu, sels) in u1.items():
                ks = self.kind[p]
                nt = Or(ks.get("NB", False), ks.get("TD", False))
                if nt is False:
                    continue
                want = Or(*[self.sig(a, p, d, True) for d in range(4)])
                tg = And(nt, anyu, Xor(self.P(a, p, "on", False), want))
                if tg is False:
                    continue
                togs[p] = tg
                tc = self.iv(0, CODES - 1)
                for (s_, stage, d, cd, src) in sels:
                    self.const([tg, s_], tc, cd, "tog-code")
                for j in range(self.K[p] + 1):
                    L = And(tg, self.sel(a, p, j, False))
                    if L is False:
                        continue
                    if j == self.K[p]:
                        self.req(Not(L), "budget")
                        continue
                    r = self.rec[p][j + 1]
                    self.tlinks.setdefault((p, j + 1), []).append(L)
                    self.imp(L, r["typ"]["T"], "tog-link")
                    self.same_action(L, (p, j + 1), a, "tog-link")
                    self.eq([L], r["scode"], tc, 0, "tog-code")
            # pistons check their power when updated
            for p in set(u1) | {nb(m, d) for m in togs for d in range(4)}:
                if p not in self.inbox or not (self.cap[p] & set(PK)):
                    continue
                ups = [(stage, d, 0, s_, cd, src) for (s_, stage, d, cd, src) in u1.get(p, (False, ()))[1]]
                for d in range(4):
                    m = nb(p, opp(d))
                    if m in togs:
                        t = And(togs[m], self.kind[m].get("NB", False))
                        ups += [(stage, dm, 1 + d, And(t, s_), cd + 1 + d, src) for (s_, stage, dm, cd, src) in u1[m][1]]
                ups = sorted([u for u in ups if u[3] is not False], key=lambda u: u[:3])
                if not ups:
                    continue
                by = {}
                for u in ups:
                    by.setdefault(u[0], {}).setdefault(u[5], []).append(u[3])
                for srcs in by.values():
                    any_ = [Or(*lits) for lits in srcs.values()]
                    for n1, u in enumerate(any_):
                        for w in any_[n1 + 1:]:
                            self.req(Or(Not(u), Not(w)), "check-order")
                earlier, firsts = False, []
                for u in ups:
                    firsts.append((And(u[3], Not(earlier)), u[4]))
                    earlier = Or(earlier, u[3])
                anyu = earlier
                wants = {"X": False, "1": False, "2": False}
                for f in range(4):
                    isp = self.P(a, p, "isp" + DN[f], True)
                    if isp is False:
                        continue
                    ext, pw = self.P(a, p, "ext", True), self.pw(a, p, f, True)
                    wx = And(isp, anyu, Not(ext), pw)
                    if wx is not False:
                        n_, exo, long_ = self.line(a, p, f, True)
                        self.req(Not(And(wx, exo)), "exotic")
                        self.req(Not(And(wx, long_)), "long-line")
                        wants["X"] = Or(wants["X"], And(wx, Or(*n_.values())))
                    rr = And(isp, anyu, ext, Not(pw))
                    if rr is not False:
                        two = self.P(a, nb(p, f, 2), "mvx" + DN[f], True)
                        self.req(Not(And(rr, two, ra["typ"]["B"])), "B-retract-moving")
                        wants["1"] = Or(wants["1"], And(rr, Not(two)))
                        wants["2"] = Or(wants["2"], And(rr, two))
                if all(w is False for w in wants.values()):
                    continue
                fc = self.iv(0, CODES - 1)
                for fl, cd in firsts:
                    self.const([fl], fc, cd, "event-code")
                for j in range(self.K[p] + 1):
                    s_j = self.sel(a, p, j, True)
                    W = {e: And(wants[e], s_j) for e in "X12"}
                    Wany = Or(*W.values())
                    if Wany is False:
                        continue
                    if j == self.K[p]:
                        self.req(Not(Wany), "budget")
                        continue
                    r = self.rec[p][j + 1]
                    self.imp(Wany, r["typ"]["E"], "event-queued")
                    for e in "X12":
                        self.imp(W[e], r["ev"][e], "event-queued")
                    self.lin([Wany], [(1, r["cpos"]), (-1, ra["pos"])], None, 0, "event-first")
                    L = self.var()
                    self.imp(L, Wany, "event-link")
                    self.elinks.setdefault((p, j + 1), []).append(L)
                    self.eq([L], r["cpos"], ra["pos"], 0, "event-link")
                    self.eq([L, Not(ra["typ"]["B"])], r["tick"], ra["tick"], 0, "event-time")
                    self.eq([L, ra["typ"]["B"]], r["tick"], ra["tick"], 1, "event-time")
                    self.eq([L], r["code"], fc, 0, "event-code")
        for p in self.box:
            for i in range(1, self.K[p] + 1):
                t = self.rec[p][i]["typ"]
                self.imp(t["T"], Or(*self.tlinks.get((p, i), ())), "tog-cause")
                self.imp(t["E"], Or(*self.elinks.get((p, i), ())), "event-cause")

    # ------------------------------------------------------------ content replaced by another cell's piston
    def passive(self):
        plinks = {}
        for q in self.box:
            if q not in self.dyn:
                continue
            for f in range(4):
                D = DN[f]
                for j in range(1, self.lmax + 2):
                    x = nb(q, opp(f), j)
                    if x not in self.inbox:
                        continue
                    for ia in range(1, self.K[x] + 1):
                        e = self.ex.get((x, ia))
                        if not e or f not in e["r"] and not e["xe_fn"][f]:
                            continue
                        a = (x, ia)
                        cases = []  # (lit, effect)
                        for n, lit in e["xe_fn"][f].items():
                            if n >= j - 1:
                                cases.append((lit, ("inc", n + 1 - j)))
                        if j == 1 and f in e["r"]:
                            cases.append((And(e["r"][f], e["pull"][f]), ("pulled",)))
                            cases.append((And(e["r"][f], Not(e["pull"][f])), ("gone",)))
                        if j == 2 and f in e["r"]:
                            cases.append((e["pull"][f], ("taken",)))
                            cases.append((e["fin"][f], ("fin",)))
                        cases = [c for c in cases if c[0] is not False]
                        if not cases:
                            continue
                        chg = Or(*[c[0] for c in cases])
                        for i in range(self.K[q] + 1):
                            sl = self.sel(a, q, i, False)
                            L = And(chg, sl)
                            if L is False:
                                continue
                            if i == self.K[q]:
                                self.req(Not(L), "budget")
                                continue
                            r, s, b = self.rec[q][i + 1], self.st[q][i + 1], self.st[q][i]
                            plinks.setdefault((q, i + 1), []).append(L)
                            self.imp(L, r["typ"]["P"], "pv-link")
                            self.same_action(L, (q, i + 1), a, "pv-link")
                            for lit, eff in cases:
                                c = And(lit, sl)
                                if c is False:
                                    continue
                                if eff[0] == "inc":
                                    self.imp(c, And(s["MV"], s["md" + D], s["mext"]), "pushed")
                                    if j == 1:
                                        for sx in "01":
                                            self.imp(c, Not(Xor(s["mHD" + sx], self.st[x][ia - 1][f"P{D}{sx}"])), "pushed")
                                    else:
                                        src = nb(q, opp(f))
                                        for k in SOL + PK:
                                            self.imp(c, Not(Xor(s["m" + k], self.P(a, src, k, False))), "pushed")
                                    self.const([c], r["scode"], code(0, eff[1]) | SHAPE, "scode")
                                    self.const([c], r["mk"], eff[1], "pushed")
                                elif eff[0] == "pulled":
                                    self.imp(c, And(s["MV"], s["md" + D], Not(s["mext"])), "pulled")
                                    for k in SOL + PK:
                                        self.imp(c, Not(Xor(s["m" + k], self.P(a, nb(q, f), k, False))), "pulled")
                                    self.const([c], r["mk"], 1, "pulled")
                                    hm = e["hmv"][f]
                                    self.const([c, hm], r["scode"], code(1) | SHAPE, "scode")
                                    self.const([c, Not(hm)], r["scode"], code(4) | SHAPE, "scode")
                                elif eff[0] == "gone":
                                    self.imp(c, s["AIR"], "head-gone")
                                    hm = e["hmv"][f]
                                    self.const([c, hm], r["scode"], code(1) | SHAPE, "scode")
                                    self.const([c, Not(hm)], r["scode"], code(5) | SHAPE, "scode")
                                elif eff[0] == "taken":
                                    self.imp(c, s["AIR"], "taken")
                                    self.const([c], r["scode"], code(5) | SHAPE, "scode")
                                else:
                                    for k in SOL + PK:
                                        self.imp(c, Not(Xor(s[k], b["m" + k])), "set-down")
                                    self.imp(c, And(Not(s["MV"]), Not(s["AIR"]), Not(s["ext"])), "set-down")
                                    self.const([c], r["scode"], code(6) | SHAPE, "scode")
        for p in self.box:
            for i in range(1, self.K[p] + 1):
                self.imp(self.rec[p][i]["typ"]["P"], Or(*plinks.get((p, i), ())), "pv-cause")

    # ------------------------------------------------------------ the queues' orders
    def orders(self):
        recs = [(p, i) for p in self.box for i in range(1, self.K[p] + 1)]
        prim = {u: Or(*[self.rec[u[0]][u[1]]["typ"][t] for t in "FSEB"]) for u in recs}
        for n1, u in enumerate(recs):
            ru = self.rec[u[0]][u[1]]
            if prim[u] is False:
                continue
            for v in recs[n1 + 1:]:
                rv = self.rec[v[0]][v[1]]
                if prim[v] is False:
                    continue
                same = Or(*[And(ru["typ"][t], rv["typ"][t]) for t in "SEB"])
                if same is False and u[0] != v[0]:
                    continue  # never in one phase, so never at one pos
                if u[0] == v[0]:
                    self.lin([same], [(1, ru["stamp"]), (-1, rv["stamp"])], None, -1, "queue-order")
                    continue
                both = And(prim[u], prim[v])
                self.req(Not(And(both, self.le(u, v), self.le(v, u))), "one-action")
                if same is not False:
                    self.lin([same, self.le(u, v)], [(1, ru["stamp"]), (-1, rv["stamp"])], None, -1, "queue-order")
                    self.lin([same, self.le(v, u)], [(1, rv["stamp"]), (-1, ru["stamp"])], None, -1, "queue-order")

    def instruments(self):
        """A note block is placed with the instrument of the block under it, and that block never
        changes kind enough to change it (a change would show to an observer): refused, not encoded."""
        def drum(s):
            return Or(s["ST"], s["QZ"], s["OB"], s["OS"], *[s[x] for x in OBSK])
        for q in self.box:
            nbk, b = self.kind[q].get("NB", False), nb(q, D_)
            if nbk is False or b not in self.dyn:
                continue
            for j in range(1, self.K[b] + 1):
                self.imp(nbk, Not(Xor(drum(self.st[b][j]), drum(self.st[b][0]))), "instrument")

    # ------------------------------------------------------------ the door
    def door(self, doorway):
        """Opens: every doorway cell is air when the input falls, and nothing is pending then.
        Closes: every cell ends as it was placed, with nothing pending by `end`."""
        a = self.fall - 2
        self.rec["FALL"] = [None, {"pos": self.iv(self.fall * self.TP, self.fall * self.TP)}]
        for p in self.box:
            for i in range(1, self.K[p] + 1):
                r = self.rec[p][i]
                late = self.var()
                self.lin([r["used"], Not(late)], [(1, r["tick"])], None, a, "halves")
                self.lin([r["used"], late], [(1, r["tick"])], self.fall, None, "halves")
                self.lin([late, Or(r["typ"]["S"], r["typ"]["B"])], [(1, r["tick"])], self.fall + 2, None, "halves")
            s, s0 = self.st[p][self.K[p]], self.st[p][0]
            for k in s:
                if s[k] is not s0[k]:
                    self.iff(s[k], s0[k], "returns")
        for d in doorway:
            self.req(self.P(("FALL", 1), d, "AIR", False), "opens")

    def build(self, doorway=None):
        self.sizes = {}
        for step in (self.make_cells, self.frame, self.execs, self.observers, self.input, self.emissions, self.cascades,
                     self.passive, self.orders, self.instruments) + ((lambda: self.door(doorway),) if doorway else ()):
            n, c, li = self.c.n, len(self.c.clauses), len(self.lins)
            step()
            self.sizes[getattr(step, "__name__", "door")] = (self.c.n - n, len(self.c.clauses) - c, len(self.lins) - li)
        return self

    # ------------------------------------------------------------ witness, solving, decoding
    def pin(self, entries, cells=None):
        """entries: {cell: [(tick, type letter[, view, machine bits])]}, a run's entries in order
        (trace.entries); cells: only these (all by default). With machine bits, the state too."""
        for p in self.box if cells is None else cells:
            got = entries.get(p, [])
            if len(got) > self.K[p]:
                raise ValueError(f"{p}: {len(got)} entries, budget {self.K[p]}")
            for i in range(1, self.K[p] + 1):
                r = self.rec[p][i]
                if i > len(got):
                    self.req(Not(r["used"]), f"witness {p}")
                else:
                    self.req(r["typ"][got[i - 1][1]], f"witness {p}")
                    self.const([], r["tick"], got[i - 1][0], f"witness {p}")
                    if len(got[i - 1]) > 3:
                        for k, x in self.st[p][i].items():
                            self.req(x if got[i - 1][3].get(k) is True else Not(x), f"witness {p}")

    def differs(self, entries, actions):
        """Requires a run other than the given one: some entry unused, typed, timed or left in
        another state, or two of its consecutive actions the other way round."""
        alts = []
        for p in self.box:
            got = entries.get(p, [])
            for i in range(1, self.K[p] + 1):
                r = self.rec[p][i]
                if i > len(got):
                    alts.append(r["used"])
                    continue
                tick, ty, _, bits = got[i - 1]
                lo, hi = self.var(), self.var()
                self.lin([lo], [(1, r["tick"])], None, tick - 1, "differs")
                self.lin([hi], [(1, r["tick"])], tick + 1, None, "differs")
                alts += [Not(r["typ"][ty]), lo, hi]
                alts += [x if bits.get(k) is not True else Not(x) for k, x in self.st[p][i].items()]
        seq, seen = [], {}
        for a in actions:
            p = a["cell"]
            prim = [i for i, g in enumerate(entries[p], 1) if g[1] in "FSEB"]
            seq.append((p, prim[seen.get(p, 0)]))
            seen[p] = seen.get(p, 0) + 1
        for u, v in zip(seq, seq[1:]):
            alts.append(self.le(v, u))
        self.req(Or(*alts), "differs")

    def cp(self):
        from ortools.sat.python import cp_model
        m = cp_model.CpModel()
        bv = [None, None] + [m.NewBoolVar("") for _ in range(self.c.n - 1)]
        self._lit = lambda x: bv[x] if x > 0 else bv[-x].Not()
        false = m.NewConstant(0)
        for cl in self.c.clauses:
            m.AddBoolOr([self._lit(x) for x in cl] or [false])
        for key, v in self.c._and.items():
            m.AddBoolAnd([self._lit(x) for x in key]).OnlyEnforceIf(self._lit(v))
            m.AddBoolOr([self._lit(v)] + [self._lit(-x) for x in key])
        self.c.clauses = []
        self.c._and.clear()
        self.memo.clear()
        self._ivs = ivs = [m.NewIntVar(lo, hi, "") for lo, hi in self.ints]
        big = self.POSMAX * CODES * 4
        for enf, terms, lo, hi in self.lins:
            ct = m.AddLinearConstraint(cp_model.LinearExpr.WeightedSum([ivs[v] for _, v in terms], [c for c, _ in terms]),
                                       -big if lo is None else lo, big if hi is None else hi)
            if enf:
                ct.OnlyEnforceIf([self._lit(e) for e in enf])
        self.lins = []
        if self.groups:
            m.AddAssumptions([self._lit(g) for g in self.groups.values()])
        return m

    def solve(self, seconds=60, workers=1, log=False, presolve=True):
        from ortools.sat.python import cp_model
        m = self.cp()
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds = seconds
        s.parameters.num_workers = workers
        s.parameters.log_search_progress = log
        s.parameters.linearization_level = 0
        s.parameters.cp_model_presolve = presolve
        st = s.Solve(m)
        self.solver = s
        name = s.StatusName(st)
        if name == "INFEASIBLE" and self.groups:
            idx = {self._lit(g).Index(): n for n, g in self.groups.items()}
            self.core = sorted(idx.get(i, str(i)) for i in s.SufficientAssumptionsForInfeasibility())
        return name

    def val(self, x):
        if x is True or x is False:
            return x
        return bool(self.solver.BooleanValue(self._lit(x)))

    def ival(self, h):
        return self.solver.Value(self._ivs[h])

    def view(self, p, i):
        s = {k: self.val(x) for k, x in self.st[p][i].items()}
        kind = [k for k in CONTENT + STATIC if s[k]]
        assert len(kind) == 1, (p, i, kind)
        k = kind[0]
        if k in ("NB", "TD", "OS") or k in OBSK:
            return (k, s["on"]) + ((s["fx"],) if k == "OS" else ())
        if k in PK:
            return (k, s["ext"])
        if k == "MV":
            return (k, [x for x in PAYK if s["m" + x]][0], [d for d in DN if s["md" + d]][0], s["mext"])
        return (k,)

    def decode(self):
        """({cell: design kind}, {cell: [(tick, off, type, view after)]}) of the solution."""
        design, lines = {}, {}
        for p in self.box:
            design[p] = [k for k, x in self.kind[p].items() if self.val(x)][0]
            out = []
            for i in range(1, self.K[p] + 1):
                r = self.rec[p][i]
                if not self.val(r["used"]):
                    break
                ty = [t for t, x in r["typ"].items() if self.val(x)][0]
                out.append((self.ival(r["tick"]), self.ival(r["off"]), ty, self.view(p, i)))
            lines[p] = out
        return design, lines

    def design(self, doorway):
        """The solution as door.py's design: kinds, settled instruments, open and close times."""
        kinds, lines = self.decode()
        ins = {}
        for p, k in kinds.items():
            if k == "NB":
                below = kinds.get(nb(p, D_), "AIR")
                ins[p] = "iB" if below == "NB" else "iD" if below in ("ST", "QZ", "OB", "OS") + OBSK else "iH"
        ticks = [t for v in lines.values() for t, _, _, _ in v]
        t_open = max([t for t in ticks if t < self.fall], default=self.rise) - self.rise
        t_close = max(ticks) - self.fall
        return {"W": self.W, "H": self.H, "doorway": doorway, "cells": kinds, "ins": ins, "t_open": t_open, "t_close": t_close}

    def stats(self):
        return {"bools": self.c.n - 1, "clauses": len(self.c.clauses), "ints": len(self.ints), "linear": len(self.lins),
                "order pairs": sum(1 for k in self.memo if len(k) == 2 and isinstance(k[0], tuple) and isinstance(k[0][0], tuple))}
