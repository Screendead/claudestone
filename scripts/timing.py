"""Tick-by-tick timing chart of a build's pistons, and replay of an edited firing schedule.

    python -m scripts.timing <spec> [--test T] [--png FILE] [--all] [--from T --to T]
    python -m scripts.timing <spec> --extract FILE.json      # the firing schedule of the run
    python -m scripts.timing <spec> --edit "x,y,z: 48->47; x,y,z: 50->none; x,y,z: +retract 60"
    python -m scripts.timing <spec> --schedule FILE.json     # replay an edited schedule file
    python -m scripts.timing <spec> --trace                  # the last server trace's hallway moves

The run is redsim's (redsim/py, the exact 26.3 port): a door spec's door_cycle is driven here
(input on, wait until still, input off, wait), any other test runs through spec.run. Ticks
count from the end of the load. A replay runs the same test with every piston scripted: power
is ignored and each piston fires only at the schedule's (tick, order), the rest of the build
running as before. It prints the new chart, the doorway's open/closed ticks and the first tick
the world differs from the original run.
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "redsim" / "py"))

from redstone import door as door_mod, fileformat, library, spec as spec_module  # noqa: E402
from redstone.harness import parse_state, signal  # noqa: E402

BUILD_HINT = ("redsim's Python module is not built: cd redsim && PYO3_PYTHON=<the venv's python> "
              "cargo build --release --features python && cp target/release/libredsim.dylib py/redsim.so")
try:
    import redsim  # noqa: E402
    from simrig import SimRig, Unsupported  # noqa: E402
except ImportError as e:  # pragma: no cover
    redsim = None
    SimRig, Unsupported = object, Exception
    _IMPORT_ERROR = e

FACE = {"north": (0, 0, -1), "south": (0, 0, 1), "west": (-1, 0, 0), "east": (1, 0, 0), "down": (0, -1, 0), "up": (0, 1, 0)}
QUIET = 30  # ticks with no piston event and nothing moving end a door operation
MAX_OP = 400
MAX_WINDOWS = 4
KIND = {0: "extend", 1: "retract", 2: "retract"}
LEGEND = ("E extend fires  R retract fires  r short retract (spits)  > extending  < retracting  "
          "# extended  . retracted  ~ pushed by another piston  (blank) no piston here")


def add(a, b):
    return tuple(x + y for x, y in zip(a, b))


@dataclass
class Event:
    tick: int
    pos: tuple
    kind: int  # 0 extend, 1 retract, 2 short retract
    # (pos, kind) of the piston event whose run queued this one in the same tick (power changed by
    # that move, as in a 0-tick pulse); None when it was queued as the tick began.
    by: tuple | None = None

    def as_json(self):
        return {"tick": self.tick, "piston": list(self.pos), "fire": "extend" if self.kind == 0 else "retract",
                **({"short": True} if self.kind == 2 else {}),
                **({"after": {"piston": list(self.by[0]), "fire": "extend" if self.by[1] == 0 else "retract"}}
                   if self.by else {})}


@dataclass
class Run:
    ticks: int = 0
    events: list = field(default_factory=list)
    rows: dict = field(default_factory=dict)  # pos -> [char per tick], index 0 = tick 1
    signals: dict = field(default_factory=dict)  # name -> [level per tick]
    doorway: list = field(default_factory=list)  # per tick: (occupied, all door material at rest)
    frames: list = field(default_factory=list)  # per tick: the box's state ids
    ops: list = field(default_factory=list)  # (label, first tick, last tick, tick 0 of its readings)
    unfired: list = field(default_factory=list)  # schedule events that could not be queued
    error: str = ""


class TimingRig(SimRig):
    """A SimRig that ticks one at a time, records every piston event and row state, and in a
    replay fires the schedule's events instead of power."""

    def __init__(self, spec, schedule=None, **kw):
        super().__init__(**kw)
        self.spec, self.schedule, self.run_ = spec, schedule, Run()
        self.frame_cells = door_mod.geometry(spec.door)[0] if spec.door else []
        self.door_blocks = {p: spec.build.blocks.get(p, "air").split("[")[0].removeprefix("minecraft:") for p in self.frame_cells}

    def load(self, build, *a, **kw):
        super().load(build, *a, **kw)
        lo, hi = build.bounds()
        self.box = (self._at(add(lo, (-2, -1, -2))), self._at(add(hi, (2, 2, 2))))
        self.pistons = {p for p, s in build.blocks.items() if parse_state(s)[0].removeprefix("minecraft:") in ("piston", "sticky_piston")}
        self.sim.record_fired(True)
        self.sim.take_fired()
        if self.schedule is not None:
            if not hasattr(self.sim, "fire_on_landing"):
                raise SystemExit(f"redsim.so predates scripted landing fires: rebuild it. {BUILD_HINT}")
            self.sim.scripted(True)

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            self.tick1()

    def tick1(self):
        r = self.run_
        t = r.ticks + 1
        waiting, after = {}, {}
        if self.schedule is not None:
            for e in self.schedule:
                if e.tick != t:
                    continue
                if e.by:
                    # Queued when the parent's event runs this tick, as the power it changes would.
                    self.sim.fire_after(self._at(e.by[0]), e.by[1] == 0, self._at(e.pos), e.kind == 0)
                    after[self._at(e.pos)] = e
                elif not self.sim.fire(self._at(e.pos), e.kind == 0):
                    if self.sim.get(self._at(e.pos)).startswith("moving_piston"):
                        # A piston still moving may land during this tick, and power would fire it then.
                        self.sim.fire_on_landing(self._at(e.pos), e.kind == 0)
                        waiting[self._at(e.pos)] = e
                    else:
                        r.unfired.append(e)
        super().step(1)
        for p, _ in (self.sim.take_unlanded() if waiting else ()):
            r.unfired.append(waiting[p])
        for p, _ in (self.sim.take_after() if after else ()):
            r.unfired.append(after[p])
        r.ticks = t
        org = self.origin
        for p, a, by in self.sim.take_fired_by():
            local = tuple(x - o for x, o in zip(p, org))
            by = by and (tuple(x - o for x, o in zip(by[0], org)), by[1])
            r.events.append(Event(t, local, a, by))
            self.pistons.add(local)
        for p in self.pistons:
            row = r.rows.setdefault(p, [])
            row.extend(" " * (t - 1 - len(row)))
            row.append(self.state_char(p))
        for e in r.events:
            if e.tick == t:
                r.rows[e.pos][-1] = "ERr"[e.kind]
        for name, p in self.spec.named.items():
            if p in self.build.blocks and signal(self.build.blocks[p]):
                r.signals.setdefault(name, []).append(self._value(p))
        if self.frame_cells:
            states = [self.sim.get(self._at(p)) for p in self.frame_cells]
            occ = frozenset(i for i, s in enumerate(states) if s != "air")
            closed = all(s.split("[")[0] == self.door_blocks[p] for s, p in zip(states, self.frame_cells))
            r.doorway.append((occ, closed))
        r.frames.append(bytes(memoryview(_u16(self.sim.region(*self.box)))))

    def state_char(self, p) -> str:
        at = self._at(p)
        state = self.sim.get(at)
        name, props = parse_state(state)
        if name in ("piston", "sticky_piston"):
            if props.get("extended") != "true":
                return "."
            d = self.sim.piston_data(add(at, FACE[props["facing"]]))
            return ">" if d and d[4] and d[3] else "#"
        if name == "moving_piston":
            d = self.sim.piston_data(at)
            return "<" if d and d[4] and not d[3] else "~"
        return " "

    def moving(self) -> bool:
        return any(row and row[-1] in "ERr<>~" for row in self.run_.rows.values())


def _u16(values):
    import array
    return array.array("H", values)


def door_cycle(rig: TimingRig, spec, cycles: int = 1):
    """Load, settle, then open and close `cycles` times, each operation until still."""
    d = spec.door
    if d.get("lever"):
        raise Unsupported("a lever door input is not modelled")
    rig.load(spec.build, probe=set(spec.named.values()), update=spec.update_pass)
    rig.step(spec_module.SETTLE)
    drive = spec.input_cells(d["input"])
    rep = spec.named.get(d.get("repeater")) if d.get("repeater") else None
    state = d.get("blocks", "closed")
    on = False
    for _ in range(cycles):
        for _ in range(2):
            kind = "open" if state == "closed" else "close"
            on = not on
            for p in drive:
                rig.drive(p, on)
            start = rig.run_.ticks + 1
            flip = before = rep and rig._value(rep)
            zero, quiet = None, 0
            while rig.run_.ticks - start < MAX_OP:
                n0 = len(rig.run_.events)
                rig.tick1()
                if zero is None and (not rep or rig._value(rep) != flip):
                    zero = rig.run_.ticks
                quiet = 0 if len(rig.run_.events) > n0 or rig.moving() else quiet + 1
                if zero is not None and quiet >= QUIET:
                    break
            del before
            rig.run_.ops.append((kind, start, rig.run_.ticks, zero))
            state = "open" if kind == "open" else "closed"


def simulate(spec, test, schedule=None) -> Run:
    if redsim is None:
        raise SystemExit(f"{BUILD_HINT}\n({_IMPORT_ERROR})")
    from redstone.plots import MAIN
    size = tuple(max(a, b + 8) for a, b in zip(MAIN.size, spec.build.bounds()[1])) if spec.build.blocks else MAIN.size
    rig = TimingRig(spec, schedule, size=size)
    try:
        if "door_cycle" in test:
            door_cycle(rig, spec)
        else:
            spec_module.TRACE_DIR = REPO / "redsim" / "target" / "sim-traces"
            try:
                spec_module._run(rig, spec, test, False)
            except AssertionError as e:
                rig.run_.error = f"test fails: {e}"
    except Unsupported as e:
        rig.run_.error = f"redsim cannot run this: {e}"
    return rig.run_


# ---- the schedule ----------------------------------------------------------------------------------

def edit(events: list[Event], text: str) -> list[Event]:
    """Apply `x,y,z: 48->47[#k]` (move; #k puts it k-th in the new tick, default last), `x,y,z: 48->none`
    (drop) and `x,y,z: +extend 50[#k]` / `+retract` (add), separated by `;`."""
    out = list(events)
    for part in filter(None, (s.strip() for s in text.split(";"))):
        m = re.fullmatch(r"(?:piston@)?\s*(-?\d+),\s*(-?\d+),\s*(-?\d+)\s*:\s*(.+)", part)
        if not m:
            raise SystemExit(f"bad edit {part!r}: want 'x,y,z: 48->47', 'x,y,z: 48->none' or 'x,y,z: +extend 50'")
        pos, rhs = tuple(map(int, m.groups()[:3])), m.group(4).strip()
        add_m = re.fullmatch(r"\+(extend|retract)\s+t?(\d+)(?:#(\d+))?", rhs)
        mv = re.fullmatch(r"t?(\d+)\s*->\s*(?:t?(\d+)(?:#(\d+))?|(none))", rhs)
        if add_m:
            e, new, k = Event(0, pos, 0 if add_m.group(1) == "extend" else 1), int(add_m.group(2)), add_m.group(3)
        elif mv:
            old = int(mv.group(1))
            found = [e for e in out if e.pos == pos and e.tick == old]
            if not found:
                have = ", ".join(str(e.tick) for e in out if e.pos == pos) or "none"
                raise SystemExit(f"{part}: piston {pos} fires at no tick {old} (its events: {have})")
            e = found[0]
            out.remove(e)
            if mv.group(4):
                continue
            new, k = int(mv.group(2)), mv.group(3)
        else:
            raise SystemExit(f"bad edit {part!r}")
        e = Event(new, pos, e.kind)
        same = [i for i, x in enumerate(out) if x.tick == new]
        before = [i for i, x in enumerate(out) if x.tick < new]
        if k is not None and int(k) < len(same):
            at = same[int(k)]
        else:
            at = (same[-1] + 1) if same else (before[-1] + 1 if before else 0)
        out.insert(at, e)
    return out


def load_schedule(path: str) -> list[Event]:
    data = json.loads(Path(path).read_text())
    return [Event(e["tick"], tuple(e["piston"]), 0 if e["fire"] == "extend" else 1,
                  (tuple(e["after"]["piston"]), 0 if e["after"]["fire"] == "extend" else 1) if e.get("after") else None)
            for e in data["events"]]


# ---- reading a run ---------------------------------------------------------------------------------

def phases(run: Run, gap: int = 6) -> list[tuple[str, int, int, int | None]]:
    """Windows of ticks to draw: the door's operations, else bursts of activity."""
    if run.ops:
        return [(k, a, b, z) for k, a, b, z in run.ops]
    busy = sorted({t + 1 for row in run.rows.values() for t, c in enumerate(row) if c in "ERr<>~"})
    out = []
    for t in busy:
        if out and t - out[-1][1] <= gap:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [("ticks", max(1, a - 2), min(run.ticks, b + 3), None) for a, b in out]


def doorway(run: Run, cells, kind: str, a: int, b: int, zero: int | None) -> str:
    seg = run.doorway[a - 1:b]
    if not seg:
        return ""
    rel = (lambda t: f"tick {t}" + (f" ({t - zero:+d} from the repeater's flip at {zero})" if zero else ""))
    open_at = next((a + i for i in range(len(seg)) if not any(o for o, _ in seg[i:])), None)
    closed_at = next((a + i for i in range(len(seg)) if all(c for _, c in seg[i:])), None)
    if kind == "ticks":  # a window the caller chose, not one operation: say when, not how it ended
        def spans(flag):
            out, run = [], None
            for i, on in enumerate(flag + [False]):
                if on and run is None:
                    run = a + i
                elif not on and run is not None:
                    out.append(f"{run}..{a + i - 1}")
                    run = None
            return " ".join(out) or "never"
        return f"doorway: clear at ticks {spans([not o for o, _ in seg])}, closed at ticks {spans([bool(c) for _, c in seg])}"
    parts = [f"clear from {rel(open_at)}" if open_at else "never clear"]
    parts.append(f"closed from {rel(closed_at)}" if closed_at else "not closed at the end")
    stuck = frozenset.intersection(*(o for o, _ in seg))
    if stuck and not closed_at or stuck and kind == "open":
        parts.append("never cleared: " + " ".join("{},{},{}".format(*cells[i]) for i in sorted(stuck)))
    return "doorway: " + ", ".join(parts)


def shown(run: Run, lo=None, hi=None):
    """The windows to draw, and a line naming those left out."""
    if lo is not None or hi is not None:
        return [("ticks", max(1, lo or 1), min(run.ticks, hi or run.ticks), None)], ""
    ws = phases(run)
    if len(ws) <= MAX_WINDOWS:
        return ws, ""
    return ws[:MAX_WINDOWS], (f"{len(ws)} bursts of motion: " + " ".join(f"{a}..{b}" for _, a, b, _ in ws)
                              + f"; the first {MAX_WINDOWS} follow (--from/--to for others)")


def chart(run: Run, spec, lo=None, hi=None, all_rows=False) -> str:
    lines = []
    fired = {e.pos for e in run.events}
    rows = sorted(p for p in run.rows if all_rows or p in fired)
    width = max([len(f"{p[0]},{p[1]},{p[2]}") for p in rows] + [len(n) for n in run.signals] + [7])
    windows, note = shown(run, lo, hi)
    if note:
        lines.append(note)
    for kind, a, b, zero in windows:
        lines.append(f"== {kind} {a}..{b}" + (f" (the repeater flips at {zero})" if zero else ""))
        ruler = "".join(str(t // 10 % 10) if t % 10 == 0 else ("|" if t % 5 == 0 else " ") for t in range(a, b + 1))
        lines.append(" " * width + "  " + ruler)
        lines.append(" " * width + "  " + "".join(str(t % 10) for t in range(a, b + 1)))
        for p in rows:
            row = run.rows[p] + [" "] * (run.ticks - len(run.rows[p]))
            lines.append(f"{p[0]},{p[1]},{p[2]}".rjust(width) + "  " + "".join(row[a - 1:b]))
        for name, vals in run.signals.items():
            lines.append(name.rjust(width) + "  " + "".join(_lvl(v) for v in vals[a - 1:b]))
        if run.doorway:
            lines.append("doorway".rjust(width) + "  " + "".join(
                "#" if c else ("." if not o else _lvl(len(o))) for o, c in run.doorway[a - 1:b]))
            lines.append(doorway(run, door_mod.geometry(spec.door)[0], kind, a, b, zero))
        evs = [e for e in run.events if a <= e.tick <= b]
        if evs:
            lines.append("events: " + "  ".join(f"{e.tick}:{'ERr'[e.kind]}@{e.pos[0]},{e.pos[1]},{e.pos[2]}" for e in evs))
    lines.append(LEGEND + ("  doorway: . clear, # closed, n cells occupied" if run.doorway else "")
                 + ("  signals: _ off, 1-9 a-f level" if run.signals else ""))
    return "\n".join(lines)


def _lvl(v: int) -> str:
    return "_" if v == 0 else "0123456789abcdef"[min(v, 15)]


# ---- the PNG ---------------------------------------------------------------------------------------

COLOURS = {"E": (220, 60, 40), "R": (40, 90, 220), "r": (150, 60, 200), ">": (245, 160, 120), "<": (130, 165, 240),
           "#": (90, 90, 90), ".": (235, 235, 235), "~": (240, 200, 60), " ": (255, 255, 255)}


def png(run: Run, path: str, lo=None, hi=None, all_rows=False) -> None:
    from PIL import Image, ImageDraw
    fired = {e.pos for e in run.events}
    rows = sorted(p for p in run.rows if all_rows or p in fired)
    labels = [f"{p[0]},{p[1]},{p[2]}" for p in rows] + list(run.signals) + (["doorway"] if run.doorway else [])
    windows, _ = shown(run, lo, hi)
    cw, ch, lw = 12, 16, 8 * max(len(s) for s in labels + ["tick"]) + 8
    total = sum(b - a + 1 for _, a, b, _ in windows) + 3 * (len(windows) - 1)
    img = Image.new("RGB", (lw + cw * total + 8, ch * (len(labels) + 2) + 8), "white")
    dr = ImageDraw.Draw(img)
    for i, s in enumerate(labels):
        dr.text((4, ch * (i + 1) + 3), s, fill="black")
    x0 = lw
    for kind, a, b, zero in windows:
        for t in range(a, b + 1):
            x = x0 + (t - a) * cw
            if t % 5 == 0:
                dr.text((x, 2), str(t), fill="black")
            for i, p in enumerate(rows):
                c = (run.rows[p] + [" "] * run.ticks)[t - 1]
                dr.rectangle([x, ch * (i + 1), x + cw - 2, ch * (i + 2) - 2], fill=COLOURS[c], outline=(200, 200, 200))
            for j, vals in enumerate(run.signals.values()):
                v = vals[t - 1]
                y = ch * (len(rows) + j + 1)
                top = y if v == 1 else y + (ch - 2) * (15 - v) // 15
                dr.rectangle([x, top if v else y + ch - 4, x + cw - 2, y + ch - 2],
                             fill=(200, 30, 30) if v else (230, 230, 230))
            if run.doorway:
                o, c = run.doorway[t - 1]
                y = ch * (len(labels))
                dr.rectangle([x, y, x + cw - 2, y + ch - 2], fill=(60, 60, 60) if c else (255, 255, 255) if not o else (250, 170, 60),
                             outline=(200, 200, 200))
            if t == zero:
                dr.line([x, ch, x, ch * (len(labels) + 1)], fill=(0, 160, 0), width=2)
        x0 += (b - a + 4) * cw
    dr.text((4, ch * (len(labels) + 1) + 2), "red E extend, blue R retract, purple r short; pale: moving; grey #: extended; "
            "yellow ~: pushed; doorway orange: occupied, dark: closed", fill="black")
    img.save(path)


# ---- the trace -------------------------------------------------------------------------------------

def from_trace(spec, test) -> str:
    path = spec_module.TRACE_DIR / spec.name / f"{test['name']}.json"
    if not path.exists():
        return f"no server trace at {path.relative_to(REPO)}: run python -m scripts.try {spec.name}"
    door = json.loads(path.read_text()).get("door")
    if not door:
        return "the trace holds no door operations (only door_cycle tests record moves)"
    out = []
    for op in door["ops"]:
        moves = op.get("moves", [])
        end = max([m[3] for m in moves] + [op.get("w") or 0]) + 2
        out.append(f"== {op['kind']} (server trace; tick 0 = the repeater's flip; times {op.get('times')})")
        out.append(" " * 20 + "".join(str(t % 10) for t in range(end + 1)))
        for to, frm, s, land in moves:
            line = [" "] * (end + 1)
            for t in range(s, land):
                line[t] = "-"
            line[s], line[min(land, end)] = "S", "L"
            src = "{},{},{}".format(*frm) if frm else "in place"
            out.append(f"{src}->{'{},{},{}'.format(*to)}".rjust(20)[:20] + "".join(line))
    out.append("rows: blocks moved in the hallway (from -> to); S starts moving, L lands. The server "
               "trace holds no piston events: use the redsim chart for those.")
    return "\n".join(out)


# ---- main ------------------------------------------------------------------------------------------

def pick_test(spec, name):
    if name:
        for t in spec.tests:
            if t["name"] == name:
                return t
        raise SystemExit(f"{spec.name} has no test {name!r}: {[t['name'] for t in spec.tests]}")
    return next((t for t in spec.tests if "door_cycle" in t), spec.tests[0] if spec.tests else {"name": "(none)"})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--test")
    ap.add_argument("--png", help="also draw the chart to this PNG")
    ap.add_argument("--all", action="store_true", help="a row for every piston, not only those that fire")
    ap.add_argument("--from", dest="lo", type=int)
    ap.add_argument("--to", dest="hi", type=int)
    ap.add_argument("--extract", metavar="FILE", help="write the run's firing schedule as JSON")
    ap.add_argument("--edit", help="replay with these edits to the run's schedule")
    ap.add_argument("--schedule", metavar="FILE", help="replay this schedule file")
    ap.add_argument("--trace", action="store_true", help="chart the last server trace's door moves instead")
    a = ap.parse_args(argv)
    spec = fileformat.load(library.path_of(a.spec))
    test = pick_test(spec, a.test)
    if a.trace:
        print(from_trace(spec, test))
        return 0
    base = simulate(spec, test)
    if base.error and not base.events:
        print(base.error)
        print(from_trace(spec, test))
        return 1
    if a.extract:
        Path(a.extract).write_text(json.dumps({"spec": spec.name, "test": test["name"], "ticks": base.ticks,
                                               "events": [e.as_json() for e in base.events]}, indent=1) + "\n")
        print(f"{len(base.events)} events over {base.ticks} ticks -> {a.extract}")
    if not (a.edit or a.schedule):
        print(f"{spec.name} / {test['name']}: redsim, {base.ticks} ticks, {len(base.events)} piston events"
              + (f"; {base.error}" if base.error else ""))
        print(chart(base, spec, a.lo, a.hi, a.all))
        if a.png:
            png(base, a.png, a.lo, a.hi, a.all)
            print(f"png: {a.png}")
        return 0
    sched = load_schedule(a.schedule) if a.schedule else list(base.events)
    if a.edit:
        sched = edit(sched, a.edit)
    new = simulate(spec, test, [Event(e.tick, e.pos, e.kind, e.by) for e in sched])
    print(f"{spec.name} / {test['name']}: replay of {len(sched)} scripted events")
    if new.unfired:
        print("not queued (not a piston in the state it needs, or the push is blocked): "
              + ", ".join(f"{e.tick}:{'ERr'[e.kind]}@{e.pos[0]},{e.pos[1]},{e.pos[2]}" for e in new.unfired))
    print(chart(new, spec, a.lo, a.hi, a.all))
    print(_diff(base, new, spec))
    if a.png:
        png(new, a.png, a.lo, a.hi, a.all)
        print(f"png: {a.png}")
    return 0


def _diff(a: Run, b: Run, spec) -> str:
    lo, hi = spec.build.bounds()
    box = ((lo[0] - 2, lo[1] - 1, lo[2] - 2), (hi[0] + 2, hi[1] + 2, hi[2] + 2), lo)
    for t, (fa, fb) in enumerate(zip(a.frames, b.frames), 1):
        if fa != fb:
            import array
            xa, xb = array.array("H"), array.array("H")
            xa.frombytes(fa)
            xb.frombytes(fb)
            nx, nz = box[1][0] - box[0][0] + 1, box[1][2] - box[0][2] + 1
            cells = [i for i in range(len(xa)) if xa[i] != xb[i]]

            def at(i):
                return f"{box[0][0] + i % nx},{box[0][1] + i // (nx * nz)},{box[0][2] + i // nx % nz}"
            return (f"first difference from the original run: tick {t}, {len(cells)} cells; "
                    + "; ".join(f"{at(i)} {redsim.Sim.state_name(xa[i])} -> {redsim.Sim.state_name(xb[i])}" for i in cells[:3]))
    if a.ticks != b.ticks:
        return f"same world as the original for {min(a.ticks, b.ticks)} ticks; the runs end at {a.ticks} / {b.ticks}"
    return "same world as the original run on every tick"


if __name__ == "__main__":
    sys.exit(main())
