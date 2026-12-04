"""A door-screen candidate as a library spec: the mechanism standing as a wall along x (the plane at
z = 1, each driver behind its cell at z = 0), every driver cell a named input, its open and close
commands as drive and wait steps in run order, the doorway checked air at the end of the open phase
and closed at the end of the close phase. The screen does not model wiring, so neither does the spec.

    python gpu/door_spec.py CAND_OR_FRONTIER.json NAME [--entry K] [--cycles N] > library/door/NAME.redstone.yaml
"""

import argparse
import json
import string
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import door  # noqa: E402
import g1  # noqa: E402

GLYPHS = {"stone": "K", "slime_block": "L", "honey_block": "Y"}


def spec(geo, d, name: str, cycles: int, description: str) -> str:
    w, h, m, phase = door.full(geo)[:4]
    faces, _ = g1.PLANES["wall_x"]
    r = door.score(geo, d)
    assert r["hit"], r
    cmds = door.commands(d, geo)
    drivers = sorted({c for _, c, _ in cmds} | {i for i in range(g1.CELLS) if d.cell[i] & 7 in (g1.K_PISTON, g1.K_STICKY) and d.cell[i] & g1.C_EXT})
    r0, c0, r1, c1 = r["r0"], r["c0"], r["r1"], r["c1"]
    letters = iter(string.ascii_lowercase)
    inp = {i: next(letters) for i in drivers}
    palette, glyph = {".": "air"}, {}
    spare = iter("ABCDEFGHIJMNOPQRSTUVWXZ0123456789")
    for i in range(g1.CELLS):
        v = d.cell[i]
        if not (r0 <= i // g1.N <= r1 and c0 <= i % g1.N <= c1) or v == g1.K_AIR:
            continue
        st = g1.state_of(v, faces)
        if st not in glyph:
            glyph[st] = GLYPHS.get(st) or next(spare)
            palette[glyph[st]] = st
    for i, a in inp.items():
        palette[a] = {"input": f"d{i // g1.N - r0}_{i % g1.N - c0}"}
    rows = list(range(r1, r0 - 1, -1))  # layers keyed by y; a layer's rows run z north to south

    def cell(i, z):
        if z == 0:
            return inp.get(i, ".")
        v = d.cell[i]
        return "." if v == g1.K_AIR else glyph[g1.state_of(v, faces)]
    layers = {r - r0: "\n".join("".join(cell(r * g1.N + c, z) for c in range(c0, c1 + 1)) for z in (0, 1)) for r in rows}
    door_cells = [(i % g1.N - c0, i // g1.N - r0) for i in range(g1.CELLS) if door.doorway(geo, i)]
    shut = {(i % g1.N - c0, i // g1.N - r0): g1.state_of(d.cell[i], faces).split("[")[0] for i in range(g1.CELLS) if door.doorway(geo, i)}

    def phase_steps(ph):
        out, now = [], ph * phase
        for t, c, on in cmds:
            if t // phase != ph:
                continue
            if t > now:
                out.append({"wait": t - now})
                now = t
            out.append({"drive": {f"d{c // g1.N - r0}_{c % g1.N - c0}": on}})
        out.append({"wait": (ph + 1) * phase - now})
        want = {k: "air" for k in shut} if ph == 0 else shut
        out += [{"check": f"if block ~{x} ~{y} ~1 {want[(x, y)]}"} for x, y in door_cells]
        return out
    initial = {f"d{i // g1.N - r0}_{i % g1.N - c0}": 1 for i in drivers if d.cell[i] & 7 in (g1.K_PISTON, g1.K_STICKY) and d.cell[i] & g1.C_EXT}
    steps = phase_steps(0) + phase_steps(1)
    doc = {"name": name, "description": description, "traits": ["piston_based"], "update_pass": "strict", "palette": palette,
           "layers": layers, "tests": [{"name": "cycles", "initial": initial, "settle": 4,
                                         "steps": [{"repeat": {"times": cycles, "steps": steps}}] if cycles > 1 else steps}]}
    return doc


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("name")
    ap.add_argument("--entry", type=int, default=0)
    ap.add_argument("--cycles", type=int, default=2)
    ap.add_argument("--description", default="")
    a = ap.parse_args(argv)
    j = json.loads(Path(a.src).read_text())
    if "frontier" in j:
        j = j["frontier"][a.entry]["cand"]
    geo, d = door.from_json(j)
    sys.path.insert(1, str(HERE.parent))
    import yaml
    from redstone import fileformat
    doc = fileformat._flow_lists(spec(geo, d, a.name, a.cycles, a.description))
    print(yaml.dump(doc, Dumper=fileformat._Dumper, sort_keys=False, width=1000), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
