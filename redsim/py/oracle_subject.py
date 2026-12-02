"""redsim as a subject of the differential harness (redstone/oracle/diff.py), run on the laptop:
the server's traces come back from a Docker satellite and are judged here.

A view is the full block state, plus the block entity's text for the blocks whose entity the
data pack captures (pack.BLOCK_ENTITIES): a moving piston's moved state, progress, extending,
source and facing; a comparator's output; a container's NBT as JSON with the empty
`components` the server adds. Anything redsim refuses, or panics on as not implemented, is
Unsupported."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import nbtpath  # noqa: E402
import redsim  # noqa: E402
import simrig  # noqa: E402
from redstone.oracle import pack, states  # noqa: E402
from redstone.oracle.diff import Unsupported  # noqa: E402

AIR = ("air", ())
_NAMES: dict[int, str] = {}


def _state(code: int) -> str:
    if code not in _NAMES:
        _NAMES[code] = redsim.Sim.state_name(code).removeprefix("minecraft:")
    return _NAMES[code]


def _plain(tag):
    """A tag as `data get` text reads back in the driver: numbers lose their type."""
    if isinstance(tag, dict):
        return {k: _plain(v) for k, v in tag.items()}
    t, x = tag
    if t == "list":
        return [_plain(e) for e in x]
    return x


def _container_text(data: dict) -> str:
    data = {k: v for k, v in data.items() if not (k == "components" and v == {})}
    return json.dumps(data, sort_keys=True)


def view(state: str, be: str | None) -> tuple:
    name, props = states.split(state)
    v = (name, tuple(sorted(props.items())))
    if be is None:
        return v
    if name == "moving_piston" or name == "comparator":
        return v + (be,)
    return v + (_container_text(json.loads(be)),)


def _be_view(sim, pos, name: str) -> str | None:
    if name == "moving_piston":
        d = sim.piston_data(pos)
        if d is None:
            return None
        moved, default, facing, extending, source, progress = d
        mname, mprops = states.split(moved.removeprefix("minecraft:"))
        text = mname if default else states.join(mname, mprops)
        return f"{text};{round(progress * 2)};{int(extending)};{int(source)};{facing}"
    try:
        nbt = sim.be_nbt(pos)
    except ValueError as e:
        raise Unsupported(str(e)) from None
    if nbt is None:
        return None
    data = _plain(nbtpath.parse(nbt))
    if name == "comparator":
        return str(data.get("OutputSignal", 0))
    return _container_text(data)


def run(case: dict) -> list[dict]:
    origin = tuple(case["origin"])
    rig = simrig.SimRig(origin)
    sim = rig.sim = redsim.Sim()
    sim.set_block_drops(False)  # the driver's gamerules
    cells = pack.cells(case)
    lo = tuple(min(c[i] for c in cells) for i in range(3))
    hi = tuple(max(c[i] for c in cells) for i in range(3))
    local = [tuple(a - o for a, o in zip(c, origin)) for c in cells]
    inputs: dict[int, list] = {}
    for tick, x, y, z, state, strict in case["inputs"]:
        inputs.setdefault(tick, []).append(((x + origin[0], y + origin[1], z + origin[2]), state, strict))
    frames = []
    try:
        for c in pack.build_of(case).to_commands(case.get("place", "strict")):
            rig._local(c)
        for k in range(case["ticks"] + 1):
            codes = sim.region(lo, hi)  # y, then z, then x: the order of pack.cells
            frame = {}
            for cell, world, code in zip(local, cells, codes):
                if code == 0:
                    continue
                name = _state(code)
                block = name.split("[")[0]
                be = _be_view(sim, world, block) if block in pack.BLOCK_ENTITIES else None
                v = (block, tuple(sorted(states.split(name)[1].items())))
                frame[cell] = v if be is None else v + ((be if block in ("moving_piston", "comparator") else be),)
            frames.append(frame)
            for pos, state, strict in inputs.get(k, []):
                if not redsim.Sim.supported(state.split("{")[0]):
                    raise Unsupported(f"block not ported: {state}")
                sim.setblock(pos, state, strict)
            sim.tick(1)
    except simrig.Unsupported as e:
        raise Unsupported(str(e)) from None
    except BaseException as e:  # a panic in the simulator surfaces as PanicException
        if "not implemented" in str(e):
            raise Unsupported(str(e)[:200]) from None
        raise
    return frames
