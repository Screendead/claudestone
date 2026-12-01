"""G2's CPU twin from Python (ctypes over g2lib.c, built on first use), and G2 as a subject of the
differential harness: random wiring layouts as harness cases, and the twin's frames as the same
views of the same cells.

A case is the 8 x 4 x 8 box (x, y, z) placed strictly in the rest state the header computed; its
drivers are cells set to a redstone block and back to air by the case's inputs, in order.
"""

import ctypes
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIB = HERE / "build" / "g2lib.so"
W, H, D = 8, 4, 8
CELLS = W * H * D
K_AIR, K_STONE, K_GLASS, K_LAMP, K_DUST, K_REP, K_CMP, K_TORCH, K_WTORCH, K_DRV, K_OBS = range(11)
DIRS = ("down", "up", "north", "south", "west", "east")
FLAGS = ("member", "mixed", "two_inputs", "unnotified", "stale", "lamp_race", "burnout", "overflow", "no_rest", "observer")
# ticks, quiet, p_on (of 256), max_len: g2.h's G2_BASE.
PROFILES = {"base": (60, 12, 80, 10)}
AIR = ("air", None)


def lib():
    if not hasattr(lib, "so"):
        sources = [HERE / "g2.h", HERE / "g2lib.c"]
        if not LIB.exists() or LIB.stat().st_mtime < max(s.stat().st_mtime for s in sources):
            LIB.parent.mkdir(exist_ok=True)
            subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-o", str(LIB), str(HERE / "g2lib.c")], check=True)
        so = ctypes.CDLL(str(LIB))
        so.g2_generate.restype = ctypes.c_int
        lib.so = so
    return lib.so


class Cmd(ctypes.Structure):
    _fields_ = [("tick", ctypes.c_ubyte), ("cell", ctypes.c_ubyte), ("on", ctypes.c_ubyte)]


class Out(ctypes.Structure):
    _fields_ = [("hash", ctypes.c_ulonglong)] + [(f, ctypes.c_uint) for f in
                                                  ("flags", "cmds", "rep", "cmp", "torch", "lamp", "dust", "locks", "mid", "ticks")]


STATS = ("flags", "flag_tick", "cmds", "rep", "cmp", "torch", "lamp", "dust", "locks", "mid", "ticks", "nodes", "multi", "obs")


def generate(profile: str, seed: int, i: int):
    """Commands, frames (a list of per-cell codes per frame, up to the flag's tick if flagged) and
    stats of case `i` of `seed`."""
    pv = (ctypes.c_int * 4)(*PROFILES[profile])
    ticks = PROFILES[profile][0]
    cmds = (Cmd * 96)()
    frames = (ctypes.c_uint * (CELLS * (ticks + 1)))()
    st = (ctypes.c_int * 14)()
    n = lib().g2_generate(pv, ctypes.c_ulonglong(seed), ctypes.c_ulonglong(i), cmds, frames, st)
    stats = dict(zip(STATS, st))
    stats["flags"] = [f for b, f in enumerate(FLAGS) if st[0] >> b & 1]
    last = ticks if not stats["flags"] else stats["flag_tick"]
    out = [list(frames[k * CELLS:(k + 1) * CELLS]) for k in range(last + 1)]
    return [(c.tick, c.cell, c.on) for c in cmds[:n]], out, stats


def result(profile: str, seed: int, i: int) -> Out:
    pv = (ctypes.c_int * 4)(*PROFILES[profile])
    o = Out()
    lib().g2_result(pv, ctypes.c_ulonglong(seed), ctypes.c_ulonglong(i), ctypes.byref(o))
    return o


def xyz(i: int) -> tuple[int, int, int]:
    return i % W, i // (W * D), (i // W) % D


def view_of(code: int) -> tuple:
    """(full state, block-entity text or None) of a frame code, as the oracle's trace shows it."""
    kind, f, par = code & 15, DIRS[code >> 4 & 7], code >> 7 & 3
    on = "true" if code >> 9 & 1 else "false"
    lock = "true" if code >> 10 & 1 else "false"
    val = code >> 11 & 15
    if kind == K_AIR:
        return AIR
    if kind == K_STONE:
        return ("stone", None)
    if kind == K_GLASS:
        return ("glass", None)
    if kind == K_LAMP:
        return (f"redstone_lamp[lit={on}]", None)
    if kind == K_DUST:
        s = [("none", "side", "up")[code >> (15 + 2 * h) & 3] for h in range(4)]  # north, east, south, west
        return (f"redstone_wire[east={s[1]},north={s[0]},power={val},south={s[2]},west={s[3]}]", None)
    if kind == K_REP:
        return (f"repeater[delay={par + 1},facing={f},locked={lock},powered={on}]", None)
    if kind == K_CMP:
        return (f"comparator[facing={f},mode={'subtract' if par else 'compare'},powered={on}]", str(val))
    if kind == K_TORCH:
        return (f"redstone_torch[lit={on}]", None)
    if kind == K_WTORCH:
        return (f"redstone_wall_torch[facing={f},lit={on}]", None)
    if kind == K_DRV:
        return ("redstone_block", None) if on == "true" else AIR
    if kind == K_OBS:
        return (f"observer[facing={f},powered={on}]", None)
    raise ValueError(code)


def case(profile: str, seed: int, i: int, origin) -> tuple[dict, list, dict]:
    """A harness case of case `i`, the twin's frames and its stats."""
    cmds, frames, stats = generate(profile, seed, i)
    blocks = []
    if frames:
        for c, code in enumerate(frames[0]):
            state, be = view_of(code)
            if state != "air":
                blocks.append([*xyz(c), state + (f"{{OutputSignal:{be}}}" if be not in (None, "0") else "")])
    # The order of a tick's inputs is the order they run in: never sort them.
    inputs = [[t, *xyz(c), "redstone_block" if on else "air", False] for t, c, on in cmds]
    return ({"origin": list(origin), "place": "strict", "ticks": PROFILES[profile][0], "tripwire": True,
             "blocks": sorted(blocks), "inputs": inputs, "box": [[0, 0, 0], [W - 1, H - 1, D - 1]],
             "g2": {"profile": profile, "seed": seed, "id": i}}, frames, stats)


def box_cells(case: dict) -> list[tuple[int, int, int]]:
    """Local cells in the harness's frame order (pack.cells: y, then z, then x)."""
    (x0, y0, z0), (x1, y1, z1) = case["box"]
    return [(x, y, z) for y in range(y0, y1 + 1) for z in range(z0, z1 + 1) for x in range(x0, x1 + 1)]


def views(frames: list) -> list[list[tuple]]:
    """The twin's frames as views in harness cell order."""
    order = [(y * D + z) * W + x for y in range(H) for z in range(D) for x in range(W)]
    cache: dict = {}
    out = []
    for f in frames:
        row = []
        for c in order:
            v = f[c]
            if v not in cache:
                cache[v] = view_of(v)
            row.append(cache[v])
        out.append(row)
    return out


def norm(state: str) -> str:
    """A full state with its properties in name order and no namespace."""
    name, _, rest = state.removeprefix("minecraft:").partition("[")
    if not rest:
        return name
    props = sorted(kv for kv in rest.rstrip("]").split(",") if kv)
    return f"{name}[{','.join(props)}]"
