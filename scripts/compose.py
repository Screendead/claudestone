"""Door search in causal order on the simulator: cases for redsim/target/release/compose, and specs from its answers.

  python -m scripts.compose case SPEC OUT [--half N]      a door spec's mechanism cells as slots (refill, replay)
  python -m scripts.compose box W H --door x,y,w,h --reader x,y OUT [--open N --close N --half N]
      an empty W x H plane with the doorway's blocks and the input observer placed, every other cell a slot
  python -m scripts.compose spec CASE "x,y,z=STATE;..." NAME > NAME.redstone.yaml
      the box case with an answer filled in, as a door spec (tools.plane_door's picture underneath)
  python -m scripts.compose sweep DIR --areas LO HI [--door WxH] [--nodes N] [--seconds S]
      every box of those areas, doorway place and input place (mirror images once), as cases in DIR with a
      run.sh for scripts.remote_run: one single-threaded search a CPU, one line a case

docs/research/door_compose.md says what the searcher does.
"""
import argparse
import io
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from redstone import fileformat
from redstone.build import block_id
from scripts.probe import case as case_mod
from scripts.probe.__main__ import ALPHABET
from tools import plane_door

# What a one-thick wall can hold and plane_door can draw, less the door's block and the input observer.
PLANE = [s for g, s in plane_door.GLYPHS.items() if g not in "QI"]


def cmd_case(a):
    spec = case_mod.load_spec(a.spec)
    door = {block_id(s) for p, s in spec.build.blocks.items() if p in set(case_mod.doorway_cells(spec))}
    (inp,) = spec.inputs.values()
    z = spec.door["doorway"]["origin"][2]
    slots = sorted(p for p, s in spec.build.blocks.items()
                   if p != inp and p not in spec.fixtures and p[2] == z and block_id(s) not in door | {"minecraft:air"})
    case_mod.write_case(spec, Path(a.out), slots, ALPHABET, half=a.half)
    print(f"{a.out}: {len(slots)} slots")


def picture(w, h, door, reader, cells=None, name="door", open_=20, close=20):
    dx, dy, dw, dh = door
    rows = [["."] * w for _ in range(h)]
    for y in range(dy, dy + dh):
        for x in range(dx, dx + dw):
            rows[y][x] = "Q"
    rows[reader[1]][reader[0]] = "I"
    glyph = {s: g for g, s in plane_door.GLYPHS.items()}
    for (x, y), state in (cells or {}).items():
        rows[y][x] = glyph[state]
    head = [f"name: {name}", "description: A one-plane door placed by the causal search (python -m scripts.compose).",
            f"doorway: {dx},{dy},{dw},{dh}", f"input: {reader[0]},{reader[1]}", "waits: 60,60",
            f"max_open: {open_}", f"max_close: {close}", f"max_volume: {w * h}"]
    return "\n".join(head) + "\n\n" + "\n".join("".join(r) for r in rows[::-1]) + "\n"


def spec_text(pic):
    with tempfile.NamedTemporaryFile("w", suffix=".txt") as f:
        f.write(pic)
        f.flush()
        out = io.StringIO()
        with redirect_stdout(out):
            plane_door.main(f.name)
    return out.getvalue()


def box_case(out, w, h, door, reader, open_, close, half):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "door" / "box.redstone.yaml"
        path.parent.mkdir()
        path.write_text(spec_text(picture(w, h, door, reader)))
        spec = fileformat.load(path)
    y0 = 1
    fixed = set(spec.build.blocks)
    slots = [(x, y + y0, 1) for y in range(h) for x in range(w) if (x, y + y0, 1) not in fixed]
    case_mod.write_case(spec, Path(out), slots, PLANE, cycles=2, half=half)
    with open(out, "a") as f:
        f.write(f"goal door {open_} {close}\nbox 0 {w - 1} {y0} {h - 1 + y0} 1 1\nvolatile {reader[0]} {reader[1] + y0} 2\n")
        f.write(f"# picture {w} {h} {','.join(map(str, door))} {reader[0]},{reader[1]}\n")
    return len(slots)


def cmd_box(a):
    n = box_case(a.out, a.w, a.h, tuple(map(int, a.door.split(","))), tuple(map(int, a.reader.split(","))), a.open, a.close, a.half)
    print(f"{a.out}: {n} slots")


def cmd_sweep(a):
    out = Path(a.dir)
    out.mkdir(parents=True, exist_ok=True)
    dw, dh = map(int, a.door.split("x"))
    names = []
    for area in range(a.areas[0], a.areas[1] + 1):
        for w in range(dw, area + 1):
            h, rest = divmod(area, w)
            if rest or h < dh:
                continue
            for dx in range(w - dw + 1):
                for dy in range(h - dh + 1):
                    # The hallway's walls stand on the ring round the doorway: the input's repeater may not stand in or on one.
                    ring = ({(x, y) for x in range(dx, dx + dw) for y in (dy - 1, dy + dh)}
                            | {(x, y) for x in (dx - 1, dx + dw) for y in range(dy, dy + dh)})
                    door = {(x, y) for x in range(dx, dx + dw) for y in range(dy, dy + dh)}
                    for rx in range(w):
                        for ry in range(h):
                            if (rx, ry) in ring | door or (rx, ry - 1) in ring:
                                continue
                            if (w - dw - dx, w - 1 - rx) < (dx, rx):
                                continue
                            name = f"a{area:02d}_{w}x{h}_d{dx}.{dy}_r{rx}.{ry}"
                            box_case(out / f"{name}.case", w, h, (dx, dy, dw, dh), (rx, ry), a.open, a.close, a.half)
                            names.append(name)
    (out / "cases.txt").write_text("\n".join(names) + "\n")
    (out / "run.sh").write_text(
        "#!/bin/sh\n# One search a CPU; a line a case. $1: CPUs.\ncd \"$(dirname \"$0\")\"\nchmod +x compose\n"
        f"xargs -P ${{1:-6}} -I@ sh -c 'echo \"@ $(timeout {a.seconds} ./compose @.case --free --plan --threads 1 --nodes {a.nodes} --quiet 2>/dev/null || echo timeout)\"' < cases.txt\n")
    print(f"{out}: {len(names)} cases")


def cmd_spec(a):
    w, h, door, reader = next(l.split()[2:] for l in open(a.case) if l.startswith("# picture"))
    cells = {}
    for part in filter(None, a.answer.split(";")):
        pos, state = part.split("=", 1)
        x, y, _ = map(int, pos.split(","))
        cells[(x, y - 1)] = state
    kw = {k: int(l.split()[i]) for l in open(a.case) if l.startswith("goal door") for k, i in (("open_", 2), ("close", 3))}
    sys.stdout.write(spec_text(picture(int(w), int(h), tuple(map(int, door.split(","))), tuple(map(int, reader.split(","))),
                                       cells, a.name, **kw)))


def main():
    ap = argparse.ArgumentParser(prog="python -m scripts.compose")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("case")
    c.add_argument("spec")
    c.add_argument("out")
    c.add_argument("--half", type=int, default=40)
    b = sub.add_parser("box")
    b.add_argument("w", type=int)
    b.add_argument("h", type=int)
    b.add_argument("--door", required=True)
    b.add_argument("--reader", required=True)
    b.add_argument("out")
    b.add_argument("--open", type=int, default=20)
    b.add_argument("--close", type=int, default=20)
    b.add_argument("--half", type=int, default=30)
    s = sub.add_parser("spec")
    s.add_argument("case")
    s.add_argument("answer")
    s.add_argument("name")
    w = sub.add_parser("sweep")
    w.add_argument("dir")
    w.add_argument("--areas", type=int, nargs=2, required=True)
    w.add_argument("--door", default="2x2")
    w.add_argument("--open", type=int, default=20)
    w.add_argument("--close", type=int, default=20)
    w.add_argument("--half", type=int, default=30)
    w.add_argument("--nodes", type=int, default=25)
    w.add_argument("--seconds", type=int, default=300)
    a = ap.parse_args()
    {"case": cmd_case, "box": cmd_box, "spec": cmd_spec, "sweep": cmd_sweep}[a.cmd](a)


if __name__ == "__main__":
    main()
