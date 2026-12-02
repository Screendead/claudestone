"""redsim as a subject of the differential harness (redstone/oracle/diff.py): `run(case)`, `view`
and `AIR`. It runs on the laptop, so it judges traces fetched with no subject (redsim's
extension is a macOS build; the satellites' containers cannot load it): see oracle_fuzz.py.

A case is built as the server builds it: the world's floor (sandstone to y=55) under any box that
reaches the surface, the blocks by Build.to_commands with the case's update pass, then for each
frame k: the frame, tick k's inputs, one level tick (scripts/door2/subject.py's order, which the
seeded-fault test confirmed)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import redsim  # noqa: E402
from simrig import FLOOR, FLOOR_Y, SimRig, Unsupported as SimUnsupported  # noqa: E402

from redstone.oracle import pack, states  # noqa: E402
from redstone.oracle.diff import Unsupported  # noqa: E402

AIR = ("air", ())
FLOOR_REACH = 16


def _flag(v) -> bool:
    return str(v).lower() in ("1", "1b", "true")


def view(state: str, be) -> tuple:
    """(name, sorted properties) with every property, a moving piston's block entity (moved
    state, half-steps of progress, extending, source) and a comparator's output added."""
    full = redsim.Sim.canonical(state.split("{")[0])
    if full is None:
        return (states.split(state)[0], ())
    name, props = states.split(full)
    items = tuple(sorted(props.items()))
    if name == "moving_piston" and be is not None:
        moved, prog, ext, src, _face = be.split(";")
        items += (("moved", view(moved, None)), ("progress", int(prog)), ("extending", _flag(ext)), ("source", _flag(src)))
    elif name == "comparator" and be is not None:
        items += (("output", int(be)),)
    return (name, items)


def run(case: dict) -> list[dict]:
    try:
        return _run(case)
    except SimUnsupported as e:
        raise Unsupported(str(e))
    except BaseException as e:  # a refusal in the simulator surfaces as a PanicException
        if "not implemented" in str(e):
            raise Unsupported(str(e).splitlines()[0][:200])
        raise


def _run(case: dict) -> list[dict]:
    ox, oy, oz = case["origin"]
    (x0, y0, z0), (x1, y1, z1) = case["box"]
    bad = sorted({states.split(b[3])[0] for b in case["blocks"] if not redsim.Sim.supported(b[3].split("{")[0])}
                 | {states.split(e[4])[0] for e in case["inputs"] if not redsim.Sim.supported(e[4].split("{")[0])})
    if bad:
        raise Unsupported("blocks not ported: " + ", ".join(bad))
    rig = SimRig((ox, oy, oz))
    sim = rig.sim
    if oy + y0 <= FLOOR_Y + 1:
        for x in range(ox + x0 - FLOOR_REACH, ox + x1 + FLOOR_REACH + 1):
            for z in range(oz + z0 - FLOOR_REACH, oz + z1 + FLOOR_REACH + 1):
                for y in (FLOOR_Y - 1, FLOOR_Y):
                    sim.setblock((x, y, z), FLOOR, True)
    for command in pack.build_of(case).to_commands(case.get("place", "strict")):
        rig._command(command)
    inputs: dict[int, list] = {}
    for tick, x, y, z, state, strict in case["inputs"]:
        inputs.setdefault(tick, []).append(f"setblock ~{x} ~{y} ~{z} {state}{' strict' if strict else ''}")
    lo, hi = (ox + x0, oy + y0, oz + z0), (ox + x1, oy + y1, oz + z1)
    cells = [(x, y, z) for y in range(y0, y1 + 1) for z in range(z0, z1 + 1) for x in range(x0, x1 + 1)]
    names: dict[int, tuple] = {}
    frames = []
    for k in range(case["ticks"] + 1):
        frame = {}
        for local, sid in zip(cells, sim.region(lo, hi)):
            if sid not in names:
                full = redsim.Sim.state_name(sid)
                names[sid] = (full, view(full, None))
            full, v = names[sid]
            name = v[0]
            if name in ("moving_piston", "comparator"):
                at = (ox + local[0], oy + local[1], oz + local[2])
                be = None
                if name == "moving_piston" and (d := sim.piston_data(at)) is not None:
                    moved, _default, facing, extending, source, progress = d
                    be = f"{moved};{round(progress * 2)};{int(extending)};{int(source)};{facing}"
                elif name == "comparator" and (o := sim.comparator_output(at)) is not None:
                    be = str(o)
                v = view(full, be)
            if v != AIR:
                frame[local] = v
        frames.append(frame)
        for command in inputs.get(k, []):
            rig._command(command)
        sim.tick(1)
    return frames
