"""How sharp the convergence run's generator is: one fault at a time is written into a copy
of the simulator, and each tier's cases are run on the faulty build and on the real one.

    python redsim/tools/seeded_faults.py [--count 3000] [--seed 0] [--write]

A case on which the two builds' traces differ would have been a difference from the server
too, wherever the real build agrees with the server on that case (which the convergence run
shows). Per fault and tier: how many of the cases differ, and the first that does. A fault no
tier finds in --count cases marks what a clean run of that length does not show. No server
is asked. With --write the table goes to oracle/results/seeded_faults.json.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REDSIM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REDSIM.parent))

from redstone.oracle import generate, redsim  # noqa: E402

# name: (file, text, replacement, what is wrong)
FAULTS = {
    "repeater_delay": ("src/blocks/repeater.rs", 'state.get_int("delay") * 2 }', 'state.get_int("delay") * 2 + 2 }',
                       "a repeater is 2 gt slow"),
    "repeater_priority": ("src/blocks/repeater.rs", "        } else if on {\n            TickPriority::VeryHigh",
                          "        } else if !on {\n            TickPriority::VeryHigh",
                          "a repeater turning off and one turning on swap tick priorities"),
    "comparator_priority": ("src/blocks/repeater.rs", "{ TickPriority::High } else { TickPriority::Normal }",
                            "{ TickPriority::Normal } else { TickPriority::Normal }",
                            "a comparator facing a diode gets no priority"),
    "neighbour_order": ("src/core.rs", "UPDATE_ORDER: [Direction; 6] = [West, East, Down, Up, North, South]",
                        "UPDATE_ORDER: [Direction; 6] = [East, West, Down, Up, North, South]",
                        "neighbour updates go east before west"),
    "shape_order": ("src/core.rs", "UPDATE_SHAPE_ORDER: [Direction; 6] = [West, East, North, South, Down, Up]",
                    "UPDATE_SHAPE_ORDER: [Direction; 6] = [West, East, North, South, Up, Down]",
                    "shape updates go up before down"),
    "push_limit": ("src/blocks/piston.rs", "self.to_push.len() > 12", "self.to_push.len() > 11", "a piston pushes 11 blocks"),
    "slime_honey": ("src/blocks/piston.rs", "if a.is(honey) && b.is(slime) {\n        false",
                    "if a.is(honey) && b.is(slime) {\n        true", "honey sticks to slime, one way round"),
    "observer_delay": ("src/blocks/observer.rs",
                       "        level.set_block_flags(pos, state.set_bool(\"powered\", true), 2);\n"
                       "        level.schedule_tick(pos, observer(), 2, TickPriority::Normal);",
                       "        level.set_block_flags(pos, state.set_bool(\"powered\", true), 2);\n"
                       "        level.schedule_tick(pos, observer(), 4, TickPriority::Normal);",
                       "an observer's pulse lasts 4 gt"),
    "torch_burnout": ("src/blocks/torch.rs", "count() >= 8", "count() >= 9", "a torch burns out after 9 toggles"),
    "tick_order": ("src/ticks.rs", "due.sort_by_key(|t| (t.0, t.1));", "due.sort_by_key(|t| (t.0, std::cmp::Reverse(t.1)));",
                   "scheduled ticks of one priority run in the reverse of the order they were scheduled in"),
    "vacated_order": ("src/blocks/piston.rs",
                      "delete_after_move.iter().map(|(p, s)| (*p, *s)).collect();",
                      "{ let mut v: Vec<(BlockPos, BlockState)> = delete_after_move.iter().map(|(p, s)| (*p, *s)).collect(); v.reverse(); v };",
                      "the cells a piston move leaves are updated in the reverse of their hash order"),
    "dust_order": ("src/blocks/wire.rs", "let order: Vec<BlockPos> = to_update.iter().copied().collect();",
                   "let mut order: Vec<BlockPos> = to_update.iter().copied().collect();\n        order.reverse();",
                   "a dust's neighbours are updated in the reverse of their hash order"),
}


def build(root: Path, target: Path) -> Path:
    subprocess.run(["cargo", "build", "--release", "--quiet", "--bin", "redsim-case"], cwd=root, check=True,
                   env=os.environ | {"CARGO_TARGET_DIR": str(target)})
    return target / "release" / "redsim-case"


def replies(binary: Path, cases: list[dict]) -> list[str]:
    os.environ["REDSIM_CASE"] = str(binary)
    redsim._stop()
    out = []
    for case in cases:
        try:
            reply = redsim.ask(case)
            out.append(json.dumps([reply.get("first"), reply.get("changes"), reply.get("panic"), reply.get("unsupported")]))
        except redsim.Crashed as e:
            out.append(f"crashed: {e}")
    redsim._stop()
    return out


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=3000)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("faults", nargs="*")
    args = parser.parse_args(argv)
    per = 1000  # a batch's cases have a slot each
    cases = {tier: [c for n in range(-(-args.count // per)) for c in generate.batch(args.seed + n, per, tier)][:args.count]
             for tier in generate.TIERS}
    table = {}
    with tempfile.TemporaryDirectory(prefix="redsim-faults-") as tmp:
        work, target = Path(tmp) / "redsim", Path(tmp) / "target"
        shutil.copytree(REDSIM, work, ignore=shutil.ignore_patterns("target", "py", "tests", "jvm"))
        real = {tier: replies(build(work, target), found) for tier, found in cases.items()}
        for name in args.faults or FAULTS:
            file, text, new, what = FAULTS[name]
            source = (work / file).read_text()
            if text not in source:
                raise SystemExit(f"{name}: {file} no longer holds {text!r}")
            (work / file).write_text(source.replace(text, new))
            try:
                faulty = build(work, target)
                row = {"fault": what}
                for tier, found in cases.items():
                    differ = [i for i, (a, b) in enumerate(zip(real[tier], replies(faulty, found))) if a != b]
                    row[tier] = {"differ": len(differ), "first": differ[0] if differ else None}
            finally:
                (work / file).write_text(source)
            table[name] = row
            print(name, json.dumps(row), flush=True)
    missed = [name for name, row in table.items() if not any(row[tier]["differ"] for tier in generate.TIERS)]
    print(f"{len(table) - len(missed)} of {len(table)} faults found in {args.count} cases a tier" + (f"; missed: {', '.join(missed)}" if missed else ""))
    if args.write:
        out = REDSIM.parent / "oracle" / "results" / "seeded_faults.json"
        out.write_text(json.dumps({"count": args.count, "seed": args.seed, "faults": table, "missed": missed}, indent=1, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
