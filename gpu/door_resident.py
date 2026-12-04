"""The resident door search's --resume: the arguments of the next chunk, printed for scripts.jobs.

    python -m scripts.jobs start door_resident gpu/gpurun --jobs 2 --gpus --resume 'python3 door_resident.py' -- sh door_resident.sh

Chunk k (k = $JOB_RESTARTS) runs ROTATION[k % len] for SECONDS with seed 0x5EED + k. On odd rounds
through the rotation an entry instead starts every restart from the best hit so far of its doorway
size (any options), perturbed. Every chunk writes its own door_frontier_*_<seed>.json in this folder.
"""

import glob
import json
import os

SECONDS = 600
ROTATION = [  # (w, h, m, options)
    (3, 3, 2, "--mat 4"), (3, 3, 3, "--mat 4 --phase 24 --deep 1"), (4, 4, 4, "--mat 4"), (4, 4, 4, "--mat 2"),
    (4, 4, 4, "--mat 4 --phase 24 --deep 1"), (5, 5, 4, "--mat 4"), (4, 4, 4, "--mat 2 --phase 32"),
    (3, 3, 3, "--mat 4 --phase 32"), (4, 4, 4, "--mat 4 --phase 32 --deep 1"), (5, 5, 4, "--mat 4 --phase 24 --deep 1"),
    (4, 4, 4, "--mat 2 --phase 24 --deep 1"), (5, 5, 4, "--mat 2 --phase 32 --deep 1"),
]


def best(w, h):
    """The best hit so far of a w x h doorway: lowest (box, pistons, ticks)."""
    found = []
    for f in glob.glob("door_frontier_*.json"):
        try:
            j = json.load(open(f))
        except (OSError, ValueError):
            continue
        if list(j["geo"][:2]) != [w, h]:
            continue
        found += [(tuple(e["point"]), f, k) for k, e in enumerate(j["frontier"])]
    if not found:
        return None
    _, f, k = min(found)
    path = f"door_best_{w}x{h}.json"
    json.dump(json.load(open(f))["frontier"][k]["cand"], open(path, "w"))
    return path


k = int(os.environ.get("JOB_RESTARTS", "0"))
w, h, m, opts = ROTATION[k % len(ROTATION)]
seed = 0x5EED + k
args = f"--geo {w} {h} {m} --seconds {SECONDS} --chains 41984 --miss 3000 --seed {seed:#x} {opts}"
if (k // len(ROTATION)) % 2 and (b := best(w, h)):
    args += f" --from {b} --perturb 4"
print(args)
