"""Observer-line router: wiring that delivers a firing schedule's pulses to pistons on time.

The problem is a spec holding only the fixed parts (pistons, door blocks, hallway, input
fixture), a schedule of piston events (`scripts.timing --extract`'s JSON or a list of pulses)
and a free region. `Problem` replays the schedule on redsim with the pistons scripted, which
gives every cell's state on every tick: cells that are ever not air are not free, and the
replay's events are the targets.

`Model` is an abstract tick model of the wiring kinds the router places (observers, note
blocks, iron trapdoors, repeaters, stone supports) over that replay: when each element
changes, what it powers (direct, through a strongly powered conductor, quasi-connectivity on
the cell above a piston), which pistons it updates, and so which piston events the wiring
would cause. `route` grows the wiring one target pulse at a time, each by a cheapest-first
search over (cell, tick) from the input or any element already placed, keeping a path only
if the model then serves that pulse and breaks nothing served before. `verify` runs the
whole build on redsim unscripted, as the server would; a mismatch bans the element the
simulator shows at fault and the routing runs again.
"""

from __future__ import annotations

import heapq
import random
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import fileformat
from .build import Build, STEP, namespaced
from .circuits import is_conductor
from .door import geometry
from .harness import parse_state

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "redsim" / "py"))

Pos = tuple[int, int, int]
DIRS: list[Pos] = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
UP, DOWN = (0, 1, 0), (0, -1, 0)
NAME = {v: k for k, v in STEP.items()}
PISTONS = ("piston", "sticky_piston")
# Kinds the router places, and the block state each is written as. `face` is the direction
# to the cell the element reads: an observer watches pos+face and powers pos-face; a
# repeater takes input from pos+face and outputs into pos-face (facing=F: input on side F).
KINDS = ("obs", "note", "trap", "rep", "stone")


def add(a: Pos, b: Pos, k: int = 1) -> Pos:
    return (a[0] + k * b[0], a[1] + k * b[1], a[2] + k * b[2])


def neg(a: Pos) -> Pos:
    return (-a[0], -a[1], -a[2])


def nbrs(p: Pos):
    return [add(p, d) for d in DIRS]


def bare(state: str) -> str:
    return parse_state(state)[0].removeprefix("minecraft:")


@dataclass(frozen=True)
class El:
    kind: str
    pos: Pos
    face: Pos | None = None
    delay: int = 1

    @property
    def out(self) -> Pos | None:
        return add(self.pos, neg(self.face)) if self.kind in ("obs", "rep") else None

    @property
    def watch(self) -> Pos | None:
        return add(self.pos, self.face) if self.kind in ("obs", "rep") else None

    def state(self) -> str:
        if self.kind == "obs":
            return f"observer[facing={NAME[self.face]}]"
        if self.kind == "rep":
            return f"repeater[facing={NAME[self.face]},delay={self.delay}]"
        if self.kind == "note":
            return "note_block"
        if self.kind == "trap":
            return "iron_trapdoor[half=bottom,facing=north]"
        return "stone"

    def label(self) -> str:
        x, y, z = self.pos
        extra = f" facing {NAME[self.face]}" if self.face else ""
        return f"{self.kind}@{x},{y},{z}{extra}" + (f" delay {self.delay}" if self.kind == "rep" else "")


# ---- the problem: fixed parts, the replayed schedule, the free cells ----------------------------

@dataclass
class Target:
    """One piston event the wiring must cause, relative to its operation's input edge."""
    pos: Pos
    rel: int
    extend: bool
    ticks: list[int]  # the absolute tick in each operation

    def label(self) -> str:
        return f"{'E' if self.extend else 'R'}@{self.pos[0]},{self.pos[1]},{self.pos[2]} +{self.rel}"


@dataclass
class Problem:
    spec: fileformat.Spec
    source: Pos               # the input's fixture repeater
    source_front: Pos         # the cell it powers
    region: set[Pos]          # cells the router may use
    lo: Pos
    hi: Pos
    ticks: int = 0
    ops: list = field(default_factory=list)          # (kind, start, end, zero)
    states: dict = field(default_factory=dict)       # pos -> [state per tick 0..ticks] (0 = before tick 1)
    static: dict = field(default_factory=dict)       # pos -> state, cells that never change
    events: list = field(default_factory=list)       # (tick, pos, extend) of the replay
    targets: list = field(default_factory=list)      # Target
    free: set = field(default_factory=set)
    env_updates: dict = field(default_factory=dict)  # tick -> cells updated by the motion
    notes: list = field(default_factory=list)

    def state(self, p: Pos, t: int) -> str:
        if p in self.static:
            return self.static[p]
        row = self.states.get(p)
        if row is None:
            return "minecraft:air"
        return row[max(0, min(t, len(row) - 1))]

    def piston_at(self, p: Pos, t: int):
        """(facing, extended) of a piston block standing (not moving) at p at the end of tick t."""
        s = self.state(p, t)
        name, props = parse_state(s)
        if name.removeprefix("minecraft:") in PISTONS:
            return STEP[props.get("facing", "north")], props.get("extended") == "true"
        return None

    def rel_tick(self, t: int):
        for kind, a, b, zero in self.ops:
            if a <= t <= b:
                return t - zero
        return None


def _region_box(spec, region_arg, grow):
    if region_arg:
        a, b = region_arg.split(":")
        lo, hi = tuple(map(int, a.split(","))), tuple(map(int, b.split(",")))
        return lo, hi
    keep = [p for p in spec.build.blocks if p not in spec.fixtures and p not in set(spec.inputs.values())]
    lo = tuple(min(p[i] for p in keep) for i in range(3))
    hi = tuple(max(p[i] for p in keep) for i in range(3))
    lo = (lo[0] - grow, max(0, lo[1] - grow), lo[2])
    hi = (hi[0] + grow, hi[1] + grow, hi[2])
    if spec.door:
        z = spec.door["doorway"]["origin"][2]
        lo, hi = (lo[0], lo[1], z), (hi[0], hi[1], z)
    return lo, hi


def load_problem(spec_path, schedule, region=None, grow=1) -> Problem:
    """Replay `schedule` (timing's {"events": [...]}, absolute ticks of a door_cycle) on the spec
    with every piston scripted, and read the targets, the motion and the free cells from it."""
    from scripts import timing

    spec = fileformat.load(spec_path)
    if not spec.door or not spec.door.get("repeater"):
        raise SystemExit(f"{spec.name}: the router needs a door spec with an input behind a fixture repeater")
    src = spec.named[spec.door["repeater"]]
    rep_face = STEP[parse_state(spec.build.blocks[src])[1]["facing"]]
    lo, hi = _region_box(spec, region, grow)
    prob = Problem(spec, src, add(src, neg(rep_face)), set(), lo, hi)
    test = next(t for t in spec.tests if "door_cycle" in t)
    events = [timing.Event(e["tick"], tuple(e["piston"]), 0 if e["fire"] == "extend" else 1) for e in schedule]
    run, cells, rows = _replay(spec, test, events, lo, hi)
    if run.error:
        raise SystemExit(f"the schedule's replay failed: {run.error}")
    if run.unfired:
        prob.notes.append("schedule events the replay could not fire: "
                          + ", ".join(f"{e.tick}:{'ER'[min(e.kind, 1)]}@{e.pos}" for e in run.unfired))
    prob.ticks, prob.ops = run.ticks, list(run.ops)
    for p, row in rows.items():
        if all(s == row[0] for s in row):
            prob.static[p] = row[0]
        else:
            prob.states[p] = row
    for t in range(1, prob.ticks + 1):
        changed = [p for p, row in prob.states.items() if row[t] != row[t - 1]]
        if changed:
            prob.env_updates[t] = {q for p in changed for q in nbrs(p) + [p]}
    prob.events = [(e.tick, e.pos, e.kind == 0) for e in run.events]
    _targets(prob)
    _free(prob)
    return prob


def _replay(spec, test, events, lo, hi):
    """The scripted replay; every cell of the box lo-1..hi+1 on every tick."""
    from scripts import timing
    from redstone.plots import MAIN

    import redsim

    box_lo, box_hi = add(lo, (-1, -1, -1)), add(hi, (1, 1, 1))
    names = {}

    class Rig(timing.TimingRig):
        def load(self, build, *a, **kw):
            super().load(build, *a, **kw)
            self.box = (self._at(box_lo), self._at(box_hi))
            self.run_.frames.clear()

    size = tuple(max(a, b + 8) for a, b in zip(MAIN.size, spec.build.bounds()[1]))
    rig = Rig(spec, events, size=size)
    timing.door_cycle(rig, spec)
    run = rig.run_
    nx, ny, nz = (box_hi[i] - box_lo[i] + 1 for i in range(3))
    cells = [(box_lo[0] + x, box_lo[1] + y, box_lo[2] + z) for y in range(ny) for z in range(nz) for x in range(nx)]
    import array
    rows = {p: [] for p in cells}
    for frame in run.frames:
        a = array.array("H")
        a.frombytes(frame)
        for p, v in zip(cells, a):
            if v not in names:
                names[v] = "minecraft:" + redsim.Sim.state_name(v).removeprefix("minecraft:")
            rows[p].append(names[v])
    # tick 0: the state before the first recorded tick
    for p in rows:
        rows[p].insert(0, rows[p][0])
    return run, cells, rows


def _targets(prob: Problem):
    by = defaultdict(list)
    for t, p, ext in prob.events:
        rel = prob.rel_tick(t)
        if rel is None:
            prob.notes.append(f"event at tick {t} on {p} falls in no operation; ignored")
            continue
        by[(p, rel, ext)].append(t)
    n_ops = len(prob.ops)
    for (p, rel, ext), ticks in sorted(by.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        prob.targets.append(Target(p, rel, ext, sorted(ticks)))
        if len(ticks) != n_ops:
            prob.notes.append(f"{'E' if ext else 'R'}@{p} +{rel} happens in {len(ticks)} of {n_ops} operations: "
                              "observer wiring repeats on every edge, so it cannot serve this alone")


def _free(prob: Problem):
    spec = prob.spec
    hall = set()
    if spec.door:
        frame, hallway, surface = geometry(spec.door)
        hall = set(hallway)
    sticky_front = set()
    for t, p, ext in prob.events:
        pa = prob.piston_at(p, t) or prob.piston_at(p, t - 1)
        if pa and "sticky" in prob.state(p, t):
            sticky_front.add(add(p, pa[0], 2))
    for x in range(prob.lo[0], prob.hi[0] + 1):
        for y in range(prob.lo[1], prob.hi[1] + 1):
            for z in range(prob.lo[2], prob.hi[2] + 1):
                p = (x, y, z)
                if p in hall or p in sticky_front or p in spec.build.blocks or p in spec.reserved:
                    continue
                if p in set(spec.inputs.values()) or p in prob.states:
                    continue
                if bare(prob.static.get(p, "air")) != "air":
                    continue
                prob.free.add(p)
    prob.region = set(prob.free)


# ---- the abstract model ----------------------------------------------------------------------------

@dataclass
class Outcome:
    served: set            # indices of targets served in every operation
    faults: list           # (tick, pos, text): a piston event the wiring causes that is not a target
    changes: dict          # El -> [ticks it changed]
    missing: dict          # target index -> text

    @property
    def ok(self):
        return not self.faults and not self.missing


class Model:
    def __init__(self, prob: Problem):
        self.p = prob
        self.cond = {}
        self.target_at = {}
        for i, tg in enumerate(prob.targets):
            for t in tg.ticks:
                self.target_at[(t, tg.pos)] = (i, tg.extend)
        self.event_at = {(t, p): ext for t, p, ext in prob.events}
        self.windows = []
        for kind, a, b, zero in prob.ops:
            self.windows.append((zero, b))

    def conductive(self, p: Pos, t: int, placed: dict) -> bool:
        el = placed.get(p)
        if el is not None:
            return el.kind in ("note", "stone")
        s = self.p.state(p, t)
        key = s
        if key not in self.cond:
            self.cond[key] = bare(s) != "air" and is_conductor(s)
        return self.cond[key]

    def blocked(self, p: Pos, facing: Pos, t: int) -> bool:
        """Whether an extension at p would fail to push (an immovable block in the line, as it stands after tick t)."""
        q = add(p, facing)
        for _ in range(13):
            b = bare(self.p.state(q, t))
            if b == "air":
                return False
            if b in ("moving_piston", "piston_head", "obsidian") or b in PISTONS and "extended=true" in self.p.state(q, t):
                return True
            q = add(q, facing)
        return True

    def run(self, els) -> Outcome:
        """Tick the wiring over each operation of the replay."""
        prob = self.p
        placed = {e.pos: e for e in els}
        watchers = defaultdict(list)
        for e in els:
            if e.kind == "obs":
                watchers[e.watch].append(e)
        reps_from = defaultdict(list)
        for e in els:
            if e.kind == "rep":
                reps_from[e.watch].append(e)
        changes = defaultdict(list)
        faults, hits = [], defaultdict(set)
        on = {e: False for e in els}
        powered_note = {e: False for e in els if e.kind in ("note", "trap")}
        src_on = False
        pending = {}  # El -> tick of its next scheduled tick
        rep_target = {}
        n_ops = len(prob.ops)
        for k, (kind, a, b, zero) in enumerate(prob.ops):
            end = b
            for t in range(zero, end + 1):
                changed = []
                if t == zero:
                    src_on = not src_on
                    changed.append(None)  # the source
                for e, when in list(pending.items()):
                    if when != t:
                        continue
                    del pending[e]
                    if e.kind == "obs":
                        on[e] = not on[e]
                        if on[e]:
                            pending[e] = t + 2
                    else:
                        on[e] = rep_target[e]
                    changed.append(e)
                # signal into cells
                emit = defaultdict(set)  # cell -> set of emitter positions emitting into it
                if src_on:
                    emit[prob.source_front].add(prob.source)
                for e in els:
                    if e.kind in ("obs", "rep") and on[e]:
                        emit[e.out].add(e.pos)
                strong = {c for c in emit if self.conductive(c, t, placed)}

                def sig_into(x, exclude=None):
                    for d in DIRS:
                        y = add(x, d)
                        if y == exclude:
                            continue
                        if y in emit.get(x, ()) or y in strong:
                            return True
                    return False
                for e in powered_note:
                    v = sig_into(e.pos)
                    if v != powered_note[e]:
                        powered_note[e] = v
                        changed.append(e)
                # repeaters read the cell behind them
                for e in els:
                    if e.kind != "rep":
                        continue
                    b_ = e.watch
                    inp = e.pos in emit and b_ in emit[e.pos] or b_ in strong
                    want = bool(inp)
                    if e not in pending and want != on[e]:
                        rep_target[e] = want
                        pending[e] = t + 2 * e.delay
                # observers watch what changed
                upd = set()
                for c in changed:
                    cpos = prob.source if c is None else c.pos
                    changes[c].append(t)
                    for w in watchers.get(cpos, ()):
                        if w not in pending:
                            pending[w] = t + 2
                    upd.update(nbrs(cpos))
                    if c is not None and c.kind in ("obs", "rep"):
                        upd.add(c.out)
                        upd.update(nbrs(c.out))
                    if c is None:
                        upd.add(prob.source_front)
                        upd.update(nbrs(prob.source_front))
                upd |= prob.env_updates.get(t, set())
                # pistons
                for x in upd:
                    pa = prob.piston_at(x, t - 1)
                    landed = False
                    if pa is None:
                        pa = prob.piston_at(x, t)
                        landed = pa is not None
                        if pa is None:
                            continue
                    facing, extended = pa
                    pw = any((add(x, d) in emit.get(x, ()) or add(x, d) in strong) for d in DIRS if d != facing)
                    if not pw:
                        above = add(x, UP)
                        pw = any((add(above, d) in emit.get(above, ()) or add(above, d) in strong)
                                 for d in DIRS if d != DOWN)
                    if landed:
                        # a piston landing checks its power in the block entity phase; the event runs next tick
                        want = self.target_at.get((t + 1, x))
                        if want is not None and pw == want[1]:
                            hits[want[0]].add(t + 1)
                        elif pw and (t + 1, x) not in self.event_at:
                            faults.append((t, x, "powered as it lands"))
                        continue
                    want = self.target_at.get((t, x))
                    if want is not None:
                        i, ext = want
                        if pw == ext:
                            hits[i].add(t)
                        continue
                    if (t, x) in self.event_at:
                        continue  # a replay event that is no target (another operation's)
                    if pw and not extended and self.blocked(x, facing, t):
                        continue
                    if pw != extended:
                        faults.append((t, x, f"{'powered' if pw else 'unpowered'} while "
                                             f"{'extended' if extended else 'retracted'}"))
        served = {i for i, ts in hits.items() if set(prob.targets[i].ticks) <= ts}
        missing = {i: "no update with the right power" for i in range(len(prob.targets)) if i not in served}
        return Outcome(served, faults, dict(changes), missing)


# ---- the search ------------------------------------------------------------------------------------

@dataclass(order=True)
class _Node:
    cost: float
    tick: int
    seq: int
    pos: Pos = field(compare=False)
    el: El | None = field(compare=False)
    parent: "_Node | None" = field(compare=False)
    added: tuple = field(compare=False, default=())


def _path(node) -> list[El]:
    out = []
    while node is not None:
        out.extend(node.added)
        node = node.parent
    return out


class Router:
    def __init__(self, prob: Problem, kinds=("obs", "note", "trap", "rep"), seed=0, out_cost=0.0):
        self.p = prob
        self.model = Model(prob)
        self.kinds = set(kinds)
        self.rng = random.Random(seed)
        self.banned: set = set()
        self.out_cost = out_cost  # extra cost for a cell outside the fixed parts' box
        fixed = [q for q in prob.spec.build.blocks if q not in prob.spec.fixtures]
        self.box = (tuple(min(q[i] for q in fixed) for i in range(3)), tuple(max(q[i] for q in fixed) for i in range(3)))

    def cell_cost(self, q: Pos) -> float:
        lo, hi = self.box
        inside = all(lo[i] <= q[i] <= hi[i] for i in range(3))
        return 1.0 + (0 if inside else self.out_cost)

    def sturdy(self, q: Pos, used: dict) -> bool:
        el = used.get(q)
        if el is not None:
            return el.kind in ("obs", "note", "stone")
        if q in self.p.states:
            return False
        s = self.p.static.get(q) or self.p.spec.build.blocks.get(q, "air")
        b = bare(s)
        return b != "air" and b not in PISTONS and is_conductor(s) or b == "observer"

    def taps(self, els, outcome):
        """(pos, rel tick, El|None) every element can be watched from."""
        zero = self.p.ops[0][3]
        out = [(self.p.source, 0, None)]
        for e in els:
            if e.kind == "stone":
                continue
            ts = outcome.changes.get(e, [])
            first = self.p.ops[0]
            for t in ts:
                if first[1] <= t <= first[2]:
                    out.append((e.pos, t - zero, e))
        return out

    def route_target(self, els, base, i, max_expand=40000):
        """Cheapest new elements that make target i served without new faults, or None."""
        prob, tg = self.p, self.p.targets[i]
        used = {e.pos: e for e in els}
        T = tg.rel
        heap, seq = [], 0
        best = {}
        for pos, t, e in self.taps(els, base):
            if t <= T - 2:
                heapq.heappush(heap, _Node(0.0, t, seq, pos, e, None))
                seq += 1
        n_base_faults = len(base.faults)
        tried = 0
        while heap and tried < max_expand:
            node = heapq.heappop(heap)
            tried += 1
            path = _path(node)
            on_path = {q.pos for q in path}
            for nxt in self._expand(node, used, on_path, T):
                key = (nxt.pos, nxt.tick, nxt.added)
                if best.get(key, 1e9) <= nxt.cost:
                    continue
                best[key] = nxt.cost
                nxt.seq = seq
                seq += 1
                cand = _path(nxt)
                if nxt.tick == T and self._may_serve(cand, tg, used):
                    out = self.model.run(els + cand)
                    if i in out.served and base.served <= out.served and len(out.faults) <= n_base_faults:
                        return cand, out
                if nxt.tick < T:
                    heapq.heappush(heap, nxt)
        return None

    def _may_serve(self, cand, tg, used):
        p = tg.pos
        last = cand[0]
        cells = {p, add(p, UP)}
        if last.kind in ("obs", "rep"):
            o = last.out
            if o in cells:
                return True
            el = used.get(o) or next((c for c in cand if c.pos == o), None)
            stat = self.p.static.get(o, "air")
            conductive = (el is not None and el.kind in ("note", "stone")) or (el is None and bare(stat) != "air" and is_conductor(stat))
            return conductive and any(q in cells for q in nbrs(o))
        if last.kind == "note":
            return any(q in cells for q in nbrs(last.pos))
        return False

    def _ok_cell(self, q, used, on_path):
        return q in self.p.free and q not in used and q not in on_path

    def _expand(self, node, used, on_path, T):
        c, t = node.pos, node.tick
        out = []
        cand_kind = node.el.kind if node.el is not None else "source"
        for d in DIRS:
            n = add(c, d)
            if not self._ok_cell(n, used, on_path):
                continue
            obs = El("obs", n, neg(d))
            if obs in self.banned:
                continue
            o = obs.out
            if o in on_path:
                continue
            base_cost = node.cost + self.cell_cost(n)
            out.append(_Node(base_cost, t + 2, 0, n, obs, node, (obs,)))
            if o in used and used[o].kind in ("note", "trap"):
                continue  # feeding an existing note block: the observer alone, above
            if not self._ok_cell(o, used, on_path | {n}):
                continue
            for kind in ("note", "trap"):
                if kind not in self.kinds:
                    continue
                el = El(kind, o)
                if el in self.banned or kind == "note" and add(o, DOWN) in self.p.states:
                    continue
                out.append(_Node(base_cost + self.cell_cost(o), t + 2, 0, o, el, node, (el, obs)))
            if "rep" in self.kinds:
                below = add(o, DOWN)
                support = self.sturdy(below, used) or below == n
                extra = ()
                if not support and self._ok_cell(below, used, on_path | {n, o}):
                    extra = (El("stone", below),)
                    support = True
                if support:
                    for dl in (1, 2, 3, 4):
                        if t + 2 + 2 * dl > T:
                            break
                        rep = El("rep", o, neg(d), dl)
                        if rep in self.banned:
                            continue
                        cost = base_cost + self.cell_cost(o) + sum(self.cell_cost(x.pos) for x in extra)
                        out.append(_Node(cost, t + 2 + 2 * dl, 0, o, rep, node, (rep, *extra, obs)))
        # a note block powered by a strongly powered note block beside it: no delay, no strength
        return out

    def route(self, order=None, els=None, log=None):
        prob = self.p
        els = list(els or [])
        out = self.model.run(els)
        todo = [i for i, tg in enumerate(prob.targets) if tg.extend]
        if order is not None:
            todo = order
        failed = {}
        for i in todo:
            if i in out.served:
                continue
            got = self.route_target(els, out, i)
            if got is None:
                failed[i] = "no path"
                if log:
                    log(f"  {prob.targets[i].label()}: no path")
                continue
            cand, out = got
            els = els + cand
            if log:
                log(f"  {prob.targets[i].label()}: +{len(cand)} " + " ".join(e.label() for e in reversed(cand)))
        return els, out, failed


# ---- verification on redsim ------------------------------------------------------------------------

def with_wiring(prob: Problem, els, name=None) -> fileformat.Spec:
    import copy
    spec = copy.deepcopy(prob.spec)
    for e in els:
        spec.build.place(e.pos, e.state())
    if name:
        spec.name = name
    return spec


def verify(prob: Problem, els):
    """Run the wired build unscripted on redsim. (events by target, extra events, run, test errors)."""
    from scripts import timing
    spec = with_wiring(prob, els)
    test = next(t for t in spec.tests if "door_cycle" in t)
    run = timing.simulate(spec, test)
    return run, spec


def compare(prob: Problem, run):
    """Per target, the tick it happened in each operation (None: missing); and events that are no target."""
    got = defaultdict(list)
    for e in run.events:
        rel = None
        for k, (kind, a, b, zero) in enumerate(run.ops):
            if a <= e.tick <= b:
                rel = (k, e.tick - zero)
        got[(e.pos, e.kind == 0)].append((e.tick, rel))
    rows, used = [], set()
    for tg in prob.targets:
        arr = []
        for k in range(len(prob.ops)):
            cands = [(t, r) for t, r in got.get((tg.pos, tg.extend), []) if r and r[0] == k and (t, tg.pos) not in used]
            if not cands:
                arr.append(None)
                continue
            t, r = min(cands, key=lambda c: abs(c[1][1] - tg.rel))
            used.add((t, tg.pos))
            arr.append(r[1])
        rows.append((tg, arr))
    extra = [e for e in run.events if (e.tick, e.pos) not in used]
    return rows, extra
