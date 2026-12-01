"""Searches a door's piston firing orders: which pistons fire, in what order, as short pulses or
long holds, so the doorway goes from closed to open and back to exactly where it started; then
the shortest gaps between them on redsim.

    python -m scripts.pulses <spec> [--toggle] [--max-ops N] [--width 2[,1,...]] [--no-holds]
                             [--no-pulses] [--top K] [--json FILE] [--png FILE] [--max-states N]

The spec is a motion layout: pistons and door blocks with a `door:` section (wiring may be
present; scripted pistons ignore power). An op fires the piston standing at a cell: `P2@x,y,z`
extends it and retracts it 2 gt later (a sticky piston leaves a pushed block out, or fetches
the block two cells in front), `E@` extends and holds, `R@` retracts. A piston that another one
moved is named by the cell it fires from.

1. Order search, on rest-to-rest moves: each move is one op run on redsim from a world at rest
   until it is at rest again, memoised, so the model is the game's own pistons. Pistons whose
   moves never touch the same cells form independent groups, searched apart and fired in
   parallel. Without --toggle it finds the shortest opening train and the shortest train back
   to the start; with --toggle one train that does both (the same pulses opening and closing).
   Breadth-first and exhaustive up to --max-ops ops per group, so "none up to N" is a fact
   about one-op-at-a-time trains of these op kinds; a group that hits --max-states says so.
2. Gaps, on redsim with the pistons scripted (scripts.timing's replay): an op waits g ticks
   after the last earlier op of its group whose cells it shares; every g starts equal and is
   then lowered one at a time while the door still works (best found, not exhaustive). A
   piston landing in a tick can fire in that tick, as under power.

Prints the orders, the best schedule's chart, and the doorway's clear and closed ticks;
--json writes a schedule `scripts.timing <spec> --schedule FILE` replays.
"""

import argparse
import array
import json
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from redstone import door as door_mod, fileformat, library, spec as spec_module
from redstone.harness import parse_state
from redstone.plots import MAIN
from scripts import timing

PISTONS = ("piston", "sticky_piston")
GLUE = ("slime_block", "honey_block")
STEPS = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
SETTLE_CAP = 60  # ticks an op may take to come to rest
START_GAPS = (3, 4, 6, 8, 12)


@dataclass(frozen=True, order=True)
class Op:
    pos: tuple
    kind: str  # "P" pulse, "E" extend and hold, "R" retract
    width: int = 0

    def label(self) -> str:
        return f"{self.kind}{self.width or ''}@{self.pos[0]},{self.pos[1]},{self.pos[2]}"

    def events(self, t: int) -> list:
        if self.kind == "P":
            return [timing.Event(t, self.pos, 0), timing.Event(t + self.width, self.pos, 1)]
        return [timing.Event(t, self.pos, 0 if self.kind == "E" else 1)]


def add(a, b, k=1):
    return tuple(x + k * y for x, y in zip(a, b))


class World:
    """Rest states of a spec's box as region bytes, and memoised rest-to-rest moves on redsim."""

    def __init__(self, spec, widths=(2,), pulses=True, holds=True):
        if timing.redsim is None:
            raise SystemExit(timing.BUILD_HINT)
        self.spec, self.widths, self.pulses, self.holds = spec, widths, pulses, holds
        lo, hi = spec.build.bounds()
        self.lo, self.hi = add(lo, (-2, -1, -2)), add(hi, (2, 2, 2))  # scripts.timing's box
        self.n = tuple(b - a + 1 for a, b in zip(self.lo, self.hi))
        self.test = next(t for t in spec.tests if "door_cycle" in t)
        rig = timing.TimingRig(spec, [], size=tuple(max(a, b + 8) for a, b in zip(MAIN.size, hi)))
        rig.load(spec.build, probe=set(spec.named.values()), update=spec.update_pass)
        rig.step(spec_module.SETTLE)
        self.origin = rig.origin
        self.abs_lo, self.abs_hi = rig._at(self.lo), rig._at(self.hi)
        self.start = self.region(rig.sim)
        self.names = {}
        self.moves = {}  # (state, op) -> (next state, touched cells) or None
        self.doorway = door_mod.geometry(spec.door)[0]
        self.door_block = {p: spec.build.blocks.get(p, "air").split("[")[0].removeprefix("minecraft:") for p in self.doorway}
        self.sims = 0
        self.mask = None
        self.unsettled = set()  # (state, op) that did not come to rest within SETTLE_CAP ticks

    # ---- cells ----
    def region(self, sim) -> bytes:
        return bytes(memoryview(array.array("H", sim.region(self.abs_lo, self.abs_hi))))

    def index(self, p) -> int:
        x, y, z = (a - b for a, b in zip(p, self.lo))
        if not (0 <= x < self.n[0] and 0 <= y < self.n[1] and 0 <= z < self.n[2]):
            return -1
        return x + self.n[0] * (z + self.n[2] * y)

    def pos(self, i) -> tuple:
        nx, nz = self.n[0], self.n[2]
        return (self.lo[0] + i % nx, self.lo[1] + i // (nx * nz), self.lo[2] + i // nx % nz)

    def name(self, v) -> str:
        if v not in self.names:
            self.names[v] = timing.redsim.Sim.state_name(v)
        return self.names[v]

    def ids(self, state):
        a = array.array("H")
        a.frombytes(state)
        return a

    def at(self, state, p) -> str:
        i = self.index(p)
        return "air" if i < 0 else self.name(self.ids(state)[i])

    def pistons(self, state):
        """[(cell, facing, sticky, extended)] of the pistons standing in a state."""
        out = []
        for i, v in enumerate(self.ids(state)):
            s = self.name(v)
            if s.split("[")[0] in PISTONS:
                name, props = parse_state(s)
                out.append((self.pos(i), timing.FACE[props["facing"]], name == "sticky_piston", props.get("extended") == "true"))
        return out

    def ops(self, state, others=frozenset()):
        """The ops at every piston of `state` but those standing on an `others` cell."""
        out = []
        for p, face, sticky, ext in self.pistons(state):
            if p in others:
                continue
            if ext:
                if self.holds:
                    out.append(Op(p, "R"))
            else:
                if self.pulses:
                    out.extend(Op(p, "P", w) for w in self.widths)
                if self.holds:
                    out.append(Op(p, "E"))
        return out

    def reads(self, state, op) -> set:
        """Cells an op's outcome can depend on: the piston, the line it pushes up to the first
        air or wall, the block it would fetch, and every neighbour of glue on the way."""
        p = op.pos
        face = timing.FACE[parse_state(self.at(state, p))[1]["facing"]]
        out = {p, add(p, face), add(p, face, 2)}
        c = add(p, face)
        for _ in range(14 if op.kind != "R" else 0):
            s = self.at(state, c)
            out.add(c)
            if s == "air":
                break
            if s.startswith(GLUE):
                out.update(add(c, d) for d in STEPS)
            c = add(c, face)
        f = add(p, face, 2)
        if self.at(state, f).startswith(GLUE):
            out.update(add(f, d) for d in STEPS)
        return out

    # ---- moves ----
    def load(self, state):
        sim = timing.redsim.Sim()
        ox, oy, oz = self.origin
        for i, v in enumerate(self.ids(state)):
            s = self.name(v)
            if s != "air":
                x, y, z = self.pos(i)
                sim.setblock((ox + x, oy + y, oz + z), s, True)
        sim.scripted(True)
        return sim

    def move(self, state, op):
        """The rest state after `op`, and the cells it touched; None if it does nothing here."""
        key = (state, op)
        if key in self.moves:
            return self.moves[key]
        self.sims += 1
        sim = self.load(state)
        evs = op.events(1)
        last, result, rest = evs[-1].tick, None, False
        for t in range(1, SETTLE_CAP + 1):
            ok = True
            for e in evs:
                if e.tick == t and not sim.fire(add(self.origin, e.pos), e.kind == 0):
                    ok = False
            if not ok:
                rest = True
                break
            sim.tick(1)
            if t >= last and not sim.pending_events and not sim.pending_ticks:
                new = self.region(sim)
                if not any(self.name(v).startswith("moving_piston") for v in set(self.ids(new))):
                    if new != state:
                        a, b = self.ids(state), self.ids(new)
                        changed = {self.pos(i) for i in range(len(a)) if a[i] != b[i]}
                        result = (new, frozenset(changed | self.reads(state, op)))
                    rest = True
                    break
        if not rest:
            self.unsettled.add(key)
        self.moves[key] = result
        return result

    def same(self, a: bytes, b: bytes) -> bool:
        """Whether two frames agree on every cell a piston move has touched (wiring may differ)."""
        if a == b:
            return True
        if self.mask is None:
            cells = set(self.doorway).union(*(r[1] for r in self.moves.values() if r))
            self.mask = sorted(i for i in map(self.index, cells) if i >= 0)
        x, y = self.ids(a), self.ids(b)
        return all(x[i] == y[i] for i in self.mask)

    # ---- goals ----
    def is_open(self, state, cells) -> bool:
        return all(self.at(state, p) == "air" for p in cells)

    def is_closed(self, state) -> bool:
        return all(self.at(state, p).split("[")[0] == self.door_block[p] for p in self.doorway)


@dataclass
class Group:
    seeds: frozenset  # piston cells at the start
    touched: set = field(default_factory=set)
    dist: dict = field(default_factory=dict)  # state -> (depth, parent state, op)
    capped: bool = False
    others: frozenset = frozenset()  # other groups' piston cells at the start: never fired by this one
    own: set = field(default_factory=set)  # cells touched near the start: the doorway cells it must clear

    def name(self):
        return " ".join("{},{},{}".format(*p) for p in sorted(self.seeds))


def explore(world, g: Group, depth: int, cap: int) -> None:
    """Breadth-first from the start over the group's own ops, to `depth` ops."""
    g.touched, g.capped = set(g.seeds), False
    g.dist = {world.start: (0, None, None)}
    q = deque([world.start])
    while q:
        s = q.popleft()
        d = g.dist[s][0]
        if d >= depth:
            continue
        for op in world.ops(s, g.others):
            r = world.move(s, op)
            g.touched |= world.reads(s, op)
            if r is None:
                continue
            new, touched = r
            g.touched |= touched
            if new not in g.dist:
                if len(g.dist) >= cap:
                    g.capped = True
                    return
                g.dist[new] = (d + 1, s, op)
                q.append(new)


def groups_of(world, depth: int, cap: int) -> list[Group]:
    """Pistons in groups whose moves share no cell, explored."""
    every = frozenset(p for p, *_ in world.pistons(world.start))

    def group(seeds):
        g = Group(seeds, others=every - seeds)
        explore(world, g, depth, cap)
        return g
    gs = [group(frozenset({p})) for p in every]
    merged = True
    while merged:
        merged = False
        for i in range(len(gs)):
            for j in range(i + 1, len(gs)):
                if gs[i].touched & gs[j].touched:
                    g = group(gs[i].seeds | gs[j].seeds)
                    gs = [x for k, x in enumerate(gs) if k not in (i, j)] + [g]
                    merged = True
                    break
            if merged:
                break
    for g in gs:
        g.own = set(g.touched)
    return sorted(gs, key=lambda g: sorted(g.seeds))


def path(dist, s) -> list:
    out = []
    while dist[s][1] is not None:
        out.append(dist[s][2])
        s = dist[s][1]
    return out[::-1]


def back_to(world, g: Group, frm, depth: int, cap: int):
    """Shortest op list from `frm` back to the start; (ops, capped)."""
    dist = {frm: (0, None, None)}
    q = deque([frm])
    while q:
        s = q.popleft()
        if s == world.start:
            return path(dist, s), False
        d = dist[s][0]
        if d >= depth:
            continue
        for op in world.ops(s, g.others):
            r = world.move(s, op)
            if r and r[0] not in dist:
                if len(dist) >= cap:
                    return None, True
                dist[r[0]] = (d + 1, s, op)
                q.append(r[0])
    return None, False


def toggle_from(world, g: Group, o, depth: int, cap: int):
    """Shortest train taking the start to `o` and `o` back to the start; (ops, capped)."""
    k = world.start
    dist = {(k, o): (0, None, None)}
    q = deque([(k, o)])
    while q:
        xy = q.popleft()
        if xy == (o, k):
            return path(dist, xy), False
        d = dist[xy][0]
        if d >= depth:
            continue
        x, y = xy
        for op in sorted(set(world.ops(x, g.others)) | set(world.ops(y, g.others))):
            rx, ry = world.move(x, op), world.move(y, op)
            if rx is None and ry is None or (x, op) in world.unsettled or (y, op) in world.unsettled:
                continue
            nxt = (rx[0] if rx else x, ry[0] if ry else y)
            if nxt not in dist:
                if len(dist) >= cap:
                    return None, True
                dist[nxt] = (d + 1, xy, op)
                q.append(nxt)
    return None, False


@dataclass
class Plan:
    """One group's trains: `open` and `close` op lists (the same list for a toggle)."""
    group: Group
    open: list
    close: list


def solve(world, g: Group, toggle: bool, depth: int, cap: int, top: int):
    """The group's shortest few plans (each from a different open state), whether a cap cut the
    search short, and the doorway cells it must clear (None if it has none)."""
    cells = [p for p in world.doorway if p in g.own and world.at(world.start, p) != "air"]
    if not cells:
        return None, False, cells
    opens = sorted((d, s) for s, (d, *_) in g.dist.items() if world.is_open(s, cells))
    found, capped = [], g.capped
    for d, o in opens:
        limit = depth if len(found) < top else max(len(p.open) + len(p.close) * (not toggle) for p in found)
        if d > limit:
            break
        if toggle:
            w, c = toggle_from(world, g, o, limit, cap)
            plan = w and Plan(g, w, w)
        else:
            w, c = back_to(world, g, o, depth, cap)
            plan = w and Plan(g, path(g.dist, o), w)
        capped |= c
        if plan:
            found.append(plan)
            found.sort(key=lambda p: (len(p.open) + (0 if toggle else len(p.close)), [o.label() for o in p.open]))
            found = found[:top]
    return found, capped, cells


def joint(world, plans, toggle: bool) -> bool:
    """Whether the groups' best plans, run one after another in one world, open the door and
    bring it back to the start."""
    s = run_ops(world, world.start, [o for pl in plans for o in pl.open])
    if not world.is_open(s, world.doorway):
        return False
    return run_ops(world, s, [o for pl in plans for o in pl.close]) == world.start


def search(world, toggle: bool, depth: int, cap: int, top: int, group_depth: int, log=print):
    """Each group's best few plans and the groups; a group with no plan gets an empty list.

    Pistons are grouped by the cells their moves touch within `group_depth` ops of the start; a
    move further out may still reach another group's cells, so the plans are run together once
    more, and a failure there, or a group with no plan, merges the groups and searches again."""
    t0 = time.time()
    gs = groups_of(world, group_depth, cap)
    what = "one train that opens and closes" if toggle else "an opening and a closing train"
    while True:
        plans, lines, stuck = {}, [], []
        for g in gs:
            explore(world, g, depth, cap)
            before = len(world.unsettled)
            found, capped, cells = solve(world, g, toggle, depth, cap, top)
            capped |= len(world.unsettled) > before or any(k[0] in g.dist for k in world.unsettled)
            plans[g.seeds] = found
            if found is None:
                continue
            if not found:
                lines.append(f"[{g.name()}]: no {what} of up to {depth} ops"
                             + (" found, but not exhaustive (state cap hit, or a move that never came to rest)" if capped else
                                f" exists ({len(g.dist)} states searched exhaustively)"))
            else:
                n = len(found[0].open) if toggle else f"{len(found[0].open)}+{len(found[0].close)}"
                lines.append(f"[{g.name()}]: {len(g.dist)} states; shortest {what}: {n} ops"
                             + (" (not exhaustive: state cap hit, or a move that never came to rest)" if capped else ""))
        covered = set().union(*(g.own | g.touched for g in gs)) if gs else set()
        stuck = [p for p in world.doorway if p not in covered and world.at(world.start, p) != "air"]
        best = [v[0] for v in plans.values() if v]
        failed = any(v == [] for v in plans.values())
        if len(gs) > 1 and (failed or not stuck and not joint(world, best, toggle)):
            for line in lines:
                log("  " + line)
            log(f"{len(gs)} groups " + ("leave part of the door without a train" if failed else "interfere when run together")
                + ": searching all pistons as one group")
            gs = [Group(frozenset().union(*(g.seeds for g in gs)), own=set().union(*(g.own for g in gs)))]
            continue
        break
    log(f"{len(world.pistons(world.start))} pistons in " + (f"{len(gs)} groups that move apart (within {group_depth} ops of the start)"
        if len(gs) > 1 else "one group") + f"; {world.sims} moves run on redsim, {time.time() - t0:.1f} s")
    for line in lines:
        log("  " + line)
    if stuck:
        log("no piston moves doorway cell(s) " + " ".join("{},{},{}".format(*p) for p in stuck) + ": no order opens it")
    return gs, plans, stuck


# ---- gaps on redsim ---------------------------------------------------------------------------------

def deps(world, ops, s) -> list[list[int]]:
    """For each op, the earlier ops of its train whose cells it shares, run from state `s`."""
    cells = []
    for op in ops:
        r = world.move(s, op)
        cells.append(r[1] if r else world.reads(s, op))
        s = r[0] if r else s
    return [[i for i in range(j) if cells[i] & cells[j]] for j in range(len(ops))]


@dataclass
class Train:
    ops: list
    pre: list
    gaps: list
    quiet: frozenset = frozenset()  # ops that find no piston to fire, or nothing to move, this time

    def ticks(self, t0) -> list[int]:
        out = []
        for j, pre in enumerate(self.pre):
            out.append((max(out[i] for i in pre) if pre else t0) + self.gaps[j])
        return out

    def events(self, t0):
        evs = []
        for k, (t, op) in enumerate(zip(self.ticks(t0), self.ops)):
            evs.extend((e.tick, k, i, e, k in self.quiet) for i, e in enumerate(op.events(t)))
        return evs

    def span(self, t0):
        return max([x[3].tick for x in self.events(t0)] + [t0]) - t0


@dataclass
class Result:
    ok: bool
    why: str = ""
    run: object = None
    events: list = field(default_factory=list)
    t0: int = 0
    t1: int = 0
    open_at: int = 0
    closed_at: int = 0
    idle: list = field(default_factory=list)  # events of quiet ops that did not fire
    loose: bool = False  # the end differs from the start only in cells no piston move touches

    def score(self):
        return (self.open_at - self.t0) + (self.closed_at - self.t1)


T0 = spec_module.SETTLE + 4


def evaluate(world, opening: list, closing: list) -> Result:
    """Replay both trains (lists of Train, fired in parallel) on redsim, as scripts.timing --schedule does."""
    span = max([t.span(T0) for t in opening] + [0])
    t1 = T0 + span + 20
    evs = sorted([x for t in opening for x in t.events(T0)] + [x for t in closing for x in t.events(t1)], key=lambda x: x[:3])
    events = [x[3] for x in evs]
    quiet = {id(x[3]) for x in evs if x[4]}
    run = timing.simulate(world.spec, world.test, events)
    res = Result(False, run=run, events=events, t0=T0, t1=t1)
    res.idle = [e for e in run.unfired if id(e) in quiet]
    unfired = [e for e in run.unfired if id(e) not in quiet]
    if run.error:
        res.why = run.error
    elif unfired:
        res.why = "not fired: " + ", ".join(f"{e.tick}:{'ER'[e.kind]}@{e.pos}" for e in unfired[:4])
    elif run.ticks <= max(e.tick for e in events) + 2:
        res.why = "the run ended before the last event"
    else:
        way = run.doorway
        clear = [not o for o, _ in way]
        if not clear[t1 - 2]:
            res.why = "the doorway is not clear when the closing train starts"
        elif not way[-1][1] or not world.same(run.frames[-1], run.frames[spec_module.SETTLE - 1]):
            res.why = "the world does not end as it started"
        else:
            a = t1 - 1
            while a > T0 and clear[a - 2]:
                a -= 1
            b = run.ticks
            while b > t1 and way[b - 2][1]:
                b -= 1
            res.ok, res.open_at, res.closed_at = True, a, b
            res.loose = run.frames[-1] != run.frames[spec_module.SETTLE - 1]
    return res


def fit_gaps(world, plans, toggle: bool, log=print):
    """Lower every gap of the chosen plans as far as redsim allows; (opening, closing, result)."""
    def trains(gaps):
        opening, closing, k = [], [], 0
        for pl, pre_o, pre_c, q_o, q_c in plans:
            n = len(pl.open)
            go = gaps[k:k + n]
            k += n
            opening.append(Train(pl.open, pre_o, go, q_o))
            if toggle:
                closing.append(Train(pl.close, pre_c, go, q_c))
            else:
                closing.append(Train(pl.close, pre_c, gaps[k:k + len(pl.close)], q_c))
                k += len(pl.close)
        return opening, closing
    n = sum(len(pl.open) + (0 if toggle else len(pl.close)) for pl, *_ in plans)
    firsts = []
    k = 0
    for pl, pre_o, pre_c, *_ in plans:
        firsts += [not p for p in pre_o]
        if not toggle:
            firsts += [not p for p in pre_c]
    best, gaps = None, None
    for g in START_GAPS:
        trial = [0 if f else g for f in firsts]
        r = evaluate(world, *trains(trial))
        if r.ok:
            best, gaps = r, trial
            break
    if best is None:
        return None, r
    improved = True
    while improved:
        improved = False
        for j in range(n):
            for v in range(0, gaps[j]):
                trial = gaps[:j] + [v] + gaps[j + 1:]
                r = evaluate(world, *trains(trial))
                if r.ok and (r.score(), sum(trial)) < (best.score(), sum(gaps)):
                    best, gaps, improved = r, trial, True
                    break
    return trains(gaps), best


# ---- output -----------------------------------------------------------------------------------------

def describe(train: Train, t0: int) -> str:
    return "  ".join(f"+{t - t0} {op.label()}" for t, op in zip(train.ticks(t0), train.ops))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--toggle", action="store_true", help="one train must open and close the door")
    ap.add_argument("--max-ops", type=int, default=10, help="longest train searched per group (default 10)")
    ap.add_argument("--width", default="2", help="pulse lengths in gt, comma separated (default 2)")
    ap.add_argument("--no-holds", action="store_true", help="pulses only")
    ap.add_argument("--no-pulses", action="store_true", help="holds only")
    ap.add_argument("--top", type=int, default=3, help="orders per group to fit gaps for (default 3)")
    ap.add_argument("--group-depth", type=int, default=2, help="ops from the start over which pistons count as apart")
    ap.add_argument("--max-states", type=int, default=20000, help="states per group before giving up")
    ap.add_argument("--json", metavar="FILE", help="write the best schedule for scripts.timing --schedule")
    ap.add_argument("--png", metavar="FILE", help="also draw the best schedule's chart")
    a = ap.parse_args(argv)
    spec = fileformat.load(library.path_of(a.spec))
    if not spec.door or not any("door_cycle" in t for t in spec.tests):
        raise SystemExit(f"{spec.name} has no door: section and door_cycle test to take the doorway from")
    world = World(spec, tuple(int(w) for w in a.width.split(",")), not a.no_pulses, not a.no_holds)
    if not world.is_closed(world.start):
        raise SystemExit("the door does not stand closed after settling")
    kinds = ", ".join(([f"{a.width} gt pulses"] if not a.no_pulses else []) + (["holds"] if not a.no_holds else []))
    print(f"{spec.name}: {'toggle (one train opens and closes)' if a.toggle else 'open, then close'}; "
          f"ops: {kinds}; up to {a.max_ops} ops a group, one op at a time, each run to rest")
    gs, plans, stuck = search(world, a.toggle, a.max_ops, a.max_states, a.top, a.group_depth)
    if stuck or any(v == [] for v in plans.values()):
        print("no schedule: some part of the door has no order (above)")
        return 1
    chosen = [(g, plans[g.seeds]) for g in gs if plans[g.seeds]]
    if not chosen:
        print("no piston needs to fire: the doorway is already clear")
        return 1
    for g, pls in chosen:
        for i, pl in enumerate(pls):
            words = " ".join(o.label() for o in pl.open)
            print(f"  {'best' if i == 0 else 'alt '} [{g.name()}]: " + (words if a.toggle else
                  f"open {words} | close " + " ".join(o.label() for o in pl.close)))
    # Fit gaps for each group's alternatives in turn (the others at their first), keep the best.
    pick = {g.seeds: 0 for g, _ in chosen}

    def fitted(pick):
        sel = []
        for g, pls in chosen:
            pl = pls[pick[g.seeds]]
            o = run_ops(world, world.start, pl.open)
            d_open, d_close = deps(world, pl.open, world.start), deps(world, pl.close, o)
            if a.toggle:
                d_open = d_close = [sorted(set(x) | set(y)) for x, y in zip(d_open, d_close)]
            sel.append((pl, d_open, d_close, quiet(world, pl.open, world.start), quiet(world, pl.close, o)))
        return fit_gaps(world, sel, a.toggle)
    t = time.time()
    trains, best = fitted(pick)
    tried = 1
    for g, pls in chosen:
        for i in range(1, len(pls)):
            alt = dict(pick, **{g.seeds: i})
            tr, r = fitted(alt)
            tried += 1
            if tr and (best is None or not best.ok or r.score() < best.score()):
                trains, best, pick = tr, r, alt
    if trains is None:
        print(f"no gaps up to {START_GAPS[-1]} ticks make the order work on redsim: {best.why}")
        return 1
    opening, closing = trains
    print(f"gaps fitted on redsim for {tried} order{'s' * (tried != 1)} in {time.time() - t:.1f} s (descent: best found, not exhaustive)")
    print(f"opening train from tick {best.t0}: " + " | ".join(describe(tr, best.t0) for tr in opening))
    if not a.toggle:
        print(f"closing train from tick {best.t1}: " + " | ".join(describe(tr, best.t1) for tr in closing))
    else:
        print(f"closing train: the same, from tick {best.t1}")
    print(f"doorway: clear from tick {best.open_at} ({best.open_at - best.t0} gt after the opening train starts), "
          f"closed from tick {best.closed_at} ({best.closed_at - best.t1} gt after the closing train starts)")
    if best.idle:
        print("events that find no piston, or a blocked push, and do nothing that time (as the search expects): "
              + ", ".join(f"{e.tick}:{'ER'[e.kind]}@{e.pos[0]},{e.pos[1]},{e.pos[2]}" for e in best.idle))
    if best.loose:
        print("the end matches the start on every cell a piston moves; wiring cells differ")
    run = best.run
    print(timing.chart(run, spec, best.t0 - 1, best.closed_at + 2))
    if a.json:
        Path(a.json).write_text(json.dumps({
            "spec": spec.name, "test": world.test["name"], "toggle": a.toggle,
            "trains": {"open": best.t0, "close": best.t1},
            "doorway": {"clear": best.open_at, "closed": best.closed_at},
            "events": [e.as_json() for e in best.events]}, indent=1) + "\n")
        print(f"schedule -> {a.json}  (python -m scripts.timing {a.spec} --schedule {a.json})")
    if a.png:
        timing.png(run, a.png, best.t0 - 1, best.closed_at + 2)
        print(f"png: {a.png}")
    return 0


def quiet(world, ops, s) -> frozenset:
    """The ops of a train, run from `s`, that change nothing."""
    out = set()
    for k, op in enumerate(ops):
        r = world.move(s, op)
        if r is None:
            out.add(k)
        s = r[0] if r else s
    return frozenset(out)


def run_ops(world, s, ops):
    for op in ops:
        r = world.move(s, op)
        s = r[0] if r else s
    return s


if __name__ == "__main__":
    sys.exit(main())
