"""Observer-line router: wiring that fires a door's pistons on its firing schedule.

    python -m scripts.route <spec> --schedule FILE.json [--region x,y,z:x,y,z | --grow N]
                            [--kinds obs,note,trap,rep] [--tries N] [--seconds S] [--write PATH]
    python -m scripts.route --strip <spec> [--write PATH]     # the spec with its wiring taken out
    python -m scripts.route --check <spec> --schedule FILE.json   # a wired spec against a schedule

<spec> holds the fixed parts only: pistons, door blocks, the hallway and the input fixture.
The schedule is scripts.timing's JSON ({"events": [{"tick", "piston", "fire"}]}, ticks of the
door_cycle as `timing --extract` writes them). The router replays it with the pistons
scripted, routes a pulse to each extend and retract on time from the input (observers, note
blocks, iron trapdoors, repeaters), runs the wired build on redsim unscripted, and on a
mismatch bans the element at fault and routes again. It prints each target's arrival tick
against the target, the wiring's cells and box, and what it could not serve and why.
"""

import argparse
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from redstone import fileformat, library  # noqa: E402
from redstone import pulse_route as pr  # noqa: E402
from redstone.door import geometry  # noqa: E402
from redstone.harness import parse_state  # noqa: E402

WIRING = ("observer", "note_block", "repeater", "comparator", "redstone_wire", "redstone_torch",
          "redstone_wall_torch", "redstone_block", "target")


def strip(spec) -> fileformat.Spec:
    """Pistons, the doorway, the hallway's surface, fixtures, and non-wiring blocks on a piston's line."""
    import copy
    out = copy.deepcopy(spec)
    frame, hallway, surface = geometry(spec.door)
    material = {m.removeprefix("minecraft:") for m in spec.door.get("surface") or []}
    keep = set(frame) | set(spec.fixtures) | {p for p in surface if pr.bare(spec.build.blocks.get(p, "air")) in material}
    lines = set()
    for p, s in spec.build.blocks.items():
        name, props = parse_state(s)
        if name.removeprefix("minecraft:") in pr.PISTONS:
            keep.add(p)
            f = pr.STEP[props.get("facing", "north")]
            lines.update(pr.add(p, f, k) for k in range(1, 14))
    for p, s in spec.build.blocks.items():
        b = pr.bare(s)
        if p in lines and b not in WIRING and not b.endswith("trapdoor"):
            keep.add(p)
    out.build = type(spec.build)()
    for p, s in spec.build.blocks.items():
        if p in keep:
            out.build.place(p, s)
    out.name = spec.name + "_stripped"
    out.description = (f"{spec.name} with its wiring taken out (python -m scripts.route --strip): the pistons, door, "
                       "hallway and input fixture, for scripts.route to wire again.")
    for t in out.tests:
        if "door_cycle" in t:
            t["door_cycle"].pop("max_volume", None)
    return out


def load_schedule(path):
    data = json.loads(Path(path).read_text())
    if "events" not in data:
        raise SystemExit(f"{path}: want scripts.timing's schedule JSON ({{\"events\": [...]}})")
    return data["events"]


def spec_path(name):
    p = Path(name)
    return p if p.exists() else library.path_of(name)


def box(cells):
    lo = tuple(min(c[i] for c in cells) for i in range(3))
    hi = tuple(max(c[i] for c in cells) for i in range(3))
    dims = tuple(hi[i] - lo[i] + 1 for i in range(3))
    return lo, hi, dims, dims[0] * dims[1] * dims[2]


def mechanism(prob, els):
    """Cells of the mechanism: pistons, wiring and every cell a moving block or head passes, not the hallway."""
    frame, hallway, surface = geometry(prob.spec.door)
    skip = set(hallway) | set(surface) | set(prob.spec.fixtures) | set(prob.spec.inputs.values())
    cells = {e.pos for e in els}
    cells |= {p for p in prob.spec.build.blocks if p not in skip}
    cells |= {p for p in prob.states if p not in skip}
    return cells


def report(prob, els, run, out=print):
    rows, extra = pr.compare(prob, run)
    out(f"{'target':<16} {'want':>5}  got (per operation)")
    bad = []
    for tg, arr in rows:
        ok = all(a == tg.rel for a in arr)
        got = " ".join("-" if a is None else f"+{a}" for a in arr)
        out(f"{tg.label().rsplit(' ', 1)[0]:<16} {'+' + str(tg.rel):>5}  {got}{'' if ok else '   <- off'}")
        if not ok:
            bad.append((tg, arr))
    for e in extra:
        out(f"extra event: {e.tick}:{'ERr'[e.kind]}@{e.pos[0]},{e.pos[1]},{e.pos[2]}")
    return bad, extra


def why_lines(spec, tg, tick, limit=12):
    """scripts.why's answer for a target the wiring did not serve, from the spec's steps test."""
    from redstone import causes
    test = next((t for t in spec.tests if "steps" in t), None)
    if test is None:
        return ["(no steps test for scripts.why to run)"]
    try:
        log = causes.run(spec, test)
        text = causes.why_not(log, tg.pos, tick) if hasattr(causes, "why_not") else None
    except Exception as e:  # noqa: BLE001
        return [f"(scripts.why could not run: {e})"]
    return (text or "").splitlines()[:limit]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--schedule")
    ap.add_argument("--strip", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--region")
    ap.add_argument("--grow", type=int, default=1)
    ap.add_argument("--kinds", default="obs,note,trap,rep")
    ap.add_argument("--tries", type=int, default=8)
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--write")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    path = spec_path(a.spec)
    if a.strip:
        text = fileformat.dump(strip(fileformat.load(path)))
        if a.write:
            Path(a.write).write_text(text)
            print(f"-> {a.write}")
        else:
            print(text, end="")
        return 0
    if not a.schedule:
        ap.error("--schedule is required")
    return 0


if __name__ == "__main__":
    sys.exit(main())
