"""The tree walk against the affine walk, draw by draw (docs/research/door_compose.md, "The refill tree walk").

    python -m scripts.probe.tree_gate AFFINE.jsonl TREE.jsonl [NOSUPPORT.jsonl]

AFFINE: `probe CASE --k K ... --support --verdict-hash --keep-hits <all>` (whole space, no budget).
TREE: `probe CASE --k K ... --walk tree --expand --verdict-hash` on the same draws.
NOSUPPORT (optional): the same with `--no-support`, which must equal the affine walk outright.
Per draw: the tree's hits are the affine walk's legal hits, its fail-tick histogram and refused
count are the legal candidates', its verdict hash (a sum over every legal candidate of a hash of
its index and verdict) is theirs, covered + filtered is the space, and filtered is the affine
walk's count of illegal candidates. Prints one line per k and exits 1 on any difference.
"""

import json
import sys
from collections import defaultdict


def lines(path):
    out = {}
    for line in open(path):
        d = json.loads(line)
        if "fewer" in d:
            continue
        out[(d["k"], d["seed"], d["draw"])] = d
    return out


def main(argv):
    affine, tree = lines(argv[0]), lines(argv[1])
    nosup = lines(argv[2]) if len(argv) > 2 else {}
    bad = 0
    tally = defaultdict(lambda: defaultdict(int))

    def fail(key, what):
        nonlocal bad
        bad += 1
        print(f"draw {key}: {what}")

    for key, a in sorted(affine.items()):
        t = tree.get(key)
        if t is None:
            fail(key, "no tree line")
            continue
        assert a["complete"] and a["evaluated"] == a["space"], f"{key}: the affine walk must cover the whole space"
        assert len(a["hit_list"]) == a["hits"], f"{key}: rerun the affine walk with --keep-hits >= {a['hits']}"
        for f in ("slots", "original", "space", "alphabet"):
            if a[f] != t[f]:
                fail(key, f"{f} differs")
        if not t["complete"]:
            fail(key, "tree walk incomplete")
        legal = {tuple(h) for h, ok in zip(a["hit_list"], a["hit_legal"]) if ok}
        removed = sum(1 for ok in a["hit_legal"] if not ok)
        got = {tuple(h) for h in t["expanded"]}
        if got != legal:
            fail(key, f"hit sets differ: {len(got - legal)} only in the tree walk, {len(legal - got)} only in the affine walk")
        checks = [
            ("covered + filtered", t["covered"] + t["filtered"], a["space"]),
            ("filtered", t["filtered"], a["filtered"]),
            ("hits", t["hits"], a["legal_hits"]),
            ("hits + removed", t["hits"] + removed, a["hits"]),
            ("refused", t["refused"], a["legal_refused"]),
            ("fail_tick", t["fail_tick"], a["legal_fail_tick"]),
            ("verdict_hash", t["verdict_hash"], a["verdict_hash"]),
        ]
        for name, x, y in checks:
            if x != y:
                fail(key, f"{name}: tree {x if name != 'fail_tick' else '...'} affine {y if name != 'fail_tick' else '...'}")
        n = nosup.get(key)
        if n is not None:
            if {tuple(h) for h in n["expanded"]} != {tuple(h) for h in a["hit_list"]}:
                fail(key, "--no-support hit set differs from the affine walk's")
            for name, x, y in [("covered", n["covered"], a["space"]), ("filtered", n["filtered"], 0), ("fail_tick", n["fail_tick"], a["fail_tick"]), ("refused", n["refused"], a["refused"])]:
                if x != y:
                    fail(key, f"--no-support {name} differs")
        s = tally[key[0]]
        s["draws"] += 1
        s["space"] += a["space"]
        s["filtered"] += t["filtered"]
        s["hits_affine"] += a["hits"]
        s["hits_tree"] += t["hits"]
        s["hits_removed"] += removed
        s["refused"] += a["refused"]
        s["nosupport_draws"] += n is not None
        s["affine_seconds"] += a["seconds"]
        s["tree_seconds"] += t["seconds"]
    for k, s in sorted(tally.items()):
        print(f"k={k}: " + ", ".join(f"{name} {v:.6g}" if isinstance(v, float) else f"{name} {v}" for name, v in s.items()))
    print("PASS" if bad == 0 else f"FAIL: {bad} differences")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
