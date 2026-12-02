"""Door synthesis on the plane machine (docs/research/door_synthesis.md).

    python -m scripts.synth admit --random N [--seed S] [--show K]   # the machine against redsim on random plane cases
"""

import argparse
import collections

from redstone.synth import ref


def show(case, upto=None):
    rows = []
    for y in reversed(range(case["h"])):
        rows.append(" ".join(f"{case['cells'].get((x, y), '.'):>3}" for x in range(case["w"])))
    return "\n".join(rows)


def admit(args):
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("admit")
    a.add_argument("--random", type=int, default=100)
    a.add_argument("--seed", type=int, default=1)
    a.add_argument("--size", type=int, default=8)
    a.add_argument("--ticks", type=int, default=60)
    a.add_argument("--show", type=int, default=1)
    a.add_argument("--profile", default="mixed", choices=sorted(ref.PROFILES))
    args = ap.parse_args()
    raise SystemExit(0 if {"admit": admit}[args.cmd](args) else 1)


if __name__ == "__main__":
    main()
