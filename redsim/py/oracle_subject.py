"""redsim as a subject of the differential harness (redstone.oracle.diff), run on this
machine: the server's traces come back from a Docker satellite (a job with no subject), and
`run` replays each case here, as the job does: placed with the case's update pass, then per
frame the capture, that tick's inputs, and one tick.

A view is the full block state; a moving piston adds its moved state, half-steps of
progress, extending, source and facing, a comparator its output, as the trace's block
entities do. Other block entities (bells, heads, command blocks) are not in the trace.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import redsim  # noqa: E402
from redstone.oracle import pack  # noqa: E402
from redstone.oracle.diff import Unsupported  # noqa: E402
from simrig import SimRig, Unsupported as SimUnsupported  # noqa: E402

AIR = ("air", ())


def _flag(v: str) -> bool:
    return v.lower() in ("1", "true", "1b")


def view(state: str, be) -> tuple:
    name = state.split("[")[0]
    if name == "moving_piston" and be is not None:
        moved, progress, extending, source, facing = be.split(";")
        return (state, (redsim.Sim.full_state(moved), int(progress), _flag(extending), _flag(source), int(facing)))
    if name == "comparator" and be is not None:
        return (state, (int(be),))
    return (state, ())


def _sim_view(sim, state: str, at) -> tuple:
    name = state.split("[")[0]
    if name == "moving_piston":
        d = sim.piston_data(at)
        if d is not None:
            moved, _, facing, extending, source, progress = d
            return (state, (moved, round(progress * 2), extending, source, facing))
    if name == "comparator":
        out = sim.comparator_output(at)
        if out is not None:
            return (state, (out,))
    return (state, ())


def run(case: dict) -> list[dict]:
    for x, y, z, state in case["blocks"]:
        if not redsim.Sim.supported(state.split("{")[0]):
            raise Unsupported(f"block not ported: {state}")
    origin = tuple(case["origin"])
    rig = SimRig(origin=origin, size=(1, 1, 1), plot="oracle")
    sim = rig.sim
    (x0, y0, z0), (x1, y1, z1) = case["box"]
    lo, hi = (origin[0] + x0, origin[1] + y0, origin[2] + z0), (origin[0] + x1, origin[1] + y1, origin[2] + z1)
    where = [tuple(a - o for a, o in zip(p, origin)) for p in pack.cells(case)]
    inputs: dict[int, list[str]] = {}
    for tick, x, y, z, state, strict in case["inputs"]:
        inputs.setdefault(tick, []).append(f"setblock ~{x} ~{y} ~{z} {state}{' strict' if strict else ''}")
    names: dict[int, str] = {}
    frames = []
    try:
        for c in pack.build_of(case).to_commands(case.get("place", "strict")):
            rig._command(c)
        for k in range(case["ticks"] + 1):
            frame = {}
            for i, sid in enumerate(sim.region(lo, hi)):
                if sid:
                    state = names.get(sid) or names.setdefault(sid, redsim.Sim.state_name(sid))
                    at = (origin[0] + where[i][0], origin[1] + where[i][1], origin[2] + where[i][2])
                    frame[where[i]] = _sim_view(sim, state, at)
            frames.append(frame)
            for c in inputs.get(k, []):
                rig._command(c)
            sim.tick(1)
    except SimUnsupported as e:
        raise Unsupported(str(e))
    except BaseException as e:  # a refusal in the simulator surfaces as PanicException
        if "not implemented" in str(e):
            raise Unsupported(str(e).splitlines()[0][:160])
        raise
    return frames
