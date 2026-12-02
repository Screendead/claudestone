#!/usr/bin/env python3
"""The showcase site on main: this week's doors, each alone in frame, and their shots.

    .venv/bin/python showreel/capture/showcase.py {plan,place,verify,clear} [--dry-run]

The site lies in chunks the world had never generated (z >= 1536 was outside every region
file on 2026-12-02), far from the plot grid and anything a player built. `place` checks that
every build's box, grown by MARGIN, is air before setting a block, and places the exact tested
commands (Build.to_commands with the spec's update pass). The specs are snapshots in
showreel/data/showcase/. `shots()` gives capture.py one Shot per (build, angle).
"""

import argparse
import math
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from redstone import fileformat, watch  # noqa: E402
from redstone.harness import checked, wait_loaded  # noqa: E402
from redstone.rcon import Rcon  # noqa: E402

DATA = ROOT / "showreel" / "data" / "showcase"
ORIGIN = (64, 56, 1664)
MARGIN = 3  # air required around each build's box
HZ = 20  # keyframes a second: the camera samples them exactly, so motion follows our easing
DAY = 6000


@dataclass
class Entry:
    key: str
    x: int  # world x of the build's west edge; fixed, so a build stays put when the list changes
    file: str
    title: str  # the name shown on screen
    hold_open: int  # game ticks to hold each state before toggling
    hold_closed: int


ENTRIES = [
    Entry("P33", 159, "door_3x3_plane", "3x3 flush door", 60, 60),
    Entry("X4", 256, "extender_up4_compact", "4-block upward extender", 40, 70),
    Entry("C21", 64, "door_2x2_plane_7x3", "2x2 door, solver-designed", 40, 40),
    Entry("C24", 111, "door_2x2_plane_composed", "2x2 door, composed by search", 40, 40),
]
# An extender's moving column, in its spec's cells: the centre the close shots frame, and the cell its block
# reaches when extended.
EXTENDERS = {"extender_up4_rod": ((18, 13, 15), (18, 17, 15)), "extender_up4_compact": ((6, 10, 2), (6, 12, 2))}


def load(e: Entry):
    """The build without what only hides it: a door's hallway ring and the extender's floor."""
    spec = fileformat.load(DATA / f"{e.file}.redstone.yaml")
    surface = {f"minecraft:{m}" for m in (spec.door or {}).get("surface", [])}
    fixtures = set(spec.fixtures)
    spec.build.blocks = {c: s for c, s in spec.build.blocks.items()
                         if s.split("[")[0] not in surface
                         and not (c in fixtures and s.startswith("minecraft:quartz_block"))}
    spec.fixtures = type(spec.fixtures)(c for c in spec.fixtures if c in spec.build.blocks)
    return spec


def layout() -> list[tuple[Entry, object, tuple]]:
    """(entry, spec, offset): offset maps a build cell to its world position."""
    out = []
    for e in ENTRIES:
        spec = load(e)
        (lx, _, lz), _ = spec.build.bounds()
        out.append((e, spec, (e.x - lx, ORIGIN[1], ORIGIN[2] - lz)))
    return out


def frame_box(spec, off) -> tuple:
    """What a whole-build shot frames: the box at rest, and for an extender the 4 cells its block rises."""
    b = world_box(spec, off)
    return (*b[:4], b[4] + 4, b[5]) if spec.name in EXTENDERS else b


def world_box(spec, off) -> tuple:
    (lx, ly, lz), (hx, hy, hz) = spec.build.bounds()
    return (lx + off[0], ly + off[1], lz + off[2], hx + off[0] + 1, hy + off[1] + 1, hz + off[2] + 1)


def at(off, cell) -> tuple[int, int, int]:
    return tuple(int(a + b) for a, b in zip(off, cell))


def input_cell(spec) -> tuple:
    name = spec.door["input"] if spec.door else next(iter(spec.inputs))
    return spec.inputs[name]


def drive_cmd(spec, off, on: bool) -> str:
    x, y, z = at(off, input_cell(spec))
    return f"setblock {x} {y} {z} {'minecraft:redstone_block' if on else 'minecraft:air'}"


def focus_box(spec, off) -> tuple:
    """What the close shots frame: the doorway (or the extender's moving column) and a ring."""
    if spec.door:
        d = spec.door["doorway"]
        x, y, z = at(off, d["origin"])
        return (x - 1, y - 1, z, x + d["width"] + 1, y + d["height"] + 1, z + 1)
    x, y, z = at(off, EXTENDERS[spec.name][0])
    return (x - 2, y - 2, z - 2, x + 3, y + 6, z + 3)


# ---- site ------------------------------------------------------------------------------

def site_rect() -> tuple[int, int, int, int]:
    boxes = [world_box(s, o) for _, s, o in layout()]
    return (min(b[0] for b in boxes) - MARGIN, min(b[2] for b in boxes) - MARGIN,
            max(b[3] for b in boxes) + MARGIN - 1, max(b[5] for b in boxes) + MARGIN - 1)


def forceload(r: Rcon, add: bool) -> None:
    x0, z0, x1, z1 = site_rect()
    checked(r, f"forceload {'add' if add else 'remove'} {x0} {z0} {x1} {z1}")
    if add:
        wait_loaded(r, (x0, ORIGIN[1], z0), (x1 - x0 + 1, 1, z1 - z0 + 1))


def is_air(r: Rcon, box: tuple) -> bool:
    """box (x0,y0,z0,x1,y1,z1 exclusive) all air: compared, slab by slab, with the same
    cells 128 blocks higher, where nothing is ever built (as door.py measures volume)."""
    x0, y0, z0, x1, y1, z1 = box
    for y in range(y0, y1):
        for zs in range(z0, z1, 64):
            ze = min(z1, zs + 64)
            out = r.cmd(f"execute if blocks {x0} {y} {zs} {x1 - 1} {y} {ze - 1} {x0} {y + 128} {zs} all")
            if not out.startswith("Test passed"):
                return False
    return True


def grown(box, m) -> tuple:
    return (box[0] - m, box[1], box[2] - m, box[3] + m, box[4] + m, box[5] + m)


def cmd_plan(args) -> int:
    for e, spec, off in layout():
        b = world_box(spec, off)
        print(f"{e.key:4} {spec.name:26} box x {b[0]}..{b[3] - 1} y {b[1]}..{b[4] - 1} z {b[2]}..{b[5] - 1}; "
              f"input {at(off, input_cell(spec))}")
    print("site", site_rect())
    for s in shots():
        print(f"  {s.id:7} {s.title:48} {s.keyframes[-1][0]:5.1f} s")
    return 0


def cmd_place(args) -> int:
    r = Rcon()
    forceload(r, True)
    todo = []
    for e, spec, off in layout():
        b = world_box(spec, off)
        if is_air(r, grown(b, MARGIN)):
            todo.append((e, spec, off))
        elif is_placed(r, spec, off):
            print(f"{e.key}: already placed")
        else:
            print(f"{e.key}: box {b} is not empty air; nothing placed")
            return 1
    for e, spec, off in todo:
        cmds = spec.build.to_commands(spec.update_pass)
        print(f"{e.key}: placing {spec.name} ({len(cmds)} commands, update {spec.update_pass})")
        if args.dry_run:
            continue
        for c in cmds:
            checked(r, f"execute positioned {off[0]} {off[1]} {off[2]} run {c}")
    return 0


def is_placed(r: Rcon, spec, off) -> bool:
    cells = list(spec.build.blocks.items())[:: max(1, len(spec.build.blocks) // 12)]
    return all(r.cmd(f"execute if block {' '.join(map(str, at(off, c)))} {s.split('{')[0]}").startswith("Test passed")
               for c, s in cells)


def cmd_verify(args) -> int:
    """One open and close of every door (real time, tick rate as it is), checked at the doorway."""
    import time
    r = Rcon()
    bad = 0
    for e, spec, off in layout():
        if spec.door:
            d = spec.door["doorway"]
            x, y, z = at(off, d["origin"])
            cells = [(x + i, y + j, z) for i in range(d["width"]) for j in range(d["height"])]
        else:
            cells = [at(off, EXTENDERS[spec.name][1])]
        def state(c):
            return r.cmd(f"execute if block {c[0]} {c[1]} {c[2]} minecraft:air").startswith("Test passed")
        before = [state(c) for c in cells]
        r.cmd(drive_cmd(spec, off, True))
        time.sleep(e.hold_open / 20 + 0.5)
        opened = [state(c) for c in cells]
        r.cmd(drive_cmd(spec, off, False))
        time.sleep(e.hold_closed / 20 + 0.5)
        after = [state(c) for c in cells]
        ok = before == after and opened != before and (all(opened) if spec.door else not any(opened))
        bad += not ok
        print(f"{e.key}: {'ok' if ok else 'FAIL'} (air before {sum(before)}/{len(cells)}, "
              f"open {sum(opened)}, after {sum(after)})")
    return 1 if bad else 0


def cmd_clear(args) -> int:
    """Back to superflat air and unforceloaded: only the build boxes, nothing else."""
    r = Rcon()
    forceload(r, True)
    for e, spec, off in layout():
        b = world_box(spec, off)
        print(f"{e.key}: clearing {b}")
        if not args.dry_run:
            checked(r, f"fill {b[0]} {b[1]} {b[2]} {b[3] - 1} {b[4] - 1} {b[5] - 1} minecraft:air strict")
    forceload(r, False)
    return 0


# ---- shots -----------------------------------------------------------------------------

def ease(s: float) -> float:
    s = min(max(s, 0.0), 1.0)
    return s * s * (3 - 2 * s)


def path(duration: float, pose) -> list:
    """Dense keyframes of pose(u), u eased from 0 to 1 over the duration."""
    n = int(duration * HZ)
    return [(i / HZ, *pose(ease(i / n))) for i in range(n + 1)]


def orbit_pose(box, az0, az1, el0, el1, margin, zoom=1.0):
    c = watch.centre(box)
    d0 = watch.fit_distance(box, (az0 + az1) / 2, (el0 + el1) / 2, margin=margin)

    def pose(u):
        az, el = az0 + (az1 - az0) * u, el0 + (el1 - el0) * u
        d = d0 * (1 + (zoom - 1) * u)
        o = watch.offset(az, el)
        return (tuple(round(c[k] + o[k] * d, 3) for k in range(3)), az, el)
    return pose


def cycles(spec, off, e, n: int, start: float = 1.5) -> tuple[list, float]:
    acts, t = [(0, "tick_rate", 20), (0, "mark", "run_start")], start
    for _ in range(n):
        acts.append((t, "rcon", drive_cmd(spec, off, True)))
        t += e.hold_open / 20
        acts.append((t, "rcon", drive_cmd(spec, off, False)))
        t += e.hold_closed / 20
    t += 0.5
    acts.append((t, "mark", "run_end"))
    return acts, t


ANGLES = [
    # id suffix, title, framing, (az0, az1, el0, el1, margin, zoom), cycles
    ("F", "front", "whole", (0, 0, 0, 0, 0.7, 0.85), 1),
    ("O", "orbit", "whole", (-50, 50, 14, 9, 0.75, 1.0), 2),
    ("C", "close", "whole", (35, 20, 0, 0, 0.9, 0.85), 2),
    ("B", "back, high", "whole", (215, 145, 26, 20, 0.8, 1.0), 1),
]


def shots() -> list:
    from shots import Shot
    out = []
    for e, spec, off in layout():
        box = world_box(spec, off)
        for sfx, name, frame, (az0, az1, el0, el1, m, zoom), n in ANGLES:
            if frame == "whole":
                fb = frame_box(spec, off)
            else:
                fb = focus_box(spec, off)
            acts, dur = cycles(spec, off, e, n)
            keys = path(dur, orbit_pose(fb, az0, az1, el0, el1, m, zoom))
            out.append(Shot(
                f"{e.key}{sfx}", f"{e.title}: {name}", "showcase", int(round((dur) * 30)), 1.0, DAY,
                keys, acts, notes=[f"{spec.name} box {box}; camera from {keys[0][1]} to {keys[-1][1]}"]))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cmd", choices=["plan", "place", "verify", "clear"])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    return {"plan": cmd_plan, "place": cmd_place, "verify": cmd_verify, "clear": cmd_clear}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
