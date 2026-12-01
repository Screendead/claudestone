"""The differential harness (redstone/oracle) from the command line, on Docker satellites.

    python -m scripts.oracle directed                 # rewrite oracle/directed/ and oracle/controls/
    python -m scripts.oracle seeded [--sats a,b]      # the seeded-fault test: exit 0 only if every directed
                                                      # case is reported, bucketed, shrunk and confirmed
    python -m scripts.oracle fuzz --seed N --count N [--subject MODULE] [--sats a,b]
    python -m scripts.oracle calibrate [C1 ...] [--sats a,b]   # the calibration runs; results in oracle/results/
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from redstone import fileformat, library
from redstone.oracle import cases as cases_module
from redstone.oracle import client, diff, shrink

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "oracle"
SUBJECT = "scripts.door2.subject"
SATS = ["dsat1", "dsat2", "dsat3", "dsat4"]
# The commit whose close_y12_probe was measured to fail on the server where the simulator passed.
Y12_COMMIT = "2668146"


def save(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")


def load(path: Path):
    return json.loads(path.read_text())


def spread(items: list, sats: list[str]) -> dict[str, list[int]]:
    """Indices of `items` dealt over the satellites in turn."""
    return {sat: list(range(n, len(items), len(sats))) for n, sat in enumerate(sats) if n < len(items)}


def solo(cases: list[dict], sats: list[str], subject: str | None = SUBJECT, traces: bool = False, **run) -> list[dict]:
    """Each case run alone at its own coordinates, shared over the satellites: its run's result,
    with the case's own `verdict` and `trace`."""
    share = spread(cases, sats)
    reports = client.fan({sat: {"cases": [cases[i] for i in mine], "subject": subject,
                                "runs": [{"cases": [n], "traces": traces, **run} for n in range(len(mine))]}
                          for sat, mine in share.items()})
    out: list = [None] * len(cases)
    for sat, mine in share.items():
        for n, i in enumerate(mine):
            run_ = reports[sat]["runs"][n]
            out[i] = {**run_, "verdict": run_.get("verdicts", {}).get(str(n)), "trace": run_.get("traces", {}).get(str(n))}
    return out


def judge(sats: list[str], subject: str = SUBJECT):
    return lambda cases: [r["verdict"] for r in solo(cases, sats, subject)]


# ---- directed cases ---------------------------------------------------------------------------

def _spec_at(commit: str, path: str) -> fileformat.Spec:
    text = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / Path(path).name
        f.write_text(text)
        return fileformat.load(f)


def directed() -> dict[str, dict]:
    y12 = _spec_at(Y12_COMMIT, "library/mechanics/close_y12_probe.redstone.yaml")
    forks = fileformat.load(library.path_of("dust_update_order_locational"))
    pair = cases_module.from_spec(forks, {"steps": [{"drive": {"d0": 1, "far0": 1}}, {"wait": 6}]})
    pair["blocks"] = [b for b in pair["blocks"] if b[0] <= 8 and (b[2] <= 3 or b[2] >= 12)]
    floor = [[x, 0, 0, "stone"] for x in range(5)]
    # A 1-tick repeater turns on for 2 ticks into a comparator that faces another repeater: the
    # comparator and the repeater's turning off are due in the same tick.
    pulse = {"origin": [140, 72, 140], "place": "strict", "ticks": 16, "tripwire": True,
             "blocks": sorted(floor + [[1, 1, 0, "repeater[facing=west,delay=1]"], [2, 1, 0, "comparator[facing=west]"],
                                       [3, 1, 0, "repeater[facing=west,delay=1]"]]),
             "inputs": [[2, 0, 1, 0, "redstone_block", False], [3, 0, 1, 0, "air", False]], "box": [[-2, -2, -2], [6, 3, 2]]}
    return {"y12_rearm": cases_module.from_spec(y12, y12.tests[0]), "comparator_pulse": pulse,
            "dust_fork_pair": cases_module.boxed(pair)}


def controls() -> dict[str, dict]:
    """Cases the simulator is known to get right: a subject that differs here is misread, not wrong."""
    push = {"origin": [140, 72, 140], "place": "strict", "ticks": 24, "tripwire": True,
            "blocks": [[1, 0, 0, "sticky_piston[facing=east,extended=false]"], [2, 0, 0, "stone"], [3, 0, 0, "cobblestone"]],
            "inputs": [[2, 0, 0, 0, "redstone_block", False], [12, 0, 0, 0, "air", False]], "box": [[-2, -2, -2], [7, 2, 2]]}
    line = {"origin": [128, 56, 128], "place": "all", "ticks": 50,
            "blocks": sorted([[x, 0, 4, "stone"] for x in range(4, 11)]
                             + [[5, 1, 4, "repeater[facing=west,delay=2]"], [6, 1, 4, "repeater[facing=west,delay=1]"],
                                [7, 1, 4, "redstone_wire"], [8, 1, 4, "redstone_wire"],
                                [9, 1, 4, "piston[facing=east,extended=false]"], [10, 1, 4, "cobblestone"]]),
            "inputs": [[22, 4, 1, 4, "redstone_block", False], [32, 4, 1, 4, "air", False]]}
    return {"piston_push": push, "repeater_line": cases_module.boxed(line)}


def write_directed() -> int:
    for folder, found in (("directed", directed()), ("controls", controls())):
        for name, case in found.items():
            save(DATA / folder / f"{name}.json", case)
            print(f"oracle/{folder}/{name}.json: {len(case['blocks'])} blocks, {case['ticks']} ticks")
    return 0


# ---- the seeded-fault test ----------------------------------------------------------------------

def seeded(sats: list[str], budget: float, only: list[str]) -> int:
    control = {p.stem: load(p) for p in sorted((DATA / "controls").glob("*.json"))}
    faults = {p.stem: load(p) for p in sorted((DATA / "directed").glob("*.json")) if not only or p.stem in only}
    names = [*control, *faults]
    verdicts = dict(zip(names, judge(sats)([*control.values(), *faults.values()])))
    failed = []
    for name in control:
        print(f"control {name}: {verdicts[name]}")
        if verdicts[name] != {"same": True}:
            failed.append(f"control {name} differs")
    for name in faults:
        print(f"reported {name}: {verdicts[name]}")
        if "signature" not in verdicts[name]:
            failed.append(f"{name} was not reported")
    if failed:
        print("FAILED: " + "; ".join(failed))
        return 1
    found = diff.buckets({name: verdicts[name] for name in faults})
    for signature, members in found.items():
        print(f"bucket {signature}: {', '.join(members)}")
    summary = {"buckets": found, "cases": {}}
    for name, case in faults.items():
        began = time.time()
        s = shrink.Shrinker(case, verdicts[name], judge(sats), budget, log=lambda text, name=name: print(f"  {name}: {text}", flush=True))
        small, verdict = s.run()
        confirmed = solo([small], sats[:1], traces=True)[0]
        again = confirmed["verdict"]
        ok = again.get("signature") == verdicts[name]["signature"] and len(small["blocks"]) < len(case["blocks"])
        save(DATA / "shrunk" / f"{name}.json", {"case": small, "verdict": again, "of": diff.digest(case),
                                                "server": confirmed["trace"]})
        summary["cases"][name] = {"signature": verdicts[name]["signature"], "blocks": [len(case["blocks"]), len(small["blocks"])],
                                  "inputs": [len(case["inputs"]), len(small["inputs"])], "ticks": [case["ticks"], small["ticks"]],
                                  "candidates": s.tested, "seconds": round(time.time() - began, 1), "confirmed": ok}
        print(f"shrunk {name}: {summary['cases'][name]}")
        if not ok:
            failed.append(f"{name}: the shrunk case was not confirmed")
    save(DATA / "results" / "seeded.json", summary)
    print("FAILED: " + "; ".join(failed) if failed else "seeded-fault test passed")
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.oracle")
    parser.add_argument("action", choices=("directed", "seeded", "fuzz", "calibrate"))
    parser.add_argument("names", nargs="*")
    parser.add_argument("--sats", default=",".join(SATS))
    parser.add_argument("--budget", type=float, default=600, help="seconds a shrink may take")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--count", type=int, default=250)
    parser.add_argument("--subject", default=None)
    args = parser.parse_args(argv)
    sats = args.sats.split(",")
    if args.action == "directed":
        return write_directed()
    if args.action == "seeded":
        return seeded(sats, args.budget, args.names)
    raise SystemExit(f"{args.action}: not built yet")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
