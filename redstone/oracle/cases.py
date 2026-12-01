"""Cases from library specs: a spec's build with one test's drive, wait, repeat and
`run: setblock` steps as the input schedule, at the spec's place in its plot. A `door_cycle`
test of a door with a repeater input becomes its input switched on and off `cycles` times,
DOOR_WAIT ticks apart (door.cycle waits for the door to settle instead; a case has a fixed
schedule)."""

import re

from ..fileformat import Spec
from ..plots import MAIN, SURFACE, plot_for
from ..spec import _settle
from .diff import Unsupported

SETBLOCK = re.compile(r"setblock ~(-?\d*) ~(-?\d*) ~(-?\d*) (\S+)( strict)?$")
IGNORED = ("check", "level", "expect", "log")  # steps that only read
AFTER = 10  # ticks kept after the last step
DOOR_WAIT = 80
# Blocks whose behaviour depends on the time of day, a random number, a fluid or an entity:
# a run of them is not repeatable tick for tick, so they are in no case.
EXCLUDED = ("daylight_detector", "dispenser", "dropper", "crafter", "water", "lava", "tnt", "sculk_sensor",
            "calibrated_sculk_sensor")


# A dispenser that holds one bucket has nothing to choose between.
ONE_BUCKET = re.compile(r'\{Items:\[\{Slot:0b,id:"minecraft:(water_)?bucket",count:1\}\]\}$')


def excluded(states: list[str]) -> list[str]:
    names = {s.split("[")[0].split("{")[0].removeprefix("minecraft:") for s in states
             if not (s.removeprefix("minecraft:").startswith("dispenser") and ONE_BUCKET.search(s))}
    return sorted(names & set(EXCLUDED))


def home(spec: Spec) -> list[int]:
    plot = plot_for(spec.path) if spec.path else None
    return list((plot or MAIN).origin)


def schedule(spec: Spec, test: dict) -> tuple[list[list], int]:
    """(inputs, ticks) of a test made only of drive, wait, run-setblock and reading steps.
    A command a test sends after t waited ticks is an input of tick t."""
    if any(k in test for k in ("truth_table", "tile", "initial", "finally")):
        raise Unsupported("test kind")
    t, inputs = test.get("settle", _settle(test)), []
    steps = test.get("steps", [])
    if "door_cycle" in test:
        door = spec.door or {}
        if "input" not in door:
            raise Unsupported("a door with a lever input")
        cfg = test["door_cycle"] or {}
        wait = cfg.get("max_ticks", DOOR_WAIT)
        steps = [{"repeat": {"times": cfg.get("cycles", 1), "steps": [{"drive": {door["input"]: 1}}, {"wait": wait},
                                                                      {"drive": {door["input"]: 0}}, {"wait": wait}]}}]

    def walk(steps: list) -> None:
        nonlocal t
        for step in steps:
            (kind, arg), = step.items()
            if kind == "wait":
                t += arg
            elif kind == "drive":
                inputs.extend([t, *pos, "minecraft:redstone_block" if on else "minecraft:air", False]
                              for name, on in arg.items() for pos in spec.input_cells(name))
            elif kind == "run" and (m := SETBLOCK.match(arg)):
                inputs.append([t, *(int(v or 0) for v in m.groups()[:3]), m.group(4), bool(m.group(5))])
            elif kind == "repeat":
                for _ in range(arg["times"]):
                    walk(arg["steps"])
            elif kind not in IGNORED:
                raise Unsupported(f"step {kind}")

    walk(steps)
    return inputs, t + AFTER


def boxed(case: dict, margin: int = 1) -> dict:
    """Set the case's box to its blocks and input cells grown by `margin`, down to the world's
    surface at most: the ground is not the case's to capture or clear."""
    points = [b[:3] for b in case["blocks"]] + [e[1:4] for e in case["inputs"]]
    lo = [min(p[a] for p in points) - margin for a in range(3)]
    hi = [max(p[a] for p in points) + margin for a in range(3)]
    lo[1] = max(lo[1], SURFACE - case["origin"][1])
    return {**case, "box": [lo, hi]}


def from_spec(spec: Spec, test: dict, margin: int = 1) -> dict:
    if spec.build.entities:
        raise Unsupported("entities")
    if out := excluded(list(spec.build.blocks.values())):
        raise Unsupported(", ".join(out))
    inputs, ticks = schedule(spec, test)
    blocks = sorted([x, y, z, state.removeprefix("minecraft:")] for (x, y, z), state in spec.build.blocks.items())
    return boxed({"origin": home(spec), "blocks": blocks, "place": spec.update_pass, "inputs": sorted(inputs),
                  "ticks": ticks}, margin)
