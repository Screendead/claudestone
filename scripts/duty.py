"""The duty map: each block's jobs over a spec's tests, counted from the simulator's causal log.

    python -m scripts.duty <spec> [--test NAME]... [--json FILE|-] [--all]

Jobs: powers X (a source: redstone block, torch, repeater, comparator, observer), conducts
(dust carrying signal to X, or a solid block that signal goes through), qc (signal into the
block above a piston), supports X (X sits or hangs on it), moved (pushed or pulled as a
door block), carried (by glue from a slime or honey block), carries (glue for a moved block),
triggers observer X, stops piston P (immovable, or the 13th block past the push limit),
delays (a repeater that switched), inverts (a torch that switched), moves (a piston that moved
blocks), observes, output (a named output). A block with one job is a merge candidate: another block might do it as well
as its own; a block with none did nothing these tests saw. Fixtures and a door's hallway walls are left out. The table
lists the fewest jobs first; `--json` writes the same per block (spec-local positions) for a
render to colour by.
"""

import argparse
import json
import sys
from collections import defaultdict

from redstone import causes
from redstone.causes import at, short
from redstone.harness import parse_state

SOURCES = {"redstone_block", "redstone_torch", "redstone_wall_torch", "repeater", "comparator", "observer",
           "lever", "stone_button", "oak_button", "daylight_detector", "target"}
FLOOR_ATTACHED = {"redstone_wire", "repeater", "comparator", "redstone_torch", "rail", "powered_rail",
                  "detector_rail", "activator_rail", "stone_pressure_plate", "heavy_weighted_pressure_plate",
                  "light_weighted_pressure_plate"}
FACES = {"north": (0, 0, -1), "south": (0, 0, 1), "west": (-1, 0, 0), "east": (1, 0, 0), "up": (0, 1, 0), "down": (0, -1, 0)}


def support_of(pos, state: str):
    """The cell `state` at pos stands or hangs on, or None."""
    block, props = parse_state(state)
    block = block.removeprefix("minecraft:")
    if block in FLOOR_ATTACHED or block.endswith("_carpet"):
        return (pos[0], pos[1] - 1, pos[2])
    if block == "redstone_wall_torch":
        d = FACES[props["facing"]]
        return (pos[0] - d[0], pos[1] - d[1], pos[2] - d[2])
    if block == "lever" or block.endswith("_button"):
        face = props.get("face", "wall")
        if face == "floor":
            return (pos[0], pos[1] - 1, pos[2])
        if face == "ceiling":
            return (pos[0], pos[1] + 1, pos[2])
        d = FACES[props["facing"]]
        return (pos[0] - d[0], pos[1] - d[1], pos[2] - d[2])
    return None


def simulated(spec) -> list:
    """The tests the simulator can run: a door spec's door_cycle is left out when it has other tests."""
    return [t for t in spec.tests if "door_cycle" not in t] or spec.tests


def _surface(spec) -> set:
    """A door's hallway walls: surface material beside the hallway is not part of the design."""
    if not spec.door:
        return set()
    from redstone import door
    material = {"minecraft:" + m.removeprefix("minecraft:") for m in spec.door.get("surface", [])}
    return {p for p in door.geometry(spec.door)[2] if p in spec.build.blocks
            and "minecraft:" + spec.build.blocks[p].split("[")[0].removeprefix("minecraft:") in material}


def duties(spec, tests) -> dict:
    left_out = set(spec.fixtures) | _surface(spec)
    design = {p: s for p, s in spec.build.blocks.items() if p not in left_out}
    jobs: dict[tuple, set] = defaultdict(set)
    for p in spec.outputs.values():
        if tuple(p) in design:
            jobs[tuple(p)].add(("output", None))
    for p, s in design.items():
        sup = support_of(p, s)
        if sup in design:
            jobs[sup].add(("supports", p))
    results = {}
    for test in tests:
        log = causes.run(spec, test)
        results[test["name"]] = log.result
        ident = {p: p for p in design}  # where each design block is now -> where it was placed
        moves: list = []

        def flush():
            if moves:
                taken = {v.pos: ident.pop(v.pos, None) for v in moves}
                for v in moves:
                    if taken[v.pos] is not None:
                        ident[v.other] = taken[v.pos]
                moves.clear()

        for e in log.events:
            if e.kind != "V" and moves:
                flush()
            if e.kind == "V":
                me = ident.get(e.pos)
                piston = log.parent(e)
                if me is not None:
                    if e.text.startswith("glue"):
                        carrier = tuple(int(c) for c in e.text.split()[1].split(","))
                        jobs[me].add(("carried", ident.get(carrier, carrier)))
                        if carrier in ident:
                            jobs[ident[carrier]].add(("carries", me))
                    else:
                        jobs[me].add(("moved", None))
                if piston is not None and piston.pos in ident:
                    jobs[ident[piston.pos]].add(("moves", None))
                moves.append(e)
            elif e.kind == "X":
                if e.other in ident and e.other != e.pos:
                    jobs[ident[e.other]].add(("stops", ident.get(e.pos, e.pos)))
            elif e.kind == "W":
                path = e.text.split()[0]
                target = ident.get(e.pos, e.pos)
                src = ident.get(e.other)
                if path == "observes":
                    if src is not None:
                        jobs[src].add(("triggers observer", target))
                    if e.pos in ident:
                        jobs[target].add(("observes", e.other))
                    continue
                if src is not None and src != target:
                    kind = short(log.state_at(e.other, e.tick))
                    jobs[src].add(("powers" if kind in SOURCES else "conducts", target))
                if e.via != e.other and e.via in ident:
                    jobs[ident[e.via]].add(("qc" if path == "qc" else "conducts", target))
            elif e.kind == "B" and e.tick >= 0 and e.pos in ident:
                b = short(e.new)
                if b == "repeater" and short(e.old) == "repeater" and "powered" in causes.change(e.old, e.new):
                    jobs[ident[e.pos]].add(("delays", None))
                if b in ("redstone_torch", "redstone_wall_torch") and "lit" in causes.change(e.old, e.new):
                    jobs[ident[e.pos]].add(("inverts", None))
        flush()
    rows = []
    for p, s in sorted(design.items()):
        js = sorted(jobs.get(p, ()), key=lambda j: (j[0], j[1] or ()))
        rows.append({"pos": list(p), "block": short(s), "count": len(js),
                     "jobs": [{"job": j, "target": list(t) if t else None} for j, t in js]})
    n = len(rows)
    total = sum(r["count"] for r in rows)
    return {"spec": spec.name, "tests": results, "blocks": rows,
            "totals": {"blocks": n, "jobs": total, "jobs_per_block": round(total / n, 2) if n else 0,
                       "single_job": sum(1 for r in rows if r["count"] == 1),
                       "no_job": sum(1 for r in rows if r["count"] == 0)}}


def job_text(j) -> str:
    return j["job"] + (f" {at(j['target'])}" if j["target"] else "")


def table(d: dict, show_all: bool) -> list[str]:
    t = d["totals"]
    lines = [f"{d['spec']}: " + "; ".join(f"{k} {v}" for k, v in d["tests"].items()),
             f"{t['blocks']} blocks, {t['jobs']} jobs, {t['jobs_per_block']} jobs per block; "
             f"{t['single_job']} with one job (merge candidates), {t['no_job']} with none"]
    rows = sorted(d["blocks"], key=lambda r: (r["count"], r["pos"]))
    shown = rows if show_all else [r for r in rows if r["count"] <= 1] + [r for r in rows if r["count"] > 1][:12]
    width = max((len(f"{at(r['pos'])} {r['block']}") for r in shown), default=10)
    for r in shown:
        jobs = ", ".join(job_text(j) for j in r["jobs"]) or "-"
        lines.append(f"  {r['count']:>2}  {(at(r['pos']) + ' ' + r['block']).ljust(width)}  {jobs}")
    if len(shown) < len(rows):
        lines.append(f"  ... {len(rows) - len(shown)} more with several jobs (--all)")
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.duty", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("--test", action="append", help="a test by name (repeatable); default every test")
    ap.add_argument("--json", metavar="FILE", help="write the map as JSON to FILE, or - for stdout only")
    ap.add_argument("--all", action="store_true", help="list every block")
    args = ap.parse_args(argv)
    spec = causes.find_spec(args.spec)
    tests = [causes.pick_test(spec, n) for n in args.test] if args.test else simulated(spec)
    d = duties(spec, tests)
    if args.json == "-":
        print(json.dumps(d, indent=1))
        return 0
    if args.json:
        with open(args.json, "w") as f:
            json.dump(d, f, indent=1)
    print("\n".join(table(d, args.all)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
