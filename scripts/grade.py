"""Grade a door against docs/rules/door-rules.md from its measured door_cycle.

    python -m scripts.grade <spec> [--test NAME] [--json]

Reads the door_cycle result from traces/<spec>/<test>.json, else traces/.game/ (run `scripts.try <spec>` first)
and the spec's blocks, and prints the categories the door qualifies for (section 2.1), the
figures each criterion ranks by (section 4), the less restrictive categories it implies, and
every point where the rules leave the answer open. It judges only what the measurement and the
blocks show; type, symmetry, sync, dentless and the misc restrictions are left to the designer.
"""

import argparse
import itertools
import json
import sys

from redstone import door as door_mod
from redstone import fileformat, library
from redstone.build import block_id, namespaced
from redstone.spec import TRACE_DIR

TIERS = ("SUPER", "FULL", "SEMI", "QUART")  # 2.1.4.1, strongest first
SLIME = {"slime_block", "honey_block"}
GRAVITY = {"sand", "red_sand", "gravel", "anvil", "chipped_anvil", "damaged_anvil", "pointed_dripstone",
           "suspicious_sand", "suspicious_gravel", "dragon_egg", "scaffolding"}
STICKY = {"sticky_piston"} | SLIME
PISTON_PARTS = {"piston", "sticky_piston", "piston_head", "moving_piston"}
TORCH_DUST = {"redstone_wire", "redstone_torch", "redstone_wall_torch"}
INPUT = {"lever", "stone_button", "repeater"}  # repeater: the harness's fixture input
FLUSH_NAMES = {0: "TRAPDOOR", 1: "FLUSH", 2: "DELUXE"}  # 2.1.4.4: door blocks protrude 0 // 1 // 2


def bare(state: str) -> str:
    return block_id(namespaced(state)).removeprefix("minecraft:")


def quartz_like(b: str) -> bool:
    # 5.16 is non-exhaustive; these are the obvious full solid movable blocks.
    return b.endswith(("_concrete", "_wool", "_terracotta", "_planks")) or b in {
        "quartz_block", "stone", "smooth_stone", "white_concrete", "iron_block", "gold_block", "diamond_block"}


def components(spec) -> tuple[list[str], list[str]]:
    """(component restrictions met, notes) from the blocks and entities, fixtures excluded (2.1.6)."""
    fixtures = set(spec.fixtures)
    used = {bare(s) for p, s in spec.build.blocks.items() if p not in fixtures} - {"air"}
    got, notes = [], []
    if not used & (SLIME | GRAVITY):
        got.append("NO SLIME // HONEY // GRAVITY BLOCKS")
    if not used & STICKY:
        got.append("NO STICKY PISTONS")
    if "observer" not in used:
        got.append("NO OBSERVERS")
    if "note_block" not in used:
        got.append("NO NOTE BLOCKS")
    if not spec.build.entities:
        got.append("NO ENTITIES")
    rest = {b for b in used - PISTON_PARTS - INPUT if not quartz_like(b)}
    if rest <= TORCH_DUST:
        got.append("TORCH AND DUST ONLY")
    if rest <= {"redstone_block"}:
        got.append("REDSTONE BLOCK ONLY")
    notes.append("NO CLOCKS, NO FLYING MACHINES, CONTAINED, ZOMBA-/ZOMBI- and the 2.1.7 misc restrictions are not "
                 "judged; 'quartz-like' (5.16) is a non-exhaustive definition, so the ONLY restrictions read "
                 f"{', '.join(sorted(rest)) or 'nothing'} as not quartz-like")
    return got, notes


def protrusion(spec, box) -> tuple[int | None, str, list[str]]:
    """How far the door blocks stand in front of the circuitry box, on the better side (2.1.4.4)."""
    way = spec.door["doorway"]
    normal, _, _ = door_mod._axes(way["facing"])
    plane = way["origin"][normal]
    lo, hi = box[0][normal], box[1][normal]
    # Positive: the whole circuitry box is that many cells behind the frame plane, seen from that side.
    sides = {"-": lo - plane, "+": plane - hi}
    side, best = max(sides.items(), key=lambda kv: kv[1])
    notes = ["2.1.4.4 does not say which side of the hallway is the front; the better side is taken",
             "2.1.4.4 does not say whether protruding more than a label's count still earns it "
             "(e.g. 2 as FLUSH); only the exact label is given",
             "SEMI FLUSH // DELUXE (circuitry also at or below the floor) needs per-cell circuitry; not judged"]
    return (best if best >= 0 else None), side, notes


def grade(spec, result: dict) -> dict:
    way = spec.door["doorway"]
    vol = result["volume"]
    ambiguous = []
    size = f"{way['width']}x{way['height']}"
    orient = "SKYDOOR" if way["facing"] in ("up", "down") else "DOOR"
    tier = result["tier"]
    eligible = tier is not None  # 3.10
    tiers = list(TIERS[TIERS.index(tier):]) if tier else []
    prot, side, pnotes = protrusion(spec, vol["box"]) if vol.get("box") else (None, None, [])
    ambiguous += pnotes
    wiring = []
    if prot in FLUSH_NAMES:
        name = FLUSH_NAMES[prot]
        wiring.append(f"FULL {name}" if name != "TRAPDOOR" else
                      ("FLOOR // CEILING TRAPDOOR" if orient == "SKYDOOR" else "WALL TRAPDOOR"))
    comps, cnotes = components(spec)
    ambiguous += cnotes
    inp = spec.door.get("lever") and "lever" or "repeater fixture"
    if inp != "lever":
        ambiguous.append("the measured input is the harness repeater (timing input, 4.3); 3.1 also needs a "
                         "button or lever on the surface that works with direct input, not checked here")
    ambiguous += [
        "type (2.1.2) is taken as REGULAR with quartz-like door blocks; dentless, symmetry, sync are not judged",
        "4.3.1 ends a standard extension at start+2 and an instant retraction at its start: closest to reading "
        "R1; 'opening time' ends when the hallway matches the opened pattern, closest to H1. All three are listed",
        "reset times (4.3.1 items 5-6) are not measured",
        "the rules do not say whether a door also competes in categories with fewer restrictions or a lower "
        "seamless tier; the implied list assumes it does",
    ]
    o, c = result["open"], result["close"]
    figures = {
        "SMALLEST": {"volume": vol["circ"], "dims": vol["dims"]},
        "FASTEST": {"opening": o, "opening visible": result["open_visible"], "closing": c,
                    "closing visible": result["close_visible"]},
    }
    restrictions = wiring[:1] + [f"{tiers[0]} SEAMLESS"] if tiers else []
    title = " ".join(restrictions + [size, orient])
    implied = []
    for t in tiers:
        for w in [wiring[0], None] if wiring else [None]:
            for k in range(len(comps), -1, -1):
                for sub in itertools.combinations(comps, k):
                    implied.append(" ".join(filter(None, [w, f"{t} SEAMLESS", size, orient]))
                                   + (f" / {', '.join(sub)}" if sub else ""))
    return {"spec": spec.name, "eligible": eligible, "category": title, "subtitle": comps, "seamless": result["seamless"],
            "protrusion": prot, "front_side": side, "figures": figures, "criteria": list(
                ("FIRST", "SMALLEST", "FASTEST", "FASTEST SMALLEST", "SMALLEST FASTEST", "SPEED-SIZE FRONTIER")),
            "implied": implied, "ambiguous": ambiguous}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("spec")
    ap.add_argument("--test")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--all", action="store_true", help="list every implied category")
    a = ap.parse_args(argv)
    spec = fileformat.load(library.path_of(a.spec))
    if not spec.door:
        sys.exit(f"{a.spec} has no door: section")
    names = [a.test] if a.test else [t["name"] for t in spec.tests if "door_cycle" in t]
    found = [(n, d / spec.name / f"{n}.json") for n in names for d in (TRACE_DIR, TRACE_DIR / ".game")]
    found = [(n, p) for n, p in found if p.exists()]
    if not found:
        sys.exit(f"no door_cycle trace for {a.spec}; run python -m scripts.try {a.spec} first")
    name, path = found[0]
    result = (json.loads(path.read_text()).get("door") or {}).get("result")
    if not result:
        sys.exit(f"{path} holds no door_cycle result")
    g = grade(spec, result)
    if a.json:
        print(json.dumps(g, indent=1))
        return 0
    print(f"{spec.name} ({name}): {'eligible' if g['eligible'] else 'NOT eligible (3.10: no seamless tier)'}")
    print(f"category: {g['category']}")
    print(f"subtitle: {', '.join(g['subtitle']) or '-'}")
    print(f"seamless columns: {g['seamless']}; protrusion {g['protrusion']} (side {g['front_side']})")
    f = g["figures"]
    print(f"SMALLEST ranks by volume {f['SMALLEST']['volume']} ({'x'.join(map(str, f['SMALLEST']['dims']))})")
    print("FASTEST ranks, in order: opening {opening}, opening visible {opening visible}, closing {closing}, "
          "closing visible {closing visible}".format(**f["FASTEST"]))
    print(f"criteria: {', '.join(g['criteria'])}")
    imp = g["implied"]
    print(f"implied categories ({len(imp)}):")
    for line in imp if a.all else imp[:12]:
        print(f"  {line}")
    if len(imp) > 12 and not a.all:
        print(f"  ... {len(imp) - 12} more (--all)")
    print("open points in the rules:")
    for n in g["ambiguous"]:
        print(f"  - {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
