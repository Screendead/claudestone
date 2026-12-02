"""redsim as a subject of the differential harness (redstone.oracle.diff): every captured cell's
full state, with a moving piston's and a comparator's block entity as the trace gives them.

A case's commands run as the pack runs them: its placement (Build.to_commands at the case's
origin), then per tick the capture, the tick's inputs (setblock, in list order) and the level
tick. Blocks redsim does not port, and simulator panics, are refusals (Unsupported)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import redsim  # noqa: E402
from simrig import FLOOR, FLOOR_REACH, FLOOR_Y, SimRig, Unsupported as SimUnsupported  # noqa: E402
from redstone.oracle import pack, states  # noqa: E402
from redstone.oracle.diff import Unsupported  # noqa: E402

AIR = ("air", None)


def view(state: str, be: str | None) -> tuple:
    name = states.split(state)[0]
    return (state, be if name in ("moving_piston", "comparator") else None)


def _be(sim, p, name: str) -> str | None:
    if name == "moving_piston":
        data = sim.piston_data(p)
        if data is None:
            return None
        moved, default, facing, extending, source, progress = data
        mname, props = states.split(moved)
        text = mname if default else states.join(mname, props)
        return f"{text};{round(progress * 2)};{int(extending)};{int(source)};{facing}"
    if name == "comparator":
        out = sim.comparator_output(p)
        return None if out is None else str(out)
    return None


def run(case: dict) -> list[dict]:
    origin = tuple(case["origin"])
    rig = SimRig(origin, (1, 1, 1), "oracle")
    sim = rig.sim
    cells = pack.cells(case)
    local = [tuple(a - o for a, o in zip(p, origin)) for p in cells]
    inputs: dict[int, list] = {}
    for tick, x, y, z, state, strict in case["inputs"]:
        if not redsim.Sim.supported(state):
            raise Unsupported(f"input block not ported: {state}")
        inputs.setdefault(tick, []).append(((origin[0] + x, origin[1] + y, origin[2] + z), state, strict))
    names: dict[int, str] = {}
    lo, hi = pack.world_box(case)
    if lo[1] <= FLOOR_Y + 1:
        # The world's floor under a box on the surface: fluids reach past the case's own blocks.
        for x in range(lo[0] - FLOOR_REACH, hi[0] + FLOOR_REACH + 1):
            for z in range(lo[2] - FLOOR_REACH, hi[2] + FLOOR_REACH + 1):
                for y in (FLOOR_Y - 1, FLOOR_Y):
                    sim.setblock((x, y, z), FLOOR, True)
    try:
        for command in pack.build_of(case).to_commands(case.get("place", "strict")):
            rig._local(command)
        frames = []
        for k in range(case["ticks"] + 1):
            ids = sim.region(lo, hi)
            frame = {}
            for p, q, i in zip(cells, local, ids):  # both y, then z, then x fastest
                if i == 0:
                    continue
                state = names.get(i) or names.setdefault(i, redsim.Sim.state_name(i))
                frame[q] = (state, _be(sim, p, states.split(state)[0]))
            frames.append(frame)
            for p, state, strict in inputs.get(k, []):
                sim.setblock(p, state, strict)
            sim.tick(1)
        return frames
    except SimUnsupported as e:
        raise Unsupported(str(e))
    except BaseException as e:  # a panic in the simulator: a refusal, never a verdict
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        raise Unsupported(f"simulator refused: {str(e)[:200]}")

