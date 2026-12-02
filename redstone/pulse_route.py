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
from .build import Build, STEP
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
    """A block the router places: obs, note, trap, rep or stone. `face` is the direction to the
    cell it reads: an observer watches pos+face and powers pos-face; a repeater takes input from
    pos+face and outputs into pos-face (facing=F: input on side F)."""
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
    seeds: list = field(default_factory=list)        # wiring kept from the spec
    unservable: set = field(default_factory=set)     # targets no wiring of the router's kinds can serve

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


WIRING = ("observer", "note_block", "repeater", "comparator", "redstone_wire", "redstone_torch",
          "redstone_wall_torch", "redstone_block", "target")


def strip(spec) -> tuple[fileformat.Spec, list]:
    """The spec without its wiring (pistons, the doorway, the hallway's surface, fixtures, and
    non-wiring blocks on a piston's line stay), and the wiring taken out as router elements
    (blocks of a kind the router does not place are left out of both and named in the second
    list as strings)."""
    import copy
    out = copy.deepcopy(spec)
    frame, hallway, surface = geometry(spec.door)
    material = {m.removeprefix("minecraft:") for m in spec.door.get("surface") or []}
    keep = set(frame) | set(spec.fixtures) | {p for p in surface if bare(spec.build.blocks.get(p, "air")) in material}
    lines = set()
    for p, s in spec.build.blocks.items():
        name, props = parse_state(s)
        if name.removeprefix("minecraft:") in PISTONS:
            keep.add(p)
            lines.update(add(p, STEP[props.get("facing", "north")], k) for k in range(1, 14))
    for p, s in spec.build.blocks.items():
        b = bare(s)
        if p in lines and b not in WIRING and not b.endswith("trapdoor"):
            keep.add(p)
    out.build = Build()
    seeds = []
    for p, s in spec.build.blocks.items():
        if p in keep:
            out.build.place(p, s)
            continue
        b, props = parse_state(s)
        b = b.removeprefix("minecraft:")
        if b == "observer":
            seeds.append(El("obs", p, STEP[props.get("facing", "south")]))
        elif b == "repeater":
            seeds.append(El("rep", p, STEP[props["facing"]], int(props.get("delay", 1))))
        elif b == "note_block":
            seeds.append(El("note", p))
        elif b == "iron_trapdoor":
            seeds.append(El("trap", p))
        elif is_conductor(s):
            seeds.append(El("stone", p))
        else:
            seeds.append(f"{s} @{p}")
    return out, seeds


def events_from_pulses(spec, pulses: list[dict]) -> list[dict]:
    """Absolute schedule events from pulses given relative to each input edge
    ([{"piston": [x, y, z], "at": [6, 18], "length": 2}]), as the door_cycle replays them: each
    operation's edge is found by replaying the operations before it."""
    from scripts import timing
    test = next(t for t in spec.tests if "door_cycle" in t)
    events = []
    for k in range(2):
        run, _, _ = _replay(spec, test, [timing.Event(e["tick"], tuple(e["piston"]), 0 if e["fire"] == "extend" else 1)
                                         for e in events], (0, 0, 0), (0, 0, 0))
        zero = run.ops[k][3]
        for pl in pulses:
            if pl.get("op", "both") not in ("both", ("open", "close")[k]):
                continue
            for rel in pl["at"]:
                events.append({"tick": zero + rel, "piston": list(pl["piston"]), "fire": "extend"})
                if pl.get("length", 2) is not None:  # None: extend and hold
                    events.append({"tick": zero + rel + pl.get("length", 2), "piston": list(pl["piston"]),
                                   "fire": "retract"})
    return sorted(events, key=lambda e: e["tick"])


def pulses_from_trains(data: dict, lead: int) -> list[dict]:
    """scripts.pulses' schedule ({"events", "trains": {"open", "close"}, "toggle"}) as pulses
    `lead` ticks after each input edge: its trains start at fixed ticks, not at the edges."""
    t_open, t_close = data["trains"]["open"], data["trains"]["close"]
    out = []
    for name, start, end in (("open", t_open, t_close), ("close", t_close, 10**9)):
        evs = sorted((e for e in data["events"] if start <= e["tick"] < end), key=lambda e: e["tick"])
        for i, e in enumerate(evs):
            if e["fire"] != "extend":
                continue
            off = next((f["tick"] for f in evs[i + 1:] if f["piston"] == e["piston"] and f["fire"] == "retract"), None)
            out.append({"piston": e["piston"], "at": [e["tick"] - start + lead], "op": name,
                        "length": (off - e["tick"]) if off is not None else None})
    if data.get("toggle"):  # one train for both edges
        out = [dict(p, op="both") for p in out if p["op"] == "open"]
    return out


def read_schedule(spec_path, data: dict, lead: int = 4) -> list[dict]:
    """Schedule events from timing's {"events": [...]}, scripts.pulses' trains (each started
    `lead` ticks after its input edge) or pulses relative to each edge {"pulses": [...]}."""
    if "trains" in data:
        data = {"pulses": pulses_from_trains(data, lead)}
    if "events" in data:
        return data["events"]
    if "pulses" in data:
        spec = fileformat.load(spec_path)
        if any(bare(s) in WIRING for s in spec.build.blocks.values()):
            spec, _ = strip(spec)
        return events_from_pulses(spec, data["pulses"])
    raise SystemExit('the schedule wants {"events": [...]} (scripts.timing --extract) or {"pulses": [...]}')


def load_problem(spec_path, schedule, region=None, grow=1, seeded=False) -> Problem:
    """Replay `schedule` (timing's {"events": [...]}, absolute ticks of a door_cycle) on the spec
    with every piston scripted, and read the targets, the motion and the free cells from it.
    With `seeded`, wiring already in the spec is taken out first and kept in `prob.seeds`, for
    the router to build on."""
    from scripts import timing

    spec = fileformat.load(spec_path)
    seeds = []
    if seeded:
        spec, seeds = strip(spec)
        bad = [x for x in seeds if isinstance(x, str)]
        if bad:
            raise SystemExit("the router cannot keep these wiring blocks: " + ", ".join(bad))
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
    prob.seeds = [e for e in seeds if e.pos in prob.free]
    prob.free -= {e.pos for e in seeds}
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
    # tick 0: the state before the first tick read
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
        t = min(ticks)
        landing = bare(prob.state(p, t - 2)) == "moving_piston" and prob.piston_at(p, t - 1) is not None
        if ext and rel % 2 and not landing:
            prob.unservable.add(len(prob.targets) - 1)
            prob.notes.append(f"E@{p} +{rel}: an odd tick, and the piston does not land the tick before; everything "
                              "the router places delays by an even number of ticks, so it cannot serve this "
                              "(an even gap in the schedule can)")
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
        self._emit = {}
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

    def emit_fault(self, src: Pos, o: Pos, rel: int, cond=None, length=2) -> bool:
        """Whether `src` powering cell o from rel to rel+length in every operation would power a
        resting piston that should not move then (o conductive per the replay, or `cond`)."""
        key = (src, o, rel, cond, length)
        if key in self._emit:
            return self._emit[key]
        bad = False
        for kind, a, b, zero in self.p.ops:
            for tick in range(zero + rel, zero + rel + length):
                c = self.conductive(o, tick, {}) if cond is None else cond
                cells = {o, add(o, DOWN)}
                if c:
                    cells |= {q for n in nbrs(o) for q in (n, add(n, DOWN))}
                for x in cells:
                    pa = self.p.piston_at(x, tick - 1)
                    if pa is None or pa[1]:
                        continue
                    facing = pa[0]
                    direct = (o == x and src != add(x, facing)) or (c and o in nbrs(x) and o != add(x, facing))
                    qc = (o == add(x, UP)) or (c and o in nbrs(add(x, UP)) and o != x)
                    if not (direct or qc):
                        continue
                    want = self.target_at.get((tick, x))
                    if want is not None and want[1] or (tick, x) in self.event_at or self.blocked(x, facing, tick):
                        continue
                    bad = True
        self._emit[key] = bad
        return bad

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
                        elif pw and (t + 1, x) not in self.event_at and not self.blocked(x, facing, t + 1):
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
        # a retraction counts only once the extension before it is served
        last_ext = {}
        for i, tg in enumerate(prob.targets):
            if tg.extend:
                last_ext[tg.pos] = i
            elif i in served and last_ext.get(tg.pos) not in served:
                served.discard(i)
        missing = {i: "no update with the right power" for i in range(len(prob.targets)) if i not in served}
        return Outcome(served, faults, dict(changes), missing)


# ---- the search ------------------------------------------------------------------------------------

@dataclass(order=True)
class _Node:
    cost: float
    tie: float
    seq: int
    tick: int = field(compare=False)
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
        self.group_tries = 12
        self.per_state = 4
        self.reserved, self.reserve_cost = set(), 3.0
        fixed = [q for q in prob.spec.build.blocks if q not in prob.spec.fixtures]
        self.box = (tuple(min(q[i] for q in fixed) for i in range(3)), tuple(max(q[i] for q in fixed) for i in range(3)))

    def cell_cost(self, q: Pos) -> float:
        lo, hi = self.box
        inside = all(lo[i] <= q[i] <= hi[i] for i in range(3))
        return 1.0 + (0 if inside else self.out_cost) + (self.reserve_cost if q in self.reserved else 0)

    def reserve(self, served, current):
        """Charge for the cells beside the pistons of targets still unserved (their only feeds)."""
        self.reserved = set()
        mine = {self.p.targets[current].pos} | {self.p.targets[j].pos for j in self.siblings(current)}
        for j, tg in enumerate(self.p.targets):
            if tg.extend and j not in served and tg.pos not in mine:
                self.reserved |= {q for z in (tg.pos, add(tg.pos, UP)) for q in nbrs(z)} & self.p.free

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
            ts = outcome.changes.get(e, [])[0::2]  # every element starts off: these are its rises
            first = self.p.ops[0]
            for t in ts:
                if first[1] <= t <= first[2]:
                    out.append((e.pos, t - zero, e))
        return out

    def route_target(self, els, base, i, max_expand=30000, accept=None, require=None):
        """Cheapest new elements that make target i served without new faults, or None. A* over
        (cell, tick, element) from every tap; the heuristic is the cells still needed to reach the
        piston's neighbourhood and to spend the remaining ticks (8 a cell at most, a repeater)."""
        prob, tg = self.p, self.p.targets[i]
        used = {e.pos: e for e in els}
        T = tg.rel
        partner = next((j for j, o in enumerate(prob.targets) if j > i and o.pos == tg.pos and not o.extend), None)
        goal_ticks = {T, T - 1}
        zone = {tg.pos, add(tg.pos, UP)}
        near = {q for z in zone for q in nbrs(z)} | zone

        def h(pos, t):
            d = min(sum(abs(a - b) for a, b in zip(pos, q)) for q in near)
            return max(d, (T - 1 - t + 7) // 8)
        heap, seq = [], 0
        best = {}
        for pos, t, e in self.taps(els, base):
            if t <= T - 2:
                heapq.heappush(heap, _Node(h(pos, t), self.rng.random(), seq, t, pos, e, None))
                seq += 1
        n_base_faults = len(base.faults)
        merges = {x.pos: ds for x in els if x.kind in ("note", "trap")
                  if (ds := downstream(els, x).get(tg.pos))}
        # observers already placed that watch an empty cell: whatever changes there sets them off
        dangling = {}
        for w in els:
            if w.kind == "obs" and w.watch not in used and w.watch in prob.free:
                ds = downstream(els + [El("trap", w.watch)], El("trap", w.watch)).get(tg.pos)
                if ds:
                    dangling[w.watch] = dangling.get(w.watch, set()) | ds
        tried = accepts = 0
        while heap and tried < max_expand:
            node = heapq.heappop(heap)
            tried += 1
            g = node.cost - h(node.pos, node.tick)
            path = _path(node)
            on_path = {q.pos for q in path}
            for nxt in self._expand(node, used, on_path, T, g):
                # paths avoid themselves, so a cheaper path to the same state does not make this
                # one useless: keep a few per state
                key = (nxt.pos, nxt.tick, nxt.el)
                n_seen = best.get(key, 0)
                if n_seen >= self.per_state:
                    continue
                best[key] = n_seen + 1
                nxt.seq = seq
                seq += 1
                cand = _path(nxt)
                merge = (nxt.el.kind == "obs" and nxt.el.out in merges and (T - nxt.tick in merges[nxt.el.out]
                                                                             or T - 1 - nxt.tick in merges[nxt.el.out])
                         or nxt.pos in dangling and (T - nxt.tick in dangling[nxt.pos] or T - 1 - nxt.tick in dangling[nxt.pos]))
                if (merge or nxt.tick in goal_ticks and self._may_serve(cand, tg, used)) :
                    out = self.model.run(els + cand)
                    if (i in out.served and (partner is None or partner in out.served) and base.served <= out.served
                            and len(out.faults) <= n_base_faults):
                        if require is not None and not require(els + cand, out):
                            continue
                        if accept is None:
                            return cand, out
                        more = accept(els + cand, out)
                        if more is not None:
                            return cand + more[0], more[1]
                        accepts += 1
                        if accepts >= self.group_tries:
                            return None
                if nxt.tick < T:
                    nxt.cost += h(nxt.pos, nxt.tick)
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

    def _expand(self, node, used, on_path, T, g):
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
            if o in on_path or self.model.emit_fault(n, o, t + 2):
                continue
            base_cost = g + self.cell_cost(n)
            out.append(_Node(base_cost, self.rng.random(), 0, t + 2, n, obs, node, (obs,)))
            if o in used and used[o].kind in ("note", "trap"):
                continue  # feeding an existing note block: the observer alone, above
            if not self._ok_cell(o, used, on_path | {n}):
                continue
            for kind in ("note", "trap"):
                if kind not in self.kinds:
                    continue
                el = El(kind, o)
                if el in self.banned or kind == "note" and (add(o, DOWN) in self.p.states
                                                            or self.model.emit_fault(n, o, t + 2, cond=True)):
                    continue
                out.append(_Node(base_cost + self.cell_cost(o), self.rng.random(), 0, t + 2, o, el, node, (el, obs)))
            if "rep" in self.kinds and d[1] == 0:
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
                        if rep in self.banned or self.model.emit_fault(o, rep.out, t + 2 + 2 * dl, length=max(2, 2 * dl)):
                            continue
                        cost = base_cost + self.cell_cost(o) + sum(self.cell_cost(x.pos) for x in extra)
                        out.append(_Node(cost, self.rng.random(), 0, t + 2 + 2 * dl, o, rep, node, (rep, *extra, obs)))
        if node.parent is None and node.el is not None and node.el.kind == "obs":
            # a note block or trapdoor on the output of an observer already placed
            o = node.el.out
            for kind in ("note", "trap"):
                el = El(kind, o)
                if (kind in self.kinds and self._ok_cell(o, used, on_path) and el not in self.banned
                        and not (kind == "note" and (add(o, DOWN) in self.p.states
                                                     or self.model.emit_fault(c, o, t, cond=True)))):
                    out.append(_Node(g + self.cell_cost(o), self.rng.random(), 0, t, o, el, node, (el,)))
        if node.el is not None and node.el.kind == "note" and "trap" in self.kinds:
            # an iron trapdoor beside a strongly powered note block: no delay, conducts nothing
            for d in DIRS:
                n = add(c, d)
                el = El("trap", n)
                if self._ok_cell(n, used, on_path) and el not in self.banned:
                    out.append(_Node(g + self.cell_cost(n), self.rng.random(), 0, t, n, el, node, (el,)))
        return out

    def siblings(self, i):
        """Later extend targets of the same piston (the same cell, or a cell it moves to along its
        facing). Its pulses are best fed through one merge point, so they are routed together."""
        tg = self.p.targets[i]
        same = self.piston_cells(tg.pos)
        return [j for j, o in enumerate(self.p.targets) if o.extend and o.rel > tg.rel and o.pos in same]

    def piston_cells(self, p):
        """Cells along p's piston's axis that a piston of the same facing stands in, never at the same
        tick as p's: where that piston goes."""
        prob = self.p
        ticks = range(prob.ticks + 1)
        mine = {t: prob.piston_at(p, t) for t in ticks}
        face = next((v[0] for v in mine.values() if v), None)
        out = {p}
        if face is None:
            return out
        for k in (-2, -1, 1, 2):
            q = add(p, face, k)
            theirs = {t: prob.piston_at(q, t) for t in ticks}
            if any(v and v[0] == face for v in theirs.values()) and not any(mine[t] and theirs[t] for t in ticks):
                out.add(q)
        return out

    def route_one(self, els, out, i, depth=0):
        """Route target i; if its piston fires again later, through a note block or trapdoor whose
        downstream reaches the piston, and only if its later pulses then route too (each merging
        into that point or tapping anywhere)."""
        sib = [j for j in self.siblings(i) if j not in out.served]
        if sib and depth < 3:
            cells = self.piston_cells(self.p.targets[i].pos)

            T = self.p.targets[i].rel
            zero = self.p.ops[0][3]

            def require(all_els, out2):
                for x in all_els:
                    if x.kind in ("note", "trap"):
                        ds = downstream(all_els, x)
                        for r in out2.changes.get(x, [])[0::2]:
                            if any(r - zero + d in (T, T - 1) for c in cells for d in ds.get(c, ())):
                                return True
                return False

            def accept(els2, out2):
                j = next((j for j in sib if j not in out2.served), None)
                if j is None:
                    return [], out2
                return self.route_one(els2, out2, j, depth + 1)
            tries, self.group_tries = self.group_tries, (6, 3, 2)[depth]
            got = self.route_target(els, out, i, accept=accept, require=require, max_expand=(30000, 6000, 3000)[depth])
            self.group_tries = tries
            if got is not None:
                return got
        return self.route_target(els, out, i, max_expand=30000 if depth == 0 else 4000)

    def route(self, order=None, els=None, log=None):
        prob = self.p
        els = list(els if els is not None else prob.seeds)
        out = self.model.run(els)
        todo = [i for i, tg in enumerate(prob.targets) if tg.extend]
        if order is not None:
            todo = order
        failed = {}
        for i in todo:
            if i in out.served:
                continue
            if i in prob.unservable:
                failed[i] = "odd tick"
                continue
            self.reserve(out.served, i)
            got = self.route_one(els, out, i)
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


def earliest(prob: Problem, pos: Pos) -> int | None:
    """A lower bound on the tick after the input edge that wiring through the free cells could
    power `pos`: an observer, the note block it powers and a trapdoor beside that carry a change
    three cells in 2 gt, and nothing the router places is faster."""
    from collections import deque
    dist = {prob.source: 0}
    todo = deque([prob.source])
    goal = {q for z in (pos, add(pos, UP)) for q in nbrs(z)}
    best = None
    while todo:
        c = todo.popleft()
        for n in nbrs(c):
            if n in prob.free and n not in dist:
                dist[n] = dist[c] + 1
                if n in goal and (best is None or dist[n] < best):
                    best = dist[n]
                todo.append(n)
    return None if best is None else 2 * -(-best // 3)


def downstream(els, start: El) -> dict:
    """Piston cell -> ticks after `start` changes that the wiring downstream of it powers that cell
    (directly, through a strongly powered conductor, or by quasi-connectivity on the cell above)."""
    watchers = defaultdict(list)
    at = {e.pos: e for e in els}
    for e in els:
        if e.kind == "obs":
            watchers[e.watch].append(e)
    out = defaultdict(set)

    def deliver(cells, d):
        for q in cells:
            out[q].add(d)
            out[add(q, DOWN)].add(d)
    seen = set()
    todo = [(start, 0)]
    while todo:
        e, d = todo.pop()
        if (e, d) in seen or d > 80:
            continue
        seen.add((e, d))
        if e.kind == "note":
            deliver(nbrs(e.pos), d)
        for w in watchers.get(e.pos, ()):
            o = w.out
            deliver([o], d + 2)
            x = at.get(o)
            if x is not None and x.kind in ("note", "trap"):
                todo.append((x, d + 2))
            todo.append((w, d + 2))
    return out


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
    """Run the wired build unscripted on redsim, as timing's door_cycle drives it. The run, with
    `powered` (element -> ticks its powered property changed) and `sources` (tick, piston cell)
    -> what powered it, for the piston events."""
    from scripts import timing
    from redstone.plots import MAIN
    spec = with_wiring(prob, els)
    watch = [e for e in els if e.kind != "stone"]

    class Rig(timing.TimingRig):
        def tick1(self):
            super().tick1()
            r, t = self.run_, self.run_.ticks
            for e in watch:
                v = "powered=true" in self.sim.get(self._at(e.pos))
                if v != self.last.get(e, False):
                    r.powered.setdefault(e, []).append(t)
                self.last[e] = v
            for ev in r.events:
                if ev.tick == t:
                    for q in (ev.pos, add(ev.pos, UP)):
                        r.sources[(t, ev.pos)] = r.sources.get((t, ev.pos), []) + [
                            tuple(a - o for a, o in zip(src, self.origin)) for src, via, path, n in self.sim.power_sources(self._at(q))]

    size = tuple(max(a, b + 8) for a, b in zip(MAIN.size, spec.build.bounds()[1]))
    rig = Rig(spec, size=size)
    rig.last = {}
    rig.run_.powered, rig.run_.sources = {}, {}
    try:
        timing.door_cycle(rig, spec)
    except Exception as e:  # noqa: BLE001
        rig.run_.error = f"redsim: {e}"
    return rig.run_, spec


def blame(prob: Problem, els, model_out: Outcome, run) -> list[El]:
    """The elements to ban after a mismatch: the first element whose powered changes differ from
    the model's, else the elements that powered the first wrong piston event."""
    first = []
    for e in els:
        if e.kind == "stone":
            continue
        want = model_out.changes.get(e, [])
        got = run.powered.get(e, [])
        if want != got:
            diff = next((a for a, b in zip(want + [10**9], got + [10**9]) if a != b), 10**9)
            first.append((min(diff, 10**9), e))
    if first:
        first.sort(key=lambda x: x[0])
        return [first[0][1]]
    rows, extra = compare(prob, run)
    by_pos = {e.pos: e for e in els}
    for e in sorted(extra, key=lambda e: e.tick):
        srcs = run.sources.get((e.tick, e.pos), [])
        hit = [by_pos[q] for q in srcs if q in by_pos]
        if hit:
            return hit
    return []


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


def score(prob: Problem, els, run) -> tuple:
    rows, extra = compare(prob, run)
    off = sum(1 for tg, arr in rows if any(a != tg.rel for a in arr)) + len(extra)
    return off, len(els)


def solve(prob: Problem, kinds=("obs", "note", "trap", "rep"), tries=None, seconds=60.0, seed=0, log=None,
          out_cost=0.0, first=False, patience=40):
    """Route with restarts until `seconds` (or `tries`) run out: targets that failed go first next
    time; every routing is run on redsim, and a mismatch the model did not predict bans the
    element at fault. Once one passes, stop after `patience` tries without a smaller one (with
`first`, at once). The best (fewest
    targets off on redsim, then fewest cells): (elements, model outcome, redsim run)."""
    import time
    t0 = time.time()
    router = Router(prob, kinds, seed, out_cost)
    prio = defaultdict(int)
    heads = defaultdict(list)  # a target -> the earlier pulses of its piston, routed with it
    for i, tg in enumerate(prob.targets):
        if tg.extend:
            for j in router.siblings(i):
                heads[j].append(i)
    best, since = None, 0
    k = 0
    while time.time() - t0 < seconds and (tries is None or k < tries):
        jitter = 0 if k == 0 else 1.5  # later tries shuffle targets of nearly equal priority
        order = sorted((i for i, tg in enumerate(prob.targets) if tg.extend),
                       key=lambda i: (-prio[i] + router.rng.uniform(0, jitter), prob.targets[i].rel))
        els, out, failed = router.route(order)
        for i in failed:
            prio[i] += 1
            for h in heads.get(i, ()):
                prio[h] += 1
        run, _ = verify(prob, els)
        sc = score(prob, els, run)
        k += 1
        if log:
            log(f"try {k}: {len(els)} cells, model serves {len(out.served)}/{len(prob.targets)}, "
                f"redsim: {sc[0]} off" + (f", banned {len(router.banned)}" if router.banned else ""))
        since += 1
        if best is None or sc < best[0]:
            best, since = (sc, els, out, run), 0
        if sc[0] and not set(failed) - prob.unservable:
            for e in blame(prob, els, out, run):
                router.banned.add(e)
                if log:
                    log(f"  ban {e.label()}")
        if best[0][0] == 0 and (first or since >= patience):
            break
        if since >= 25 and best[0][0]:  # stuck: start the priorities again
            prio.clear()
            since = 0
    return best[1], best[2], best[3]


def _solve_worker(args):
    spec_path, schedule, region, grow, seeded, kinds, seconds, seed, first = args
    prob = load_problem(spec_path, schedule, region, grow, seeded)
    els, out, run = solve(prob, kinds, None, seconds, seed, first=first)
    return score(prob, els, run), seed, [(e.kind, e.pos, e.face, e.delay) for e in els]


def solve_parallel(spec_path, schedule, region=None, grow=1, seeded=False, kinds=("obs", "note", "trap", "rep"),
                   seconds=60.0, jobs=4, first=False):
    """`solve` with one seed per process; the best result's elements and its seed."""
    from concurrent.futures import ProcessPoolExecutor
    args = [(spec_path, schedule, region, grow, seeded, kinds, seconds, seed, first) for seed in range(jobs)]
    try:
        with ProcessPoolExecutor(jobs) as pool:
            results = list(pool.map(_solve_worker, args))
    except PermissionError:  # no process pools here (a sandbox without semaphores): one search
        results = [_solve_worker(args[0])]
    sc, seed, els = min(results)
    return [El(k, p, f, d) for k, p, f, d in els], seed, sorted(r[0] for r in results)
