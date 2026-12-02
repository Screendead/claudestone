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
BLOCK.update({f"R{d}{n}": f"repeater[facing={FACING[d]},delay={n}]" for d in "WE" for n in "1234"})
BLOCK.update({f"C{d}": f"comparator[facing={FACING[d]}]" for d in "WE"})
NAME = {v.split("[")[0]: k for k, v in BLOCK.items() if "[" not in v}
STONES = ("white_concrete", "stone", "cobblestone", "smooth_stone")


WALL = {v: k for k, v in FACING.items()}
FLAT = {"west": "W", "east": "E", "north": "D", "south": "U"}


def canon(state, data, facing=WALL):
    """redsim's state string (and a moving block's data) as plane.frame's tuple. `facing` names the
    plane's four directions; an observer facing south out of a wall is the input reader OS."""
    name, _, props = state.removeprefix("minecraft:").partition("[")
    pr = dict(kv.split("=") for kv in props.rstrip("]").split(",")) if props else {}
    d = facing.get(pr.get("facing"), "?")
    if name == "note_block":
        return ("NB", pr["powered"] == "true", {"harp": "iH", "basedrum": "iD", "bass": "iB"}.get(pr["instrument"], pr["instrument"]))
    if name == "iron_trapdoor":
        return ("TD", pr["powered"] == "true")
    if name == "observer":
        return ("OS" if facing is WALL and pr["facing"] == "south" else "O" + d, pr["powered"] == "true")
    if name in ("piston", "sticky_piston"):
        return (f"P{d}{int(name == 'sticky_piston')}", pr["extended"] == "true")
    if name == "repeater":
        return (f"R{d}{pr['delay']}" + ("locked" if pr["locked"] == "true" else ""), pr["powered"] == "true")
    if name == "comparator":
        return (f"C{d}" + ("subtract" if pr["mode"] == "subtract" else ""), pr["powered"] == "true")
    if name == "piston_head":
        return (f"H{d}{int(pr['type'] == 'sticky')}",)
    if name == "moving_piston":
        moved, _default, _facing, extending, source, progress = data
        m = canon(moved, None, facing)
        pay = m[0] + ("*" if m[0] in OBS and m[1] else "") if m[0] in plane.PAY else "HD" + m[0][2] if m[0][0] == "H" else m[0]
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
                out.setdefault(t + 1, []).append(("powered=true" in now, p))
            was = now
    # A repeater turning off ticks at a higher priority than one turning on.
    return {t: [p for _, p in sorted(v, key=lambda x: x[0])] for t, v in out.items()}


def run_machine(case, stop_on_forbid=True, machine=plane):
    """The machine on a concrete case: yields (tick, frame, forbids raised in that tick)."""
    w, h = case["w"], case["h"]
    design = {(x, y): {case["cells"].get((x, y), "AIR"): True} for x in range(w) for y in range(h)}
    ring = [p for p in design if p[0] in (0, w - 1) or p[1] in (0, h - 1)]
    st = machine.initial(design)
    ext = ext_ticks(case)
    for t in range(1, case["ticks"] + 1):
        st, F = machine.step(st, {p: True for p in ext.get(t, [])}, ring)
        raised = [(n, p) for n, p, lit in F if lit is True]
        if raised and stop_on_forbid:
            yield t, None, raised
            return
        yield t, machine.frame(st), raised


def compare(case, machine=plane):
    """(verdict, detail, cell-ticks that changed): ("admitted", None) | ("refused", (tick, forbids)) |
    ("mismatch", (tick, cell, machine, reference))."""
    ref = Ref(case)
    was, changes = None, 0
    for t, fr, raised in run_machine(case, machine=machine):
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
    "repeaters": [("AIR", 44), ("ST", 14), ("QZ", 3), ("NB", 3), ("TD", 1), ("RB", 1)] + [(k, 4) for k in OBS] + [(k, 1 if k[2] == "0" else 2.5) for k in PIST] + [(f"R{d}{n}", 1.2) for d in "WE" for n in "1234"] + [("CW", 1.2), ("CE", 1.2)],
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
            if k in plane.DIODES and cells.get((x, y - 1), "AIR") not in plane.STURDY:
                k = "ST"  # a repeater needs a block to stand on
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


def spec_case(spec):
    """A one-plane door spec as a plane case: (case, z of the plane, {OS cell: input name}).
    Raises ValueError with the reason where the spec is outside the machine's alphabet."""
    blocks = spec.build.blocks
    if spec.update_pass != "strict":
        raise ValueError(f"update_pass {spec.update_pass}: only strict placement is modelled")
    zs = collections.Counter(p[2] for p, b in blocks.items() if not any(i in b for i in INERT))
    z = zs.most_common(1)[0][0]
    by_name = {v.split("[")[0]: k for k, v in BLOCK.items()}
    cells, fixture, bad, ins = {}, {}, collections.Counter(), {}
    for (x, y, pz), b in blocks.items():
        name, _, props = b.split("{")[0].removeprefix("minecraft:").partition("[")
        pr = dict(kv.split("=") for kv in props.rstrip("]").split(",")) if props else {}
        if "{" in b:
            bad[name + " with block-entity data"] += 1
            continue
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
        if k == "NB":
            ins[(x + 1, y)] = {"harp": "iH", "basedrum": "iD", "bass": "iB"}.get(pr.get("instrument", "harp"))
            if ins[(x + 1, y)] is None:
                bad[b] += 1
    if bad:
        raise ValueError("outside the alphabet: " + ", ".join(f"{b} x{n}" for b, n in sorted(bad.items())))
    if any(p[1] < 1 for p in cells):
        raise ValueError("a plane cell at y=0: the machine keeps that row empty")
    if set(fixture) != {p for p, k in cells.items() if k == "OS"}:
        raise ValueError("every south-facing observer needs a fixture repeater behind it, and the reverse")
    w = max(p[0] for p in cells) + 2
    h = max(p[1] for p in cells) + 2
    return {"w": w, "h": h, "cells": cells, "ins": ins, "ticks": 0}, z, fixture


def compare_spec(spec, edges, ticks, machine=plane):
    """The machine against redsim on a door spec, its input switched before the ticks in
    `edges`. Returns compare()'s verdicts, and the number of cell-ticks that changed."""
    from simrig import SimRig
    case, z, fixture = spec_case(spec)
    rig = SimRig()
    rig.load(spec.build, probe=set(spec.named.values()), update=spec.update_pass)
    drive = spec.input_cells(spec.door["input"]) if spec.door else [p for cells in spec.inputs.values() for p in cells]
    w, h = case["w"], case["h"]
    design = {(x, y): {case["cells"].get((x, y), "AIR"): True} for x in range(w) for y in range(h)}
    for p, i in case["ins"].items():
        design[p][i] = True
    ring = [p for p in design if p[0] in (0, w - 1) or p[1] in (0, h - 1)]
    st = machine.initial(design)

    def world(p):
        q = rig._at((p[0] - 1, p[1], z))
        s = rig.sim.get(q)
        return canon(s, rig.sim.piston_data(q) if "moving_piston" in s else None)

    rep = {p: rig.sim.get(rig._at(q)) for p, q in fixture.items()}
    on, changes, was = False, 0, machine.frame(st)
    for t in range(1, ticks + 1):
        if t - 1 in edges:
            on = not on
            for p in drive:
                rig.drive(p, on)
        rig.sim.tick(1)
        now = {p: rig.sim.get(rig._at(q)) for p, q in fixture.items()}
        st, F = machine.step(st, {p: True for p in fixture if now[p] != rep[p]}, ring)
        rep = now
        raised = [(n, p) for n, p, lit in F if lit is True]
        if raised:
            return "refused", (t, raised), changes
        fr = machine.frame(st)
        for p in sorted(fr):
            want = world(p)
            if fr[p] != want:
                return "mismatch", (t, p, fr[p], want), changes
            changes += fr[p] != was[p]
        was = fr
    return "admitted", None, changes


def cells_of(fr):
    """A machine state from a frame of static blocks: {cell: bits}, or the kinds it cannot hold."""
    out, bad = {}, set()
    for p, t in fr.items():
        k = t[0]
        if k not in plane.KINDS or k == "MV":
            bad.add(k)
            continue
        c = {k: True}
        if k == "NB":
            c["on"], c[t[2]] = t[1], True
        elif k in ("TD", "OS") or k in OBS or k in plane.DIODES:
            c["on"] = t[1]
        elif k in PIST:
            c["ext"] = t[1]
        out[p] = {a: b for a, b in c.items() if b is not False}
    return out, bad


def compare_test(spec, test, margin=2):
    """The machine against redsim on one test of a spec whose blocks lie in one flat layer (over a
    floor): the test runs on SimRig as the harness runs it, and from its first command on the
    machine takes the same commands and every cell of the layer is compared on every tick.
    Returns (verdict, detail, ticks compared)."""
    from simrig import SimRig
    from redstone import spec as spec_module

    blocks = spec.build.blocks
    ys = collections.Counter(p[1] for p, b in blocks.items() if "smooth_stone" not in b)
    if not ys:
        return "refused", "no blocks", 0
    y0 = ys.most_common(1)[0][0]
    off = [p for p, b in blocks.items() if p[1] != y0 and not (p[1] == y0 - 1 and any(s in b for s in STONES))]
    if off:
        return "refused", f"blocks outside one flat layer over a floor: {sorted({blocks[p] for p in off})[:4]}", 0
    xs, zs = [p[0] for p in blocks], [p[2] for p in blocks]
    x0, z0 = min(xs) - margin, min(zs) - margin
    w, h = max(xs) - x0 + margin + 1, max(zs) - z0 + margin + 1
    P = [(x, z) for x in range(w) for z in range(h)]
    ring = [p for p in P if p[0] in (0, w - 1) or p[1] in (0, h - 1)]
    state = {"st": None, "pre": [], "verdict": None, "ticks": 0}

    class Mirror(SimRig):
        def world(self, p):
            return self._at((p[0] + x0, y0, p[1] + z0))

        def frame(self):
            out = {}
            for p in P:
                s = self.sim.get(self.world(p))
                out[p] = canon(s, self.sim.piston_data(self.world(p)) if "moving_piston" in s else None, FLAT)
            return out

        def start(self):
            if state["st"] is not None or state["verdict"]:
                return
            if self.sim.pending_ticks or self.sim.pending_events:
                state["verdict"] = ("refused", "the build is not at rest when the first command comes")
                return
            st, bad = cells_of(self.frame())
            if bad:
                state["verdict"] = ("refused", "outside the alphabet: " + ", ".join(sorted(bad)))
                return
            state["st"] = st

        def act(self, pos, block):
            self.start()
            if state["verdict"]:
                return
            name = block.removeprefix("minecraft:").split("[")[0]
            kind = NAME.get(name, "ST" if name in STONES else None)
            p, dy = (pos[0] - x0, pos[2] - z0), pos[1] - y0
            if kind not in ("AIR", "RB", "ST") or p not in state["st"] or dy not in (-1, 0, 1, 2) or (dy and kind == "ST"):
                state["verdict"] = ("refused", f"command not modelled: setblock {pos} {block}")
            elif dy == 0:
                now = ([a[2] for a in state["pre"] if a[:2] == ("set", p)] or [k for k in plane.KINDS if state["st"][p].get(k) is True])[-1]
                if now != kind:
                    state["pre"].append(("set", p, kind))
            elif dy == 1:
                # A block above: it powers the cell under it and, by quasi-connectivity, the four around that.
                state["pre"] += [("qc", q, kind == "RB") for q in [p] + [plane.nb(p, d) for d in range(4)] if q in state["st"]] + [("upd", p)]
            elif dy == -1:
                state["pre"] += [("qc", p, kind == "RB"), ("upd", p)]
            else:
                state["pre"].append(("qc", p, kind == "RB"))

        def drive(self, pos, on):
            self.act(pos, "redstone_block" if on else "air")
            super().drive(pos, on)

        def _command(self, command):
            t = command.split()
            if t[0] == "setblock" and self.base:
                self.act(tuple(int(v[1:] or 0) for v in t[1:4]), t[4])
            return super()._command(command)

        def step(self, n=1):
            for _ in range(n):
                self.sim.tick(1)
                if state["st"] is None or state["verdict"]:
                    continue
                st, F = plane.step(state["st"], {}, ring, pre=state["pre"], flat=True)
                state["pre"] = []
                raised = [(a, b) for a, b, lit in F if lit is True]
                if raised:
                    state["verdict"] = ("refused", raised)
                    continue
                fr, want = plane.frame(st), self.frame()
                bad = [p for p in P if fr[p] != want[p]]
                if bad:
                    state["verdict"] = ("mismatch", (state["ticks"] + 1, bad[0], fr[bad[0]], want[bad[0]]))
                    continue
                state["st"] = st
                state["ticks"] += 1

    rig = Mirror()
    try:
        spec_module._run(rig, spec, test, False, write_trace=False)
    except AssertionError as e:
        if not state["verdict"]:
            state["verdict"] = ("refused", f"the test fails on redsim: {str(e)[:80]}")
    except Exception as e:  # SimRig refuses what redsim does not port
        if not state["verdict"]:
            state["verdict"] = ("refused", f"{type(e).__name__}: {str(e)[:100]}")
    v = state["verdict"] or ("admitted", None)
    return v[0], v[1], state["ticks"]


LIVE = (("t_", ("d1",)), ("dc", ("d1",)), ("t0_", ("d0",)), ("e_", ("eX", "e1", "e2")), ("mk", ("MV",)), ("i", ("NB",)), ("g", ("d0", "d1")))


def meaningful(cell, bit):
    """Whether a state bit is read: a key only while its tick or event is pending, and so on."""
    for prefix, flags in LIVE:
        if bit.startswith(prefix) and (prefix != "i" or bit in ("iH", "iD", "iB")):
            return any(cell.get(f, False) for f in flags)
    return True


def symbolic_check(case, free, alternatives, slots=(6, 6, 6), machine=plane):
    """The machine with variables against itself with bools: `free` cells take one variable per kind
    (their own and `alternatives`), the circuit is evaluated at the case's own design, and every
    meaningful state bit and forbid of every tick must agree. Returns None or the first difference."""
    from . import circuit
    w, h = case["w"], case["h"]
    conc = {(x, y): {case["cells"].get((x, y), "AIR"): True} for x in range(w) for y in range(h)}
    ring = [p for p in conc if p[0] in (0, w - 1) or p[1] in (0, h - 1)]
    ext = ext_ticks(case)

    def run(design):
        st, out = machine.initial(design), []
        for t in range(1, case["ticks"] + 1):
            st, F = machine.step(st, {p: True for p in ext.get(t, [])}, ring, **({"slots": slots} if machine is plane else {}))
            out.append((st, F))
        return out

    circuit.use(circuit.Circuit())
    a = run(conc)
    c = circuit.use(circuit.Circuit())
    sym, assign = dict(conc), {}
    for p in free:
        own = case["cells"].get(p, "AIR")
        sym[p] = {k: c.var() for k in [own] + [k for k in alternatives if k != own]}
        assign.update({v: k == own for k, v in sym[p].items()})
    b = run(sym)
    val = c.evaluate(assign)

    def ev(x):
        return x if isinstance(x, bool) else (val[x] if x > 0 else not val[-x])

    for t, ((sa, fa), (sb, fb)) in enumerate(zip(a, b), 1):
        for p in sa:
            got = {k: ev(v) for k, v in sb[p].items()}
            for k in sorted(set(sa[p]) | set(got)):
                if sa[p].get(k, False) != got.get(k, False) and (meaningful(sa[p], k) or meaningful(got, k)):
                    return t, p, k, sa[p].get(k, False), got.get(k, False)
        fa_, fb_ = sorted((n, str(p)) for n, p, l in fa if l is True), sorted({(n, str(p)) for n, p, l in fb if ev(l)})
        if fa_ != fb_:
            return t, "forbids", fa_[:3], fb_[:3]
        if fa_:
            return None
    return None
