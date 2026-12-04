"""The resident door search's --resume: the arguments of the next chunk, printed for scripts.jobs.

    python -m scripts.jobs start door_resident gpu/gpurun --jobs 2 --gpus --resume 'python3 door_resident.py' -- sh door_resident.sh

Chunk k (k = $JOB_RESTARTS) runs ROTATION[k % len] for SECONDS with seed 0x5EED + k. Stone doorways
are what the record rules' default door blocks allow, so they take 8 of every 10 chunks; a
BEST entry starts every restart from the best stone hit so far of its size (else the hand-built
3x3), perturbed by K random moves; its geo and phase are the seed's. Every chunk writes its own door_frontier_*_<seed>.json in this folder.
"""

import glob
import json
import os

SECONDS = 600
STONE = 2
ROTATION = [  # (w, h, m, options); no --mat is a stone doorway, BEST K starts from the best stone hit after K moves
    (3, 3, 4, "--phase 32 --deep 1"), (3, 3, 4, "BEST 4"), (4, 4, 4, "--mat 4"),
    (3, 3, 4, "--phase 24 --deep 1"), (3, 3, 4, "BEST 8"), (3, 3, 3, "--phase 32 --deep 1"),
    (3, 3, 4, "--phase 32"), (4, 4, 4, "--mat 4 --phase 24 --deep 1"), (3, 3, 4, "BEST 16"), (3, 3, 4, "--phase 24"),
]
FALLBACK = {(3, 3): "door_3x3_hand.json"}


def stone(cand, w, h, m):
    cells = cand["cells"]
    return all(cells.get(str((m + 1 + r) * 16 + m + 1 + c)) == STONE for r in range(h) for c in range(w))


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


k = int(os.environ.get("JOB_RESTARTS", "0"))
w, h, m, opts = ROTATION[k % len(ROTATION)]
seed = 0x5EED + k
args = f"--geo {w} {h} {m} --seconds {SECONDS} --chains 41984 --miss 3000 --seed {seed:#x} "
args += f"--from {best(w, h)} --perturb {opts.split()[1]}" if opts.startswith("BEST") else opts
print(args)
