"""Does a candidate's run depend on what ran before it in the same game? (Game.reset)

    python -m game.independence [--rts N]

The candidate holds what carries state between runs: a primed TNT (random push, random blast
rays) in a dirt shell, a minecart on powered rails, sand that falls, a torch clock fast enough to
burn out, a daylight detector (game-time phase), and a layer of decaying leaves under random
ticks. Predecessors leave a primed TNT mid-fuse, minecarts and falling sand in flight, pistons
mid-move, pending repeater ticks, the torch's toggle history and a different game-time phase.
The candidate's frames (every block, block entities, and every entity's position, motion and
fuse) are compared: fresh game against fresh game, and after each predecessor in one game."""

import argparse
import os
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from game.game import Game  # noqa: E402

DROPS = [os.environ.get("DROPS", "true")]
O = (1000, 56, 1000)
AREA = [O[0] - 16, O[1], O[2] - 16, O[0] + 40, O[1] + 24, O[2] + 40]
BOX = [O[0] - 8, O[1] - 2, O[2] - 8, O[0] + 30, O[1] + 10, O[2] + 22]
FLOOR = f"fill {AREA[0]} {O[1] - 8} {AREA[2]} {AREA[3]} {O[1] - 1} {AREA[5]} sandstone strict"


def at(x, y, z) -> str:
    return f"{O[0] + x} {O[1] + y} {O[2] + z}"


def candidate() -> tuple[list[str], dict[str, list[str]]]:
    place = [FLOOR,
             f"fill {at(-6, 0, -6)} {at(6, 8, 6)} dirt hollow", f"setblock {at(0, 1, 0)} tnt",  # TNT in a dirt shell
             *[f"setblock {at(10 + i, 0, 0)} stone" for i in range(12)],                       # minecart on powered rails
             *[f"setblock {at(10 + i, 1, 0)} powered_rail[shape=east_west]" for i in range(12)],
             f"setblock {at(10, 0, -1)} redstone_block",
             f"setblock {at(10, 4, 4)} sand",                                                    # sand over air
             f"setblock {at(14, 0, 4)} stone", f"setblock {at(14, 1, 4)} redstone_torch",        # torch clock: burnout
             f"setblock {at(15, 1, 4)} repeater[facing=west,delay=1]", f"setblock {at(16, 1, 4)} stone",
             f"setblock {at(16, 2, 4)} redstone_wire", f"setblock {at(15, 2, 4)} stone", f"setblock {at(14, 2, 4)} redstone_wire",
             f"setblock {at(18, 0, 8)} daylight_detector", f"setblock {at(18, 0, 9)} redstone_lamp",
             f"fill {at(0, 9, 10)} {at(15, 9, 21)} oak_leaves[persistent=false,distance=7]"]  # decays on random ticks
    inputs = {"0": [f"summon minecart {at(10.5, 1, 0.5)}", f"setblock {at(10, 5, 4)} air"],
              "5": [f"setblock {at(1, 1, 0)} redstone_block"]}
    return place, inputs


def predecessors() -> list[tuple[str, list[str], dict[str, list[str]], int]]:
    """(name, placement, inputs, ticks): each stops with something under way."""
    busy = [FLOOR,
            f"setblock {at(0, 1, 0)} tnt", f"setblock {at(0, 1, 1)} redstone_block",          # TNT lit, cut off at tick 30
            *[f"summon minecart {at(10.5 + i, 1, 0.5)} {{Motion:[0.6,0.0,0.0]}}" for i in range(4)],
            *[f"setblock {at(i, 6, 4)} sand" for i in range(8, 20)],                           # sand rain
            f"setblock {at(14, 1, 4)} redstone_torch", f"setblock {at(13, 1, 4)} sticky_piston[facing=west]",
            f"setblock {at(12, 1, 4)} slime_block",
            *[f"setblock {at(2 + i, 1, 8)} repeater[facing=west,delay=4]" for i in range(8)],
            f"setblock {at(10, 1, 8)} redstone_block"]
    clock = [FLOOR, f"setblock {at(14, 0, 4)} stone", f"setblock {at(14, 1, 4)} redstone_torch",
             f"setblock {at(15, 1, 4)} repeater[facing=west,delay=1]", f"setblock {at(16, 1, 4)} stone",
             f"setblock {at(16, 2, 4)} redstone_wire", f"setblock {at(15, 2, 4)} stone", f"setblock {at(14, 2, 4)} redstone_wire",
             f"fill {at(0, 9, 10)} {at(15, 9, 21)} oak_leaves[persistent=false,distance=7]"]
    return [("busy", busy, {"3": [f"setblock {at(13, 0, 4)} redstone_block"]}, 30),
            ("clock and leaves", clock, {}, 57),
            ("long idle", [FLOOR], {}, 1013)]


def job(place, inputs, ticks, entities=True) -> dict:
    return {"reset": AREA, "place": place, "inputs": inputs, "box": BOX, "be": ["moving_piston", "comparator"],
            "ticks": ticks, "entities": entities}


def first_difference(a: dict, b: dict, ticks: int) -> str | None:
    """The first tick at which two runs' blocks or entities differ, and how."""
    def frames(r):
        now, at, rows = list(r["first"]), 0, dict((k, v) for k, v in r["entities"])
        ents = []
        for k in range(ticks + 1):
            while at < len(r["changes"]) and r["changes"][at][0] == k:
                now[r["changes"][at][1]] = r["changes"][at][2]
                at += 1
            ents = rows.get(k, ents)
            yield [r["palette"][c] for c in now], ents
    for k, ((fa, ea), (fb, eb)) in enumerate(zip(frames(a), frames(b))):
        if fa != fb:
            i = next(i for i, (x, y) in enumerate(zip(fa, fb)) if x != y)
            return f"tick {k}: cell {i} {fa[i]} / {fb[i]}"
        if ea != eb:
            return f"tick {k}: entities {ea[:2]} / {eb[:2]}"
    return None


def digest(reply: dict) -> str:
    keep = {k: reply[k] for k in ("palette", "first", "changes", "entities")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


def fresh(rts: int) -> Game:
    g = Game()
    g.cmd(f"gamerule random_tick_speed {rts}")
    g.cmd(f"gamerule block_drops {DROPS[0]}")
    g.forceload(AREA[0] - 16, AREA[2] - 16, AREA[3] + 16, AREA[5] + 16)
    return g


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rts", type=int, default=3)
    ap.add_argument("--ticks", type=int, default=200)
    a = ap.parse_args(argv)
    place, inputs = candidate()
    runs: dict[str, str] = {}
    stats, replies = {}, {}
    for n in (1, 2):
        g = fresh(a.rts)
        r = g.case(job(place, inputs, a.ticks))
        runs[f"fresh game {n}"] = digest(r)
        replies[f"fresh game {n}"] = r
        stats[f"fresh game {n}"] = {"changes": len(r["changes"]), "entity rows": len(r["entities"]),
                                    "entities at end": len(r["entities"][-1][1]) if r["entities"] else 0}
        g.close()
    g = fresh(a.rts)
    for name, p, i, t in predecessors():
        g.case(job(p, i, t))
        r = g.case(job(place, inputs, a.ticks))
        runs[f"after {name}"] = digest(r)
        replies[f"after {name}"] = r
    r = g.case(job(place, inputs, a.ticks))
    runs["after itself"] = digest(r)
    replies["after itself"] = r
    g.close()
    same = len(set(runs.values())) == 1
    base = replies["fresh game 1"]
    diffs = {name: first_difference(base, r, a.ticks) for name, r in replies.items()}
    print(json.dumps({"random_tick_speed": a.rts, "block_drops": DROPS[0], "ticks": a.ticks, "same": same, "runs": runs,
                      "first difference from fresh game 1": diffs, "stats": stats}, indent=1))
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
