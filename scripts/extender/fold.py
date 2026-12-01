"""A shorter upward 4-block extender column in a one-block-deep slice: four sticky pistons under a
3-block honey rod, every driver a repeater pointing into the column from the slice's own plane.

Build coordinates: column x=0, z=0, floor y=0. Retracted: pistons P1..P4 at y=-7..-4, honey -3..-1, the
block at 0. Extended: P1 -7, P2 -5, P3 -3, P4 -1 (each with its head above), honey 1..3, block 4. The hold
levels -7, -5, -3, -1 have a driver on the east side, the fetch-only levels -6, -4, -2 on the west side,
so every repeater stands on an obsidian support that is not another driver.

Retraction is ten actions (P4..P1 released top-down, each pulled-down piston fetching its load with a
short pulse: extend into the one-cell gap, retract).

    python -m scripts.extender.fold        # writes library/door/extender_up4_compact_fold_drivers.redstone.yaml
"""

from pathlib import Path

from redstone.build import Build
from redstone.fileformat import Spec, dump

FLOOR = 0
PISTONS = [-7, -6, -5, -4]
ROD = [-3, -2, -1]
HOLDS = {"u7": -7, "u5": -5, "u3": -3, "u1": -1}  # east side
FETCH = {"p6": -6, "p4": -4, "p2": -2}  # west side
LIB = Path(__file__).resolve().parents[2] / "library" / "door"


def column(extended: bool) -> dict:
    c = {}
    if extended:
        for y in (-7, -5, -3, -1):
            c[(0, y, 0)] = "sticky_piston[facing=up,extended=true]"
            c[(0, y + 1, 0)] = "piston_head[facing=up,type=sticky,short=false]"
        for y in (1, 2, 3):
            c[(0, y, 0)] = "honey_block"
        c[(0, 4, 0)] = "quartz_block"
    else:
        c[(0, -8, 0)] = "air"
        for y in PISTONS:
            c[(0, y, 0)] = "sticky_piston[facing=up,extended=false]"
        for y in ROD:
            c[(0, y, 0)] = "honey_block"
        c[(0, 0, 0)] = "quartz_block"
        for y in (1, 2, 3, 4):
            c[(0, y, 0)] = "air"
    return c


def drivers() -> dict:
    """name -> (repeater cell, facing, feeder cell)."""
    d = {n: ((1, y, 0), "east", (2, y, 0)) for n, y in HOLDS.items()}
    d |= {n: ((-1, y, 0), "west", (-2, y, 0)) for n, y in FETCH.items()}
    return d


def floor(xr=(-2, 2), zr=(-1, 1)) -> dict:
    """Quartz floor; obsidian on the cells touching the hole, since the honey rod would drag quartz."""
    f = {}
    for x in range(xr[0], xr[1] + 1):
        for z in range(zr[0], zr[1] + 1):
            if (x, z) != (0, 0):
                f[(x, FLOOR, z)] = "obsidian" if abs(x) + abs(z) == 1 else "quartz_block"
    return f


def rest_check(cells: dict, at) -> str:
    return " ".join(f"if block ~{x} ~{y} ~{z} {s}" for (x, y, z), s in sorted((at(p), s) for p, s in cells.items()))


def driver_spec(G: int = 8, plen: int = 4, s: int = 4, cycles: int = 3) -> Spec:
    at = lambda p: (p[0] + 2, p[1] + 8, p[2] + 1)
    spec = Spec("extender_up4_compact_fold_drivers", Build(), description=(
        "Driver level of a one-block-deep upward 4-block extender: four sticky pistons under a 3-block honey "
        "rod, seven harness-fed repeaters into the column (holds east, fetch pulses west)."))
    blocks = column(False) | floor()
    for n, (rep, facing, _) in drivers().items():
        blocks[rep] = f"repeater[facing={facing},delay=1]"
        blocks[(rep[0], rep[1] - 1, rep[2])] = "obsidian"
    for p, st in blocks.items():
        spec.build.place(at(p), st)
    spec.fixtures |= {at(p) for p in floor()}
    for n, (rep, _, feed) in drivers().items():
        spec.inputs[n] = at(feed)
        spec.named[f"t_{n}"] = at(rep)
    rise = [(0, "u7", 1), (s, "u5", 1), (2 * s, "u3", 1), (3 * s, "u1", 1)]
    acts = ["u1", "u3", "p2", "u5", "p4", "u3", "u7", "p6", "u5", "p4"]
    holds_off = {0, 1, 3, 6}
    fall = []
    for k, n in enumerate(acts):
        t = k * G
        if k in holds_off:
            fall.append((t, n, 0))
        else:
            fall += [(t, n, 1), (t + plen, n, 0)]
    def steps_for(events, tail):
        out, now = [], 0
        for t in sorted({e[0] for e in events}):
            if t > now:
                out.append({"wait": t - now})
                now = t
            out.append({"drive": {n: v for tt, n, v in events if tt == t}})
        out.append({"wait": tail})
        return out
    ext, ret = rest_check(column(True), at), rest_check(column(False), at)
    steps = []
    for _ in range(cycles):
        steps += steps_for(rise, 60) + [{"check": ext}]
        steps += steps_for(fall, 60) + [{"check": ret}]
    steps += [{"wait": 100}, {"check": ret}]
    spec.tests = [{"name": f"{cycles} cycles", "settle": 20, "steps": steps}]
    return spec


def main() -> None:
    spec = driver_spec()
    (LIB / f"{spec.name}.redstone.yaml").write_text(dump(spec))
    print(spec.name)


if __name__ == "__main__":
    main()
