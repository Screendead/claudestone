"""The in-memory game as a subject of the differential harness (redstone/oracle/diff.py).

A case runs as the oracle's data pack runs it on a satellite: the reach of the case emptied
(Game.reset: blocks, entities, pending ticks and block events, a fixed game-time phase and
random seed) and the ground under it put back, the blocks placed by Build.to_commands with the
case's update pass at its origin, then per frame k: the frame, tick k's inputs, one server tick.

A cell's view is what the trace holds: the full state, or "?" for a block the pack has no
decoder for, and for the blocks whose entity the pack captures (pack.BLOCK_ENTITIES) the entity
as driver.canon gives it. `pack`, `states` and `driver` are whichever ones are imported, so the
subject follows a branch's pack."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from redstone.oracle import pack, snbt, states  # noqa: E402
from redstone.oracle.diff import Unsupported  # noqa: E402
from redstone.oracle.driver import GAMERULES, canon  # noqa: E402
from redstone.plots import SURFACE  # noqa: E402

AIR = ("air", ())
_GAME = None
_LOADED: set = set()  # chunks forceloaded


def game():
    global _GAME
    if _GAME is None:
        from game.game import shared
        _GAME = shared()
        for rule, (value, _) in GAMERULES.items():
            _GAME.cmd(f"gamerule {rule} {value}")
    return _GAME


def view(state: str, be) -> tuple:
    """(block, sorted properties), the block entity's text as one more property."""
    name, props = states.split(state)
    return (name, tuple(sorted(props.items())) + ((("@block_entity", be),) if be is not None else ()))


def job(case: dict, entities: bool = False) -> dict:
    """What Game.java runs for a case."""
    ox, oy, oz = case["origin"]
    lo, hi = pack.world_box(case, pack.REACH)
    reset = [lo[0], max(lo[1], SURFACE), lo[2], *hi]
    place = [f"execute positioned {ox} {oy} {oz} run {c}" for c in pack.build_of(case).to_commands(case.get("place", "strict"))]
    if lo[1] < SURFACE:  # the ground under the case, as the oracle's sweep restores it
        top, deep = SURFACE - 1, SURFACE - 1 + pack.GROUND_DY
        place = [f"clone {lo[0]} {deep} {lo[2]} {hi[0]} {deep} {hi[2]} {lo[0]} {top} {lo[2]} strict"] + place
    inputs: dict[str, list[str]] = {}
    for tick, x, y, z, state, strict in case["inputs"]:
        inputs.setdefault(str(tick), []).append(f"setblock {ox + x} {oy + y} {oz + z} {state}{' strict' if strict else ''}")
    blo, bhi = pack.world_box(case)
    return {"reset": reset, "place": place, "inputs": inputs, "box": [*blo, *bhi], "be": list(pack.BLOCK_ENTITIES),
            "ticks": case["ticks"], "entities": entities}


def frames(case: dict, entities: bool = False) -> tuple[list[list[tuple]], dict]:
    """Every frame's views in cell order (pack.cells), and the raw reply."""
    g = game()
    lo, hi = pack.world_box(case, pack.REACH + 16)
    chunks = {(x, z) for x in range(lo[0] >> 4, (hi[0] >> 4) + 1) for z in range(lo[2] >> 4, (hi[2] >> 4) + 1)}
    if not chunks <= _LOADED:
        # The whole arena at once: cases are packed across it.
        from redstone.oracle import generate
        (ax, _, az), (sx, _, sz) = getattr(generate, "ARENA", ((lo[0], 0, lo[2]), (1, 0, 1)))
        m = pack.REACH + 16
        for x0, z0, x1, z1 in ((ax - m, az - m, ax + sx + m, az + sz + m), (lo[0], lo[2], hi[0], hi[2])):
            g.forceload(x0, z0, x1, z1)
            _LOADED.update((x, z) for x in range(x0 >> 4, (x1 >> 4) + 1) for z in range(z0 >> 4, (z1 >> 4) + 1))
    reply = g.case(job(case, entities))
    known = set(pack.vocabulary([case])) | {"air"}
    views = []
    for entry in reply["palette"]:
        state, _, nbt = entry.partition("\0")
        if states.split(state)[0] not in known:
            views.append(view("?", None))
            continue
        views.append(view(state, canon(snbt.parse(nbt)[0]) if nbt else None))
    now = list(reply["first"])
    out = [[views[c] for c in now]]
    changes = reply["changes"]
    at = 0
    for k in range(1, case["ticks"] + 1):
        while at < len(changes) and changes[at][0] == k:
            now[changes[at][1]] = changes[at][2]
            at += 1
        out.append([views[c] for c in now])
    return out, reply


def run(case: dict) -> list[dict]:
    if not all(states.split(b[3])[0] in states.table() for b in case["blocks"]):
        raise Unsupported("a block outside blocks.json")
    rows, _ = frames(case)
    origin = case["origin"]
    where = [tuple(a - o for a, o in zip(p, origin)) for p in pack.cells(case)]
    return [{q: v for q, v in zip(where, row) if v != AIR} for row in rows]
