"""Door search in causal order on the simulator: cases for redsim/target/release/compose, and specs from its answers.

  python -m scripts.compose case SPEC OUT [--half N]      a door spec's mechanism cells as slots (refill, replay)
  python -m scripts.compose box W H --door x,y,w,h --reader x,y OUT [--open N --close N --half N]
      an empty W x H plane with the doorway's blocks and the input observer placed, every other cell a slot
  python -m scripts.compose spec PICTURE_OR_CASE "x,y,z=STATE;..." NAME > NAME.redstone.yaml
      the box case with an answer filled in, as a door spec (tools.plane_door's picture underneath)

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


def cmd_box(a):
    door = tuple(map(int, a.door.split(",")))
    reader = tuple(map(int, a.reader.split(",")))
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "door" / "box.redstone.yaml"
        path.parent.mkdir()
        path.write_text(spec_text(picture(a.w, a.h, door, reader)))
        spec = fileformat.load(path)
    y0 = 1
    fixed = set(spec.build.blocks)
    slots = [(x, y + y0, 1) for y in range(a.h) for x in range(a.w) if (x, y + y0, 1) not in fixed]
    case_mod.write_case(spec, Path(a.out), slots, PLANE, cycles=2, half=a.half)
    rx, ry = reader
    with open(a.out, "a") as f:
        f.write(f"goal door {a.open} {a.close}\nbox 0 {a.w - 1} {y0} {a.h - 1 + y0} 1 1\nvolatile {rx} {ry + y0} 2\n")
        f.write(f"# picture {a.w} {a.h} {a.door} {a.reader}\n")
    print(f"{a.out}: {len(slots)} slots")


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
    a = ap.parse_args()
    {"case": cmd_case, "box": cmd_box, "spec": cmd_spec}[a.cmd](a)


if __name__ == "__main__":
    main()
