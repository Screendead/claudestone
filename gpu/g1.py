"""G1's CPU twin from Python (ctypes over g1lib.c, built on first use), and G1 as a subject of
the differential harness: random planar layouts as harness cases, and the twin's frames as
views of the same cells.

A case lies flat: the layout at local y = 1 inside an obsidian ring, and its drivers at y = 0,
under the pistons, set to a redstone block and back to air by the case's inputs. Its box holds
both layers, so a run clears the drivers too.
"""

import ctypes
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIB = HERE / "build" / "g1lib.so"
N = 16
CELLS = N * N
K_AIR, K_OBS, K_STONE, K_SLIME, K_HONEY, K_PISTON, K_STICKY, K_HEAD = range(8)
C_EXT, C_MOV = 0x20, 0x40
FACES = ("north", "south", "west", "east")
NAMES = {K_OBS: "obsidian", K_STONE: "stone", K_SLIME: "slime_block", K_HONEY: "honey_block"}
FLAGS = ("on_not_idle", "blocked_power", "off_not_ext", "pending_moved", "blocked_event", "short_no_spit", "overflow",
         "spit_beside_head")
AIR = ("air", ())

# w, h, ticks, quiet, p_on (of 256), max_len; weights of air, stone, slime, honey, piston, sticky piston, obsidian
PROFILES = {"door": (12, 11, 40, 8, 128, 6, 40, 16, 12, 12, 10, 10, 0)}


class Cmd(ctypes.Structure):
    _fields_ = [("tick", ctypes.c_ubyte), ("cell", ctypes.c_ubyte), ("on", ctypes.c_ubyte)]


def lib():
    if not hasattr(lib, "so"):
        sources = [HERE / "g1.h", HERE / "g1lib.c"]
        if not LIB.exists() or LIB.stat().st_mtime < max(s.stat().st_mtime for s in sources):
            LIB.parent.mkdir(exist_ok=True)
            subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-o", str(LIB), str(HERE / "g1lib.c")], check=True)
        so = ctypes.CDLL(str(LIB))
        so.g1_generate.restype = ctypes.c_int
        so.g1_replay.restype = ctypes.c_int
        lib.so = so
    return lib.so


def _buffers(ticks):
    return ((ctypes.c_ushort * (CELLS * (ticks + 1)))(), (ctypes.c_ubyte * (CELLS * (ticks + 1)))(), (ctypes.c_int * 6)())


def _stats(st) -> dict:
    return {"flags": [f for i, f in enumerate(FLAGS) if st[0] >> i & 1], "flag_tick": st[1], "cmds": st[2],
            "moved": st[3], "branched": st[4], "events": st[5]}


def generate(profile: str, seed: int, i: int):
    """The layout, commands, frames and stats of schedule `i` of `seed`."""
    pv = (ctypes.c_int * 13)(*PROFILES[profile])
    ticks = PROFILES[profile][2]
    start = (ctypes.c_ushort * CELLS)()
    cmds = (Cmd * 96)()
    frames, fdrv, st = _buffers(ticks)
    n = lib().g1_generate(pv, ctypes.c_ulonglong(seed), ctypes.c_ulonglong(i), start, cmds, frames, fdrv, st)
    return list(start), [(c.tick, c.cell, c.on) for c in cmds[:n]], frames, fdrv, _stats(st)


def replay(profile_values, start, cmds, ticks):
    pv = (ctypes.c_int * 13)(*profile_values)
    arr = (ctypes.c_ushort * CELLS)(*start)
    cs = (Cmd * max(1, len(cmds)))(*[Cmd(*c) for c in cmds])
    frames, fdrv, st = _buffers(ticks)
    lib().g1_replay(pv, arr, cs, len(cmds), frames, fdrv, st)
    return frames, fdrv, _stats(st)


# ---- block states --------------------------------------------------------------------------------

def state_of(v: int) -> str:
    k = v & 7
    if k == K_AIR:
        return "air"
    if k in (K_PISTON, K_STICKY):
        name = "piston" if k == K_PISTON else "sticky_piston"
        return f"{name}[extended={'true' if v & C_EXT else 'false'},facing={FACES[v >> 3 & 3]}]"
    return NAMES[k]


def cell_of(state: str) -> int:
    name, _, rest = state.partition("[")
    props = dict(kv.split("=") for kv in rest.rstrip("]").split(",") if kv)
    if name in ("piston", "sticky_piston"):
        v = (K_PISTON if name == "piston" else K_STICKY) | FACES.index(props["facing"]) << 3
        return v | (C_EXT if props.get("extended") == "true" else 0)
    for k, n in NAMES.items():
        if n == name:
            return k
    raise ValueError(state)


def case(profile: str, seed: int, i: int, origin) -> tuple[dict, dict]:
    """A harness case of schedule `i` and the twin's stats for it."""
    start, cmds, _, _, stats = generate(profile, seed, i)
    w, h, ticks = PROFILES[profile][:3]
    blocks = sorted([c % N, 1, c // N, state_of(v)] for c, v in enumerate(start)
                    if v != K_AIR and c % N <= w + 1 and c // N <= h + 1)
    # The order of a tick's inputs is the order their events run in: never sort them.
    inputs = [[t, c % N, 0, c // N, "redstone_block" if on else "air", False] for t, c, on in cmds]
    return ({"origin": list(origin), "place": "strict", "ticks": ticks, "tripwire": True, "blocks": blocks, "inputs": inputs,
             "box": [[0, 0, 0], [w + 1, 1, h + 1]], "g1": {"profile": profile, "seed": seed, "id": i}}, stats)


# ---- the subject ---------------------------------------------------------------------------------

def _model_view(v: int, k: int) -> tuple:
    if v & C_MOV:
        moved = v & 0x3F
        face, extending, source, start = v >> 8 & 3, v >> 10 & 1, v >> 11 & 1, v >> 12 & 15
        sticky = (moved & 7) == K_STICKY or ((moved & 7) == K_HEAD and moved & C_EXT)
        return ("moving_piston", (("extending", extending), ("face", face + 2), ("facing", FACES[face]),
                                  ("moved", repr(_model_view(moved, k))), ("progress", ((k - start) & 15) - 1),  # the saved progress is progressO
                                  ("source", source), ("type", "sticky" if source and sticky else "normal")))
    kind = v & 7
    if kind == K_AIR:
        return AIR
    if kind in (K_PISTON, K_STICKY):
        return ("piston" if kind == K_PISTON else "sticky_piston", (("extended", bool(v & C_EXT)), ("facing", FACES[v >> 3 & 3])))
    if kind == K_HEAD:
        return ("piston_head", (("facing", FACES[v >> 3 & 3]), ("type", "sticky" if v & C_EXT else "normal")))
    return (NAMES[kind], ())


def _flag(x) -> int:
    return 1 if str(x) in ("1", "True", "true", "1b") else 0


def view(state: str, be) -> tuple:
    """The same view of a server cell. A piston head's `short` is not compared."""
    name, _, rest = state.removeprefix("minecraft:").partition("[")
    p = dict(kv.split("=") for kv in rest.split("{")[0].rstrip("]").split(",") if kv)
    if name in ("piston", "sticky_piston"):
        return (name, (("extended", p.get("extended", "false") == "true"), ("facing", p.get("facing", "north"))))
    if name == "piston_head":
        return (name, (("facing", p.get("facing", "north")), ("type", p.get("type", "normal"))))
    if name == "moving_piston":
        moved, prog, ext, src, face = (be or "air;0;0;0;0").split(";")
        return (name, (("extending", _flag(ext)), ("face", int(face)), ("facing", p.get("facing", "north")),
                       ("moved", repr(view(moved, None))), ("progress", int(prog)), ("source", _flag(src)),
                       ("type", p.get("type", "normal"))))
    return (name, ())


def run(case: dict) -> tuple[list[dict], dict]:
    """The twin's frames of a case, from its blocks and inputs alone: {local cell: view} per frame
    up to the end, or up to and including the tick a flag was raised in; and its stats."""
    (_, _, _), (x1, _, z1) = case["box"]
    pv = list(PROFILES[case["g1"]["profile"]]) if "g1" in case else [x1 - 1, z1 - 1, case["ticks"], 0, 0, 1, *[0] * 7]
    pv[0], pv[1], pv[2] = x1 - 1, z1 - 1, case["ticks"]
    start = [K_OBS] * CELLS
    for z in range(1, z1):
        for x in range(1, x1):
            start[z * N + x] = K_AIR
    for x, y, z, state in case["blocks"]:
        start[z * N + x] = cell_of(state)
    cmds = [(t, z * N + x, 1 if state == "redstone_block" else 0) for t, x, y, z, state, _ in case["inputs"]]
    frames, fdrv, stats = replay(pv, start, cmds, case["ticks"])
    last = case["ticks"] if not stats["flags"] else stats["flag_tick"]
    out = []
    for k in range(last + 1):
        f = {}
        for z in range(z1 + 1):
            for x in range(x1 + 1):
                c = z * N + x
                if (v := _model_view(frames[k * CELLS + c], k)) != AIR:
                    f[(x, 1, z)] = v
                if fdrv[k * CELLS + c]:
                    f[(x, 0, z)] = ("redstone_block", ())
        out.append(f)
    return out, stats
