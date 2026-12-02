"""Seeded generator cases on a Docker satellite, judged against redsim here.

    python oracle_fuzz.py --seed N --count N [--profile inputs] [--sats dsat4] [--per 250]
    python oracle_fuzz.py --seed N --count N --rejudge      # the saved traces, judged again
    python oracle_fuzz.py --seed N --count N --solo         # also rerun each mismatch alone

The server's traces are kept in target/oracle/ (they take minutes to make); the summary goes to
oracle/results/redsim_<profile>_<seed>.json: cases the same on every cell of every frame, refusals
by reason, and mismatches by signature with their case indices."""

import argparse
import collections
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

import oracle_subject  # noqa: E402
from redstone.oracle import diff, generate  # noqa: E402
from scripts import oracle  # noqa: E402


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--profile", default="inputs")
    ap.add_argument("--sats", default="dsat4")
    ap.add_argument("--per", type=int, default=250)
    ap.add_argument("--rejudge", action="store_true")
    ap.add_argument("--solo", action="store_true")
    a = ap.parse_args(argv)
    sats = a.sats.split(",")
    cases = generate.batch(a.seed, a.count, a.profile)
    saved = HERE.parent / "target" / "oracle" / f"{a.profile}_{a.seed}_{a.count}.json"
    began = time.time()
    if a.rejudge:
        traces = json.loads(saved.read_text())
    else:
        results = oracle.packed(cases, sats, None, per=a.per, traces=True)
        traces = [r["trace"] for r in results]
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps(traces))
    served = time.time() - began
    verdicts = {i: diff.judge(c, t, oracle_subject) for i, (c, t) in enumerate(zip(cases, traces))}
    refusals = collections.Counter(v["skip"].split(":")[0] + ": " + v["skip"].split(": ", 1)[-1][:70]
                                   for v in verdicts.values() if "skip" in v)
    found = diff.buckets(verdicts)
    summary = {"seed": a.seed, "count": a.count, "profile": a.profile, "sats": sats, "server_s": round(served, 1),
               "same": sum(1 for v in verdicts.values() if v.get("same")),
               "refused": sum(refusals.values()), "refusals": dict(refusals.most_common()),
               "mismatched": sum(len(m) for m in found.values()),
               "buckets": {sig: members[:20] for sig, members in found.items()},
               "frames": sum(t["frames"] for t in traces), "cells": sum(len(t["first"]) for t in traces)}
    if a.solo and found:
        mism = [i for m in found.values() for i in m]
        solo = oracle.solo([cases[i] for i in mism], sats, None, traces=True)
        again = {i: diff.judge(cases[i], r["trace"], oracle_subject) for i, r in zip(mism, solo)}
        summary["solo"] = {str(i): ("same" if v.get("same") else v.get("signature", v.get("skip"))) for i, v in again.items()}
    out = ROOT / "oracle" / "results" / f"redsim_{a.profile}_{a.seed}.json"
    out.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "buckets"} | {"buckets": {s: len(m) for s, m in found.items()}}, indent=1))
    for sig, members in list(found.items())[:5]:
        print(sig, verdicts[members[0]])
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
