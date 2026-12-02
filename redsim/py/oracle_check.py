"""redsim against the real server on seeded random planar cases (redstone.oracle.generate),
every captured cell on every tick: the cases run on a Docker satellite for their traces, and
oracle_subject replays them here.

    python py/oracle_check.py --sat dsat5 --profile actuators --seed 1 --chunks 8 [--per 250]

Each chunk is one job of `per` cases from seed*1000+chunk. Writes
oracle/results/redsim_<profile>_<seed>_<chunks>x<per>.json.
"""

import argparse
import collections
import json
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(line_buffering=True)
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

import oracle_subject  # noqa: E402
from redstone.oracle import client, diff, generate  # noqa: E402


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sat", default="dsat5")
    ap.add_argument("--profile", default="actuators")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--chunks", type=int, default=8)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--per", type=int, default=250)
    ap.add_argument("--ticks", type=int, default=60)
    a = ap.parse_args(argv)
    began = time.time()
    verdicts, skips, frames = {}, collections.Counter(), 0
    for chunk in range(a.first, a.first + a.chunks):
        cases = generate.batch(a.seed * 1000 + chunk, a.per, a.profile, a.ticks)
        t = time.time()
        report = client.run(a.sat, {"cases": cases, "subject": None,
                                    "runs": [{"cases": list(range(len(cases))), "traces": True}]})
        traces = report["runs"][0].get("traces", {})
        for n, case in enumerate(cases):
            trace = traces.get(str(n))
            v = {"skip": "no trace"} if trace is None else diff.judge(case, trace, oracle_subject)
            verdicts[f"{chunk}/{n}"] = v
            if "skip" in v:
                skips[v["skip"].split(" at ")[0].split(":")[0]] += 1
            else:
                frames += trace["frames"]
        bad = sum(1 for n in range(len(cases)) if "signature" in verdicts[f"{chunk}/{n}"])
        print(f"chunk {chunk}: {len(cases)} cases, {time.time() - t:.0f}s, {bad} differ")
    differ = {k: v for k, v in verdicts.items() if "signature" in v}
    summary = {"profile": a.profile, "seed": a.seed, "chunks": [a.first, a.chunks], "per": a.per, "sat": a.sat,
               "seconds": round(time.time() - began), "cases": len(verdicts),
               "same": sum(1 for v in verdicts.values() if v.get("same")), "differ": len(differ),
               "skipped": dict(skips), "compared_frames": frames,
               "buckets": {s: len(m) for s, m in diff.buckets(verdicts).items()},
               "mismatches": dict(list(differ.items())[:40]),
               "refusals": collections.Counter(v["skip"][:90] for v in verdicts.values() if "skip" in v).most_common(20)}
    out = HERE.parents[1] / "oracle" / "results" / f"redsim_{a.profile}_{a.seed}_{a.first}+{a.chunks}x{a.per}.json"
    out.write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("mismatches",)}, indent=1))
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
