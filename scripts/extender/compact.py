"""A compact upward 4-block sticky-piston extender: four stacked pistons, a honey rod and four side sources.

Build coordinates: the column is x=0, z=0 and P1's base is y=0. Four sticky pistons face up (bases y=0..3
at rest, y=0,2,4,6 extended) and carry ROD honey blocks and then the block, so the floor is y=4+ROD.
A source beside the column at height h powers the piston at h directly and the piston at h-1 by
quasi-connectivity, so sources at the even heights 0,2,4,6 hold the extended stack, and at rest positions
they give the pull pulses: a piston with a one-cell gap above it extends into the gap and brings down what
is above when it retracts.

    python -m scripts.extender.compact drivers [order] [cycles=N s=N gap=N width=N rise_s=N fall_up=1]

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
