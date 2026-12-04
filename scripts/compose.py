"""Door search in causal order on the simulator: cases for redsim/target/release/compose, and specs from its answers.

  python -m scripts.compose case SPEC OUT [--half N] [--3d]   a door spec's mechanism cells (in the doorway's plane) as slots
  python -m scripts.compose case SPEC OUT --cut {x,y,z}{-,+} [--near N]
      the design one cell smaller on that side (the removed face's blocks gone), every cell within N layers of
      the cut free; door blocks, doorway, input and fixtures stay; the alphabet adds the spec's own states
  python -m scripts.compose box W H --door x,y,w,h --reader x,y OUT [--open N --close N --half N]
      an empty W x H plane with the doorway's blocks and the input observer placed, every other cell a slot
  python -m scripts.compose apply SPEC "x,y,z=STATE;..." NAME [--cut C] > NAME.redstone.yaml
      a spec's answer (its `eval` field) written into the spec itself, less the face a --cut case removed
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


def cut_face(spec, cut, plane_z=None):
    """The design's occupied cells, and the axis, coordinate and cells of its outermost layer on side `cut`.

    With `plane_z` the layer is the plane's (z = plane_z) only: the hallway's walls beside it stay."""
    (inp,) = spec.inputs.values()
    occupied = [p for p, s in spec.build.blocks.items()
                if p != inp and p not in spec.fixtures and block_id(s) != "minecraft:air"]
    inside = [p for p in occupied if plane_z is None or p[2] == plane_z]
    axis = "xyz".index(cut[0])
    face = (min if cut[1] == "-" else max)(p[axis] for p in inside)
    return occupied, axis, face, {p for p in inside if p[axis] == face}


def cmd_apply(a):
    spec = case_mod.load_spec(a.spec)
    blocks = dict(spec.build.blocks)
    for p in cut_face(spec, a.cut, None if getattr(a, "whole", False) else spec.door["doorway"]["origin"][2])[3] if a.cut else ():
        del blocks[p]
    for item in filter(None, a.answer.split(";")):
        pos, state = item.split("=", 1)
        p = tuple(map(int, pos.split(",")))
        if state.removeprefix("minecraft:") == "air":
            blocks.pop(p, None)
        else:
            blocks[p] = state if ":" in state.split("[")[0] else f"minecraft:{state}"
    spec.build.blocks.clear()
    spec.build.blocks.update(blocks)
    spec.name = a.name
    sys.stdout.write(fileformat.dump(spec))


def cmd_case(a):
    spec = case_mod.load_spec(a.spec)
    (inp,) = spec.inputs.values()
    doorway = set(case_mod.doorway_cells(spec))
    door = {block_id(s) for p, s in spec.build.blocks.items() if p in doorway}
    door |= {block_id(b if ":" in b else f"minecraft:{b}") for b in spec.door.get("blocks", [])}
    mech = {p: s for p, s in spec.build.blocks.items()
            if p != inp and p not in spec.fixtures and block_id(s) not in door | {"minecraft:air"}}
    alphabet = ALPHABET
    if a.whole or a.cut:
        alphabet = ALPHABET + sorted({s.removeprefix('minecraft:') for s in mech.values()} - set(ALPHABET))
    else:
        z = spec.door["doorway"]["origin"][2]
        mech = {p: s for p, s in mech.items() if p[2] == z}
    drop = set()
    if a.cut:
        # The design's box one cell smaller on one side: what stood in the removed face is gone (air
        # there for good), and every cell within `near` layers of the cut is free, air cells included.
        plane_z = None if a.whole else spec.door["doorway"]["origin"][2]
        occupied, axis, face, drop = cut_face(spec, a.cut, plane_z)
        inward = 1 if a.cut[1] == "-" else -1
        if drop & {p for p, s in spec.build.blocks.items() if block_id(s) in door - {"minecraft:air"}} or drop & doorway:
            raise SystemExit(f"the {a.cut} face holds door blocks or doorway cells")
        # In the plane, the box is the plane's own extent: hallway walls below or beside it do not widen it.
        inside = [p for p in occupied if plane_z is None or p[2] == plane_z]
        lo = [min(p[i] for p in (inside if i < 2 else occupied)) for i in range(3)]
        hi = [max(p[i] for p in (inside if i < 2 else occupied)) for i in range(3)]
        layers = {face + inward * d for d in range(1, a.near + 1)}
        fixed = doorway | set(spec.fixtures) | {inp} | {p for p, s in spec.build.blocks.items() if block_id(s) in door - {"minecraft:air"}}
        box = [(x, y, z) for x in range(lo[0], hi[0] + 1) for y in range(lo[1], hi[1] + 1) for z in range(lo[2], hi[2] + 1)]
        off_plane = {p for p in box if plane_z is not None and p[2] != plane_z}
        slots = sorted(p for p in box if p[axis] in layers and p not in fixed | off_plane)
        # Nothing may stand in the removed face or outside the door's box on any tick.
        # Below y 0 is the floor, never air, so the shell stops at the surface.
        shell = {(x, y, z) for x in range(lo[0] - 1, hi[0] + 2) for y in range(max(lo[1] - 1, 0), hi[1] + 2)
                 for z in range(lo[2] - 1, hi[2] + 2)} - set(box)
        face_layer = {p for p in box if p[axis] == face}
        forbid = sorted((face_layer | shell | off_plane) - set(spec.fixtures) - {inp} - (set(occupied) - drop))
    else:
        slots = sorted(mech)
        forbid = []
    case_mod.write_case(spec, Path(a.out), slots, alphabet, half=a.half, drop=drop)
    with open(a.out, "a") as f:
        f.writelines(f"forbid {x} {y} {z}\n" for x, y, z in forbid)
    print(f"{a.out}: {len(slots)} slots, {len(drop)} blocks removed, alphabet {len(alphabet)}")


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
    c.add_argument("--3d", dest="whole", action="store_true",
                   help="every mechanism cell is free, not only the doorway's plane; the alphabet adds the spec's states")
    c.add_argument("--cut", choices=[f"{x}{s}" for x in "xyz" for s in "-+"],
                   help="remove the design's outermost layer on this side and free the cells near it")
    c.add_argument("--near", type=int, default=2, help="with --cut: how many layers next to the cut are free")
    b = sub.add_parser("box")
    b.add_argument("w", type=int)
    b.add_argument("h", type=int)
    b.add_argument("--door", required=True)
    b.add_argument("--reader", required=True)
    b.add_argument("out")
    b.add_argument("--open", type=int, default=20)
    b.add_argument("--close", type=int, default=20)
    b.add_argument("--half", type=int, default=30)
    ap_ = sub.add_parser("apply")
    ap_.add_argument("spec")
    ap_.add_argument("answer")
    ap_.add_argument("name")
    ap_.add_argument("--cut", choices=[f"{x}{s}" for x in "xyz" for s in "-+"])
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
    {"case": cmd_case, "apply": cmd_apply, "box": cmd_box, "spec": cmd_spec, "sweep": cmd_sweep}[a.cmd](a)


if __name__ == "__main__":
    main()
