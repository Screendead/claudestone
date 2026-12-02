"""Plays pulse ops on a motion layout by hand and draws the plane after each:
    python sketches/door/v2/explore.py SPEC.yaml "P2@3,7,1 P2@1,2,1 ..."
An op that does nothing is marked. Uses scripts.pulses' World (rest-to-rest moves on redsim)."""
import os
import sys

sys.path.insert(0, os.getcwd())
from redstone import fileformat
from scripts import pulses

SHORT = {"air": ".", "smooth_quartz": "Q", "white_concrete": "W", "piston_head": "+", "stone": "K"}


def draw(world, state, z=1):
    rows = []
    for y in range(world.hi[1] - 2, world.lo[1], -1):
        row = ""
        for x in range(world.lo[0] + 2, world.hi[0] - 1):
            s = world.at(state, (x, y, z))
            name = s.split("[")[0]
            if name == "sticky_piston":
                f = s.split("facing=")[1].split(",")[0].split("]")[0]
                row += {"up": "U", "down": "T", "east": "E", "west": "X"}[f] if "extended=false" in s or "extended" not in s else "#"
            else:
                row += SHORT.get(name, "?")
        rows.append(row)
    return "\n".join(rows)


def main(path, ops=""):
    spec = fileformat.load(path)
    world = pulses.World(spec, widths=(2, 4))
    s = world.start
    print(draw(world, s))
    for word in ops.split():
        kind, pos = word.split("@")
        op = pulses.Op(tuple(map(int, pos.split(","))), kind[0], int(kind[1:] or 0))
        r = world.move(s, op)
        print(f"-- {word}{'' if r else ': nothing'}")
        if r:
            s = r[0]
            print(draw(world, s))


if __name__ == "__main__":
    main(*sys.argv[1:])
