"""G2's twin against its judges, on cases from the twin's own generator: redsim (gpu/../redsim's g2ref,
here on the laptop) or the real server (the differential harness on one Docker satellite). Every cell
of the box is compared on every tick; a flagged case is compared up to the tick its flag was raised in.

    python gpu/g2_authority.py redsim --seed 1 --count 10000 [--origins 3] [--mirror]
    python gpu/g2_authority.py server --oracle <checkout with redstone/oracle> --sat dsatN --seed 1 --count 10000

redsim runs each case at its harness origin, and with --origins K at K - 1 more, and with --mirror
mirrored in x too: an unflagged case must give the same frames everywhere, so a difference between
them is an order dependence the flags missed. Writes gpu/results/g2_<judge>_<seed>_<first>_<count>.json.
"""

import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import argparse
import json
import os
import subprocess
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import g2  # noqa: E402

ARENA = ((128, 64, 128), (192, 96, 192))  # the harness's arena (origin, size); the reference air is 128 above
GAP = 3
G2REF = Path(os.environ.get("G2REF", HERE.parent / "redsim" / "target" / "release" / "g2ref"))
# Extra origins for redsim: far apart, and at odd offsets, so the dust's hash order differs.
SHIFTS = [(0, 0, 0), (37, 5, -61), (-1003, 11, 517), (4099, -3, 2053), (-77, 21, -9001)]


def slots() -> list[tuple[int, int, int]]:
    (ox, oy, oz), (sx, sy, sz) = ARENA
    px, py, pz = g2.W + GAP, g2.H + GAP, g2.D + GAP
    return [(ox + 2 + a * px, oy + 2 + b * py, oz + 2 + c * pz)
            for b in range((sy - 4) // py) for c in range((sz - 4) // pz) for a in range((sx - 4) // px)]


def first_diff(mine: list[list[tuple]], theirs) -> dict | None:
    """The first (tick, cell) where the judge's frames differ from the twin's; theirs yields (k, views)."""
    for k, row in theirs:
        if k >= len(mine):
            return None
        for i, v in enumerate(row):
            if v != mine[k][i]:
                return {"tick": k, "cell": list(g2_cells[i]), "judge": repr(v), "twin": repr(mine[k][i])}
    return None


g2_cells = [(x, y, z) for y in range(g2.H) for z in range(g2.D) for x in range(g2.W)]


# ---- redsim ------------------------------------------------------------------------------------------

def mirror_state(s: str) -> str:
    """The same block mirrored in x: east and west swap."""
    swap = {"facing=east": "facing=west", "facing=west": "facing=east"}
    name, _, rest = s.partition("[")
    if not rest:
        return s
    props = []
    for kv in rest.rstrip("]").split(","):
        if kv in swap:
            kv = swap[kv]
        elif name == "redstone_wire" and kv.split("=")[0] in ("east", "west"):
            k, v = kv.split("=")
            kv = f"{'west' if k == 'east' else 'east'}={v}"
        props.append(kv)
    return g2.norm(f"{name}[{','.join(props)}]")


def mirrored(case: dict) -> dict:
    m = lambda x: g2.W - 1 - x  # noqa: E731
    blocks = [[m(x), y, z, mirror_state(s.split("{")[0]) + (s[s.index("{"):] if "{" in s else "")] for x, y, z, s in case["blocks"]]
    return {**case, "blocks": sorted(blocks),
            "inputs": [[t, m(x), y, z, st, strict] for t, x, y, z, st, strict in case["inputs"]]}


def to_ref(cases: list[tuple[str, dict]]) -> str:
    out = []
    for key, c in cases:
        (x0, y0, z0), (x1, y1, z1) = c["box"]
        out.append(f"C {key} {' '.join(map(str, c['origin']))} {c['ticks']} {x0} {y0} {z0} {x1} {y1} {z1}")
        out += [f"B {x} {y} {z} {s}" for x, y, z, s in c["blocks"]]
        out += [f"I {t} {x} {y} {z} {s}" for t, x, y, z, s, _ in c["inputs"]]
        out.append("E")
    return "\n".join(out) + "\n"


def run_ref(cases: list[tuple[str, dict]], rest: bool) -> dict[str, dict]:
    """{key: {"frames": [views per frame], "pending": n}} from g2ref."""
    res = subprocess.run([str(G2REF)] + (["--rest"] if rest else []), input=to_ref(cases), capture_output=True, text=True, check=True)
    out, cur, now, frames = {}, None, None, None
    for line in res.stdout.splitlines():
        w = line.split(" ")
        if w[0] == "C":
            cur, now, frames = w[1], [None] * len(g2_cells), {}
        elif w[0] == "F":
            k, i = int(w[1]), int(w[2])
            state = g2.norm(w[3])
            v = (state, w[4]) if len(w) > 4 else (state, None)
            if v[0] == "air":
                v = g2.AIR
            frames.setdefault(k, []).append((i, v))
        elif w[0] == "E":
            rows, row = [], now
            for k in range(int(w[2])):
                row = list(row)
                for i, v in frames.get(k, []):
                    row[i] = v
                rows.append(row)
            out[cur] = {"frames": rows, "pending": int(w[3])}
    return out


def judge_redsim(a) -> int:
    free = slots()
    results, began = {}, time.time()
    per = 500
    every = [int(w) for w in open(a.ids).read().split()] if a.ids else list(range(a.first, a.first + a.count))
    if a.ids:
        a.first, a.count = 0, len(every)
    for b0 in range(0, len(every), per):
        ids = every[b0:b0 + per]
        batch, twin = [], {}
        for n, i in enumerate(ids):
            origin = free[(i - a.first) % a.per]  # the slot the server run gives it
            case, frames, stats = g2.case(a.profile, a.seed, i, origin)
            twin[i] = (g2.views(frames), stats)
            for s, (dx, dy, dz) in enumerate(SHIFTS[:a.origins]):
                o = [origin[0] + dx, origin[1] + dy, origin[2] + dz]
                batch.append((f"{i}/{s}", {**case, "origin": o}))
                if a.mirror:
                    batch.append((f"{i}/{s}m", mirrored({**case, "origin": o})))
        ref = run_ref(batch, rest=True)
        bad = 0
        for i in ids:
            mine, stats = twin[i]
            r = {"stats": stats, "frames": len(mine)}
            for key in [k for k, _ in batch if k.startswith(f"{i}/")]:
                got = ref[key]
                if got["pending"]:
                    r.setdefault("not_at_rest", []).append(key)
                rows = got["frames"]
                if key.endswith("m"):
                    rows = [[(mirror_state(v[0]), v[1]) if v != g2.AIR else v for v in
                             [row[(y * g2.D + z) * g2.W + (g2.W - 1 - x)] for (x, y, z) in g2_cells]] for row in rows]
                d = first_diff(mine, enumerate(rows))
                if d:
                    r.setdefault("differ", {})[key] = d
            results[i] = r
            bad += "differ" in r or "not_at_rest" in r
        print(f"ids {ids[0]}..{ids[-1]}: {time.time() - began:.1f}s, {bad} differ or not at rest")
    return summarize(a, "redsim", results, began)


# ---- server ------------------------------------------------------------------------------------------

def judge_server(a) -> int:
    sys.path.insert(1, a.oracle)
    from redstone.oracle import client, diff, states

    free = slots()
    results, began = {}, time.time()
    decode: dict = {}

    def view(value):
        key = value if isinstance(value, int) else tuple(value)
        if key not in decode:
            code, be = (value, None) if isinstance(value, int) else value
            state = states.decode(code)
            decode[key] = g2.AIR if state == "air" else (state, be)
        return decode[key]

    for b0 in range(a.first, a.first + a.count, a.per):
        ids = list(range(b0, min(b0 + a.per, a.first + a.count)))
        cases, twin = [], {}
        for n, i in enumerate(ids):
            case, frames, stats = g2.case(a.profile, a.seed, i, free[n])
            cases.append(case)
            twin[i] = (g2.views(frames), stats)
        t = time.time()
        report = client.run(a.sat, {"cases": cases, "subject": None, "runs": [{"cases": list(range(len(cases))), "traces": True}]})
        run = report["runs"][0]
        for n, i in enumerate(ids):
            mine, stats = twin[i]
            trace = run.get("traces", {}).get(str(n))
            if trace is None:
                results[i] = {"skip": "no trace", "stats": stats}
                continue
            if trace["escaped"] is not None:
                results[i] = {"skip": f"escaped at tick {trace['escaped']}", "stats": stats}
                continue
            d = first_diff(mine, ((k, [view(v) for v in values]) for k, values in diff.frames(trace)))
            results[i] = {"stats": stats, "frames": len(mine), **({"differ": {"server": d}} if d else {})}
        bad = sum(1 for i in ids if "differ" in results[i])
        print(f"ids {ids[0]}..{ids[-1]}: {time.time() - t:.1f}s, {bad} differ")
    return summarize(a, "server", results, began)


# ---- summary -----------------------------------------------------------------------------------------

def summarize(a, judge: str, results: dict, began: float) -> int:
    judged = {i: r for i, r in results.items() if "skip" not in r}
    unflagged = [i for i, r in judged.items() if not r["stats"]["flags"]]
    differ = [i for i, r in judged.items() if "differ" in r]
    rest = [i for i, r in judged.items() if "not_at_rest" in r]
    act = Counter()
    for i in unflagged:
        for key in ("rep", "cmp", "torch", "lamp", "dust", "obs", "locks", "mid", "multi"):
            act[key] += bool(judged[i]["stats"][key])
    summary = {
        "judge": judge, "profile": a.profile, "seed": a.seed, "first": a.first, "count": a.count,
        "sat": getattr(a, "sat", None), "origins": getattr(a, "origins", 1), "mirror": getattr(a, "mirror", False),
        "seconds": round(time.time() - began, 1), "judged": len(judged), "skipped": len(results) - len(judged),
        "unflagged": len(unflagged), "flagged": len(judged) - len(unflagged),
        "flag_counts": {f: sum(1 for r in judged.values() if f in r["stats"]["flags"]) for f in g2.FLAGS},
        "unflagged_active": dict(act), "compared_frames": sum(r["frames"] for r in judged.values()),
        "differ": len(differ), "differ_unflagged": sum(1 for i in differ if not judged[i]["stats"]["flags"]),
        "not_at_rest": len(rest),
        "mismatches": {i: results[i] for i in differ[:50]},
        "skips": {i: r["skip"] for i, r in results.items() if "skip" in r},
    }
    name = f"ids_{Path(a.ids).stem}" if getattr(a, "ids", None) else f"{a.first}_{a.count}"
    out = HERE / "results" / f"g2_{judge}_{a.seed}_{name}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("mismatches", "skips")}, indent=1))
    return 0 if summary["differ"] == 0 and not rest and summary["judged"] else 1


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("judge", choices=["redsim", "server"])
    ap.add_argument("--oracle", default=str(HERE.parent))
    ap.add_argument("--sat", default=None)
    ap.add_argument("--profile", default="base")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=200)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--per", type=int, default=250)
    ap.add_argument("--origins", type=int, default=1)
    ap.add_argument("--mirror", action="store_true")
    ap.add_argument("--ids", default=None, help="redsim: judge only the ids listed in this file (one a line), all of --seed")
    a = ap.parse_args(argv)
    return judge_redsim(a) if a.judge == "redsim" else judge_server(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
