"""Fuzz redsim against the server: seeded random cases (redstone/oracle/generate.py) run on Docker
satellites with no subject, their traces judged here with oracle_subject.

    python oracle_fuzz.py --sats dsat2 --seed N --count N [--profile fluids] [--per 125] [--save DIR]

Writes oracle/results/fuzz_<seed>_<profile>_redsim.json: counts of cases that agree on every cell
of every frame, differ (with the first difference of each), escaped their box, or that redsim
refuses (and why), and the frames compared. --save keeps each differing case with its trace."""

import argparse
import collections
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import oracle_subject  # noqa: E402

from redstone.oracle import diff, generate  # noqa: E402
from scripts import oracle  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sats", default="dsat2")
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--profile", default="fluids")
    ap.add_argument("--ticks", type=int, default=60)
    ap.add_argument("--per", type=int, default=125)
    ap.add_argument("--save")
    a = ap.parse_args()
    cases = generate.batch(a.seed, a.count, a.profile, a.ticks)
    began = time.time()
    results = oracle.packed(cases, a.sats.split(","), None, per=a.per, traces=True)
    ran = time.time() - began
    tally, refused, differ = collections.Counter(), collections.Counter(), []
    frames = 0
    for i, (case, r) in enumerate(zip(cases, results)):
        trace = r["trace"]
        if trace is None:
            tally["no trace"] += 1
            continue
        verdict = diff.judge(case, trace, oracle_subject)
        if verdict.get("same"):
            tally["same"] += 1
            frames += trace["frames"]
        elif "skip" in verdict:
            kind = "escaped" if verdict["skip"].startswith("escaped") else "refused"
            tally[kind] += 1
            if kind == "refused":
                refused[verdict["skip"][:120]] += 1
        else:
            tally["differ"] += 1
            differ.append({"case": i, **verdict})
            if a.save:
                out = Path(a.save) / f"fuzz_{a.seed}_{i}.json"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps({"case": case, "verdict": verdict, "server": trace}))
    fluid = sum(1 for c in cases if any(b[3].split("[")[0] in ("water", "lava") or "waterlogged=true" in b[3] or "bucket" in b[3]
                                        for b in c["blocks"]))
    summary = {"seed": a.seed, "count": a.count, "profile": a.profile, "ticks": a.ticks, "server_seconds": round(ran, 1),
               "with_fluid_blocks": fluid, **dict(tally), "frames_compared": frames,
               "refused_why": dict(refused.most_common()), "differ": differ[:50]}
    out = REPO / "oracle" / "results" / f"fuzz_{a.seed}_{a.profile}_redsim.json"
    out.write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "differ"}, indent=1))
    for d in differ[:10]:
        print(d)
    return 1 if tally["differ"] else 0


if __name__ == "__main__":
    sys.exit(main())
