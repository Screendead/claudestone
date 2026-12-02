"""G1's twin against the real server: random planar layouts (flat, or walls along x and z) from the twin's own generator, run as
cases of the differential harness on a Docker satellite, every cell of both layers compared on
every tick. A flagged case is compared up to the tick its flag was raised in; nothing after.

    python gpu/g1_authority.py --oracle <checkout with redstone/oracle> --seed 1 --count 200 [--sat dsat6]

Writes gpu/results/authority_<profile>_<seed>_<count>.json.
"""

import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARENA = ((128, 64, 128), (192, 96, 192))  # the harness's arena; the reference air is 128 above
GAP = 3


def slots(profile: str) -> list[tuple[int, int, int]]:
    import g1
    w, h = g1.PROFILES[profile][:2]
    (ox, oy, oz), (sx, sy, sz) = ARENA
    px, pz, py = w + 2 + GAP, h + 2 + GAP, 2 + GAP
    if g1.PROFILES[profile][13]:  # walls along x and along z share one slot
        px = pz = py = max(w, h) + 2 + GAP
    return [(ox + 2 + a * px, oy + 2 + b * py, oz + 2 + c * pz)
            for b in range((sy - 4) // py) for c in range((sz - 4) // pz) for a in range((sx - 4) // px)]


def compare(case: dict, trace: dict, diff, pack) -> dict:
    import g1
    if trace is None:
        return {"skip": "no trace"}
    if trace["escaped"] is not None:
        return {"skip": f"escaped at tick {trace['escaped']}"}
    mine, stats = g1.run(case)
    origin = case["origin"]
    where = [tuple(a - o for a, o in zip(p, origin)) for p in pack.cells(case)]
    views: dict = {}
    out = {"stats": stats, "frames": len(mine)}
    for k, values in diff.frames(trace):
        if k >= len(mine):
            break
        for i, value in enumerate(values):
            key = value if isinstance(value, int) else tuple(value)
            if key not in views:
                views[key] = g1.view(*diff.cell(value))
            theirs, ours = views[key], mine[k].get(where[i], g1.AIR)
            if theirs != ours:
                return {**out, "tick": k, "cell": list(where[i]), "server": repr(theirs), "twin": repr(ours)}
    return {**out, "same": True}


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--oracle", required=True)
    ap.add_argument("--sat", default="dsat6")
    ap.add_argument("--profile", default="door")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=200)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--per", type=int, default=250)
    a = ap.parse_args(argv)
    sys.path.insert(1, a.oracle)
    import g1
    from redstone.oracle import client, diff, pack

    free = slots(a.profile)
    ids = list(range(a.first, a.first + a.count))
    results, began = {}, time.time()
    for b0 in range(0, len(ids), a.per):
        batch = ids[b0:b0 + a.per]
        cases = [g1.case(a.profile, a.seed, i, free[n])[0] for n, i in enumerate(batch)]
        t = time.time()
        report = client.run(a.sat, {"cases": cases, "subject": None,
                                    "runs": [{"cases": list(range(len(cases))), "traces": True}]})
        run = report["runs"][0]
        for n, i in enumerate(batch):
            results[i] = compare(cases[n], run.get("traces", {}).get(str(n)), diff, pack)
        bad = sum(1 for i in batch if "tick" in results[i])
        print(f"ids {batch[0]}..{batch[-1]}: {time.time() - t:.1f}s, {bad} differ")

    judged = [r for r in results.values() if "skip" not in r]
    unflagged = [r for r in judged if not r["stats"]["flags"]]
    differ = [i for i, r in results.items() if "tick" in r]
    summary = {
        "profile": a.profile, "seed": a.seed, "first": a.first, "count": a.count, "sat": a.sat,
        "seconds": round(time.time() - began, 1), "judged": len(judged), "skipped": len(results) - len(judged),
        "unflagged": len(unflagged), "flagged": len(judged) - len(unflagged),
        "unflagged_moved": sum(1 for r in unflagged if r["stats"]["moved"]),
        "unflagged_branched": sum(1 for r in unflagged if r["stats"]["branched"]),
        "flag_counts": {f: sum(1 for r in judged if f in r["stats"]["flags"]) for f in g1.FLAGS},
        "compared_frames": sum(r["frames"] for r in judged),
        "differ": len(differ), "differ_unflagged": sum(1 for i in differ if not results[i]["stats"]["flags"]),
        "mismatches": {i: results[i] for i in differ[:50]},
        "skips": {i: r["skip"] for i, r in results.items() if "skip" in r},
    }
    out = HERE / "results" / f"authority_{a.profile}_{a.seed}_{a.first}_{a.count}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("mismatches", "skips")}, indent=1))
    return 0 if summary["differ_unflagged"] == 0 and summary["judged"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
