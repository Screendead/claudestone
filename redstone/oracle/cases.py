"""Cases from library specs: a spec's build with one test's drive, wait and `run: setblock`
steps as the input schedule, at the spec's place in its plot."""

import re

from ..fileformat import Spec
from ..plots import MAIN, plot_for
from ..spec import _settle
from .diff import Unsupported

SETBLOCK = re.compile(r"setblock ~(-?\d*) ~(-?\d*) ~(-?\d*) (\S+)( strict)?$")
IGNORED = ("check", "level", "expect", "log")  # steps that only read
AFTER = 10  # ticks kept after the last step
# Blocks whose behaviour depends on the time of day, a random number, a fluid or an entity:
# a run of them is not repeatable tick for tick, so they are in no case.
EXCLUDED = ("daylight_detector", "dispenser", "dropper", "crafter", "water", "lava", "tnt", "sculk_sensor",
            "calibrated_sculk_sensor")


def excluded(states: list[str]) -> list[str]:
    return sorted({s.split("[")[0].removeprefix("minecraft:") for s in states} & set(EXCLUDED))


def home(spec: Spec) -> list[int]:
    plot = plot_for(spec.path) if spec.path else None
    return list((plot or MAIN).origin)


def schedule(spec: Spec, test: dict) -> tuple[list[list], int]:
    """(inputs, ticks) of a test made only of drive, wait, run-setblock and reading steps.
    A command a test sends after t waited ticks is an input of tick t."""
    if any(k in test for k in ("truth_table", "tile", "door_cycle", "initial", "finally")):
        raise Unsupported("test kind")
    t, inputs = test.get("settle", _settle(test)), []
    for step in test.get("steps", []):
        (kind, arg), = step.items()
        if kind == "wait":
            t += arg
        elif kind == "drive":
            inputs += [[t, *pos, "minecraft:redstone_block" if on else "minecraft:air", False]
                       for name, on in arg.items() for pos in spec.input_cells(name)]
        elif kind == "run" and (m := SETBLOCK.match(arg)):
            inputs.append([t, *(int(v or 0) for v in m.groups()[:3]), m.group(4), bool(m.group(5))])
        elif kind not in IGNORED:
            raise Unsupported(f"step {kind}")
    return inputs, t + AFTER


def boxed(case: dict, margin: int = 1, ground: bool = True) -> dict:
    """Set the case's box to its blocks and input cells grown by `margin`; `ground` keeps the
    floor of a case that stands on the world's surface and turns the tripwire off."""
    points = [b[:3] for b in case["blocks"]] + [e[1:4] for e in case["inputs"]]
    lo = [min(p[a] for p in points) - margin for a in range(3)]
    hi = [max(p[a] for p in points) + margin for a in range(3)]
    if ground:
        lo[1] += margin
    return {**case, "box": [lo, hi], "tripwire": not ground}


def from_spec(spec: Spec, test: dict, margin: int = 1) -> dict:
    if spec.build.entities:
        raise Unsupported("entities")
    if out := excluded(list(spec.build.blocks.values())):
        raise Unsupported(", ".join(out))
    inputs, ticks = schedule(spec, test)
    blocks = sorted([x, y, z, state.removeprefix("minecraft:")] for (x, y, z), state in spec.build.blocks.items())
    return boxed({"origin": home(spec), "blocks": blocks, "place": spec.update_pass, "inputs": sorted(inputs),
                  "ticks": ticks}, margin)
