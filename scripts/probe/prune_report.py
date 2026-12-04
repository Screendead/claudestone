"""Summaries of probe's --touch-stats and --merge-stats output.

usage: python -m scripts.probe.prune_report touch A FILE   (lines: draw cand k touched stop door)
       python -m scripts.probe.prune_report merge FILE     (lines: sample A full to_stop stop_rows passfail refused stop door touched)

touch: an exact walk that branches only on holes a run touches has one leaf per (touched holes,
their letters); a candidate with j untouched holes shares its leaf with A^j - 1 others, so
leaves / candidates = E[A^-j] over uniform candidates, and candidates per simulated run is its
inverse (not E[A^j]).
"""
import random
import sys
from collections import Counter, defaultdict


def touch(a, path):
    rows = [tuple(map(int, l.split())) for l in open(path)]
    k = rows[0][2]

    def report(sel, label):
        if not sel:
            return
        n = len(sel)
        dist = Counter(r[3] for r in sel)
        stops = Counter("works" if r[4] == -1 else "refused" if r[4] == -2 else "stops" for r in sel)
        inv = sum(a ** -(k - r[3]) for r in sel) / n
        naive = sum(a ** (k - r[3]) for r in sel) / n
        by_draw = defaultdict(list)
        for r in sel:
            by_draw[r[0]].append(a ** -(k - r[3]))
        draws = list(by_draw)
        rng = random.Random(1)
        boots = []
        for _ in range(200):
            pick = [rng.choice(draws) for _ in draws]
            vals = [v for d in pick for v in by_draw[d]]
            boots.append(1 / (sum(vals) / len(vals)))
        boots.sort()
        per_draw = sorted(1 / (sum(v) / len(v)) for v in by_draw.values())
        q = lambda xs, p: xs[min(len(xs) - 1, int(p * len(xs)))]
        print(f"{label}: {n} candidates over {len(draws)} draws, k={k}, A={a}; {dict(stops)}")
        print("  touched holes: " + ", ".join(f"{t}: {dist[t] / n:.4f}" for t in range(k + 1)))
        print(f"  mean touched {sum(r[3] for r in sel) / n:.3f}")
        print(f"  candidates per run = 1/E[A^-j] = {1 / inv:.4g}  (bootstrap over draws 5-95%: {q(boots, .05):.4g} .. {q(boots, .95):.4g})")
        print(f"  naive E[A^j] = {naive:.4g}")
        print(f"  per draw 1/E[A^-j]: min {per_draw[0]:.4g}, 10% {q(per_draw, .1):.4g}, median {q(per_draw, .5):.4g}, 90% {q(per_draw, .9):.4g}, max {per_draw[-1]:.4g}")

    report(rows, "all draws")
    report([r for r in rows if r[5] == 0], "draws without a doorway hole")
    report([r for r in rows if r[5] == 1], "draws with a doorway hole")


def merge(path):
    rows = [l.split() for l in open(path)]
    used = [r for r in rows if r[1] != "none"]
    print(f"{len(rows)} samples, {len(rows) - len(used)} with no touched hole (skipped)")
    groups = [("all", used), ("varied hole not in the doorway", [r for r in used if r[8] == "0"]), ("varied hole in the doorway", [r for r in used if r[8] == "1"])]
    groups += [(f"{t} holes touched", [r for r in used if r[9] == str(t)]) for t in sorted({int(r[9]) for r in used})]
    for label, sel in groups:
        if not sel:
            continue
        a = int(sel[0][1])
        n = len(sel)
        ctx = Counter("works" if r[7] == "-1" else "refused" if r[7] == "-2" else "stops" for r in sel)
        print(f"{label}: {n} touched holes, A={a}, contexts {dict(ctx)}, refused letters {sum(int(r[6]) for r in sel) / (n * a):.3%}")
        for col, name in ((2, "full trace + stop row"), (3, "trace to own stop + stop row"), (4, "stop row"), (5, "works/fails")):
            v = sorted(int(r[col]) for r in sel)
            mean = sum(v) / n
            dist = Counter(v)
            q = lambda p: v[min(n - 1, int(p * n))]
            top = ", ".join(f"{c}:{dist[c]}" for c in sorted(dist)[:12])
            print(f"  {name}: mean classes {mean:.2f} (10% {q(.1)}, median {q(.5)}, 90% {q(.9)}, max {v[-1]}); ceiling A/mean = {a / mean:.2f}; counts {top}{' ...' if len(dist) > 12 else ''}")


if __name__ == "__main__":
    if sys.argv[1] == "touch":
        touch(int(sys.argv[2]), sys.argv[3])
    else:
        merge(sys.argv[2])
