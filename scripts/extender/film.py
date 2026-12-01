"""Replay a spec test one tick at a time on a satellite and log a column of cells and the named
repeaters every tick: which block each cell holds (moving_piston included), which repeaters are on.

    python -m scripts.extender.film <spec> <test> --server dsat1 [--x X --z Z --y0 A --y1 B] [--out file.json]

Only drive, use, wait, check and repeat steps are replayed; checks are evaluated and reported.
"""

import argparse
import json
import sys
from pathlib import Path

from redstone import docker_sats  # noqa: F401  (adds the dsats to SERVERS)
from redstone.fileformat import load
from redstone.harness import PACK, Rig
from redstone.library import path_of
from redstone.plots import plot_for
from redstone.rcon import Rcon
from redstone.servers import SERVERS, take

CODES = [("M", "moving_piston"), ("E", "sticky_piston[extended=true]"), ("p", "sticky_piston[extended=false]"),
         ("h", "piston_head"), ("H", "honey_block"), ("Q", "quartz_block"), ("O", "obsidian"), (".", "air")]


def film_function(cells, repeaters) -> str:
    lines = [f"data modify storage {PACK}:film f set value {{}}"]
    for i, (x, y, z) in enumerate(cells):
        for code, pred in CODES:
            lines.append(f'execute if block ~{x} ~{y} ~{z} {pred} run data modify storage {PACK}:film f.c{i} '
                         f'set value "{code}"')
    for name, (x, y, z) in repeaters.items():
        lines.append(f"execute if block ~{x} ~{y} ~{z} repeater[powered=true] run data modify storage "
                     f"{PACK}:film f.r_{name} set value 1")
    return "\n".join(lines) + "\n"


def parse(reply: str, n: int) -> tuple[str, list[str]]:
    import re
    col = "".join((re.search(rf'\bc{i}: "(.)"', reply) or [None, "?"])[1] for i in range(n))
    on = sorted(re.findall(r"\br_(\w+): 1", reply))
    return col, on


def timeline(frames) -> dict:
    """Column changes after each input edge, [tick after the edge, column], for rise and fall; every
    cycle must give the same list."""
    edges, cur = [], None
    for f in frames:
        if f["event"].startswith(("drive", "use")):
            cur = {"start": f["tick"], "changes": [], "last": None}
            edges.append(cur)
        elif "column" in f and cur is not None:
            if f["column"] != cur["last"]:
                cur["changes"].append([f["tick"] - cur["start"], f["column"]])
                cur["last"] = f["column"]
    out = {"rise": edges[0]["changes"], "fall": edges[1]["changes"]}
    for i, e in enumerate(edges):
        want = out["rise" if i % 2 == 0 else "fall"]
        if e["changes"][1:] != want[1:]:
            raise SystemExit(f"edge {i} differs from the first cycle")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("test")
    ap.add_argument("--server", required=True)
    ap.add_argument("--x", type=int)
    ap.add_argument("--z", type=int)
    ap.add_argument("--y0", type=int)
    ap.add_argument("--y1", type=int)
    ap.add_argument("--out")
    ap.add_argument("--timeline", nargs=2, metavar=("FILE", "KEY"),
                    help="merge each edge's column changes (first cycle; every cycle must match) into FILE under KEY")
    a = ap.parse_args(argv)
    spec = load(path_of(a.spec))
    test = next(t for t in spec.tests if t["name"] == a.test)
    piston = min(p for p, s in spec.build.blocks.items() if "sticky_piston" in s)
    x, z = a.x if a.x is not None else piston[0], a.z if a.z is not None else piston[2]
    y0 = a.y0 if a.y0 is not None else piston[1] - 1
    y1 = a.y1 if a.y1 is not None else max(p[1] for p in spec.build.blocks if (p[0], p[2]) == (x, z)) + 5
    cells = [(x, y, z) for y in range(y0, y1 + 1)]
    reps = {n: p for n, p in spec.named.items() if "repeater" in spec.build.blocks[p]}
    server = SERVERS[a.server]
    plot = plot_for(spec.path)
    lock = take(server)
    rig = Rig(Rcon(port=server.rcon_port), plot.origin, plot.size, plot.name, server=server)
    frames, failures = [], []
    try:
        rig.load(spec.build, update=spec.update_pass, functions={"film": film_function(cells, reps)})
        drivers = set()
        for name, on in (test.get("initial") or {}).items():
            for pos in spec.input_cells(name):
                rig.drive(pos, bool(on))
        rig.step(test.get("settle", 20))
        tick = 0

        def shoot(event=""):
            col, on = parse(rig.call(["film"], read=f"{PACK}:film f"), len(cells))
            frames.append({"tick": tick, "event": event, "column": col, "on": on})

        def run(steps):
            nonlocal tick
            for st in steps:
                (kind, arg), = st.items()
                if kind == "drive":
                    for name, on in arg.items():
                        for pos in spec.input_cells(name):
                            rig.drive(pos, bool(on))
                    frames.append({"tick": tick, "event": f"drive {arg}"})
                elif kind == "use":
                    rig.use(spec.named[arg])
                    frames.append({"tick": tick, "event": f"use {arg}"})
                elif kind == "wait":
                    for _ in range(arg):
                        rig.step(1)
                        tick += 1
                        shoot()
                elif kind == "check":
                    if not rig.run(f"execute positioned {rig.abs((0, 0, 0))} {arg}").startswith("Test passed"):
                        failures.append(f"tick {tick}: check failed: {arg[:120]}")
                elif kind == "repeat":
                    for _ in range(arg["times"]):
                        run(arg["steps"])
        shoot("start")
        run(test["steps"])
    finally:
        rig.release()
        lock.close()
    last = None
    for f in frames:
        if "column" not in f:
            print(f"{f['tick']:>5} {f['event']}")
            continue
        key = (f["column"], f["on"])
        if key != last:
            print(f"{f['tick']:>5} {f['column']}  {' '.join(f['on'])}")
            last = key
    for msg in failures:
        print("FAIL", msg)
    if a.timeline:
        path, key = Path(a.timeline[0]), a.timeline[1]
        doc = json.loads(path.read_text()) if path.exists() else {}
        doc[key] = timeline(frames)
        path.write_text(json.dumps(doc, indent=1) + "\n")
    if a.out:
        Path(a.out).write_text(json.dumps({"spec": a.spec, "test": a.test, "server": a.server, "cells": cells,
                                           "frames": frames, "failures": failures}))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
