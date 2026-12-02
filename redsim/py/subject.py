"""redsim as a subject of the differential harness (redstone.oracle.diff), judged on this
machine: the extension is built for it, not for the satellites' containers, so the server's
traces come back from a run with no subject (`scripts.oracle fuzz --judge-here
redsim.py.subject`) and each case is run here.

A view is the full state, every property; a moving piston adds its block entity as the
harness saves it (moved state, a bare id when it is its block's default, progress in half
steps, extending, source, facing), a comparator its output. A case is placed with Build.to_commands at its own origin, as the
data pack places it, after the same clear; frame k is taken before the inputs of tick k and
before the level ticks."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import redsim  # noqa: E402
from redstone.oracle import pack, states  # noqa: E402
from redstone.oracle.diff import Unsupported  # noqa: E402

AIR = ("air", ())


def _state(full: str) -> tuple[str, tuple]:
    name, props = states.split(full)
    return name, tuple(sorted(props.items()))


def view(state: str, be: str | None) -> tuple:
    name, props = _state(state)
    if be is None:
        return (name, props)
    if name == "moving_piston":
        moved, half, extending, source, facing = be.split(";")
        moved_name, given = states.split(moved)
        return (name, props, ("moved", _state(states.join(moved_name, given))), ("progress", int(half)),
                ("extending", int(extending)), ("source", int(source)), ("facing", int(facing)))
    if name == "comparator":
        return (name, props, ("output", int(be)))
    return (name, props, ("be", be))


def _view_here(sim, p, full: str) -> tuple:
    name, props = _state(full)
    if name == "moving_piston":
        data = sim.piston_data(p)
        if data is None:
            return (name, props)
        moved, default, facing, extending, source, progress = data
        # The harness saves a block's default state as its bare id.
        moved = _state(states.split(moved)[0] if default else moved)
        return (name, props, ("moved", moved), ("progress", round(progress * 2)),
                ("extending", int(extending)), ("source", int(source)), ("facing", facing))
    if name == "comparator":
        out = sim.comparator_output(p)
        return (name, props) if out is None else (name, props, ("output", out))
    return (name, props)


def _command(sim, origin, command: str) -> None:
    t = command.split()
    at = lambda i: tuple(o + int(v.removeprefix("~") or 0) for o, v in zip(origin, t[i:i + 3]))  # noqa: E731
    if t[0] == "setblock":
        if "{" in t[4]:
            raise Unsupported(f"block entity data: {t[4]}")
        sim.setblock(at(1), t[4], len(t) > 5 and t[5] == "strict")
    elif t[0] == "clone":
        words = t[10:]
        sim.clone(at(1), at(4), at(7), "masked" in words, next((w for w in words if w in ("force", "move", "normal")), "normal"),
                  "strict" in words)
    else:
        raise Unsupported(f"command {command}")


def run(case: dict) -> list[dict]:
    try:
        return _run(case)
    except BaseException as e:  # pyo3's PanicException: the simulator refused a path it does not port
        if "not implemented" in str(e):
            raise Unsupported(str(e)) from None
        raise


def _run(case: dict) -> list[dict]:
    blocks = [b[3] for b in case["blocks"]] + [e[4] for e in case["inputs"]]
    bad = sorted({states.split(b)[0] for b in blocks if not redsim.Sim.supported(b)})
    if bad:
        raise Unsupported("not ported: " + ", ".join(bad))
    sim = redsim.Sim()
    origin = tuple(case["origin"])
    for command in pack.build_of(case).to_commands(case.get("place", "strict")):
        _command(sim, origin, command)
    inputs: dict[int, list] = {}
    for tick, x, y, z, state, strict in case["inputs"]:
        inputs.setdefault(tick, []).append(((origin[0] + x, origin[1] + y, origin[2] + z), state, strict))
    (lo, hi) = pack.world_box(case)
    names: dict[int, str] = {}
    frames = []
    for k in range(case["ticks"] + 1):
        frame = {}
        ids = sim.region(lo, hi)
        i = 0
        for y in range(lo[1], hi[1] + 1):
            for z in range(lo[2], hi[2] + 1):
                for x in range(lo[0], hi[0] + 1):
                    sid = ids[i]
                    i += 1
                    if sid == 0:
                        continue
                    full = names.get(sid) or names.setdefault(sid, redsim.Sim.state_name(sid))
                    frame[(x - origin[0], y - origin[1], z - origin[2])] = _view_here(sim, (x, y, z), full)
        frames.append(frame)
        for p, state, strict in inputs.get(k, []):
            sim.setblock(p, state, strict)
        sim.tick(1)
    return frames
