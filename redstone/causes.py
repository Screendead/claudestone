"""Cause chains from redsim's causal log (redsim/src/cause.rs), for scripts.why and scripts.duty.

`run(spec, test)` runs one test on the simulator with the log on and returns a `Log`: every
state change, scheduled tick, block event, neighbour update that led somewhere, piston move and
refused move, each linked to the event it came from, plus what powered each block that changed.
Positions are spec-local; `tick` is the test's tick (the frame it shows in), placement is -1.
"""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import fileformat, library
from . import spec as spec_module
from .harness import parse_state
from .plots import MAIN, plot_for

REDSIM_PY = Path(__file__).resolve().parent.parent / "redsim" / "py"
BUILD_HINT = ("the simulator's Python module is not built: (cd redsim && PYO3_PYTHON=../.venv/bin/python "
              "cargo build --release --features python && cp target/release/libredsim.dylib py/redsim.so)")


def _simrig():
    if str(REDSIM_PY) not in sys.path:
        sys.path.insert(0, str(REDSIM_PY))
    try:
        import simrig
    except ImportError as e:
        raise SystemExit(f"{e}: {BUILD_HINT}") from None
    return simrig


def supported(state: str) -> bool:
    return _simrig().redsim.Sim.supported(state.split("{", 1)[0])


@dataclass
class Event:
    i: int
    kind: str
    tick: int
    pos: tuple
    other: tuple
    via: tuple
    parent: int
    text: str

    @property
    def new(self) -> str:
        return self.text.split(">", 1)[1] if self.kind == "B" else ""

    @property
    def old(self) -> str:
        return self.text.split(">", 1)[0] if self.kind == "B" else ""


@dataclass
class Log:
    spec: fileformat.Spec
    test: dict
    events: list[Event]
    result: str  # "passed", or the failure's first line
    origin: tuple
    samples: dict = field(default_factory=dict)  # tick -> whatever on_tick returned

    def parent(self, e: Event) -> Event | None:
        return self.events[e.parent] if e.parent >= 0 else None

    def sibling_change(self, e: Event) -> Event | None:
        """For an update from block X: X's change that sent it, when X changed in the same frame
        and sent its updates after its own change returned (dust, commands)."""
        if not hasattr(self, "_by_parent"):
            self._by_parent = {}
            for x in self.events:
                if x.kind == "B":
                    self._by_parent.setdefault((x.parent, x.pos), []).append(x)
        found = None
        for x in self._by_parent.get((e.parent, e.other), []):
            if x.i < e.i:
                found = x
        return found

    def moves_into(self, pos) -> list[Event]:
        if not hasattr(self, "_moves"):
            self._moves = {}
            for e in self.events:
                if e.kind == "V":
                    self._moves.setdefault(e.other, []).append(e)
        return self._moves.get(tuple(pos), [])

    def changes(self, pos=None):
        return self.at_pos("B", pos) if pos is not None else [e for e in self.events if e.kind == "B"]

    def at_pos(self, kind: str, pos) -> list[Event]:
        """Events of one kind at pos, in order (indexed on first use)."""
        if not hasattr(self, "_index"):
            self._index = {}
            for e in self.events:
                self._index.setdefault((e.kind, e.pos), []).append(e)
        return self._index.get((kind, tuple(pos)), [])

    def state_at(self, pos, tick: int) -> str:
        """The block at pos after `tick`'s frame: placement counts as tick -1."""
        e = self.last_change(pos, tick)
        return e.new if e else "air"

    def last_change(self, pos, tick: int) -> Event | None:
        found = None
        for e in self.at_pos("B", pos):
            if e.tick <= tick:
                found = e
        return found

    def power(self, pos, tick: int) -> list[Event]:
        """What powered pos at the end of `tick`, if it changed then (W events)."""
        seen, out = set(), []
        for e in self.at_pos("W", pos):
            if e.tick == tick and (e.other, e.via, e.text) not in seen:
                seen.add((e.other, e.via, e.text))
                out.append(e)
        return out

    def name_of(self, pos) -> str:
        for kind, cells in (("input", self.spec.inputs), ("", self.spec.named)):
            for n, p in cells.items():
                if tuple(p) == tuple(pos):
                    return f"{kind} {n}".strip()
        return ""

    def is_design(self, pos) -> bool:
        return tuple(pos) in self.spec.build.blocks and tuple(pos) not in self.spec.fixtures


def find_spec(name: str) -> fileformat.Spec:
    if name.endswith(".yaml") and Path(name).exists():
        return fileformat.load(name)
    try:
        return fileformat.load(library.path_of(name))
    except (LookupError, FileNotFoundError, ValueError) as e:
        raise SystemExit(f"no spec {name!r}: {e}") from None


def pick_test(spec: fileformat.Spec, name: str | None) -> dict:
    if not spec.tests:
        raise SystemExit(f"{spec.name} has no tests")
    if name is None:
        return spec.tests[0]
    for t in spec.tests:
        if t["name"] == name:
            return t
    raise SystemExit(f"{spec.name} has no test {name!r}; tests: " + "; ".join(t["name"] for t in spec.tests))


def run(spec: fileformat.Spec, test: dict, full: bool = False, on_tick=None) -> Log:
    """One test on the simulator with the causal log on; `on_tick(sim, tick)` is called after
    every tick and what it returns is kept in Log.samples."""
    simrig = _simrig()
    plot = (plot_for(spec.path) if spec.path else None) or MAIN
    rig = simrig.SimRig(plot.origin, plot.size, plot.name)
    rig.cause = "full" if full else "lazy"
    samples = {}
    if on_tick is not None:
        def hook(r):
            samples[r.sim.game_time - r.base] = on_tick(r.sim, r.sim.game_time - r.base)
        rig.on_tick = hook
    kept = spec_module.TRACE_DIR
    spec_module.TRACE_DIR = Path(tempfile.gettempdir()) / "redstone-why-traces"  # never the server's traces
    result = "passed"
    try:
        spec_module.run(rig, spec, test, trace=False)
    except simrig.Unsupported as e:
        raise SystemExit(f"{spec.name}::{test['name']}: the simulator does not model this: {e}") from None
    except AssertionError as e:
        result = "failed: " + (str(e).splitlines() or [""])[0]
    finally:
        spec_module.TRACE_DIR = kept
    ox, oy, oz = rig.origin
    local = lambda p: (p[0] - ox, p[1] - oy, p[2] - oz)  # noqa: E731
    events = []
    for i, (kind, g, pos, other, via, parent, text) in enumerate(rig.sim.causes()):
        tick = -1 if i < rig.placed else g - rig.base
        if kind == "V" and text.startswith("glue"):
            text = "glue " + ",".join(map(str, local(tuple(int(v) for v in text.split()[1:]))))
        events.append(Event(i, kind, tick, local(pos), local(other), local(via), parent, text))
    log = Log(spec, test, events, result, rig.origin, samples)
    log.local = local
    return log


# ---- describing -----------------------------------------------------------------------------------

def short(state: str) -> str:
    return parse_state(state)[0].removeprefix("minecraft:")


def at(p) -> str:
    return "@" + ",".join(map(str, p))


def change(old: str, new: str) -> str:
    """What changed between two states, briefly: 'powered=true', or 'stone -> air'."""
    (b0, p0), (b1, p1) = parse_state(old), parse_state(new)
    if b0 != b1:
        return f"{short(old)} -> {short(new)}"
    diff = [f"{k}={v}" for k, v in p1.items() if p0.get(k) != v]
    return " ".join(diff) or "(same)"


CONSUMERS = {"redstone_wire", "repeater", "comparator", "redstone_torch", "redstone_wall_torch", "redstone_lamp",
             "piston", "sticky_piston", "dispenser", "dropper", "note_block", "observer"} | {"waxed_copper_bulb"}


def state_before(log: Log, pos, index: int) -> str:
    state = "air"
    for e in log.at_pos("B", pos):
        if e.i < index:
            state = e.new
    return state


def moved_into(log: Log, e: Event) -> Event | None:
    """The V event of the block whose move made e (a cell turning into a moving block)."""
    found = None
    for v in log.moves_into(e.pos):
        if v.i < e.i:
            found = v
    return found


def label(log: Log, e: Event) -> str:
    if short(e.new) == "moving_piston":
        v = moved_into(log, e)
        if v is not None:
            how = "carried by glue from @" + v.text.split()[1] if v.text.startswith("glue") else "pushed"
            return f"{short(state_before(log, v.pos, v.i))} {at(v.pos)} starts moving to {at(e.pos)} ({how})"
        return f"piston arm {at(e.pos)} moving"
    block = short(e.new) if short(e.new) != "air" else short(e.old)
    name = log.name_of(e.pos)
    return f"{block} {at(e.pos)}" + (f" ({name})" if name else "")


def tick_text(t: int) -> str:
    return "placement" if t < 0 else f"t{t}"


@dataclass
class Hop:
    """One state change in a chain, and how the one before it in time led to it."""
    event: Event
    link: str


def chain(log: Log, e: Event) -> list[Hop]:
    """The state changes behind e, newest first, each with the link from its cause. The last
    hop ends at a harness command, or at a cause from before the log began."""
    hops: list[Hop] = []
    cur = e
    while cur is not None:
        links, p = [], log.parent(cur)
        while p is not None and p.kind != "B" and p.kind != "C":
            links.append(p)
            if p.kind in "NU" and (b := log.sibling_change(p)) is not None:
                p = b
                break
            p = log.parent(p)
        hops.append(Hop(cur, describe_link(log, cur, links, p)))
        if p is None or p.kind == "C":
            if p is not None:
                hops.append(Hop(p, ""))
            break
        cur = p
    return hops


def describe_link(log: Log, e: Event, links: list[Event], cause: Event | None) -> str:
    """How `cause` (a state change or command) led to e through the events between them."""
    parts = []
    for x in links:
        if x.kind == "N" and cause is not None and cause.kind == "B":
            if x.other != cause.pos:
                parts.append(f"update through {short(log.state_at(x.other, x.tick))} {at(x.other)}")
            else:
                parts.append("neighbour update")
        elif x.kind == "U":
            parts.append(f"shape update from {at(x.other)}")
        elif x.kind == "S":
            sched = log.parent(x)
            if sched is not None and sched.kind == "P":
                delay = sched.text.split()[1]
                parts.append(f"scheduled tick (queued {tick_text(sched.tick)}, delay {delay})")
            else:
                parts.append("scheduled tick (queued before the log)")
        elif x.kind == "E":
            q = log.parent(x)
            what = {"0": "extend", "1": "retract", "2": "retract (drop)"}.get(x.text.split()[1], "event")
            parts.append(f"{what} of {short(log.state_at(x.pos, x.tick - 1))} {at(x.pos)} (block event queued {tick_text(q.tick) if q else '?'})")
        elif x.kind == "M":
            moved = [v for v in log.moves_into(x.pos) if v.tick <= x.tick]
            v = moved[-1] if moved else None
            how = ""
            if v is not None:
                how = f", from {at(v.pos)}" + (f", carried by glue from @{v.text.split()[1]}" if v.text.startswith("glue") else "")
            parts.append(f"moving block landed{how}")
    # The chain is walked child to parent; read it parent to child.
    return " <- ".join(parts)


def dust_run(hops: list[Hop], i: int) -> int:
    """The end (exclusive) of a run of dust changes starting at hops[i]."""
    j = i
    while j < len(hops) and hops[j].event.kind == "B" and short(hops[j].event.new) == "redstone_wire":
        j += 1
    return j


def render(log: Log, hops: list[Hop], depth: int | None = 8, power: bool = True) -> list[str]:
    """The chain as a call stack: the asked change first, each line's cause under it."""
    lines = []
    i, shown = 0, 0
    while i < len(hops):
        if depth is not None and shown >= depth:
            rest = sum(1 for h in hops[i:] if h.event.kind == "B")
            lines.append(f"  ... {rest} more (--depth {depth + rest} or --full to expand)")
            break
        h = hops[i]
        e = h.event
        if e.kind == "C":
            cmd = e.text
            name = ""
            if cmd.startswith("drive"):
                p = tuple(int(v) for v in cmd.split()[1:4])
                name = log.name_of(p)
            lines.append(f"{'  <- ' if lines else ''}harness: {cmd}" + (f" ({name})" if name else "") + f" at {tick_text(e.tick)}")
            break
        j = dust_run(hops, i) if short(e.new) == "redstone_wire" else i + 1
        prefix = "  <- " if lines else ""
        if j - i > 1:
            first, last = hops[i].event, hops[j - 1].event
            pw = [parse_state(h.event.new)[1].get("power", "?") for h in hops[i:j]]
            ticks = sorted({h.event.tick for h in hops[i:j]})
            span = tick_text(ticks[0]) + (f"..{tick_text(ticks[-1])}" if len(ticks) > 1 else "")
            lines.append(f"{prefix}dust x{j - i} {at(first.pos)} .. {at(last.pos)} power {pw[0]}..{pw[-1]} at {span}")
            link = hops[j - 1].link
        else:
            what = "" if short(e.new) == "moving_piston" else " " + change(e.old, e.new)
            lines.append(f"{prefix}{label(log, e)}{what} at {tick_text(e.tick)}")
            link = h.link
        if power and shown == 0:
            found = log.power(e.pos, e.tick)
            if not found and e.tick >= 0 and short(e.new) in CONSUMERS:
                lines.append("       no input powered after this change")
            for w in found:
                via = f" through {at(w.via)}" if w.via != w.other else ""
                path, strength = w.text.split()
                lines.append(f"       powered by {short(log.state_at(w.other, w.tick))} {at(w.other)} ({path}{via}, {strength})")
        if link:
            lines.append(f"       via {link}")
        shown += 1
        i = j
    if hops and hops[-1].event.kind != "C" and (depth is None or shown < depth):
        lines.append("  <- (cause from before the log: the build as placed)")
    return lines
