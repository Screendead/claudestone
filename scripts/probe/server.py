"""Check the searcher's answers on a Docker satellite.

A candidate runs twice on the same schedule as the searcher's case: on SimRig, reading the
full state of every cell of the build's box after every tick, and on the satellite, where a
function reads each cell against the states the simulator saw there. Every tick of every cell
must agree, the doorway must match the original door's trace, and no entity may appear.
"""

import json
import os
import subprocess
import re
import sys
from pathlib import Path

from redstone import docker_sats  # noqa: F401  (adds the dsats to SERVERS)
from redstone.build import Build
from redstone.harness import Rig
from redstone.rcon import Rcon
from redstone.servers import SERVERS, take

from . import case as case_mod

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "redsim" / "py"))


def read_case(path: Path) -> dict:
    import redsim
    alpha, slots = [], []
    for line in path.read_text().splitlines():
        w = line.split()
        if w and w[0] == "slot":
            slots.append(((int(w[1]), int(w[2]), int(w[3])), w[4]))
            if w[4] not in alpha:
                alpha.append(w[4])
    # The searcher's alphabet: slot states first, in order, then the alpha lines it keeps.
    for line in path.read_text().splitlines():
        w = line.split()
        if w and w[0] == "alpha" and w[1] not in alpha and redsim.Sim.supported(w[1].split("{")[0]):
            alpha.append(w[1])
    return {"alpha": alpha, "slots": slots}


def box(blocks: dict) -> list[tuple[int, int, int]]:
    lo, hi = Build(blocks).bounds()
    return [(x, y, z) for y in range(lo[1], hi[1] + 1) for z in range(lo[2], hi[2] + 1) for x in range(lo[0], hi[0] + 1)]


def schedule(rig, inp, settle, cycles, half, read):
    rig.step(settle)
    rows = []
    for _ in range(cycles):
        for on in (True, False):
            rig.drive(inp, on)
            for _ in range(half):
                rig.step(1)
                rows.append(read())
    return rows


def observe_sim(spec, blocks, cells, settle, cycles, half):
    from simrig import SimRig
    plot = case_mod.plot_of(spec)
    (inp,) = spec.inputs.values()
    rig = SimRig(plot.origin, plot.size, plot.name)
    rig.load(Build(blocks), probe=set(), drivers={inp}, update="strict")
    at = rig._at
    return schedule(rig, inp, settle, cycles, half, lambda: [rig.sim.get(at(p)).removeprefix("minecraft:") for p in cells])


def observe_server(spec, blocks, cells, expected, server_name, settle, cycles, half):
    """Rows of the state each cell matched among the simulator's states for it ('?' if none),
    and the number of non-player entities within a block of the build at the end."""
    plot = case_mod.plot_of(spec)
    (inp,) = spec.inputs.values()
    seen = [sorted({row[i] for row in expected}) for i in range(len(cells))]
    lines = ["data modify storage probe:o t set value []"]
    for i, (p, states) in enumerate(zip(cells, seen)):
        for j, s in enumerate(states):
            lines.append(f"execute if block ~{p[0]} ~{p[1]} ~{p[2]} {s} run data modify storage probe:o t append value {i * 1000 + j}")
    server = SERVERS[server_name]
    lock = take(server)
    try:
        rig = Rig(Rcon(port=server.rcon_port), plot.origin, plot.size, plot.name, server=server)
        try:
            rig.load(Build(blocks), probe=set(), drivers={inp}, update="strict", functions={"obs": "\n".join(lines) + "\n"})

            def read():
                got = ["?"] * len(cells)
                for v in re.findall(r"(\d+)[,\]]", rig.call(["obs"], read="probe:o t").split("data:", 1)[-1]):
                    i, j = divmod(int(v), 1000)
                    got[i] = seen[i][j]
                return got

            rows = schedule(rig, inp, settle, cycles, half, read)
            lo, hi = Build(blocks).bounds()
            d = [b - a + 2 for a, b in zip(lo, hi)]
            reply = rig.run(f"execute positioned {rig.abs(tuple(v - 1 for v in lo))} if entity "
                            f"@e[type=!player,dx={d[0]},dy={d[1]},dz={d[2]}]")
            entities = int(re.findall(r"\d+", reply)[-1]) if reply.startswith("Test passed") else 0
        finally:
            rig.release()
    finally:
        os.utime(lock.name)
        lock.close()
    return rows, entities


def check(spec, sub: dict, server_name, settle, cycles, half):
    """Run one assignment (relative cell -> state) both ways. A dict of what agreed."""
    (inp,) = spec.inputs.values()
    blocks = {p: s for p, s in spec.build.blocks.items() if p != inp}
    blocks.update(sub)
    blocks = {p: s for p, s in blocks.items() if s != "air"}
    cells = box(blocks)
    door = case_mod.doorway_cells(spec)
    sim = observe_sim(spec, blocks, cells, settle, cycles, half)
    srv, entities = observe_server(spec, blocks, cells, sim, server_name, settle, cycles, half)
    diff = [(t, cells[i], sim[t][i], srv[t][i]) for t in range(len(sim)) for i in range(len(cells)) if sim[t][i] != srv[t][i]]
    original = {p: s for p, s in spec.build.blocks.items() if p != inp}
    ref = observe_sim(spec, original, door, settle, cycles, half)
    name = lambda s: s.split("[")[0].split("{")[0]  # noqa: E731
    di = [cells.index(p) for p in door]
    doorway_same = all([name(row[i]) for i in di] == [name(s) for s in ref[t]] for t, row in enumerate(srv))
    return {"agree": not diff, "first_diff": diff[:3], "doorway_works": doorway_same, "entities": entities,
            "ticks": len(sim), "cells": len(cells)}


def cmd_check(a):
    spec = case_mod.load_spec(a.spec)
    case = read_case(Path(a.case))
    settle, cycles, half = (int(v) for v in next(l for l in Path(a.case).read_text().splitlines() if l.startswith("schedule")).split()[1:])
    todo = []
    for path in a.results:
        for line in Path(path).read_text().splitlines():
            r = json.loads(line)
            slots = [tuple(s) for s in r["slots"]]
            for hit in r["hit_list"]:
                sub = {p: case["alpha"][i] for p, i in zip(slots, hit)}
                if hit != r["original"]:
                    todo.append(("hit", r["k"], r["draw"], sub))
    import random
    rng = random.Random(a.seed)
    rng.shuffle(todo)
    if a.limit is not None:
        todo = todo[:a.limit]
    # Misses: k = 1 candidates outside a draw's hits that the searcher calls broken, not refused.
    singles = [json.loads(l) for path in a.results for l in Path(path).read_text().splitlines() if l.startswith('{"k":1,')]
    binary = Path(__file__).resolve().parents[2] / "redsim" / "target" / "release" / "probe"
    tries, misses = 0, []
    while singles and len(misses) < a.misses and tries < 50 * a.misses:
        tries += 1
        r = rng.choice(singles)
        i = rng.randrange(len(case["alpha"]))
        if [i] in r["hit_list"]:
            continue
        p = tuple(r["slots"][0])
        verdict = subprocess.run([str(binary), a.case, "--eval", f"{p[0]},{p[1]},{p[2]}={case['alpha'][i]}"],
                                 capture_output=True, text=True).stdout.strip()
        if verdict.startswith("differs"):
            misses.append(("miss", 1, r["draw"], {p: case["alpha"][i]}))
    todo = misses + todo
    if not todo:
        todo = [("original", 0, 0, {})]
    print(f"{len(todo)} assignments to check on {a.server}", flush=True)
    for kind, k, draw, sub in todo:
        res = check(spec, sub, a.server, settle, cycles, half)
        print(json.dumps({"kind": kind, "k": k, "draw": draw, "sub": {str(list(p)): s for p, s in sub.items()}, **res}), flush=True)
