"""Random planar cases run on a Docker satellite, judged here against redsim (oracle_subject):
the server's traces come back, the subject runs on the laptop.

    python py/fuzz_local.py --sats dsat1 --seed N --count N [--profile containers] [--keep DIR]

Prints and saves oracle/results/redsim_<profile>_<seed>.json: cases the same, skipped (refused
by redsim, or escaped their box), and the buckets of first differences with a case of each."""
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sats", default="dsat1")
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--count", type=int, default=250)
    ap.add_argument("--profile", default="containers")
    ap.add_argument("--keep", help="write each differing case and its trace here")
    a = ap.parse_args()
    cases = generate.batch(a.seed, a.count, a.profile)
    began = time.time()
    results = oracle.packed(cases, a.sats.split(","), None, traces=True)
    server_s = time.time() - began
    verdicts, skips = {}, collections.Counter()
    for i, (case, r) in enumerate(zip(cases, results)):
        v = diff.judge(case, r["trace"], oracle_subject)
        verdicts[i] = v
        if "skip" in v:
            skips[v["skip"][:90]] += 1
        elif "signature" in v and a.keep:
            d = Path(a.keep)
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{a.seed}_{i}.json").write_text(json.dumps({"case": case, "verdict": v, "trace": r["trace"]}))
    found = diff.buckets(verdicts)
    summary = {"seed": a.seed, "count": a.count, "profile": a.profile, "server_seconds": round(server_s, 1),
               "same": sum(1 for v in verdicts.values() if v.get("same")),
               "skipped": sum(skips.values()), "skips": dict(skips.most_common()),
               "buckets": {sig: {"cases": len(m), "first": m[0], "verdict": verdicts[m[0]]} for sig, m in found.items()}}
    print(json.dumps(summary, indent=1))
    out = oracle.DATA / "results" / f"redsim_{a.profile}_{a.seed}.json"
    out.write_text(json.dumps(summary, indent=1) + "\n")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
