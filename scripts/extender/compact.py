"""A compact upward 4-block sticky-piston extender: four stacked pistons, a honey rod and four side sources.

Build coordinates: the column is x=0, z=0 and P1's base is y=0. Four sticky pistons face up (bases y=0..3
at rest, y=0,2,4,6 extended) and carry ROD honey blocks and then the block, so the floor is y=4+ROD.
A source beside the column at height h powers the piston at h directly and the piston at h-1 by
quasi-connectivity, so sources at the even heights 0,2,4,6 hold the extended stack, and at rest positions
they give the pull pulses: a piston with a one-cell gap above it extends into the gap and brings down what
is above when it retracts.

    python -m scripts.extender.compact drivers [order] [cycles=N s=N gap=N width=N rise_s=N fall_up=1]
    python -m scripts.extender.compact program <name> "<rise program>" "<fall program>" [cycles=N tail=N]
    python -m scripts.extender.compact burst

Measured on the driver-level spec (repeater sources on harness inputs, one satellite, one cycle each unless
the committed 3-cycle default):
- sources rising in the same tick fail (an upper piston fires first and blocks the ones below); 4 gt apart works;
- sources falling top-down 2 gt apart fail, 4 gt apart works;
- pull pulses of 2 gt and of 4 gt both work, 8 gt apart and 4 gt apart (back to back);
- the orders 642424 and 64264264 retract fully;
- 642642642 retracts fully back to back (gap 4) and fails with the pulses 8 gt apart: a pulse on 2 with the stack
  down and at rest lifts the rod and leaves it up;
- sources falling bottom-up (fall_up=1, the same order as the rise, so one delay chain serves both edges) work
  when followed by the pulls 420642424 or 420642642642, back to back.

Programs on the same four sources that need far less of a sequencer (program_spec; each run 2 cycles on a
satellite unless noted, pulses 2 gt wide, times in gt after the first source's change):
- sources rising 2 gt apart bottom-up work (0, 2, 4, 6), and so do sources falling 2 gt apart bottom-up or all
  in the same tick; after either fall the pistons stand apart at 0, 2, 4, 6 with the rod one cell down;
- the two-phase burst (burst_spec, 3 cycles): from 2 gt after the last fall, four pulses 8 gt apart on source 4
  (phase A), the same four 4 gt later on sources 6 and 2 together (phase B), and one pulse on source 0 with
  phase A's second pulse. Retraction is complete with phase A's fourth pulse; phase B's fourth is optional;
- it also passes with every pulse 4 gt wide; it fails with phase A 2 gt and phase B 4 gt wide, with the phases
  6 gt apart (period 12), and with a fifth pulse on each phase (the count has to be exact);
- the bottom source falling late instead of its one pulse fails;
- the same retraction as two identical frames 12 or 16 gt apart also passes: a frame is 4 at 0, 6 and 2 at 4,
  4 and 0 at 8, 2 at 12 (the pulse on 0 may be in both frames);
- as four sweeps 4, 2, 0 then 6, 4, 2 three times, 4 gt apart, it passes too;
- with three more sources on the other side at 1, 3 and 5, each fetching through quasi-connectivity
  (5; 6 and 3; 4 and 1; 5 and 2; 3; 4, one step every 4 gt), it passes, and with the pulses on 3, 4 at 4 gt
  wide and on 1, 2 at 6 gt wide it fails;
- with the sources falling top-down, each fall can be followed by its own fetches (6 falls, 4 falls, pulse 6;
  2 falls, pulses 4 then 5; 0 falls, pulses 2, 3, 4): it passes.
On the split driver spec (split_spec: the four level repeaters on one input, the note-block splitter on a burst
input, source 0 on a third; 2 cycles each): the burst may start 6 gt later; source 0 may get one long pulse that
ends on the same tick as the short one instead; a burst at 0, 8, 12, 20 fails (the period has to stay 8 gt).
Every pulse in these programs lands after its source's level has risen on the other input edge, so a sequencer
that makes the same pulses on both edges and ORs them with the level needs no edge detector.

Mechanics relied on (docs/MECHANICS.md): piston_qc_shared_side_input, piston_landed_powered_extends_next_tick,
pull_origin_air_at_event, piston_quasi_connectivity_bud, honey_block_does_not_conduct.
"""

import sys

from redstone.build import Build
from redstone.fileformat import Spec, dump
from redstone.library import LIBRARY, SUFFIX

ROD = 3
HEIGHTS = (0, 2, 4, 6)
PISTON = "sticky_piston[facing=up,extended=false]"


def floor_y(rod: int = ROD) -> int:
    return 4 + rod


def column(rod: int = ROD, extended: bool = False) -> dict:
    c = {(0, -1, 0): "obsidian"}
    if extended:
        for y in HEIGHTS:
            c[(0, y, 0)] = "sticky_piston[facing=up,extended=true]"
            c[(0, y + 1, 0)] = "piston_head[facing=up,type=sticky,short=false]"
        top = 8
    else:
        for y in range(4):
            c[(0, y, 0)] = PISTON
        top = 4
    for i in range(rod):
        c[(0, top + i, 0)] = "honey_block"
    c[(0, top + rod, 0)] = "quartz_block"
    return c


def floor(rod: int = ROD, x0: int = -2, x1: int = 2, z0: int = -2, z1: int = 2) -> dict:
    """Quartz, except obsidian on the four cells touching the hole: the honey rod would drag quartz."""
    f = {}
    for x in range(x0, x1 + 1):
        for z in range(z0, z1 + 1):
            if (x, z) != (0, 0):
                f[(x, floor_y(rod), z)] = "obsidian" if abs(x) + abs(z) == 1 else "quartz_block"
    return f


def rest_check(cells: dict, at) -> list:
    conds = [f"if block ~{x} ~{y} ~{z} {s}" for (x, y, z), s in sorted((at(p), s) for p, s in cells.items())]
    out, cur = [], ""
    for c in conds:
        if cur and len(cur) + len(c) + 1 > 900:
            out.append(cur)
            cur = ""
        cur = f"{cur} {c}".strip()
    return [{"check": c} for c in out + [cur]]


def steps_for(events: list, tail: int) -> list:
    out, now = [], 0
    for t in sorted({e[0] for e in events}):
        if t > now:
            out.append({"wait": t - now})
            now = t
        out.append({"drive": {n: int(on) for tt, n, on in events if tt == t}})
    out.append({"wait": tail})
    return out


def pulses(order: str, start: int, gap: int, width: int) -> list:
    """Pull pulses: one per character of `order` ('6', '4', '2', '0'), `gap` apart."""
    ev = []
    for i, ch in enumerate(order):
        ev += [(start + i * gap, f"s{ch}", True), (start + i * gap + width, f"s{ch}", False)]
    return ev


def driver_spec(name: str = "extender_up4_compact_wild_drivers", order: str = "642424", s: int = 4, gap: int = 4, width: int = 4,
                rod: int = ROD, cycles: int = 3, rise_s: int = 4, fall_up: int = 0) -> Spec:
    """The column with one fixture repeater per source, each fed by a harness input on a schedule."""
    at = lambda p: (p[0] + 2, p[1] + 1, p[2] + 2)
    spec = Spec(name, Build(), description=(
        f"Driver level of a compact upward 4-block sticky-piston extender ({rod}-block honey rod): four repeaters "
        f"into the column at heights 0, 2, 4, 6, each fed by a harness input. Sources rise bottom-up and fall top-down "
        f"{s} gt apart, then give {width} gt pull pulses in the order {order}: extension 14 gt, retraction 46 gt from "
        "the first source's change. The floor cells touching the hole are obsidian."))
    blocks = column(rod) | floor(rod)
    for h in HEIGHTS:
        blocks[(1, h, 0)] = "repeater[facing=east,delay=1]"
        blocks[(1, h - 1, 0)] = "obsidian"
        spec.inputs[f"s{h}"] = at((2, h, 0))
        spec.named[f"r{h}"] = at((1, h, 0))
    for p, st in blocks.items():
        spec.build.place(at(p), st)
    spec.fixtures |= {at(p) for p in floor(rod)}
    rise = [(rise_s * i, f"s{h}", True) for i, h in enumerate(HEIGHTS)]
    fall = [(s * i, f"s{h}", False) for i, h in enumerate(HEIGHTS if fall_up else reversed(HEIGHTS))]
    fall += pulses(order, 4 * s + 4, gap, width)
    ext = rest_check(column(rod, True), at)
    ret = rest_check(column(rod, False), at)
    steps = []
    for _ in range(cycles):
        steps += steps_for(rise, 30) + ext + steps_for(fall, 30) + ret
    steps += [{"wait": 100}] + ret
    spec.tests = [{"name": f"{cycles} cycles", "settle": 20, "steps": steps}]
    return spec


def events(prog: str) -> list:
    ev = []
    for tok in prog.split():
        src, when = tok.split("@")
        if when.endswith("-"):
            ev.append((int(when[:-1]), src, False))
        elif ":" in when:
            t, w = map(int, when.split(":"))
            ev += [(t, src, True), (t + w, src, False)]
        else:
            ev.append((int(when), src, True))
    return ev


STONE = "stone"
DUST_EW = "redstone_wire[east=side,west=side,north=none,south=none]"


def holds() -> dict:
    """East of the column: one repeater per source, delays 1 to 4 bottom-up, so one level on all four inputs
    rises and falls 2 gt apart."""
    b = {}
    for i, h in enumerate(HEIGHTS):
        b[(1, h, 0)] = f"repeater[facing=east,delay={i + 1}]"
        b[(1, h - 1, 0)] = "obsidian"
    return b


def splitter() -> dict:
    """West of the column: a pulse on the note block at (-3, 4) reaches source 4 through dust and one repeater
    (phase A), and sources 6 and 2 through an observer and two repeaters each (phase B, 4 gt later, same width)."""
    b = {(-3, 4, 0): "note_block", (-2, 4, 0): DUST_EW, (-2, 3, 0): STONE,
         (-1, 4, 0): "repeater[facing=west,delay=1]", (-1, 3, 0): "obsidian",
         (-3, 5, 0): "observer[facing=down]", (-3, 6, 0): STONE,
         (-3, 3, 0): "observer[facing=up]", (-3, 2, 0): STONE}
    for h in (6, 2):
        b[(-2, h, 0)] = "repeater[facing=west,delay=1]"
        b[(-1, h, 0)] = "repeater[facing=west,delay=1]"
        b[(-2, h - 1, 0)] = STONE
        b[(-1, h - 1, 0)] = "obsidian"
    return b


def split_spec(name: str = "extender_up4_compact_split_drivers", k0: int = 6, z: int = 16, cycles: int = 3,
               rise_pulses: bool = True, burst: str = "") -> Spec:
    """The column with its level repeaters and pulse splitter, on three harness inputs: the level L (all four
    hold repeaters), the burst K (a fixture repeater into the note block) and the single pulse Z (source 0)."""
    at = lambda p: (p[0] + 5, p[1] + 1, p[2] + 2)
    spec = Spec(name, Build(), description=(
        "Driver level of a compact upward 4-block sticky-piston extender (3-block honey rod) with its level repeaters "
        "and pulse splitter: one level input on four repeaters (delays 1 to 4), a burst input of four 2 gt pulses 8 gt "
        "apart into a note block that feeds source 4 directly and sources 6 and 2 through observers 4 gt later, and "
        "one pulse on source 0. The same pulses follow both level edges."))
    blocks = column() | floor(ROD, -5, 2) | holds() | splitter()
    blocks |= {(-4, 4, 0): "repeater[facing=west,delay=1]", (-4, 3, 0): STONE,
               (-1, 0, 0): "repeater[facing=west,delay=1]", (-1, -1, 0): STONE}
    fix = set(floor(ROD, -5, 2)) | {(-4, 4, 0), (-4, 3, 0)}
    for p, st in blocks.items():
        spec.build.place(at(p), st)
    spec.fixtures |= {at(p) for p in fix}
    spec.extra_inputs["L"] = [at((2, h, 0)) for h in HEIGHTS]
    spec.inputs["L"] = spec.extra_inputs["L"][0]
    spec.inputs["K"] = at((-5, 4, 0))
    spec.inputs["Z"] = at((-2, 0, 0))
    burst = burst or " ".join(f"K@{k0 + 8 * i}:2" for i in range(4)) + f" Z@{z}:2"
    rise = events("L@0 " + (burst if rise_pulses else ""))
    fall = events("L@0- " + burst)
    steps = []
    for _ in range(cycles):
        steps += steps_for(rise, 30) + rest_check(column(ROD, True), at)
        steps += steps_for(fall, 30) + rest_check(column(ROD, False), at)
    steps += [{"wait": 100}] + rest_check(column(ROD, False), at)
    spec.tests = [{"name": f"{cycles} cycles", "settle": 20, "steps": steps}]
    return spec


GLOW = "glowstone"
DUST = "redstone_wire[east=side,west=side,north=side,south=side]"
LEVER_CELL, INPUT_BLOCK = (2, -1, -1), (2, -1, 0)


def ladder() -> dict:
    """East of the level repeaters: the input block under a dust ladder on glowstone, so the lever's level reaches
    all four level repeaters in the same tick, and a note block beside the input block that an observer under the
    column watches: it hands each lever edge to the west side as a 2 gt pulse."""
    b = {INPUT_BLOCK: STONE, (2, 0, 0): DUST, (1, -1, 0): "note_block", (0, -1, 0): "observer[facing=east]"}
    for y in (1, 3, 5):
        b[(2, y, 0)] = GLOW
        b[(2, y + 1, 0)] = DUST
        b[(3, y - 1, 0)] = GLOW
        b[(3, y, 0)] = DUST
    return b


def burst_generator() -> dict:
    """West, under and beside the splitter. The edge pulse runs west under three repeaters (note block, two
    observers, a block with dust on it). East of the dust, repeaters of 4, 1 and 4 ticks give source 0 one 8 gt
    pulse that ends 2 gt after phase A's second pulse. Above the dust an observer starts three 4-tick repeaters
    running west; observers on the first and third fire on both edges of the 8 gt pulse, four pulses 8 gt apart,
    onto a dust line that feeds the splitter's repeater."""
    b = {(-1, -1, 0): "note_block", (-2, -1, 0): "observer[facing=east]", (-3, -1, 0): "observer[facing=east]",
         (-4, -1, 0): STONE, (-4, 0, 0): DUST_EW,
         (-3, 0, 0): "repeater[facing=west,delay=4]", (-2, 0, 0): "repeater[facing=west,delay=1]",
         (-1, 0, 0): "repeater[facing=west,delay=4]",
         (-4, 1, 0): "observer[facing=down]", (-4, 2, 0): STONE,
         (-4, 4, 0): "repeater[facing=west,delay=1]", (-4, 3, 0): STONE}
    for x in (-5, -6, -7):
        b[(x, 2, 0)] = "repeater[facing=east,delay=4]"
        b[(x, 1, 0)] = STONE
        b[(x, 4, 0)] = DUST_EW
    b |= {(-5, 3, 0): "observer[facing=down]", (-7, 3, 0): "observer[facing=down]", (-6, 3, 0): STONE}
    return b


def design() -> dict:
    d = column() | holds() | splitter() | ladder() | burst_generator()
    d[(1, -1, 0)] = "note_block"
    del d[(0, -1, 0)]
    d[(0, -1, 0)] = "observer[facing=east]"
    return d


def full_spec(lever: bool, name: str, cycles: int = 3, up: int = 80, down: int = 120) -> Spec:
    """The whole build on one input: a lever on the input block's north face, or a fixture repeater in its place."""
    at = lambda p: (p[0] + 7, p[1] + 2, p[2] + 2)
    blocks = design()
    fl = floor(ROD, -7, 3)
    extra = {LEVER_CELL: "lever[face=wall,facing=north,powered=false]"} if lever else {
        LEVER_CELL: "repeater[facing=north,delay=1]", (2, -2, -1): STONE}
    spec = Spec(name, Build(), description=(
        "A compact upward 4-block sticky-piston extender in one vertical slice: four stacked sticky pistons under a "
        "3-block honey rod, level repeaters on one side, a note-block pulse splitter and its burst generator on the "
        f"other. Driven by {'a lever' if lever else 'a repeater'} on the input block."))
    for p, st in (blocks | fl | extra).items():
        spec.build.place(at(p), st)
    spec.fixtures |= {at(p) for p in fl}
    spec.update_pass = "strict"  # a placement update on a watched block would start the burst
    if lever:
        spec.named["lever"] = at(LEVER_CELL)
    else:
        spec.fixtures |= {at(p) for p in extra}
        spec.inputs["in"] = at((2, -1, -2))
    for q, st in blocks.items():
        if st.startswith("repeater"):
            spec.named["r_{}_{}".format(*q).replace("-", "m")] = at(q)
    col = lambda ext: {q: st for q, st in column(ROD, ext).items() if q[1] >= 0}
    steps = []
    for _ in range(cycles):
        steps += [{"use": "lever"} if lever else {"drive": {"in": 1}}, {"wait": up}] + rest_check(col(True), at)
        steps += [{"use": "lever"} if lever else {"drive": {"in": 0}}, {"wait": down}] + rest_check(col(False), at)
    steps += [{"wait": 100}] + rest_check(col(False), at)
    spec.tests = [{"name": f"{cycles} cycles", "settle": 80, "steps": steps}]
    return spec


def program_spec(name: str, rise: str, fall: str, rod: int = ROD, cycles: int = 2, tail: int = 30) -> Spec:
    """The column with a repeater source per name used in the two programs, east (e<h>) or west (w<h>) of the
    column at height h. A program is space-separated events `<source>@<gt>` (on and stay on), `<source>@<gt>-`
    (off) or `<source>@<gt>:<width>` (a pulse)."""
    at = lambda p: (p[0] + 3, p[1] + 1, p[2] + 2)
    rise_ev, fall_ev = events(rise), events(fall)
    spec = Spec(name, Build(), description=f"Driver-level program on the compact extender column. Rise: {rise}. Fall: {fall}.")
    blocks = column(rod) | floor(rod, -3, 3)
    for src in sorted({e[1] for e in rise_ev + fall_ev}):
        side, h = (1 if src[0] == "e" else -1), int(src[1:])
        blocks[(side, h, 0)] = f"repeater[facing={'east' if side == 1 else 'west'},delay=1]"
        blocks.setdefault((side, h - 1, 0), "obsidian")
        spec.inputs[src] = at((2 * side, h, 0))
        spec.named[f"r_{src}"] = at((side, h, 0))
    for p, st in blocks.items():
        spec.build.place(at(p), st)
    spec.fixtures |= {at(p) for p in floor(rod, -3, 3)}
    steps = []
    for _ in range(cycles):
        steps += steps_for(rise_ev, tail) + rest_check(column(rod, True), at)
        steps += steps_for(fall_ev, tail) + rest_check(column(rod, False), at)
    steps += [{"wait": 100}] + rest_check(column(rod, False), at)
    spec.tests = [{"name": "program", "settle": 20, "steps": steps}]
    return spec


def burst_spec(name: str = "extender_up4_compact_burst_drivers", start: int = 8, width: int = 2, cycles: int = 3) -> Spec:
    """The two-phase burst on the four sources: rises and falls 2 gt apart bottom-up, then four pulses 8 gt
    apart on source 4, the same 4 gt later on sources 6 and 2, and one pulse on source 0."""
    fall = ["e0@0-", "e2@2-", "e4@4-", "e6@6-"]
    for k in range(4):
        a = start + 8 * k
        fall += [f"e4@{a}:{width}", f"e6@{a + 4}:{width}", f"e2@{a + 4}:{width}"]
    fall.append(f"e0@{start + 8}:{width}")
    spec = program_spec(name, "e0@0 e2@2 e4@4 e6@6", " ".join(fall), cycles=cycles)
    spec.description = (
        "Driver level of a compact upward 4-block sticky-piston extender (3-block honey rod) on a two-phase burst: "
        "four repeaters into the column at heights 0, 2, 4, 6 rise and fall 2 gt apart bottom-up; retraction is then "
        f"four {width} gt pulses 8 gt apart on source 4, the same pulses 4 gt later on sources 6 and 2, and one pulse on "
        "source 0 with the second pulse on 4.")
    return spec


def write(spec: Spec) -> None:
    path = LIBRARY / "door" / f"{spec.name}{SUFFIX}"
    path.write_text(dump(spec))
    print(path)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "drivers"
    if what == "drivers":
        order = sys.argv[2] if len(sys.argv) > 2 else "642424"
        kw = {k: int(v) for k, v in (a.split("=") for a in sys.argv[3:])}
        write(driver_spec(order=order, **kw))
    elif what == "full":
        write(full_spec(False, "extender_up4_compact", cycles=int(sys.argv[2]) if len(sys.argv) > 2 else 3))
        write(full_spec(True, "extender_up4_compact_lever", cycles=int(sys.argv[2]) if len(sys.argv) > 2 else 3))
    elif what == "split":
        write(split_spec(**{k: int(v) for k, v in (a.split("=") for a in sys.argv[2:])}))
    elif what == "burst":
        write(burst_spec())
    elif what == "program":
        write(program_spec(sys.argv[2], sys.argv[3], sys.argv[4], **{k: int(v) for k, v in (a.split("=") for a in sys.argv[5:])}))
