"""The curve from the searcher's JSON lines (files or job logs): per k, candidates evaluated
before the first working assignment, distinct working assignments, and two extrapolations to
the whole door (k = every slot).

- log-linear: per k the pooled hit rate p (hits over candidates evaluated, every draw, budgeted
  ones included; with no hit, p < 3/evaluated at 95%), and a least-squares line of log10(1/p),
  the expected candidates to the first hit in a random order, on k.
- independent cells: k = 1 gives each slot's working-state count w; if cells were independent a
  draw's working count would be the product of its slots' w. The measured k = 2 and 4 counts
  check that, and the product over every slot gives the whole door's odds per candidate.
"""

import json
import math
from collections import defaultdict
from pathlib import Path


def load(paths) -> list[dict]:
    """One entry per (k, seed, draw), its shards merged; `complete` only if every shard is in."""
    parts = defaultdict(dict)
    for path in paths:
        for line in Path(path).read_text().splitlines():
            if not line.startswith('{"k"'):
                continue
            r = json.loads(line)
            parts[(r["k"], r["seed"], r["draw"])][r.get("shard", 0)] = r
    out = []
    for (k, seed, draw), shards in sorted(parts.items()):
        rs = list(shards.values())
        n = rs[0].get("shards", 1)
        firsts = [r["first_hit"] for r in rs if r["first_hit"] is not None]
        out.append({
            "k": k, "seed": seed, "draw": draw, "slots": rs[0]["slots"], "original": rs[0]["original"],
            "space": rs[0]["space"], "alphabet": rs[0]["alphabet"],
            "evaluated": sum(r["evaluated"] for r in rs), "refused": sum(r["refused"] for r in rs),
            "hits": sum(r["hits"] for r in rs), "first_hit": min(firsts) if firsts else None,
            "complete": len(rs) == n and all(r["complete"] for r in rs),
            "hit_list": [h for r in rs for h in r["hit_list"]],
            "seconds": sum(r["seconds"] for r in rs),
        })
    return out


def gmean(xs):
    return 10 ** (sum(math.log10(x) for x in xs) / len(xs)) if xs else float("nan")


def cmd_fit(a):
    rows = load(a.results)
    by_k = defaultdict(list)
    for r in rows:
        by_k[r["k"]].append(r)
    print("k  draws  complete  space      to-first-hit (geo mean, median)  censored  distinct hits (geo mean, min..max)  refused  cpu-s")
    points = []
    for k in sorted(by_k):
        rs = by_k[k]
        firsts = [r["first_hit"] + 1 for r in rs if r["first_hit"] is not None]
        censored = [r["evaluated"] for r in rs if r["first_hit"] is None]
        complete = [r for r in rs if r["complete"]]
        hits = [r["hits"] for r in complete]
        med = sorted(firsts)[len(firsts) // 2] if firsts else None
        refused = sum(r["refused"] for r in rs) / max(1, sum(r["evaluated"] for r in rs))
        print(f"{k:<2} {len(rs):<6} {len(complete):<9} {rs[0]['space']:<10.3g} {gmean(firsts):<12.4g} {med!s:<20} "
              f"{len(censored)} (>= {min(censored) if censored else 0:.3g})  {gmean(hits):<10.4g} "
              f"{min(hits) if hits else '-'}..{max(hits) if hits else '-'}  {refused:.2%}  {sum(r['seconds'] for r in rs):.0f}")
        evaluated = sum(r["evaluated"] for r in rs) - sum(r["refused"] for r in rs)
        found = sum(r["hits"] for r in rs)
        if found:
            points.append((k, math.log10(evaluated / found)))
            print(f"   pooled: {found} hits in {evaluated:.3g} judged candidates, 1 in {evaluated / found:.3g}")
        else:
            print(f"   pooled: no hit in {evaluated:.3g} judged candidates, 1 in more than {evaluated / 3:.3g} (95%)")
    if len({k for k, _ in points}) >= 2:
        n = len(points)
        mx = sum(k for k, _ in points) / n
        my = sum(y for _, y in points) / n
        b = sum((k - mx) * (y - my) for k, y in points) / sum((k - mx) ** 2 for k, _ in points)
        c = my - b * mx
        print(f"\nlog-linear fit: log10(candidates per hit) = {c:.3f} + {b:.3f} k   (x{10 ** b:.1f} per slot)")
        for k in (4, 8, 16, 32):
            print(f"  k = {k}: 10^{c + b * k:.1f}")
        if a.whole:
            print(f"  k = {a.whole} (whole door): 10^{c + b * a.whole:.0f}")
    singles = {}
    for r in by_k.get(1, []):
        if r["complete"]:
            singles[tuple(r["slots"][0])] = r["hits"]
    if singles:
        A = by_k[1][0]["alphabet"]
        print(f"\nk = 1 over {len(singles)} slots: working states per slot, of {A}: "
              + ", ".join(f"{w}: {n}" for w, n in sorted(_count(singles.values()).items())))
        for k in sorted(by_k):
            if k == 1:
                continue
            ratios = [r["hits"] / math.prod(singles[tuple(s)] for s in r["slots"]) for r in by_k[k]
                      if r["complete"] and all(tuple(s) in singles for s in r["slots"])]
            if ratios:
                print(f"  k = {k}: measured / independent-cells product over {len(ratios)} draws: geo mean {gmean(ratios):.3g}, "
                      f"range {min(ratios):.3g}..{max(ratios):.3g}")
        odds = sum(math.log10(A / w) for w in singles.values())
        print(f"  independent cells, whole door ({len(singles)} slots): one candidate in 10^{odds:.0f} works "
              f"(blind space 10^{len(singles) * math.log10(A):.0f})")


def _count(xs):
    out = defaultdict(int)
    for x in xs:
        out[x] += 1
    return out
