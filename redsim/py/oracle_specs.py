"""Library spec tests as differential-harness cases (redstone/oracle/cases.py, without its exclusion
list), run on a Docker satellite and judged here with oracle_subject: every cell of each build's
box (grown by --margin) on every tick, not only what the test checks.

    python oracle_specs.py --sats dsat2 <spec>... [--margin 2]

Prints one verdict per test and writes oracle/results/specs_redsim.json."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import oracle_subject  # noqa: E402

from redstone import fileformat, library  # noqa: E402
from redstone.oracle import cases, diff  # noqa: E402
from scripts import oracle  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sats", default="dsat2")
    ap.add_argument("--margin", type=int, default=2)
    ap.add_argument("specs", nargs="+")
    a = ap.parse_args()
    made, names = [], []
    for name in a.specs:
        spec = fileformat.load(library.path_of(name))
        for test in spec.tests:
            inputs, ticks = cases.schedule(spec, test)
            blocks = sorted([x, y, z, s.removeprefix("minecraft:")] for (x, y, z), s in spec.build.blocks.items())
            made.append(cases.boxed({"origin": cases.home(spec), "blocks": blocks, "place": spec.update_pass,
                                     "inputs": sorted(inputs), "ticks": ticks}, a.margin))
            names.append(f"{name}::{test['name']}")
    # One case at a time: every spec builds at its plot's origin, so two would overlap.
    out, bad = {}, 0
    for name, case in zip(names, made):
        r = oracle.packed([case], a.sats.split(","), None, per=1, traces=True)[0]
        v = diff.judge(case, r["trace"], oracle_subject) if r["trace"] else {"skip": "no trace"}
        cells = (case["box"][1][0] - case["box"][0][0] + 1) * (case["box"][1][1] - case["box"][0][1] + 1) * (case["box"][1][2] - case["box"][0][2] + 1)
        out[name] = {**v, "frames": r["trace"]["frames"] if r["trace"] else 0, "cells": cells}
        bad += "signature" in v
        print(name, json.dumps(out[name]), flush=True)
    (REPO / "oracle" / "results" / "specs_redsim.json").write_text(json.dumps(out, indent=1) + "\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
