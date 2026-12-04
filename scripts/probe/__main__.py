"""python -m scripts.probe {case,check,fit} ...

  case SPEC OUT [--settle N --cycles N --half N]   write the searcher's case for a door spec
      (REDSTONE_SPEC_PATH finds specs outside library/). Slots: every non-air cell of the build
      but the door's own blocks (--plane: only those in the doorway's plane, the mechanism of a
      one-plane door without its hallway walls). Alphabet: ALPHABET plus every slot's own state, with
      the plain solids folded into one (PLAIN).
  check SPEC RESULTS --server dsatN [--limit N]   run each searcher hit (and, with --misses N,
      a sample of misses) on that Docker satellite and compare the doorway on every tick.
  fit RESULTS...                                    the curve: per k, candidates to the first
      hit and distinct hits, and a log-linear fit extrapolated to the whole door.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from redstone import door as door_mod
from redstone.build import block_id

from . import case as case_mod

FACINGS = ["north", "south", "east", "west", "up", "down"]
H = ["north", "south", "east", "west"]
# Placeable states a blind searcher would try in one cell (all ported by redsim).
ALPHABET = (
    ["air", "stone", "glass", "obsidian", "redstone_block", "slime_block", "honey_block", "note_block",
     "redstone_wire", "redstone_wire[north=side,south=side,east=side,west=side]", "redstone_torch"]
    + [f"redstone_wall_torch[facing={f}]" for f in H]
    + [f"repeater[facing={f},delay={d}]" for f in H for d in range(1, 5)]
    + [f"comparator[facing={f},mode={m}]{{OutputSignal:0}}" for f in H for m in ("compare", "subtract")]
    + [f"observer[facing={f}]" for f in FACINGS]
    + [f"{p}[facing={f}]" for p in ("piston", "sticky_piston") for f in FACINGS]
)
# Full opaque blocks that differ in nothing redstone sees (conduction, pushing, stickiness, note-block
# instrument): a hole tried with each would run the same candidate several times. The door's own blocks
# are never slots, so the doorway check does not tell them apart either.
PLAIN = {"stone", "smooth_stone", "smooth_quartz", "quartz_block", "sandstone"}


def plain(state: str) -> bool:
    name = block_id(state).removeprefix("minecraft:")
    return name in PLAIN or name.endswith("_concrete")


def cmd_case(a):
    spec = case_mod.load_spec(a.spec)
    door_blocks = {f"minecraft:{b}".replace("minecraft:minecraft:", "minecraft:") for b in spec.door.get("blocks", [])}
    (inp,) = spec.inputs.values()
    slots = sorted(p for p, s in spec.build.blocks.items()
                   if p != inp and p not in spec.fixtures and block_id(s) != "minecraft:air" and block_id(s) not in door_blocks)
    if a.plane:
        d = spec.door["doorway"]
        normal = door_mod._axes(d["facing"])[0]
        slots = [p for p in slots if p[normal] == d["origin"][normal]]
    # one plain solid for every hole: the one most of the slots already hold, else ALPHABET's stone
    solid = Counter(block_id(spec.build.blocks[p]) for p in slots if plain(spec.build.blocks[p])).most_common(1)
    alphabet = ALPHABET
    if solid:
        for p in slots:
            if plain(spec.build.blocks[p]):
                spec.build.blocks[p] = solid[0][0]
        alphabet = [s for s in ALPHABET if not plain(s)]
    case_mod.write_case(spec, Path(a.out), slots, alphabet, a.settle, a.cycles, a.half)
    print(f"{a.out}: {len(slots)} slots, alphabet {len(alphabet)} plus the slots' own states"
          + (f" (plain solids as {solid[0][0]})" if solid else ""))


def main():
    ap = argparse.ArgumentParser(prog="python -m scripts.probe")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("case")
    c.add_argument("spec")
    c.add_argument("out")
    c.add_argument("--settle", type=int, default=60)
    c.add_argument("--cycles", type=int, default=2)
    c.add_argument("--half", type=int, default=40)
    c.add_argument("--plane", action="store_true", help="slots in the doorway's plane only")
    k = sub.add_parser("check")
    k.add_argument("spec")
    k.add_argument("case")
    k.add_argument("results", nargs="+")
    k.add_argument("--server", required=True)
    k.add_argument("--limit", type=int, default=50)
    k.add_argument("--misses", type=int, default=0)
    k.add_argument("--seed", type=int, default=1)
    f = sub.add_parser("fit")
    f.add_argument("results", nargs="+")
    f.add_argument("--whole", type=int, help="slots in the whole door, for the extrapolation")
    a = ap.parse_args()
    if a.cmd == "case":
        cmd_case(a)
    elif a.cmd == "check":
        from . import server
        server.cmd_check(a)
    else:
        from . import fit
        fit.cmd_fit(a)


if __name__ == "__main__":
    sys.exit(main())
