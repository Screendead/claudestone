"""Door-screen hits checked twice over: replayed through the twin (door.score) and through g1.fire
(the firing schedule of the same commands, from the same closed board), then run on the real server
on a Docker satellite as harness cases, every cell of both layers compared on every tick, once as a
wall along x and once along z. A hit is only a hit once the server agrees.

    python gpu/door_authority.py --oracle <checkout with redstone/oracle> FRONTIER.json... [--top K] [--sat dsat4] [--replay-only]
        [--planes wall_x wall_z] [--out DIR]

A firing candidate (no wiring modelled) is placed with its events as driver commands, on each plane
where the twin runs those commands unflagged and frame for frame as its firing run; on a standing wall
a driver quasi-powers the piston under the one it drives, so a stacked mechanism may need the flat
plane. Writes <out>/door_authority_<tag>.json (out: gpu/results).
"""

import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import argparse
import json
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import door  # noqa: E402
import g1  # noqa: E402

ARENA = ((128, 64, 128), (192, 96, 192))  # the harness's arena, as g1_authority uses it
GAP = 3


def replay(entry: dict) -> dict:
    """The twin's and g1.fire's verdicts on a frontier entry."""
    geo, d = door.from_json(entry["cand"])
    r = door.score(geo, d)
    frames, st = g1.fire(list(d.cell), door.fire_events(d, geo), door.ticks(geo))
    at = lambda k: [frames[k * g1.CELLS + i] for i in range(g1.CELLS)]  # noqa: E731
    opened, closed = at(geo[3]), at(door.ticks(geo))
    fire_ok = (not st["flags"] and all(opened[i] == g1.K_AIR for i in range(g1.CELLS) if door.doorway(geo, i))
               and not any(v & g1.C_MOV for v in opened) and closed == list(d.cell))
    twin_ok = bool(r["hit"]) and (r["box"], r["pistons"], r["open_t"], r["close_t"]) == (
        entry["box"], entry["pistons"], entry["open_t"], entry["close_t"])
    return {"twin": twin_ok, "fire": fire_ok, "fire_flags": st["flags"]}


def slots(side: int):
    (ox, oy, oz), (sx, sy, sz) = ARENA
    p = side + GAP
    return [(ox + 2 + a * p, oy + 2 + b * p, oz + 2 + c * p)
            for b in range((sy - 4) // p) for c in range((sz - 4) // p) for a in range((sx - 4) // p)]


def compare(geo, d, plane, case, trace, diff, pack) -> dict:
    if trace is None:
        return {"skip": "no trace"}
    if trace["escaped"] is not None:
        return {"skip": f"escaped at tick {trace['escaped']}"}
    mine, r = door.twin_frames(geo, d, plane)
    origin = case["origin"]
    where = [tuple(a - o for a, o in zip(p, origin)) for p in pack.cells(case)]
    views: dict = {}
    for k, values in diff.frames(trace):
        if k >= len(mine):
            break
        for i, value in enumerate(values):
            key = value if isinstance(value, int) else tuple(value)
            if key not in views:
                views[key] = g1.view(*diff.cell(value))
            theirs, ours = views[key], mine[k].get(where[i], g1.AIR)
            if theirs != ours:
                return {"frames": len(mine), "tick": k, "cell": list(where[i]), "server": repr(theirs), "twin": repr(ours)}
    return {"frames": len(mine), "same": True}


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("frontiers", nargs="+")
    ap.add_argument("--oracle")
    ap.add_argument("--sat", default="dsat4")
    ap.add_argument("--top", type=int, default=0, help="the first K entries of each frontier (0: all)")
    ap.add_argument("--replay-only", action="store_true")
    ap.add_argument("--trim", action="store_true", help="trim each entry on the twin first")
    ap.add_argument("--tag", default="sample")
    ap.add_argument("--planes", nargs="+", default=["wall_x", "wall_z"], choices=list(g1.PLANES))
    ap.add_argument("--out", default=str(HERE / "results"))
    a = ap.parse_args(argv)

    entries = []
    for f in a.frontiers:
        fr = json.loads(Path(f).read_text())["frontier"]
        entries += fr[:a.top] if a.top else fr
    if a.trim:  # the twin's greedy trim, then the same checks on what it leaves
        for e in entries:
            geo, d = door.from_json(e["cand"])
            t = door.trim(geo, d)
            r = door.score(geo, t)
            e.update(box=r["box"], pistons=r["pistons"], open_t=r["open_t"], close_t=r["close_t"], cand=door.to_json(geo, t),
                     picture=door.picture(geo, t, (r["r0"], r["c0"], r["r1"], r["c1"])), commands=door.commands(t, geo))
    out = []
    for e in entries:
        rp = replay(e)
        out.append({"geo": e["cand"]["geo"], "box": e["box"], "pistons": e["pistons"], "open_t": e["open_t"],
                    "close_t": e["close_t"], "replay": rp, "cand": e["cand"], "picture": e.get("picture"),
                    "commands": e.get("commands")})
        geo, d = door.from_json(e["cand"])
        out[-1]["planes"] = [p for p in a.planes if not d.fire or door.as_drivers(geo, d, p)["same"]]
        print(f"{e['cand']['geo']} box {e['box']} pistons {e['pistons']} ticks {e['open_t']}+{e['close_t']}: replay {rp}"
              f", placeable on {out[-1]['planes']}")
    if not a.replay_only:
        sys.path.insert(1, a.oracle)
        from redstone.oracle import client, diff, pack
        cases, keys = [], []
        side = max(max(e["geo"][0], e["geo"][1]) + 2 * e["geo"][2] + 2 for e in out)
        free = slots(side)
        for n, e in enumerate(out):
            geo, d = door.from_json(e["cand"])
            for plane in e["planes"]:
                cases.append(door.case(geo, d, plane, free[len(cases)]))
                keys.append((n, plane, geo, d))
        assert len(cases) <= len(free), (len(cases), len(free))
        t = time.time()
        report = client.run(a.sat, {"cases": cases, "subject": None, "runs": [{"cases": list(range(len(cases))), "traces": True}]})
        run = report["runs"][0]
        for j, (n, plane, geo, d) in enumerate(keys):
            out[n].setdefault("server", {})[plane] = compare(geo, d, plane, cases[j], run.get("traces", {}).get(str(j)), diff, pack)
        print(f"{len(cases)} cases on {a.sat}: {time.time() - t:.1f}s")
    for e in out:
        e["confirmed"] = e["replay"]["twin"] and e["replay"]["fire"] and (
            a.replay_only or (bool(e["planes"]) and all(v.get("same") for v in e.get("server", {}).values())))
    summary = {"sat": None if a.replay_only else a.sat, "entries": len(out), "replayed_ok": sum(e["replay"]["twin"] and e["replay"]["fire"] for e in out),
               "server_same": None if a.replay_only else sum(bool(e.get("server")) and all(v.get("same") for v in e["server"].values()) for e in out),
               "confirmed": sum(e["confirmed"] for e in out), "results": out}
    dest = Path(a.out) / f"door_authority_{a.tag}.json"
    dest.write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}))
    for e in out:
        if not a.replay_only and not e["planes"]:
            print("NOT PLACEABLE", e["geo"], e["box"], "its events flag or move otherwise as driver commands")
        elif "server" in e and not all(v.get("same") for v in e["server"].values()):
            print("DIFFERS", e["geo"], e["box"], e["server"])
    return 0 if summary["confirmed"] == len(out) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
