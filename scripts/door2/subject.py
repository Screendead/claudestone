"""scripts/door2/sim.py as a subject of the differential harness (redstone.oracle.diff).

The simulator works out a dust's shape itself and takes a dust with nothing beside it for a
cross, so the four side properties of a placed dust are not passed to it and not compared.
Every plain full block is its `stone`, with the block's id kept so a moved block can be told
apart. It does not model a moving block's progress or a repeater's lock; neither is compared.
"""

from redstone.oracle import states
from redstone.oracle.diff import Unsupported

from .sim import AIR as SIM_AIR, B, World

AIR = ("air", ())
SOLID = {"stone", "smooth_stone", "cobblestone", "quartz_block", "stone_bricks", "white_concrete", "white_wool",
         "iron_block", "smooth_quartz", "polished_andesite", "black_concrete", "gray_concrete"}
PISTONS = ("piston", "sticky_piston")


def to_sim(state: str) -> B:
    name, p = states.split(state)
    if name == "air":
        return SIM_AIR
    if name in PISTONS:
        return B(name, facing=p.get("facing", "north"), extended=p.get("extended") == "true")
    if name == "piston_head":
        return B(name, facing=p.get("facing", "north"), sticky=p.get("type") == "sticky")
    if name == "redstone_block":
        return B("rb")
    if name == "redstone_wire":
        return B(name, power=int(p.get("power", 0)))
    if name == "repeater":
        return B(name, facing=p.get("facing", "north"), delay=int(p.get("delay", 1)), powered=p.get("powered") == "true")
    if name == "comparator":
        return B(name, facing=p.get("facing", "north"), powered=p.get("powered") == "true")
    if name == "redstone_torch":
        return B(name, lit=p.get("lit", "true") == "true")
    if name == "redstone_wall_torch":
        return B(name, facing=p.get("facing", "north"), lit=p.get("lit", "true") == "true")
    if name in ("glass", "obsidian"):
        return B(name)
    if name in SOLID:
        return B("stone", id=name)
    raise Unsupported(name)


def _view(st: B, moving=None) -> tuple:
    n, p = st.n, st.p
    if n == "air":
        return AIR
    if n == "stone":
        return (p.get("id", "stone"), ())
    if n == "rb":
        return ("redstone_block", ())
    if n in PISTONS:
        return (n, (("extended", bool(p["extended"])), ("facing", p["facing"])))
    if n == "piston_head":
        return (n, (("facing", p["facing"]), ("sticky", bool(p.get("sticky")))))
    if n == "redstone_wire":
        return (n, (("power", p.get("power", 0)),))
    if n == "repeater":
        return (n, (("delay", p.get("delay", 1)), ("facing", p["facing"]), ("powered", bool(p["powered"]))))
    if n == "comparator":
        return (n, (("facing", p["facing"]), ("powered", bool(p["powered"]))))
    if n == "redstone_torch":
        return (n, (("lit", bool(p.get("lit", True))),))
    if n == "redstone_wall_torch":
        return (n, (("facing", p["facing"]), ("lit", bool(p.get("lit", True)))))
    if n == "moving_piston" and moving is not None:
        moved, extending, source = moving
        return (n, (("extending", extending), ("facing", p["facing"]), ("moved", repr(_view(moved))), ("source", source)))
    return (n, ())


def view(state: str, be: str | None) -> tuple:
    name, p = states.split(state)
    try:
        if name == "moving_piston" and be is not None:
            moved, _, extending, source, _ = be.split(";")
            return _view(B(name, facing=p["facing"]), (to_sim(moved), extending == "1", source == "1"))
        return _view(to_sim(state))
    except Unsupported:
        return (name, ())


def run(case: dict) -> list[dict]:
    w = World()
    blocks = {(x, y, z): to_sim(state) for x, y, z, state in case["blocks"]}
    if case.get("place", "strict") == "strict":
        for pos, st in blocks.items():
            w.cmd_set_silent(pos, st)
    elif case["place"] == "all":
        w.load(blocks)
    else:
        raise Unsupported(f"placement {case['place']}")
    inputs: dict[int, list] = {}
    for tick, x, y, z, state, strict in case["inputs"]:
        inputs.setdefault(tick, []).append(((x, y, z), to_sim(state), strict))
    frames = []
    for k in range(case["ticks"] + 1):
        frames.append({pos: _view(st, (w.be[pos].moved, bool(w.be[pos].extending), bool(w.be[pos].source)) if pos in w.be else None)
                       for pos, st in w.b.items()})
        for pos, st, strict in inputs.get(k, []):
            (w.cmd_set_silent if strict else w.cmd_set)(pos, st)
        w.tick()
    return frames
