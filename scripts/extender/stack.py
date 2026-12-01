"""A fast upward 4-block sticky-piston extender: the column, its 13 driver repeaters and their schedule.

Build coordinates: the column is x=0, z=0, the floor plane y=0. Four sticky pistons face up, bases at
y=-8..-5 when retracted. In the rod build four honey blocks (y=-4..-1) carry the block (quartz, y=0), so
every piston and wire stays below the floor; in the plain build the block sits on the top piston.

Extension: P1 lifts everything, then P2, P3, P4 each fire once the one below has landed. Retraction takes
ten actions: a piston pulled down while retracted leaves its load behind, so it fetches it with a pull
pulse (extend into the one-cell gap, retract). Each driver is a repeater pointing straight into the
column; a piston is held by two repeaters on different sides, an "up" tap that follows the input with
delay a_k and a "down" tap with delay b_k >= a_k, so the hold rises at a_k and falls at b_k.
"""

from redstone.build import Build
from redstone.fileformat import Spec

FLOOR = 0
BOTTOM = -9  # the obsidian under P1 and the lowest repeater supports
HOLD_Y = [-8, -6, -4, -2]  # P1..P4 base cells when extended: the up and down taps face these
# Pull pulses: action k of the retraction -> the driver that gives it.
PULLS = {2: "px3", 4: "px5", 5: "pz4", 7: "px7", 8: "pz6", 9: "px5"}

# name -> (repeater cell, facing, feeder cell): facing is the repeater's input side.
DRIVERS = {}
for k, y in enumerate(HOLD_Y, 1):
    DRIVERS[f"u{k}"] = ((1, y, 0), "east", (2, y, 0))
    DRIVERS[f"d{k}"] = ((0, y, 1), "south", (0, y, 2))
for y in (3, 5, 7):
    DRIVERS[f"px{y}"] = ((-1, -y, 0), "west", (-2, -y, 0))
for y in (4, 6):
    DRIVERS[f"pz{y}"] = ((0, -y, -1), "north", (0, -y, -2))


def column(rod: bool, extended: bool = False) -> dict:
    """The column's blocks at rest, build coordinates."""
    c = {(0, BOTTOM, 0): "obsidian"}
    if extended:
        for y in HOLD_Y:
            c[(0, y, 0)] = "sticky_piston[facing=up,extended=true]"
            c[(0, y + 1, 0)] = "piston_head[facing=up,type=sticky,short=false]"
        top = 0
    else:
        for i in range(4):
            c[(0, -8 + i, 0)] = "sticky_piston[facing=up,extended=false]"
        top = -4
    if rod:
        for i in range(4):
            c[(0, top + i, 0)] = "honey_block"
        c[(0, top + 4, 0)] = "quartz_block"
    else:
        c[(0, top, 0)] = "quartz_block"
    return c


def drivers() -> dict:
    """The 13 driver repeaters (delay 1) and their obsidian supports."""
    b = {}
    for (x, y, z), facing, _ in DRIVERS.values():
        b[(x, y, z)] = f"repeater[facing={facing},delay=1]"
        b[(x, y - 1, z)] = "obsidian"
    return b


def floor(radius: int = 2) -> dict:
    """The floor plane: quartz, except obsidian on the four cells touching the hole (honey would drag quartz)."""
    f = {}
    for x in range(-radius, radius + 1):
        for z in range(-radius, radius + 1):
            if (x, z) != (0, 0):
                f[(x, FLOOR, z)] = "obsidian" if abs(x) + abs(z) == 1 else "quartz_block"
    return f


def schedule(G: int = 8, first: int = 14, s: int = 4, plen: int = 4) -> dict:
    """Feeder edges after each input edge: {'rise': [(t, name, on)], 'fall': [...]}, sorted."""
    a = [s * i for i in range(4)]
    b = [first + 6 * G, first + 3 * G, first + G, first]  # P1..P4 holds fall
    rise, fall = [], []
    for k in range(4):
        rise += [(a[k], f"u{k + 1}", True), (b[k], f"d{k + 1}", True)]
        fall += [(a[k], f"u{k + 1}", False), (b[k], f"d{k + 1}", False)]
    for k, name in PULLS.items():
        t = first + k * G
        fall += [(t, name, True), (t + plen, name, False)]
    return {"rise": sorted(rise), "fall": sorted(fall)}


def steps_for(events: list, tail: int) -> list:
    """drive/wait steps for edges at their ticks, then `tail` more ticks."""
    out, now = [], 0
    for t in sorted({e[0] for e in events}):
        if t > now:
            out.append({"wait": t - now})
            now = t
        out.append({"drive": {n: int(on) for tt, n, on in events if tt == t}})
    out.append({"wait": tail})
    return out


def rest_check(cells: dict, at) -> str:
    """One `check:` chain asserting every cell (build coordinates mapped by `at`)."""
    return " ".join(f"if block ~{x} ~{y} ~{z} {state}" for (x, y, z), state in
                    sorted((at(p), s) for p, s in cells.items()))


def offset(dx: int, dy: int, dz: int):
    return lambda p: (p[0] + dx, p[1] + dy, p[2] + dz)


def driver_spec(rod: bool, G: int = 8, first: int = 14, cycles: int = 3, plen: int = 4, name: str = "") -> Spec:
    """The column and its drivers alone, each feeder a harness input cell (a redstone block)."""
    at = offset(2, -BOTTOM, 2)
    name = name or f"extender_up4_{'rod' if rod else 'plain'}_drivers"
    spec = Spec(name, Build(), description=(
        "Driver level of a fast upward 4-block sticky-piston extender"
        + (" (block carried on a 4-block honey rod)" if rod else " (block on the top piston)")
        + f": 13 repeaters into the column, each fed by a harness input on its own schedule (spacing {G} gt)."))
    blocks = column(rod) | drivers() | (floor() if rod else {})
    for p, s in blocks.items():
        spec.build.place(at(p), s)
    if rod:
        spec.fixtures |= {at(p) for p in floor()}
    for name_, (rep, _, feeder) in DRIVERS.items():
        spec.inputs[name_] = at(feeder)
        spec.named[f"t_{name_}"] = at(rep)
    sch = schedule(G, first, plen=plen)
    ext = rest_check(column(rod, True), at)
    ret = rest_check(column(rod, False), at)
    steps = []
    for _ in range(cycles):
        steps += steps_for(sch["rise"], 60) + [{"check": ext}]
        steps += steps_for(sch["fall"], 60) + [{"check": ret}]
    steps += [{"wait": 100}, {"check": ret}]
    spec.tests = [{"name": f"{cycles} cycles", "settle": 20, "steps": steps}]
    return spec

