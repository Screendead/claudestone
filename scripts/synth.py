"""Door synthesis on the plane machine (docs/research/door_synthesis.md).

    python -m scripts.synth admit --random N [--seed S] [--profile P] [--size 8] [--ticks 60]   # random walls
    python -m scripts.synth admit --spec PATH...        # one-plane door specs, two cycles
    python -m scripts.synth admit --mechanics NAME...   # library/mechanics specs, test by test
    python -m scripts.synth symbolic --random N [--seed S] [--profile P]   # the machine with variables against itself with bools
    python -m scripts.synth size W H TICKS [--slots 3,3,3]   # variables and clauses per tick of a free W x H box

`admit` runs the machine with every cell pinned against redsim, every cell on every tick: a case is
admitted, refused (the machine's forbid rules, by name) or a mismatch (a fault in the machine; exit 1).
"""

import argparse
import collections
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "redsim" / "py"))

from redstone import fileformat, library  # noqa: E402
from redstone.synth import circuit, plane, ref  # noqa: E402


def show(case):
    return "\n".join(" ".join(f"{case['cells'].get((x, y), '.'):>3}" for x in range(case["w"])) for y in reversed(range(case["h"])))


def admit_random(args):
    counts, why, shown, activity = collections.Counter(), collections.Counter(), 0, []
    for i in range(args.random):
        seed = args.seed * 100003 + i
        case = ref.random_case(seed, args.size, args.size, args.ticks, profile=args.profile)
        verdict, detail, changes = ref.compare(case)
        counts[verdict] += 1
        if verdict == "admitted":
            activity.append(changes)
        if verdict == "refused":
            for name in {name for name, _ in detail[1]}:
                why[name] += 1
        if verdict == "mismatch" and shown < args.show:
            shown += 1
            print(f"case {seed}: mismatch at tick {detail[0]} cell {detail[1]}: machine {detail[2]} reference {detail[3]}")
            print(show(case), "\ninputs", case["inputs"])
    activity.sort()
    print(f"{args.profile}: {dict(counts)}; refusals by rule: {dict(why)}")
    if activity:
        print(f"cell-ticks changed per admitted case: median {activity[len(activity) // 2]}, max {activity[-1]}, total {sum(activity)}")
    return counts["mismatch"] == 0


def admit_specs(args):
    ok = True
    for path in args.spec:
        try:
            verdict, detail, changes = ref.compare_spec(fileformat.load(path), [5, 85, 165, 245], 330)
        except ValueError as e:
            verdict, detail, changes = "refused", str(e), 0
        print(f"{Path(path).name}: {verdict}{'' if detail is None else ' ' + str(detail)[:300]} ({changes} cell-ticks changed)")
        ok &= verdict != "mismatch"
    return ok


def admit_mechanics(args):
    ok = True
    for name in args.mechanics:
        spec = fileformat.load(library.path_of(name))
        results = [ref.compare_test(spec, t) for t in spec.tests]
        for t, r in zip(spec.tests, results):
            if r[0] != "admitted":
                print(f"    {name} :: {t['name'][:60]}: {r[0]} {str(r[1])[:200]}")
        print(f"{name}: {sum(r[0] == 'admitted' for r in results)} of {len(results)} tests admitted, {sum(r[2] for r in results)} ticks compared")
        ok &= all(r[0] != "mismatch" for r in results)
    return ok


def symbolic(args):
    import random
    bad = 0
    for i in range(args.random):
        seed = args.seed * 100003 + i
        case = ref.random_case(seed, 5, 5, 20, margin=2, profile=args.profile)
        rng = random.Random(seed)
        frames = [fr for _, fr, _ in ref.run_machine(case) if fr]
        active = sorted({p for a, b in zip(frames, frames[1:]) for p in a if a[p] != b[p] and case["cells"].get(p, "AIR") not in ("OS", "AIR")})
        cells = active or sorted(p for p, k in case["cells"].items() if k != "OS")
        free = rng.sample(cells, min(3, len(cells)))
        alts = rng.sample([k for k in plane.DESIGN_KINDS if k not in ("OS", "AIR")], 2) + ["AIR"]
        diff = ref.symbolic_check(case, free, alts)
        if diff:
            bad += 1
            print(f"case {seed}: free {free} over {alts}: differs at tick {diff[0]}: {diff[1:]}")
            print(show(case))
    print(f"{args.random} cases, {bad} where variables and bools disagree")
    return bad == 0


def size(args):
    c = circuit.use(circuit.Circuit())
    w, h = args.w + 2, args.h + 2
    kinds = [k for k in plane.DESIGN_KINDS if k != "OS"]
    design = {(x, y): {"AIR": True} if x in (0, w - 1) or y in (0, h - 1) else {"OS": True} if (x, y) == (1, 1) else {k: c.var() for k in kinds}
              for x in range(w) for y in range(h)}
    ring = [p for p in design if p[0] in (0, w - 1) or p[1] in (0, h - 1)]
    st, t0 = plane.initial(design), time.time()
    for t in range(args.ticks):
        n0, c0 = c.n, len(c.clauses)
        st, _ = plane.step(st, {(1, 1): t == 1}, ring, slots=tuple(int(x) for x in args.slots.split(",")))
        print(f"tick {t}: +{c.n - n0} variables, +{len(c.clauses) - c0} clauses, {time.time() - t0:.1f} s")
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("admit")
    a.add_argument("--random", type=int, default=0)
    a.add_argument("--spec", nargs="*", default=[])
    a.add_argument("--mechanics", nargs="*", default=[])
    a.add_argument("--seed", type=int, default=1)
    a.add_argument("--size", type=int, default=8)
    a.add_argument("--ticks", type=int, default=60)
    a.add_argument("--show", type=int, default=1)
    a.add_argument("--profile", default="mixed", choices=sorted(ref.PROFILES))
    y = sub.add_parser("symbolic")
    y.add_argument("--random", type=int, default=20)
    y.add_argument("--seed", type=int, default=1)
    y.add_argument("--profile", default="pistons", choices=sorted(ref.PROFILES))
    z = sub.add_parser("size")
    z.add_argument("w", type=int)
    z.add_argument("h", type=int)
    z.add_argument("ticks", type=int)
    z.add_argument("--slots", default="3,3,3")
    args = ap.parse_args()
    if args.cmd == "size":
        ok = size(args)
    elif args.cmd == "symbolic":
        ok = symbolic(args)
    else:
        ok = (not args.random or admit_random(args)) & admit_specs(args) & admit_mechanics(args)
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
