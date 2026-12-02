"""The reference for the plane machine: the same plane case run on redsim, frame by frame.

A case is {"w", "h", "cells": {(x, y): kind}, "inputs": {(x, y): [ticks at which that OS cell's
fixture is switched]}, "ticks"}. The plane is a wall along x; every OS cell (an observer facing
south, out of the plane) watches a fixture repeater behind it, driven by a redstone block, as a
door spec's input is.
"""

import collections
import random
import sys
from pathlib import Path

from . import plane
from .plane import DN, FACING, OBS, PIST

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "redsim" / "py"))

ORIGIN = (64, 100, 64)
BLOCK = {"AIR": "air", "ST": "stone", "QZ": "smooth_quartz", "OB": "obsidian", "RB": "redstone_block", "NB": "note_block", "TD": "iron_trapdoor",
         "OS": "observer[facing=south]"}
BLOCK.update({"O" + d: f"observer[facing={FACING[d]}]" for d in DN})
BLOCK.update({f"P{d}{s}": f"{'sticky_' if s == '1' else ''}piston[facing={FACING[d]}]" for d in DN for s in "01"})
NAME = {v.split("[")[0]: k for k, v in BLOCK.items() if "[" not in v}


def canon(state, data):
    """redsim's state string (and a moving block's data) as plane.frame's tuple."""
    name, _, props = state.removeprefix("minecraft:").partition("[")
    pr = dict(kv.split("=") for kv in props.rstrip("]").split(",")) if props else {}
    d = {v: k for k, v in FACING.items()}.get(pr.get("facing"))
    if name == "note_block":
        return ("NB", pr["powered"] == "true", {"harp": "iH", "basedrum": "iD", "bass": "iB"}.get(pr["instrument"], pr["instrument"]))
    if name == "iron_trapdoor":
        return ("TD", pr["powered"] == "true")
    if name == "observer":
        return ("OS" if pr["facing"] == "south" else "O" + d, pr["powered"] == "true")
    if name in ("piston", "sticky_piston"):
        return (f"P{d}{int(name == 'sticky_piston')}", pr["extended"] == "true")
    if name == "piston_head":
        return (f"H{d}{int(pr['type'] == 'sticky')}",)
    if name == "moving_piston":
        moved, _default, _facing, extending, source, progress = data
        m = canon(moved, None)
        pay = m[0] if m[0] in plane.PAY else "HD" + m[0][2] if m[0][0] == "H" else m[0]
        return ("MV", pay, d, bool(extending), bool(source), progress)
    return (NAME.get(name, "ST" if name in STONES else name),)


class Ref:
    def __init__(self, case):
        import redsim
        self.case = case
        self.sim = redsim.Sim()
        ox, oy, oz = ORIGIN
        self.at = lambda p: (ox + p[0], oy + p[1], oz)
        for p in sorted(case["cells"], key=lambda p: (p[1], p[0])):
            k = case["cells"][p]
            if k != "AIR":
                self.sim.setblock(self.at(p), BLOCK[k], True)
            if k == "OS":
                x, y, z = self.at(p)
                self.sim.setblock((x, y - 1, z + 1), "stone", True)
                self.sim.setblock((x, y, z + 1), "repeater[facing=south]", True)
        self.level = {p: False for p in case.get("inputs", {})}
        self.t = 0

    def tick(self):
        """Runs tick self.t + 1 after setting the inputs switched before it."""
        for p, ticks in self.case.get("inputs", {}).items():
            if self.t in ticks:
                self.level[p] = not self.level[p]
                x, y, z = self.at(p)
                self.sim.setblock((x, y, z + 2), "redstone_block" if self.level[p] else "air", False)
        self.sim.tick(1)
        self.t += 1

    def frame(self):
        out = {}
        for x in range(self.case["w"]):
            for y in range(self.case["h"]):
                q = self.at((x, y))
                s = self.sim.get(q)
                out[(x, y)] = canon(s, self.sim.piston_data(q) if "moving_piston" in s else None)
        return out


def ext_ticks(case):
    """{tick: [OS cells whose fixture repeater changes in that tick]}, from the fixture alone on redsim."""
    import redsim
    out = {}
    for p, ticks in case.get("inputs", {}).items():
        sim = redsim.Sim()
        sim.setblock((0, 99, 1), "stone", True)
        sim.setblock((0, 100, 1), "repeater[facing=south]", True)
        level, was = False, sim.get((0, 100, 1))
        for t in range(case["ticks"]):
            if t in ticks:
                level = not level
                sim.setblock((0, 100, 2), "redstone_block" if level else "air", False)
            sim.tick(1)
            now = sim.get((0, 100, 1))
            if now != was:
                out.setdefault(t + 1, []).append(p)
            was = now
    return out


def run_machine(case, stop_on_forbid=True):
    """The machine on a concrete case: yields (tick, frame, forbids raised in that tick)."""
    w, h = case["w"], case["h"]
    design = {(x, y): {case["cells"].get((x, y), "AIR"): True} for x in range(w) for y in range(h)}
    ring = [p for p in design if p[0] in (0, w - 1) or p[1] in (0, h - 1)]
    st = plane.initial(design)
    ext = ext_ticks(case)
    for t in range(1, case["ticks"] + 1):
        st, F = plane.step(st, {p: True for p in ext.get(t, [])}, ring)
        raised = [(n, p) for n, p, lit in F if lit is True]
        if raised and stop_on_forbid:
            yield t, None, raised
            return
        yield t, plane.frame(st), raised


def compare(case):
    """(verdict, detail, cell-ticks that changed): ("admitted", None) | ("refused", (tick, forbids)) |
    ("mismatch", (tick, cell, machine, reference))."""
    ref = Ref(case)
    was, changes = None, 0
    for t, fr, raised in run_machine(case):
        ref.tick()
        if raised:
            return "refused", (t, raised), changes
        want = ref.frame()
        for p in sorted(want):
            if fr[p] != want[p]:
                return "mismatch", (t, p, fr[p], want[p]), changes
            changes += was is not None and fr[p] != was[p]
        was = fr
    return "admitted", None, changes


PROFILES = {
    "mixed": [("AIR", 46), ("ST", 12), ("QZ", 5), ("OB", 2), ("NB", 5), ("TD", 3)] + [(k, 4) for k in OBS] + [(k, 1.5 if k[2] == "0" else 2.5) for k in PIST],
    # few blocks a piston cannot move, so runs go on for longer before a refusal
    "pistons": [("AIR", 50), ("ST", 14), ("QZ", 6), ("OB", 1), ("NB", 1.5), ("TD", 0.5)] + [(k, 1.5) for k in OBS] + [(k, 2 if k[2] == "0" else 3.5) for k in PIST],
    "observers": [("AIR", 40), ("ST", 8), ("QZ", 2), ("NB", 6), ("TD", 4)] + [(k, 7) for k in OBS] + [(k, 1 if k[2] == "0" else 2) for k in PIST],
}


def random_case(seed, w=8, h=8, ticks=60, margin=3, profile="mixed"):
    rng = random.Random(f"{seed}/{profile}")
    kinds, weights = zip(*PROFILES[profile])
    W, H = w + 2 * margin, h + 2 * margin
    cells = {}
    for x in range(margin, margin + w):
        for y in range(margin, margin + h):
            k = rng.choices(kinds, weights)[0]
            if k != "AIR":
                cells[(x, y)] = k
    inputs = {}
    for _ in range(rng.randint(2, 5)):
        p = (rng.randrange(margin, margin + w), rng.randrange(margin, margin + h))
        if any(q[0] == p[0] and abs(q[1] - p[1]) <= 1 for q in inputs):
            continue  # one fixture's support block would stand in the other's repeater
        cells[p] = "OS"
        t, ts = rng.randint(0, 6), []
        while t < ticks - 4:
            ts.append(t)
            t += rng.choice([1, 2, 2, 3, 4, 4, 6, 8, 12, 20])
        inputs[p] = ts
    return {"w": W, "h": H, "cells": cells, "inputs": inputs, "ticks": ticks}


INERT = ("white_concrete",)  # the wall's two faces: beside the plane, never powered, never moved
STONES = ("white_concrete", "stone", "cobblestone", "smooth_stone")


def spec_case(spec):
    """A one-plane door spec as a plane case: (case, z of the plane, {OS cell: input name}).
    Raises ValueError with the reason where the spec is outside the machine's alphabet."""
    blocks = spec.build.blocks
    if spec.update_pass != "strict":
        raise ValueError(f"update_pass {spec.update_pass}: only strict placement is modelled")
    zs = collections.Counter(p[2] for p, b in blocks.items() if not any(i in b for i in INERT))
    z = zs.most_common(1)[0][0]
    by_name = {v.split("[")[0]: k for k, v in BLOCK.items()}
    cells, fixture, bad = {}, {}, collections.Counter()
    for (x, y, pz), b in blocks.items():
        name, _, props = b.removeprefix("minecraft:").partition("[")
        pr = dict(kv.split("=") for kv in props.rstrip("]").split(",")) if props else {}
        if pz != z:
            if name in INERT or (name == "stone" and (x, y + 1, pz) in blocks and "repeater" in blocks[(x, y + 1, pz)]):
                continue
            if name == "repeater" and pz == z + 1 and pr.get("facing") == "south":
                fixture[(x + 1, y)] = (x, y, pz)
                continue
            bad[f"{b} out of the plane"] += 1
            continue
        if name == "observer":
            k = "OS" if pr.get("facing", "south") == "south" else "O" + {v: k for k, v in FACING.items()}.get(pr["facing"], "?")
        elif name in ("piston", "sticky_piston"):
            k = f"P{ {v: k for k, v in FACING.items()}.get(pr.get('facing', 'north'), '?')}{int(name == 'sticky_piston')}"
        elif name in STONES:
            k = "ST"
        else:
            k = by_name.get(name, "?")
        if "?" in k or (pr.get("extended") == "true") or pr.get("powered") == "true":
            bad[b] += 1
            continue
        cells[(x + 1, y)] = k
    if bad:
        raise ValueError("outside the alphabet: " + ", ".join(f"{b} x{n}" for b, n in sorted(bad.items())))
    if any(p[1] < 1 for p in cells):
        raise ValueError("a plane cell at y=0: the machine keeps that row empty")
    if set(fixture) != {p for p, k in cells.items() if k == "OS"}:
        raise ValueError("every south-facing observer needs a fixture repeater behind it, and the reverse")
    w = max(p[0] for p in cells) + 2
    h = max(p[1] for p in cells) + 2
    return {"w": w, "h": h, "cells": cells, "ticks": 0}, z, fixture


def compare_spec(spec, edges, ticks):
    """The machine against redsim on a door spec, its input switched before the ticks in
    `edges`. Returns compare()'s verdicts, and the number of cell-ticks that changed."""
    from simrig import SimRig
    case, z, fixture = spec_case(spec)
    rig = SimRig()
    rig.load(spec.build, probe=set(spec.named.values()), update=spec.update_pass)
    drive = spec.input_cells(spec.door["input"]) if spec.door else [p for cells in spec.inputs.values() for p in cells]
    w, h = case["w"], case["h"]
    design = {(x, y): {case["cells"].get((x, y), "AIR"): True} for x in range(w) for y in range(h)}
    ring = [p for p in design if p[0] in (0, w - 1) or p[1] in (0, h - 1)]
    st = plane.initial(design)

    def world(p):
        q = rig._at((p[0] - 1, p[1], z))
        s = rig.sim.get(q)
        return canon(s, rig.sim.piston_data(q) if "moving_piston" in s else None)

    rep = {p: rig.sim.get(rig._at(q)) for p, q in fixture.items()}
    on, changes, was = False, 0, plane.frame(st)
    for t in range(1, ticks + 1):
        if t - 1 in edges:
            on = not on
            for p in drive:
                rig.drive(p, on)
        rig.sim.tick(1)
        now = {p: rig.sim.get(rig._at(q)) for p, q in fixture.items()}
        st, F = plane.step(st, {p: True for p in fixture if now[p] != rep[p]}, ring)
        rep = now
        raised = [(n, p) for n, p, lit in F if lit is True]
        if raised:
            return "refused", (t, raised), changes
        fr = plane.frame(st)
        for p in sorted(fr):
            want = world(p)
            if fr[p] != want:
                return "mismatch", (t, p, fr[p], want), changes
            changes += fr[p] != was[p]
        was = fr
    return "admitted", None, changes
