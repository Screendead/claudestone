"""A door spec driven through open and close cycles as one oracle case, so every cell of its box is
compared on every tick: the server's trace from a Docker satellite against the game's run.

    python -m game.door_case SPEC... [--cycles N] [--half T] [--settle T] [--sats dsatN,...] [--out FILE]

The case is the spec's build (fixtures included, its update pass) at its home in its plot, the
box its bounds grown by 2 across and above (never below the surface), and the door's input a
redstone block set and removed every `half` ticks after `settle`: the spec needs a fixture
repeater input (door: repeater), since a lever's click is not a setblock. Prints, per spec, the
cells, frames and the first difference if any; --out also writes that as JSON."""

import argparse
import json
import sys

from redstone import fileformat, library
from redstone.oracle import diff
from redstone.oracle.cases import home


def case(spec, cycles: int, half: int, settle: int) -> dict:
    if not spec.door or not spec.door.get("repeater"):
        raise SystemExit(f"{spec.name}: needs a door with a fixture repeater input")
    inp = spec.inputs[spec.door["input"]]
    inp = tuple(inp[0]) if isinstance(inp[0], (list, tuple)) else tuple(inp)
    blocks = [[*p, s] for p, s in sorted(spec.build.blocks.items()) if p != inp]
    lo, hi = spec.build.bounds()
    inputs, t = [], settle
    for _ in range(cycles):
        inputs += [[t, *inp, "minecraft:redstone_block", False], [t + half, *inp, "minecraft:air", False]]
        t += 2 * half
    return {"origin": home(spec), "box": [[lo[0] - 2, max(lo[1], 0), lo[2] - 2], [hi[0] + 2, hi[1] + 2, hi[2] + 2]],
            "blocks": blocks, "inputs": inputs, "ticks": t, "place": spec.update_pass}


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("specs", nargs="+")
    ap.add_argument("--cycles", type=int, default=3)
    ap.add_argument("--half", type=int, default=60)
    ap.add_argument("--settle", type=int, default=40)
    ap.add_argument("--sats", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    from game import subject
    from game.fuzz import idle_sats
    from scripts import oracle
    cases = [case(fileformat.load(library.path_of(n)), a.cycles, a.half, a.settle) for n in a.specs]
    sats = a.sats.split(",") if a.sats else idle_sats(1)
    found = oracle.solo(cases, sats, None, traces=True)
    out = {}
    for name, c, r in zip(a.specs, cases, found):
        verdict = diff.judge(c, r["trace"], subject)
        (x0, y0, z0), (x1, y1, z1) = c["box"]
        out[name] = {"cells": (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1), "frames": r["trace"]["frames"],
                     "server changes": len(r["trace"]["changes"]), "verdict": verdict}
        print(name, json.dumps(out[name]))
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f, indent=1)
    return 0 if all(v["verdict"].get("same") for v in out.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
