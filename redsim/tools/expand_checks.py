"""Turn a spec test's `wait` steps into the simulator's prediction, tick by tick: every cell of
the build's box (fixtures and the floor layer too) that changes gets a `check` of its old state
in the tick before and of its new state in the tick it changes. The server then judges the
prediction. Tests made of run, drive, wait and check steps only; other checks are kept.

    python tools/expand_checks.py <spec.redstone.yaml> [--test NAME]... [--write]

Prints the new tests' steps as YAML, or with --write rewrites them in the file (keeping the
rest of the file as it is) under a `# expanded` marker per test.
"""
import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "py"))
sys.path.insert(0, str(HERE.parents[1]))

import redsim  # noqa: E402
import yaml  # noqa: E402
from simrig import SimRig  # noqa: E402

from redstone import fileformat  # noqa: E402
from redstone.plots import MAIN, plot_for  # noqa: E402
from redstone.spec import _settle  # noqa: E402


def watched(spec, margin: int):
    (lo, hi) = spec.build.bounds()
    return [(x, y, z) for x in range(lo[0] - margin, hi[0] + margin + 1) for y in range(lo[1], hi[1] + margin + 1)
            for z in range(lo[2] - margin, hi[2] + margin + 1)]


def expand(spec, test: dict, margin: int) -> list:
    plot = plot_for(spec.path) or MAIN
    rig = SimRig(plot.origin, plot.size, plot.name)
    rig.load(spec.build, update=spec.update_pass)
    cells = watched(spec, margin)

    def look():
        return {c: rig.sim.get(rig._at(c)) for c in cells}

    def check(c, state):
        return {"check": f"if block ~{c[0]} ~{c[1]} ~{c[2]} {state}"}

    drivers = {p for name in spec.inputs for p in spec.input_cells(name)}
    rig.sim.tick(test.get("settle", _settle(test)))
    out, now = [], look()
    for step in test["steps"]:
        (kind, arg), = step.items()
        if kind in ("run", "drive"):
            if kind == "run":
                rig._local(arg)
            else:
                for name, on in arg.items():
                    for p in spec.input_cells(name):
                        rig.drive(p, bool(on))
            out.append(step)
            after = look()
            out += [check(c, after[c]) for c in cells if after[c] != now[c] and c not in drivers]
            now = after
        elif kind == "check":
            out.append(step)
        elif kind == "wait":
            pending = 0
            for _ in range(arg):
                rig.sim.tick(1)
                pending += 1
                after = look()
                changed = [c for c in cells if after[c] != now[c]]
                if changed:
                    if pending > 1:
                        out.append({"wait": pending - 1})
                    out += [check(c, now[c]) for c in changed]
                    out.append({"wait": 1})
                    out += [check(c, after[c]) for c in changed]
                    pending = 0
                now = after
            if pending:
                out.append({"wait": pending})
        else:
            raise SystemExit(f"step {kind} not handled")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--test", action="append")
    ap.add_argument("--margin", type=int, default=0)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    path = Path(a.spec)
    spec = fileformat.load(path)
    raw = yaml.safe_load(path.read_text())
    for t, rt in zip(spec.tests, raw["tests"]):
        if a.test and t["name"] not in a.test:
            continue
        rt["steps"] = expand(spec, t, a.margin)
        if not a.write:
            print(f"# {t['name']}")
            print(yaml.safe_dump(rt["steps"], sort_keys=False, width=200))
    if a.write:
        text = path.read_text()
        head = text[:text.index("\ntests:") + 1]
        path.write_text(head + yaml.safe_dump({"tests": raw["tests"]}, sort_keys=False, width=200))


if __name__ == "__main__":
    main()
