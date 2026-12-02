"""The Rust simulator (redsim/, through its Python module) as a subject of the differential
harness, judged on this machine: `scripts.oracle fuzz --here redstone.oracle.redsim_local`
takes the server's traces from the satellites and runs each case here.

Every property of every cell is compared, with a moving piston's moved state, progress,
direction and source, and a comparator's output, as the driver captures them (`canon`).
A block or command the simulator does not port, and a read it refuses (a panic saying "not
implemented"), make a case Unsupported; any other panic is raised.
"""

import sys
from functools import cache
from pathlib import Path

from . import pack, states
from .diff import Unsupported

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "redsim" / "py"))
import redsim  # noqa: E402
import simrig  # noqa: E402

AIR = ("air", ())


@cache
def view(state: str, be: str | None) -> tuple:
    name, props = states.split(state)
    if be is not None and name == "moving_piston":
        moved, progress, extending, source, facing = be.split(";")
        props |= {"be_moved": moved, "be_progress": progress, "be_extending": extending, "be_source": source,
                  "be_facing": facing}
    elif be is not None:
        props["be"] = be
    return (name, tuple(sorted(props.items())))


@cache
def _name(code: int) -> str:
    name, props = states.split(redsim.Sim.state_name(code))
    return states.join(name, props)


def _be(sim, p, state: str) -> str | None:
    if state.startswith("moving_piston"):
        data = sim.piston_data(p)
        if data is None:
            return None
        moved, default, facing, extending, source, progress = data
        name, props = states.split(moved)
        moved = name if default else states.join(name, props)
        return f"{moved};{round(progress * 2)};{int(extending)};{int(source)};{facing}"
    if state.startswith("comparator"):
        out = sim.comparator_output(p)
        return None if out is None else str(out)
    return None


def run(case: dict) -> list[dict]:
    for state in [b[3] for b in case["blocks"]] + [e[4] for e in case["inputs"]]:
        if not redsim.Sim.supported(state.split("{")[0]):
            raise Unsupported(state)
    origin = tuple(case["origin"])
    rig = simrig.SimRig(origin)
    try:
        for command in pack.build_of(case).to_commands(case.get("place", "strict")):
            rig._local(command)
        inputs: dict[int, list] = {}
        for tick, x, y, z, state, strict in case["inputs"]:
            inputs.setdefault(tick, []).append(((origin[0] + x, origin[1] + y, origin[2] + z), state, strict))
        (x0, y0, z0), (x1, y1, z1) = case["box"]
        lo = (origin[0] + x0, origin[1] + y0, origin[2] + z0)
        hi = (origin[0] + x1, origin[1] + y1, origin[2] + z1)
        where = [(x - origin[0], y - origin[1], z - origin[2]) for x, y, z in pack.cells(case)]
        frames = []
        for k in range(case["ticks"] + 1):
            frame = {}
            for cell, code in zip(where, rig.sim.region(lo, hi)):
                if code == 0:
                    continue
                state = _name(code)
                p = (origin[0] + cell[0], origin[1] + cell[1], origin[2] + cell[2])
                frame[cell] = view(state, _be(rig.sim, p, state))
            frames.append(frame)
            for p, state, strict in inputs.get(k, []):
                rig.sim.setblock(p, state, strict)
            rig.sim.tick(1)
        return frames
    except simrig.Unsupported as e:
        raise Unsupported(str(e)) from None
    except BaseException as e:  # a panic in the simulator surfaces as PanicException
        if "not implemented" in str(e):
            raise Unsupported(str(e)[:200]) from None
        raise
