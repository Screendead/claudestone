"""Writes a copy of a library spec turned about y and moved, with its tests rewritten to match, so the
same tick-by-tick checks prove the build in every orientation and at other places in a chunk:

    python -m tools.turned_spec SPEC OUTDIR [--turns Q] [--shift X,Y,Z] [--folder F] [--reload]
    REDSTONE_SPEC_PATH=OUTDIR python -m scripts.try SPEC_t<Q>...

Q quarter turns clockwise seen from above (redstone.rotate). The copy's lowest corner lands on SHIFT,
so a shift moves the build within its plot (a build at the plot origin sits 2 blocks into a chunk).
It is written to OUTDIR/F/ (default: the spec's own folder), which sets its plot. Positions in
`check`/`run` commands (`block`, `blocks`, `loaded`) are turned; block states in them are turned
only in the properties they name, so a partial state such as repeater[powered=false] stays partial.

--reload adds a test `chunk reload`: the first test's repeated cycle (its steps up to the second input
step, then the rest) twice, with the chunks unloaded and loaded again before each input step after
the first. It removes every forced chunk (`forceload remove all`), so run it on a satellite only:
`unless loaded` also holds for a chunk still loaded as a border chunk beside a forced one. The reload
is proved by the steps after it, which fail on a chunk not loaded again.
"""
import argparse
import copy
import dataclasses
import re
from pathlib import Path

from redstone import fileformat, library
from redstone.build import Build
from redstone.rotate import HORIZONTAL, parse_state, rotate_pos, rotate_state, format_state, turn

TRIPLE = r"(~-?\d+) (~-?\d+) (~-?\d+)"


class Frame:
    def __init__(self, q, cells, shift):
        self.q = q
        moved = [rotate_pos(p, q) for p in cells]
        lo = [min(p[i] for p in moved) for i in range(3)]
        self.off = tuple(shift[i] - (lo[i] if i != 1 else 0) for i in range(3))

    def pos(self, p):
        r = rotate_pos(p, self.q)
        return tuple(r[i] + self.off[i] for i in range(3))

    def state(self, s):
        return rotate_state(s, self.q)

    def partial(self, s):
        """A check's state, turned in the properties it names only."""
        block, props, nbt = parse_state(s if ":" in s.split("[")[0] else "minecraft:" + s)
        if not props or not self.q:
            return s
        full = parse_state(rotate_state(format_state(block, props, nbt), self.q))[1]
        named = {turn(k, self.q) if k in HORIZONTAL else k for k in props}
        out = format_state(block, {k: v for k, v in full.items() if k in named}
                           | {k: props[k] for k in named if k not in full}, nbt)
        return out if ":" in s.split("[")[0] else out.removeprefix("minecraft:")


def rel(p):
    return " ".join(f"~{v}" for v in p)


def turn_command(fr, cmd):
    """`block P S`, `blocks A B D mode` and `loaded P` in an execute chain or a run command."""
    def num(t):
        return tuple(int(v[1:]) for v in t)

    def one(m):
        return rel(fr.pos(num(m.groups())))

    def block(m):
        return f"block {rel(fr.pos(num(m.groups()[:3])))} {fr.partial(m.group(4))}"

    def blocks(m):
        g = m.groups()
        a, b, d = num(g[0:3]), num(g[3:6]), num(g[6:9])
        lo = tuple(map(min, a, b))
        hi = tuple(map(max, a, b))
        src = [fr.pos(lo), fr.pos(hi)]
        dst = [fr.pos(d), fr.pos(tuple(d[i] + hi[i] - lo[i] for i in range(3)))]
        return f"blocks {rel(map(min, *src))} {rel(map(max, *src))} {rel(map(min, *dst))}"

    cmd = re.sub(rf"\bblocks {TRIPLE} {TRIPLE} {TRIPLE}", blocks, cmd)
    cmd = re.sub(rf"\bblock {TRIPLE} (\S+)", block, cmd)
    cmd = re.sub(rf"\bloaded {TRIPLE}", lambda m: "loaded " + one(m), cmd)
    if re.search(r"~-?\d+ ~-?\d+ ~-?\d+", re.sub(rf"\b(block|blocks|loaded) ({TRIPLE} ?)+", "", cmd)):
        raise SystemExit(f"a position this tool does not turn: {cmd}")
    return cmd


def turn_steps(fr, steps):
    out = []
    for st in steps:
        st = copy.deepcopy(st)
        if "repeat" in st:
            st["repeat"]["steps"] = turn_steps(fr, st["repeat"]["steps"])
        for key in ("check", "run", "log"):
            if key in st:
                st[key] = turn_command(fr, st[key])
        out.append(st)
    return out


def reload_steps(probe, box):
    (x0, z0), (x1, z1) = box
    return [{"run": "forceload remove all"}, {"wait": 100}, {"check": f"unless loaded {rel(probe)}"},
            {"run": f"forceload add ~{x0 - 16} ~{z0 - 16} ~{x1 + 16} ~{z1 + 16}"},
            {"wait": 100}]


def reload_test(spec):
    """The first test's cycle, twice, with an unload and reload before each later input step."""
    first = spec.tests[0]
    body = first["steps"][0]["repeat"]["steps"] if "repeat" in first["steps"][0] else first["steps"]
    inputs = [i for i, st in enumerate(body) if "use" in st or "drive" in st]
    if len(inputs) != 2 or inputs[0] != 0:
        raise SystemExit("--reload needs a cycle of exactly two input steps, the first at its start")
    out_half, in_half = body[:inputs[1]], body[inputs[1]:]
    cells = list(spec.build.blocks)
    xs, zs = [p[0] for p in cells], [p[2] for p in cells]
    box = ((min(xs), min(zs)), (max(xs), max(zs)))
    probe = next(iter(spec.inputs.values()), None) or next(iter(spec.named.values()))
    reload = reload_steps(probe, box)
    steps = out_half + reload + in_half + reload + out_half + reload + in_half
    return {"name": "chunk reload", "settle": first.get("settle", 20), "steps": copy.deepcopy(steps)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("outdir")
    ap.add_argument("--turns", type=int, default=0)
    ap.add_argument("--shift", default="0,0,0")
    ap.add_argument("--folder")
    ap.add_argument("--name")
    ap.add_argument("--reload", action="store_true")
    a = ap.parse_args(argv)
    base = fileformat.load(library.path_of(a.spec))
    shift = tuple(int(v) for v in a.shift.split(","))
    cells = list(base.build.blocks) + list(base.inputs.values()) + list(base.named.values())
    fr = Frame(a.turns % 4, cells, shift)
    name = a.name or f"{base.name}_t{a.turns % 4}" + ("" if shift == (0, 0, 0) else "_s" + "_".join(map(str, shift)))
    tests = [dict(t, steps=turn_steps(fr, t["steps"])) if "steps" in t else t for t in base.tests]
    spec = dataclasses.replace(
        base, name=name, path=None, door=None,
        build=Build({fr.pos(p): fr.state(s) for p, s in base.build.blocks.items()}),
        inputs={n: fr.pos(p) for n, p in base.inputs.items()},
        outputs={n: fr.pos(p) for n, p in base.outputs.items()},
        named={n: fr.pos(p) for n, p in base.named.items()},
        extra_inputs={n: [fr.pos(p) for p in ps] for n, ps in base.extra_inputs.items()},
        fixtures={fr.pos(p) for p in base.fixtures}, reserved={fr.pos(p) for p in base.reserved},
        description=f"{base.name} turned {a.turns % 4} quarter turns, lowest corner at {a.shift}",
        tests=tests)
    if a.reload:
        spec.tests = spec.tests + [reload_test(spec)]
    folder = Path(a.outdir) / (a.folder or base.path.parent.name)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{name}.redstone.yaml"
    out.write_text(fileformat.dump(spec))
    print(out)


if __name__ == "__main__":
    main()
