"""Observer-line router: wiring that fires a door's pistons on its firing schedule.

    python -m scripts.route <spec> --schedule FILE.json [--grow N | --region x,y,z:x,y,z]
                            [--kinds obs,note,trap,rep] [--seconds S] [--jobs N] [--seeded]
                            [--against SPEC] [--write [PATH]]
    python -m scripts.route --strip <spec> [--write PATH]          # the spec with its wiring taken out
    python -m scripts.route --check <spec> --schedule FILE.json    # a wired spec against a schedule

<spec> is a door spec holding the fixed parts: pistons, door blocks, the hallway and the input
fixture (`--strip` makes one from a wired door). With `--seeded`, wiring already in it is kept
and the router adds the rest. The schedule is scripts.timing's JSON ({"events": [{"tick",
"piston", "fire"}]}, door_cycle ticks, as `timing --extract` writes them), scripts.pulses --json
(its trains start --lead ticks after each input edge), or pulses relative to each input edge
({"pulses": [{"piston": [x, y, z], "at": [6, 18], "length": 2}]}). The router
replays it with the pistons scripted, routes a pulse to every extend and retract on time from
the input (observers, note blocks, iron trapdoors, repeaters), runs the wired build on redsim
unscripted, bans what redsim shows at fault and routes again, with restarts until --seconds,
one seed per job. It prints each target's arrival tick against the target, the wiring's cells
and box, the plane as a picture, and for anything it could not serve, scripts.why's answer.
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

GLYPH = {(0, -1, 0): "v", (0, 1, 0): "^", (1, 0, 0): ">", (-1, 0, 0): "<", (0, 0, 1): "I", (0, 0, -1): "O"}
KIND_GLYPH = {"note": "N", "trap": "D", "stone": "K"}


def strip(spec) -> fileformat.Spec:
    out, _ = pr.strip(spec)
    out.name = spec.name + "_stripped"
    out.description = (f"{spec.name} with its wiring taken out (python -m scripts.route --strip): the pistons, door, "
                       "hallway and input fixture, for scripts.route to wire again.")
    for t in out.tests:
        if "door_cycle" in t:
            t["door_cycle"].pop("max_volume", None)
    return out


def spec_path(name):
    p = Path(name)
    return p if p.exists() else library.path_of(name)


def box(cells):
    lo = tuple(min(c[i] for c in cells) for i in range(3))
    hi = tuple(max(c[i] for c in cells) for i in range(3))
    dims = tuple(hi[i] - lo[i] + 1 for i in range(3))
    return lo, hi, dims, dims[0] * dims[1] * dims[2]


def mechanism(prob, els):
    """Pistons, wiring and every cell a moving block or head passes, leaving out the hallway,
    its walls and the input fixture."""
    frame, hallway, surface = geometry(prob.spec.door)
    skip = set(hallway) | set(surface) | set(prob.spec.fixtures) | set(prob.spec.inputs.values())
    cells = {e.pos for e in els}
    cells |= {p for p in prob.spec.build.blocks if p not in skip}
    cells |= {p for p, row in prob.states.items() if p not in skip and any(pr.bare(s) != "air" for s in row)}
    return cells


def size_line(prob, els) -> str:
    lo, hi, dims, vol = box(mechanism(prob, els))
    kinds = {}
    for e in els:
        kinds[e.kind] = kinds.get(e.kind, 0) + 1
    parts = ", ".join(f"{n} {k}" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1]))
    return (f"wiring: {len(els)} cells ({parts}); mechanism box {dims[0]}x{dims[1]}x{dims[2]} = {vol} "
            f"(x {lo[0]}..{hi[0]}, y {lo[1]}..{hi[1]}, z {lo[2]}..{hi[2]})")


def picture(prob, els) -> list[str]:
    """The build's one plane, top row first, if pistons and wiring share one z."""
    at = {e.pos: e for e in els}
    zs = {p[2] for p in at} | {p[2] for p, s in prob.spec.build.blocks.items() if pr.bare(s) in pr.PISTONS}
    if len(zs) != 1:
        return []
    z = zs.pop()
    cells = [p for p in list(at) + list(prob.spec.build.blocks) if p[2] == z]
    xs = range(min(p[0] for p in cells), max(p[0] for p in cells) + 1)
    out = []
    for y in range(max(p[1] for p in cells), min(p[1] for p in cells) - 1, -1):
        row = ""
        for x in xs:
            e = at.get((x, y, z))
            s = prob.spec.build.blocks.get((x, y, z))
            if e is not None:
                row += GLYPH[e.face] if e.kind == "obs" else ("R" if e.kind == "rep" else KIND_GLYPH[e.kind])
            elif s is None:
                row += "."
            else:
                b, props = pr.parse_state(s)
                b = b.removeprefix("minecraft:")
                row += ({"up": "U", "down": "T", "east": "E", "west": "X", "north": "n", "south": "s"}[props.get("facing", "north")]
                        if b in pr.PISTONS else "W" if b == "white_concrete" else "Q" if b in ("smooth_quartz", "quartz_block")
                        else "#")
        out.append(f"  y{y:<3}{row}")
    out.append(f"  (z={z}; v ^ > < observers by facing, N note block, D iron trapdoor, R repeater, K stone, "
               "U T E X pistons by facing, Q door, W wall)")
    return out


def report(prob, run, out=print):
    """Each target's arrival in each operation against its tick; returns (off targets, extra events)."""
    rows, extra = pr.compare(prob, run)
    out(f"  {'target':<17} {'want':>4}  got (open, close)")
    bad = []
    for tg, arr in rows:
        ok = all(a == tg.rel for a in arr)
        got = " ".join("-" if a is None else f"+{a}" for a in arr)
        name = f"{'extend' if tg.extend else 'retract'} {tg.pos[0]},{tg.pos[1]},{tg.pos[2]}"
        out(f"  {name:<17} {'+' + str(tg.rel):>4}  {got}{'' if ok else '   <- off'}")
        if not ok:
            bad.append((tg, arr))
    for e in extra:
        out(f"  extra event: tick {e.tick} {'ERr'[e.kind]} at {e.pos[0]},{e.pos[1]},{e.pos[2]}")
    return bad, extra


def why_lines(spec_file, spec, tg) -> list[str]:
    """scripts.why on the spec's steps test, for a target the wiring did not serve."""
    from scripts import why
    test = next((t for t in spec.tests if "steps" in t), None)
    if test is None:
        return ["    (no steps test for scripts.why to run)"]
    tick = tg.ticks[0]
    try:
        lines = why.why_not(spec, test, tg.pos, tick, 6)
    except SystemExit as e:
        lines = [str(e)]
    except Exception as e:  # noqa: BLE001
        lines = [f"scripts.why could not run: {e}"]
    cmd = f"python -m scripts.why {spec_file} {test['name']} --cell {','.join(map(str, tg.pos))} --tick {tick} --why-not"
    return ["    " + line for line in lines[:14]] + [f"    ({cmd})"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--schedule")
    ap.add_argument("--strip", action="store_true", help="write the spec with its wiring taken out")
    ap.add_argument("--check", action="store_true", help="check a wired spec against the schedule")
    ap.add_argument("--seeded", action="store_true", help="keep the spec's own wiring and add to it")
    ap.add_argument("--region", help="the cells the router may use, x,y,z:x,y,z (default: the plane of the doorway)")
    ap.add_argument("--grow", type=int, default=1, help="cells around the fixed parts' box (default 1)")
    ap.add_argument("--kinds", default="obs,note,trap,rep")
    ap.add_argument("--lead", type=int, default=4,
                    help="for a scripts.pulses schedule: ticks from each input edge to its train's first pulse (default 4)")
    ap.add_argument("--seconds", type=float, default=60, help="search time per job (default 60)")
    ap.add_argument("--jobs", type=int, default=4, help="parallel searches, one seed each (default 4)")
    ap.add_argument("--first", action="store_true", help="stop each job at its first routing redsim passes")
    ap.add_argument("--against", help="a wired spec to compare cells and box with")
    ap.add_argument("--write", nargs="?", const="", help="write the routed spec (default <spec>_routed beside it)")
    ap.add_argument("-v", "--verbose", action="store_true", help="one line per try (one job only)")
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
    schedule = pr.read_schedule(path, json.loads(Path(a.schedule).read_text()), a.lead)
    seeded = a.seeded or a.check
    kinds = tuple(a.kinds.split(","))
    prob = pr.load_problem(path, schedule, a.region, a.grow, seeded)
    n_ext = sum(1 for t in prob.targets if t.extend)
    print(f"{prob.spec.name}: {len(prob.targets)} targets ({n_ext} extends) over {len(prob.ops)} operations, "
          f"{len(prob.free)} free cells in x {prob.lo[0]}..{prob.hi[0]}, y {prob.lo[1]}..{prob.hi[1]}, "
          f"z {prob.lo[2]}..{prob.hi[2]}" + (f", {len(prob.seeds)} cells of wiring kept" if prob.seeds else ""))
    for note in prob.notes:
        print(f"note: {note}")
    t0 = time.time()
    if a.check:
        els = list(prob.seeds)
    elif a.verbose or a.jobs <= 1:
        els, _, _ = pr.solve(prob, kinds, None, a.seconds, 0, log=print if a.verbose else None, first=a.first)
    else:
        els, seed, scores = pr.solve_parallel(path, schedule, a.region, a.grow, seeded, kinds, a.seconds, a.jobs, a.first)
        print(f"searched {len(scores)} seed(s) for up to {a.seconds:.0f} s each; best per seed (targets off/cells): "
              + " ".join(f"{s[0]}/{s[1]}" for s in scores))
    run, spec = pr.verify(prob, els)
    if not a.check:
        print(f"routed in {time.time() - t0:.1f} s; redsim, unscripted, ticks from each input edge:")
    bad, extra = report(prob, run)
    print(size_line(prob, els))
    if a.against:
        ref = pr.load_problem(spec_path(a.against), schedule, a.region, a.grow, True)
        print(f"{ref.spec.name}: " + size_line(ref, ref.seeds))
    print("\n".join(picture(prob, els)))
    print(f"{len(prob.targets) - len(bad)} of {len(prob.targets)} targets on time"
          + (f", {len(extra)} extra piston events" if extra else ""))
    out_path = None
    if a.write is not None:
        name = prob.spec.name.removesuffix("_stripped") + "_routed"
        out_path = Path(a.write) if a.write else path.with_name(f"{name}.redstone.yaml")
        spec.name = out_path.name.removesuffix(".redstone.yaml")
        spec.path = out_path
        lo, hi, dims, vol = box(mechanism(prob, els))
        spec.description = (f"Wired by python -m scripts.route from {path.name} and its schedule: {len(els)} cells of "
                            f"wiring, mechanism box {dims[0]}x{dims[1]}x{dims[2]} = {vol}.")
        for t in spec.tests:
            if "door_cycle" in t:
                t["door_cycle"]["max_volume"] = vol
        out_path.write_text(fileformat.dump(spec))
        print(f"-> {out_path}   (prove it on a server: python -m scripts.try {out_path})")
    if bad and not a.check:
        print("not served:")
        why_spec = spec if out_path is None else fileformat.load(out_path)
        for tg, arr in bad[:4]:
            soon = pr.earliest(prob, tg.pos)
            print(f"  {tg.label()} (got {arr}); "
                  + (f"nothing the router places reaches it before +{soon}" if soon is not None
                     else "no free cell beside it is reachable from the input")
                  + "; scripts.why on the routing:")
            print("\n".join(why_lines(out_path or path, why_spec, tg)))
    return 0 if not bad and not extra else 1


if __name__ == "__main__":
    sys.exit(main())
