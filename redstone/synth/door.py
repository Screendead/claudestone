"""Door synthesis on the plane machine: a one-plane piston door as a SAT instance.

Coordinates are a plane case's (ref.py): the box is x in 1..W, y in 1..H, ring cells around it
stay AIR. A design is {"W", "H", "doorway": (x, y, w, h), "cells": {cell: kind} over the box,
"ins": {NB cell: "iH"|"iD"|"iB"}}; the one OS cell is among the cells.

Schedule (plane.step indices, state S[t] after step t, S[0] the strict placement):
    step 1           no input change; S[1] == S[0]
    step RISE = 2    ext on the OS cell (its fixture repeater turns on)
    S[A], A = RISE + t_open      every doorway cell AIR, and S[A + 1] == S[A] (a fixed point)
    step FALL = A + 2            ext again (the repeater turns off)
    S[C], C = FALL + t_close     == S[0]
Every forbid literal of every step is false. States are compared on the bits that mean
something (REL: a bit counts where its cell has a kind, or a pending flag, that reads it). A
state equal to the next with no input change is a fixed point of a deterministic step, so it
holds until the next edge; S[C] == S[0] makes every cycle the same as the first.
"""

import random
import time

from . import plane, ref
from .circuit import And, Circuit, Not, Or, use

RISE = 2
INSTRUMENTS = ("iH", "iD", "iB")
INS_NAME = {"iH": "harp", "iD": "basedrum", "iB": "bass"}
ALPHABET = tuple(k for k in plane.DESIGN_KINDS if k not in ("QZ", "OS"))


def schedule(t_open, t_close):
    a = RISE + t_open
    fall = a + 2
    return {"rise": RISE, "open": a, "fall": fall, "closed": fall + t_close}


def grid(W, H):
    cells = [(x, y) for x in range(W + 2) for y in range(H + 2)]
    ring = [p for p in cells if p[0] in (0, W + 1) or p[1] in (0, H + 1)]
    return cells, ring


def doorway_cells(doorway):
    dx, dy, dw, dh = doorway
    return [(x, y) for y in range(dy, dy + dh) for x in range(dx, dx + dw)]


def faces(doorway):
    """Plane cells in front of and behind which the wall faces (z-1, z+1) stand."""
    dx, dy, dw, dh = doorway
    return ({(x, y) for x in range(dx, dx + dw) for y in (dy - 1, dy + dh)}
            | {(x, y) for x in (dx - 1, dx + dw) for y in range(dy, dy + dh)})


def os_candidates(W, H, doorway):
    """Where the input observer may stand: its fixture repeater (z+1) and that repeater's
    support (z+1, y-1) must not take a face cell, and its output (z-1) must not power one."""
    f, door = faces(doorway), set(doorway_cells(doorway))
    return [(x, y) for x in range(1, W + 1) for y in range(1, H + 1)
            if (x, y) not in door and (x, y) not in f and (x, y - 1) not in f]


class Encoding:
    pass


class SigCircuit(Circuit):
    """A Circuit that knows each gate's value on every one of N enumerated design assignments
    (bit i of a signature): a gate equal to a constant or to an earlier literal on all of them
    is that constant or literal. Exact, since the CNF admits only those N assignments."""

    def __init__(self, n):
        super().__init__()
        self.mask = (1 << n) - 1
        self.sig = {}
        self.table = {}
        self.one = super().var()
        self.sig[self.one] = self.mask
        self.table[self.mask] = self.one
        self.clauses.append((self.one,))

    def input(self, s):
        v = super().var()
        self.sig[v] = s
        self.table.setdefault(s, v)
        return v

    def sg(self, x):
        if x is True:
            return self.mask
        if x is False:
            return 0
        return self.sig[x] if x > 0 else self.mask ^ self.sig[-x]

    def and_(self, xs):
        key = tuple(sorted(set(xs)))
        if len(key) == 1:
            return key[0]
        got = self._and.get(key)
        if got is not None:
            return got
        s = self.mask
        for x in key:
            s &= self.sg(x)
        if s == 0:
            r = False
        else:
            r = self.table.get(s)
            if r is None:
                r = self.table.get(self.mask ^ s)
                r = -r if r is not None else None
            if r is None:
                v = self.var()
                self.sig[v] = s
                self.table[s] = v
                for x in key:
                    self.clauses.append((-v, x))
                self.clauses.append((v,) + tuple(-x for x in key))
                r = v
        self._and[key] = r
        return r


def options(p, alphabet, ins_free):
    """A free cell's choices as (kind, instrument or None)."""
    out = []
    for k in alphabet:
        out += [(k, i) for i in INSTRUMENTS] if k == "NB" and ins_free else [(k, None)]
    return out


def radix_sig(n, stride, radix, j):
    """Bits i of n with (i // stride) % radix == j."""
    period = stride * radix
    unit = ((1 << stride) - 1) << (j * stride)
    reps = -(-n // period)
    return (unit * (((1 << (period * reps)) - 1) // ((1 << period) - 1))) & ((1 << n) - 1)


# Each bit and what makes it mean something (a kind of the cell, or a pending flag); where
# none holds the machine may leave stale values in it that nothing reads again.
_OBSX = plane.OBS + ("OS",)
_PENDING_T = ("d0", "d1")
_PENDING_E = ("eX", "e1", "e2")
REL = {"on": _OBSX + ("NB", "TD") + plane.DIODES, "d0": _OBSX + plane.DIODES, "d1": _OBSX + plane.DIODES, "fx": ("OS",),
       "iH": ("NB",), "iD": ("NB",), "iB": ("NB",), "ext": plane.PIST, "eX": plane.PIST, "e1": plane.PIST, "e2": plane.PIST}
REL.update({k: _PENDING_T for k in getattr(plane, "TK", ()) + getattr(plane, "TK0", ())})
REL.update({k: _PENDING_E for k in getattr(plane, "EK", ())})
REL.update({k: ("d1",) for k in plane.DC})
REL.update({k: _PENDING_T for k in ("gX", "gS", "gW", "gA", "gE", "gB")})  # the rounds machine's tick origins

# The machine the solver's instance is unrolled with: plane (exact, every action in order) or
# rounds (conservative and local: a pinned cell far from a free one stays a constant).
ENCODER = plane


def relevant(k):
    if k in REL:
        return REL[k]
    if k.startswith("m"):
        return ("MV",)
    return None


def gated(c, k):
    rel = relevant(k)
    v = c.get(k, False)
    return v if rel is None else And(Or(*[c.get(r, False) for r in rel]), v)


def encode(W, H, doorway, t_open, t_close, *, os=None, pins=None, ins=None, alphabet=None, qz_outside=False,
           exhaustive=1 << 20, build_seconds=None, follow=None):
    """The door instance as CNF. pins: {box cell: kind} fixed (AIR included); every other box
    cell outside the doorway is free over `alphabet`. os: the input cell, or None to let the
    solver choose among os_candidates. ins: {cell: instrument} fixed for pinned note blocks;
    every other note block's instrument at placement is a design choice. Where the free
    choices multiply to at most `exhaustive` designs (and os is given), gates are merged by
    their value on every design (SigCircuit)."""
    t0 = time.time()
    alphabet = ALPHABET if alphabet is None else alphabet
    pins = dict(pins or {})
    ins = dict(ins or {})
    cells, ring = grid(W, H)
    door = set(doorway_cells(doorway))
    sch = schedule(t_open, t_close)
    if os is not None:
        pins[os] = "OS"
    cands = [os] if os is not None else [p for p in os_candidates(W, H, doorway) if p not in pins]
    free = [p for p in cells if p not in ring and p not in door and p not in pins]
    kinds_of = {p: list(alphabet) + (["QZ"] if qz_outside else []) + (["OS"] if os is None and p in cands else []) for p in free}
    opts = {p: options(p, kinds_of[p], True) for p in free}
    opts.update({p: [("NB", i) for i in INSTRUMENTS] for p, k in pins.items() if k == "NB" and p not in ins})
    n = 1
    for o in opts.values():
        n *= len(o)
    sig = os is not None and n <= exhaustive
    C = use(SigCircuit(n) if sig else Circuit())
    e = Encoding()
    e.solver = None
    if STREAM and not sig:
        e.solver = cadical([])
        C.clauses = Sink(e.solver)
    e.W, e.H, e.doorway, e.t_open, e.t_close, e.sched = W, H, doorway, t_open, t_close, sch
    e.circuit, e.violations, e.kvars, e.ivars, e.space, e.exhaustive = C, [], {}, {}, n, sig
    e.ok = C.mask if sig else None

    def need(lit, why):
        if lit is False:
            e.violations.append(why)
        if sig:
            e.ok &= C.sg(lit)
            if lit is not False and C.sg(lit) == C.mask:
                return
        C.require(lit)

    def need_eq(a, b, why):
        if a is True or a is False:
            need(b if a else Not(b), why)
        elif b is True or b is False:
            need(a if b else Not(a), why)
        elif a != b:
            if sig:
                e.ok &= C.mask ^ (C.sg(a) ^ C.sg(b))
                if C.sg(a) == C.sg(b):
                    return
            C.clauses.append((-a, b))
            C.clauses.append((a, -b))

    def exactly_one(lits):
        C.clauses.append(tuple(lits))
        for i in range(len(lits)):
            for j in range(i + 1, len(lits)):
                C.clauses.append((-lits[i], -lits[j]))

    def new_inputs(p, keyf, names, stride):
        """One input per name: the options of p whose keyf is that name."""
        o = opts[p]
        if sig:
            return {nm: C.input(sum_sigs(n, stride, len(o), [j for j, x in enumerate(o) if keyf(x) == nm])) for nm in names}
        return {nm: C.var() for nm in names}

    stride = 1
    design = {}
    for p in cells:
        if p in ring:
            design[p] = {"AIR": True}
        elif p in door:
            design[p] = {"QZ": True}
        elif p in pins:
            design[p] = {pins[p]: True}
        else:
            vs = new_inputs(p, lambda x: x[0], kinds_of[p], stride)
            exactly_one(list(vs.values()))
            e.kvars[p] = vs
            design[p] = dict(vs)
            if "NB" in vs:
                e.ivars[p] = new_inputs(p, lambda x: x[1], INSTRUMENTS, stride)
            stride *= len(opts[p])
        if p in pins and pins[p] == "NB" and p not in ins:
            e.ivars[p] = new_inputs(p, lambda x: x[1], INSTRUMENTS, stride)
            stride *= len(opts[p])
    if os is None:
        os_lits = [e.kvars[p]["OS"] for p in cands]
        if not os_lits:
            need(False, "no cell for the input observer")
        else:
            exactly_one(os_lits)
    S0 = ENCODER.initial(design)
    for p, c in S0.items():
        nb = c.get("NB", False)
        if nb is False:
            continue
        if p in e.ivars:
            vs = e.ivars[p]
            C.clauses.append(((-nb,) if nb is not True else ()) + tuple(vs.values()))
            for i, a in enumerate(INSTRUMENTS):
                for b in INSTRUMENTS[i + 1:]:
                    C.clauses.append((-vs[a], -vs[b]))
                if nb is not True:
                    C.clauses.append((nb, -vs[a]))
            c.update(vs)
        else:
            c.update({k: k == ins[p] for k in INSTRUMENTS})
    e.n_forbids = 0
    states = [S0]
    st = S0
    ext_on = {p: True for p in cands}

    def eq_states(a, b, why, ignore=()):
        for p in cells:
            ca, cb = a.get(p, {}), b.get(p, {})
            for k in set(ca) | set(cb):
                if k not in ignore:
                    need_eq(gated(ca, k), gated(cb, k), (why, p, k))

    e.growth = []
    e.status = "built"
    for t in range(1, sch["closed"] + 1):
        if build_seconds is not None and time.time() - t0 > build_seconds:
            e.status = "budget"
            break
        st, F = ENCODER.step(st, ext_on if t in (sch["rise"], sch["fall"]) else {}, ring)
        for name, p, lit in F:
            if lit is not False:
                e.n_forbids += 1
            need(Not(lit), ("forbid", name, p, t))
        if follow is not None:
            # Outside the window every cell repeats a reference run tick for tick, so it is a
            # constant again in the next step and the instance stays the size of the window.
            states_, window = follow
            st = dict(st)
            for p in cells:
                if p not in window:
                    ca, cb = st.get(p, {}), states_[t][p]
                    for k in set(ca) | set(cb):
                        need_eq(gated(ca, k), gated(cb, k), ("follow", p, k, t))
                    st[p] = states_[t][p]
        states.append(st)
        e.growth.append((t, C.n, len(C.clauses), round(time.time() - t0, 2)))
        if t == 1:
            eq_states(st, S0, "rest")
        if t == sch["open"]:
            for p in door:
                need(st[p].get("AIR", False), ("open", p))
        if t == sch["open"] + 1:
            eq_states(st, states[t - 1], "hold")
    if e.status == "built":
        eq_states(st, S0, "cycle")
    e.states = states
    e.clauses = C.clauses
    e.n_vars = C.n
    e.build_time = time.time() - t0
    e.solutions = bin(e.ok).count("1") if sig else None
    return e


def sum_sigs(n, stride, radix, js):
    s = 0
    for j in js:
        s |= radix_sig(n, stride, radix, j)
    return s


def decode(e, model):
    true = {v for v in model if v > 0}
    cells = {}
    for x in range(1, e.W + 1):
        for y in range(1, e.H + 1):
            p = (x, y)
            vs = e.kvars.get(p)
            if vs is None:
                k = [k for k, v in e.states[0][p].items() if v is True and k in plane.KINDS]
                cells[p] = k[0]
            else:
                cells[p] = [k for k, v in vs.items() if v in true][0]
    ins = {}
    for p, k in cells.items():
        if k == "NB":
            vs = e.ivars.get(p)
            ins[p] = [k2 for k2, v in vs.items() if v in true][0] if vs else [k2 for k2 in INSTRUMENTS if e.states[0][p].get(k2) is True][0]
    return {"W": e.W, "H": e.H, "doorway": e.doorway, "cells": cells, "ins": ins,
            "t_open": e.t_open, "t_close": e.t_close}


def block(e, design):
    """A clause that rules this design out (kinds and instruments of the free cells)."""
    lits = [-e.kvars[p][design["cells"][p]] for p in e.kvars]
    lits += [-vs[design["ins"][p]] for p, vs in e.ivars.items() if p in design["ins"]]
    e.circuit.clauses.append(tuple(lits))
    return lits


def diverge(e, design):
    """Exhaustive encodings only: the first tick where the symbolic run, read at `design`'s
    assignment, differs from the concrete run of `design` on a bit that means something.
    A difference is the machine evaluating differently with variables than with bools."""
    C = e.circuit
    idx, stride = 0, 1
    for p in grid(e.W, e.H)[0]:
        if p in e.kvars:
            kinds = list(e.kvars[p])
            o = [(k, i) for k in kinds for i in ((INSTRUMENTS) if k == "NB" else (None,))]
            idx += o.index((design["cells"][p], design["ins"].get(p) if design["cells"][p] == "NB" else None)) * stride
            stride *= len(o)
        elif p in e.ivars:
            idx += INSTRUMENTS.index(design["ins"][p]) * stride
            stride *= 3
    val = lambda l: l if l is True or l is False else bool(C.sg(l) >> idx & 1)
    _, ring = grid(e.W, e.H)
    st, osc = place(design), os_of(design)
    for t in range(len(e.states)):
        if t:
            st, _ = plane.step(st, {osc: True} if t in (e.sched["rise"], e.sched["fall"]) else {}, ring)
        S = e.states[t]
        for p in S:
            a = {k: val(v) for k, v in S[p].items()}
            b = {k: bool(v) for k, v in st[p].items()}
            bad = [k for k in set(a) | set(b) if bool(gated(a, k)) != bool(gated(b, k))]
            if bad:
                return t, p, sorted(k for k in a if a[k]), sorted(k for k in b if b[k])
    return None


# False where redsim is not at hand (a solve on the desktop): the model is returned unverified.
VERIFY = True
# True: clauses go to the solver as they are made and are not kept (a third of the memory).
STREAM = False


class Sink(list):
    """A clause list that hands each clause to a solver and keeps only the count and the last."""

    def __init__(self, solver):
        super().__init__()
        self.solver, self.count, self.empty, self.last = solver, 0, False, None

    def append(self, c):
        self.count += 1
        self.last = c
        if len(c) == 0:
            self.empty = True
        else:
            self.solver.add_clause(c)

    def __len__(self):
        return self.count

    def __iter__(self):
        return iter([()] if self.empty else [])

    def __getitem__(self, i):
        return self.last

    def __delitem__(self, i):
        pass


def cadical(clauses):
    import pysat.solvers
    return getattr(pysat.solvers, "Cadical195", None)(bootstrap_with=clauses) if hasattr(pysat.solvers, "Cadical195") else pysat.solvers.Cadical153(bootstrap_with=clauses)


def solve_cnf(e, seconds=None, conflicts=None, solver=None, chunk=20000):
    """("sat", model) | ("unsat", None) | ("budget", None), and stats. pysat's CaDiCaL cannot be
    interrupted, so a time budget is checked between runs of `chunk` conflicts."""
    if e.violations or any(len(c) == 0 for c in e.clauses):
        return "unsat", None, {"conflicts": 0, "time": 0.0, "trivial": e.violations[:5]}
    s = solver or e.solver or cadical(e.clauses)
    c0 = s.accum_stats().get("conflicts", 0)
    t0 = time.time()
    while True:
        used = s.accum_stats().get("conflicts", 0) - c0
        step = chunk if conflicts is None else min(chunk, conflicts - used)
        if step <= 0 or (seconds is not None and time.time() - t0 >= seconds):
            r = None
            break
        s.conf_budget(step)
        r = s.solve_limited()
        if r is not None:
            break
    stats = {"conflicts": s.accum_stats().get("conflicts", 0) - c0, "time": time.time() - t0}
    if r is None:
        return "budget", None, stats
    return ("sat", s.get_model(), stats) if r else ("unsat", None, stats)


# ---------------------------------------------------------------- concrete runs

def place(design):
    """{grid cell: {kind: True, instrument: True}} for plane.initial, instruments overridden."""
    W, H = design["W"], design["H"]
    cells, _ = grid(W, H)
    d = {p: {design["cells"].get(p, "AIR"): True} for p in cells}
    st = plane.initial(d)
    for p, i in design["ins"].items():
        for k in INSTRUMENTS:
            st[p][k] = k == i
    return st


def reference_states(design, sch):
    """The design's own run on the encoding machine: the state after each step of the schedule."""
    cells, ring = grid(design["W"], design["H"])
    st = ENCODER.initial({p: {design["cells"].get(p, "AIR"): True} for p in cells})
    for p, i in design["ins"].items():
        st[p] = {**{k: v for k, v in st[p].items() if k not in INSTRUMENTS}, i: True}
    out, osc = [st], os_of(design)
    for t in range(1, sch["closed"] + 1):
        st, F = ENCODER.step(st, {osc: True} if t in (sch["rise"], sch["fall"]) else {}, ring)
        if any(lit is True for _, _, lit in F):
            raise ValueError(f"the reference design is refused at step {t}: {[(n, p) for n, p, lit in F if lit is True][:3]}")
        out.append(st)
    return out


def os_of(design):
    return [p for p, k in design["cells"].items() if k == "OS"][0]


def edges(design, cycles):
    """Input switch ticks (before tick s + 1; the fixture changes in tick s + 2) over cycles."""
    sch = schedule(design["t_open"], design["t_close"])
    period = sch["closed"]
    out = []
    for c in range(cycles):
        out += [c * period + sch["rise"] - 2, c * period + sch["fall"] - 2]
    return out, period


class Reference(ref.Ref):
    """ref.Ref with each note block placed with its design instrument."""

    def __init__(self, case, ins):
        import redsim
        self.case = case
        self.sim = redsim.Sim()
        ox, oy, oz = ref.ORIGIN
        self.at = lambda p: (ox + p[0], oy + p[1], oz)
        for p in sorted(case["cells"], key=lambda p: (p[1], p[0])):
            k = case["cells"][p]
            if k == "NB":
                self.sim.setblock(self.at(p), f"note_block[instrument={INS_NAME[ins[p]]}]", True)
            elif k != "AIR":
                self.sim.setblock(self.at(p), ref.BLOCK[k], True)
            if k == "OS":
                x, y, z = self.at(p)
                self.sim.setblock((x, y - 1, z + 1), "stone", True)
                self.sim.setblock((x, y, z + 1), "repeater[facing=south]", True)
        self.level = {p: False for p in case.get("inputs", {})}
        self.t = 0


def verify(design, cycles=3):
    """The design on the concrete plane machine and on redsim over `cycles` cycles: every cell of
    every tick compared, and the doorway open and held from each open tick to the fall, closed
    and back to the placed frame from each closed tick to the next rise. None, or (what, detail)."""
    W, H = design["W"], design["H"]
    door = doorway_cells(design["doorway"])
    sch = schedule(design["t_open"], design["t_close"])
    ins_edges, period = edges(design, cycles)
    ticks = cycles * period + 2
    osc = os_of(design)
    case = {"w": W + 2, "h": H + 2, "cells": {p: k for p, k in design["cells"].items() if k != "AIR"},
            "inputs": {osc: ins_edges}, "ticks": ticks}
    extt = ref.ext_ticks(case)
    want_ext = sorted(c * period + t for c in range(cycles) for t in (sch["rise"], sch["fall"]))
    if sorted(extt) != want_ext:
        return "ext-ticks", (sorted(extt), want_ext)
    _, ring = grid(W, H)
    st = place(design)
    rs = Reference(case, design["ins"])
    frames = [rs.frame()]
    if plane.frame(st) != frames[0]:
        return "placement", None
    for t in range(1, ticks + 1):
        st, F = plane.step(st, {p: True for p in extt.get(t, [])}, ring)
        raised = [(n, p) for n, p, lit in F if lit is True]
        if raised:
            return "plane-forbid", (t, raised)
        rs.tick()
        fr, want = plane.frame(st), rs.frame()
        for p in sorted(want):
            if fr[p] != want[p]:
                return "mismatch", (t, p, fr[p], want[p])
        frames.append(want)
    f0 = frames[0]
    for c in range(cycles):
        b = c * period
        if any(frames[t] != f0 for t in range(b, b + sch["rise"])):
            return "redsim-rest", c
        hold = range(b + sch["open"], b + sch["fall"])
        if any(frames[t][p] != ("AIR",) for t in hold for p in door):
            return "redsim-open", c
        if any(frames[t] != frames[b + sch["open"]] for t in hold):
            return "redsim-open-moves", c
        shut = range(b + sch["closed"], min(b + period + sch["rise"], ticks + 1))
        if any(frames[t] != f0 for t in shut):
            return "redsim-closed", c
    return None


def cegis(e, seconds=None, conflicts=None, max_rounds=50, log=print):
    """Solve, verify each model on redsim, block and retry what fails. Returns
    (status, design, stats) with stats counting rounds and rejections by kind."""
    stats = {"rounds": 0, "rejected": {}, "conflicts": 0, "solve_time": 0.0}
    if e.status != "built":
        return "build-budget", None, stats
    if e.violations or any(len(c) == 0 for c in e.clauses):
        stats["trivial"] = e.violations[:5]
        return "unsat", None, stats
    s = e.solver or cadical(e.clauses)
    n0 = len(e.clauses)
    try:
        while stats["rounds"] < max_rounds:
            stats["rounds"] += 1
            left = None if seconds is None else max(0.01, seconds - stats["solve_time"])
            status, model, st = solve_cnf(e, left, conflicts, solver=s)
            stats["conflicts"] += st["conflicts"]
            stats["solve_time"] += st["time"]
            if status != "sat":
                return status, None, stats
            d = decode(e, model)
            t0 = time.time()
            bad = verify(d) if VERIFY else None
            stats["verify_time"] = stats.get("verify_time", 0.0) + time.time() - t0
            if bad is None:
                return "sat", d, stats
            stats["rejected"][bad[0]] = stats["rejected"].get(bad[0], 0) + 1
            log(f"  rejected by {bad[0]}: {bad[1]}")
            log(picture(d))
            block(e, d)
            if not isinstance(e.circuit.clauses, Sink):
                s.add_clause(e.circuit.clauses[-1])
                del e.circuit.clauses[n0:]
        return "budget", None, stats
    finally:
        s.delete()


# ---------------------------------------------------------------- pictures and specs

GLYPH = {"AIR": ".", "ST": "K", "QZ": "Q", "OB": "O", "TD": "D", "OW": "<", "OE": ">", "OD": "v", "OU": "^", "OS": "I",
         "RB": "R", "PU1": "U", "PD1": "T", "PE1": "E", "PW1": "X", "PU0": "u", "PD0": "t", "PE0": "e", "PW0": "x"}
NB_GLYPH = {"iH": "N", "iD": "B", "iB": "b"}
_spare = iter("123456789acfghjkmnpqwyzACFGHJLMPSVYZ")
GLYPH.update({k: next(_spare) for k in plane.DESIGN_KINDS if k not in GLYPH and k != "NB"})


def glyph(design, p):
    k = design["cells"].get(p, "AIR")
    return NB_GLYPH[design["ins"][p]] if k == "NB" else GLYPH[k]


def picture(design):
    return "\n".join("".join(glyph(design, (x, y)) for x in range(1, design["W"] + 1))
                     for y in range(design["H"], 0, -1))


def block_state(design, p):
    k = design["cells"].get(p, "AIR")
    if k == "NB":
        return f"note_block[instrument={INS_NAME[design['ins'][p]]}]"
    return ref.BLOCK[k]


def write_spec(design, path, name, description="", slack=8):
    """A one-plane door spec in tools/plane_door.py's layout: the plane at z=1 between the wall's
    faces at z=0 and z=2, the fixture repeater and its support behind the input observer, the
    input block at z=3. Spec (x, y) = plane-case (x - 1, y)."""
    from pathlib import Path
    W, H = design["W"], design["H"]
    dx, dy, dw, dh = design["doorway"]
    f = faces(design["doorway"])
    ox, oy = os_of(design)
    glyphs = {}
    rows_by_y = {}
    for y in range(0, H + 1):
        plane_row, wall, behind, drive = [], [], [], []
        for x in range(1, W + 1):
            p = (x, y)
            if 1 <= y <= H:
                s = block_state(design, p)
                g = "." if s == "air" else glyph(design, p)
                if g != ".":
                    glyphs[g] = s
            else:
                g = "."
            plane_row.append(g)
            wall.append("W" if p in f else ".")
            b = "W" if p in f else "."
            if p == (ox, oy):
                b = "r"
            if p == (ox, oy - 1):
                b = "s"
            behind.append(b)
            drive.append("i" if p == (ox, oy) else ".")
        rows_by_y[y] = ("".join(wall), "".join(plane_row), "".join(behind), "".join(drive))
    q = lambda s: "'" + s.replace("'", "''") + "'"
    out = [f"name: {name}", f"description: {q(description) if description else 'Synthesised one-plane door.'}",
           "traits: [piston_based, observer_based, entityless]", "update_pass: strict", "palette:",
           "  .: air", "  W: white_concrete"]
    out += [f"  {q(g)}: {q(s)}" for g, s in sorted(glyphs.items())]
    out += ["  r: {name: rep, block: 'repeater[facing=south]', fixture: true}", "  s: {block: stone, fixture: true}",
            "  i: {input: door_in}", "layers:"]
    for y in range(0, H + 1):
        out.append(f"  {y}: |")
        out += [f"    {r}" for r in rows_by_y[y]]
    cells = [(x - 1, y) for (x, y) in doorway_cells(design["doorway"])]
    wait_open, wait_close = design["t_open"] + 2 + slack, design["t_close"] + 2 + slack
    is_ = lambda block: [f"  - check: if block ~{x} ~{y} ~1 {block}" for x, y in cells]
    out += ["door:", f"  doorway: {{origin: [{dx - 1}, {dy}, 1], width: {dw}, height: {dh}, facing: north}}", "  depth: 1",
            "  blocks: closed", "  surface: [white_concrete]", "  input: door_in", "  repeater: rep", "tests:",
            "- name: toggles", "  steps:"]
    for _ in range(2):
        out += ["  - drive: {door_in: 1}", f"  - wait: {wait_open}", *is_("air"),
                "  - drive: {door_in: 0}", f"  - wait: {wait_close}", *is_("smooth_quartz")]
    out += ["- name: cycle", f"  door_cycle: {{cycles: 3, max_open: {design['t_open'] + slack}, "
            f"max_close: {design['t_close'] + slack}, max_volume: {W * H}}}"]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(out) + "\n")


# ---------------------------------------------------------------- experiments

def spec_design(spec):
    """A one-plane door spec as a design (harp note blocks, as strict placement gives), with
    the plane case's grid. Raises ValueError where ref.spec_case does."""
    case, _z, fixture = ref.spec_case(spec)
    W, H = case["w"] - 2, case["h"] - 2
    d = spec.door["doorway"]
    if d["facing"] != "north":
        raise ValueError("only doors facing north (plane along x)")
    doorway = (d["origin"][0] + 1, d["origin"][1], d["width"], d["height"])
    cells = {(x, y): case["cells"].get((x, y), "AIR") for x in range(1, W + 1) for y in range(1, H + 1)}
    ins = {p: "iH" for p, k in cells.items() if k == "NB"}
    return {"W": W, "H": H, "doorway": doorway, "cells": cells, "ins": ins, "t_open": None, "t_close": None}


def same(a, b, ignore=()):
    """Concrete states equal on every bit that means something."""
    for p in set(a) | set(b):
        ca, cb = a.get(p, {}), b.get(p, {})
        for k in set(ca) | set(cb):
            if k not in ignore and bool(gated(ca, k)) != bool(gated(cb, k)):
                return False
    return True


def steady(design, limit=400):
    """One cycle concretely, each edge at the first fixed point: the note block instruments
    after it, then (t_open, t_close) of a cycle placed with those instruments, on schedule()."""
    _, ring = grid(design["W"], design["H"])
    osc = os_of(design)

    def run(d):
        s0 = place(d)
        sts = [s0]

        def go(ext):
            st, F = plane.step(sts[-1], {osc: True} if ext else {}, ring)
            raised = [(n, p) for n, p, lit in F if lit is True]
            if raised:
                raise ValueError(f"the machine refuses the design at tick {len(sts)}: {raised}")
            sts.append(st)

        def settle():
            while len(sts) < limit:
                go(False)
                if same(sts[-1], sts[-2]):
                    return len(sts) - 2
            raise ValueError("no fixed point within the limit")

        go(False)
        go(True)
        a = settle()
        go(True)
        c = settle()
        return sts[c], a, c

    st, _, _ = run(design)
    d2 = dict(design, ins={p: [k for k in INSTRUMENTS if st[p].get(k) is True][0] for p in design["ins"]})
    st2, a, c = run(d2)
    if not same(st2, place(d2)):
        raise ValueError("the cycle does not return to its start")
    return d2, a - RISE, c - (a + 2)


def refill(spec_path, k, seed, slack=2, seconds=120, alphabet=None, log=print, exhaustive=1 << 20, build_seconds=100, window=None):
    """window: a radius. Cells further than that from every emptied slot must repeat the
    original door's run tick for tick (a narrower question than refilling, and a much smaller instance)."""
    from redstone import fileformat
    spec = fileformat.load(spec_path)
    orig = spec_design(spec)
    orig, t_open, t_close = steady(orig)
    t_open += slack
    t_close += slack
    door = set(doorway_cells(orig["doorway"]))
    slots_pool = sorted(p for p, kd in orig["cells"].items() if kd not in ("AIR", "OS") and p not in door)
    rng = random.Random(seed)
    slots = sorted(rng.sample(slots_pool, k))
    pins = {p: kd for p, kd in orig["cells"].items() if p not in slots and p not in door}
    pin_ins = {p: i for p, i in orig["ins"].items() if p not in slots}
    follow = None
    if window is not None:
        near = {(x + dx, y + dy) for x, y in slots for dx in range(-window, window + 1) for dy in range(-window, window + 1)}
        follow = (reference_states(dict(orig, t_open=t_open, t_close=t_close), schedule(t_open, t_close)), near)
    e = encode(orig["W"], orig["H"], orig["doorway"], t_open, t_close, os=os_of(orig), pins=pins,
               ins=pin_ins, alphabet=alphabet, exhaustive=exhaustive, build_seconds=build_seconds, follow=follow)
    status, d, st = cegis(e, seconds=seconds, log=log)
    div = diverge(e, dict(orig, t_open=t_open, t_close=t_close)) if e.exhaustive and e.status == "built" else None
    if div and status == "unsat":
        status = "diverged"
    out = {"k": k, "divergence": div, "seed": seed, "slots": slots, "pool": len(slots_pool), "t_open": t_open, "t_close": t_close,
           "vars": e.n_vars, "clauses": len(e.clauses), "build_time": e.build_time, "forbid_lits": e.n_forbids,
           "space": e.space, "exhaustive": e.exhaustive, "solutions": e.solutions, "built": e.status,
           "ticks_built": len(e.growth),
           "status": status, **st}
    if d:
        out["design"] = d
        out["equals_original"] = all(d["cells"][p] == orig["cells"][p] for p in slots)
        out["refill"] = {p: (orig["cells"][p], d["cells"][p]) for p in slots}
    return out, orig


def minimise(w, h, t_open, t_close, max_area=40, seconds=60, conflicts=None, mirror=False, min_w=None, min_h=None, build_seconds=60, log=print):
    """Boxes in increasing area holding a w x h doorway, every doorway position in each.
    Returns (first verified design or None, [per-instance results])."""
    boxes = sorted(((W, H) for W in range(min_w or w, max_area + 1) for H in range(min_h or h, max_area + 1)
                    if W * H <= max_area and W * H > w * h), key=lambda b: (b[0] * b[1], b[1]))
    results = []
    for W, H in boxes:
        for dx in range(1, W - w + 2):
            if mirror and (dx - 1) > (W - (dx - 1 + w)):
                continue
            for dy in range(1, H - h + 2):
                doorway = (dx, dy, w, h)
                e = encode(W, H, doorway, t_open, t_close, build_seconds=build_seconds)
                status, d, st = cegis(e, seconds=seconds, conflicts=conflicts, log=log)
                r = {"box": (W, H), "doorway": doorway, "status": status, "vars": e.n_vars, "clauses": len(e.clauses),
                     "build_time": e.build_time, **st}
                results.append(r)
                why = f" {st['trivial'][0]}" if st.get("trivial") else ""
                log(f"box {W}x{H} doorway at {dx},{dy}: {status}{why} (build {e.build_time:.1f}s, solve {st['solve_time']:.1f}s, "
                    f"{st['conflicts']} conflicts, {e.n_vars} vars, {len(e.clauses)} clauses)")
                if status == "sat":
                    return d, results
    return None, results
