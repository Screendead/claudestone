"""The resident door search: the arguments of its next chunk, and the server check of its stone hits.

    python -m scripts.jobs start door_resident gpu/gpurun --jobs 2 --gpus --resume 'python3 door_resident.py' -- sh door_resident.sh
    python gpu/door_resident.py check gpu/gpurun --sat dsatN     (from the repository root)

As --resume (no arguments, cwd the staging folder): chunk k runs ROTATION[k % len] for SECONDS with
seed 0x5EED + k. k comes from resident_next in the folder (else $JOB_RESTARTS) and is advanced there,
so a restarted job goes on with new seeds instead of repeating old chunks. Stone doorways are what the
record rules' default door blocks allow, so they take 8 of every 10 chunks; a BEST entry starts every
restart from the best stone hit so far of its size (else the hand-built 3x3), perturbed by K random
moves; its geo and phase are the seed's. Every chunk writes its own door_frontier_*_<seed>.json in
the folder. Before each chunk, every stone hit in those files not yet queued is appended to
stone_queue.json.

check: queues as above, then runs door_authority.py --trim on every queued hit not yet in
stone_checked.json, on the given Docker satellite (started for the check if it was down, and stopped
after), and records each verdict in stone_checked.json. Results go to gpu/results as door_authority
files tagged resident_stone_<date>.
"""

import glob
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SECONDS = 600
STONE = 2
ROTATION = [  # (w, h, m, options); no --mat is a stone doorway, BEST K starts from the best stone hit after K moves
    (3, 3, 4, "--phase 32 --deep 1"), (3, 3, 4, "BEST 4"), (4, 4, 4, "--mat 4"),
    (3, 3, 4, "--phase 24 --deep 1"), (3, 3, 4, "BEST 8"), (3, 3, 3, "--phase 32 --deep 1"),
    (3, 3, 4, "--phase 32"), (4, 4, 4, "--mat 4 --phase 24 --deep 1"), (3, 3, 4, "BEST 16"), (3, 3, 4, "--phase 24"),
]
FALLBACK = {(3, 3): "door_3x3_hand.json"}
QUEUE, CHECKED = "stone_queue.json", "stone_checked.json"


def stone(cand, w, h, m):
    cells = cand["cells"]
    return all(cells.get(str((m + 1 + r) * 16 + m + 1 + c)) == STONE for r in range(h) for c in range(w))


def stone_hits(folder: Path):
    """(file, entry) for every frontier entry with a stone doorway."""
    for f in sorted(folder.glob("door_frontier_*.json")):
        try:
            j = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        for e in j["frontier"]:
            g = e["cand"]["geo"]
            if stone(e["cand"], g[0], g[1], g[2]):
                yield f.name, e


def key_of(cand) -> str:
    return hashlib.sha256(json.dumps(cand, sort_keys=True).encode()).hexdigest()[:16]


def load(path: Path) -> list:
    return json.loads(path.read_text()) if path.exists() else []


def queue(folder: Path) -> list:
    """Appends the stone hits not yet queued to the queue; returns the whole queue."""
    q = load(folder / QUEUE)
    have = {x["key"] for x in q}
    new = 0
    for name, e in stone_hits(folder):
        k = key_of(e["cand"])
        if k not in have:
            have.add(k)
            q.append({"key": k, "file": name, "queued": round(time.time()), "entry": e})
            new += 1
    if new:
        (folder / QUEUE).write_text(json.dumps(q, indent=1) + "\n")
    print(f"stone queue: {new} new, {len(q)} in all", file=sys.stderr)
    return q


def best(w, h):
    """The best stone hit so far of a w x h doorway (lowest box, pistons, ticks), as a seed file."""
    found = []
    for f in glob.glob("door_frontier_*.json"):
        try:
            j = json.load(open(f))
        except (OSError, ValueError):
            continue
        if list(j["geo"][:2]) != [w, h]:
            continue
        found += [(tuple(e["point"]), e["cand"]) for e in j["frontier"] if stone(e["cand"], w, h, e["cand"]["geo"][2])]
    if not found:
        return FALLBACK.get((w, h))
    path = f"door_best_{w}x{h}.json"
    json.dump(min(found, key=lambda x: x[0])[1], open(path, "w"))
    return path


def resume() -> None:
    try:
        queue(Path("."))
    except Exception as e:  # a bad queue must not stop the search
        print(f"stone queue failed: {e}", file=sys.stderr)
    nxt = Path("resident_next")
    k = int(nxt.read_text()) if nxt.exists() else int(os.environ.get("JOB_RESTARTS", "0"))
    nxt.write_text(f"{k + 1}\n")
    w, h, m, opts = ROTATION[k % len(ROTATION)]
    seed = 0x5EED + k
    args = f"--geo {w} {h} {m} --seconds {SECONDS} --chains 41984 --miss 3000 --seed {seed:#x} "
    args += f"--from {best(w, h)} --perturb {opts.split()[1]}" if opts.startswith("BEST") else opts
    print(args)


def check(argv) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="door_resident.py check")
    ap.add_argument("folder", type=Path)
    ap.add_argument("--sat", required=True)
    a = ap.parse_args(argv)
    q = queue(a.folder)
    done = load(a.folder / CHECKED)
    seen = {x["key"] for x in done}
    todo = [x for x in q if x["key"] not in seen]
    if not todo:
        print("no stone hits waiting")
        return 0
    here = Path(__file__).resolve().parent
    tag = f"resident_stone_{time.strftime('%Y%m%d_%H%M%S')}"
    pending = a.folder / "stone_pending.json"
    pending.write_text(json.dumps({"frontier": [x["entry"] for x in todo]}) + "\n")
    sys.path.insert(0, ".")
    from redstone import docker_sats
    sat = docker_sats.BY_NAME[a.sat]
    started = not sat.is_up()
    if started:
        print(sat.start())
    try:
        p = subprocess.run([sys.executable, str(here / "door_authority.py"), str(pending), "--trim", "--oracle", ".",
                            "--sat", a.sat, "--tag", tag])
    finally:
        if started:
            print(sat.stop())
    out = here / "results" / f"door_authority_{tag}.json"
    if not out.exists():
        print(f"door_authority wrote nothing (exit {p.returncode}); the queue is unchanged")
        return 1
    results = json.loads(out.read_text())["results"]
    for x, r in zip(todo, results):
        done.append({"key": x["key"], "file": x["file"], "checked": round(time.time()), "sat": a.sat, "result": out.name,
                     "confirmed": r["confirmed"], "geo": r["geo"], "box": r["box"], "pistons": r["pistons"],
                     "open_t": r["open_t"], "close_t": r["close_t"]})
    (a.folder / CHECKED).write_text(json.dumps(done, indent=1) + "\n")
    print(f"{len(todo)} checked, {sum(r['confirmed'] for r in results)} confirmed: {out}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["check"]:
        sys.exit(check(sys.argv[2:]))
    resume()
