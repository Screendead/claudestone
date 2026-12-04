"""The door screen's CPU twin from Python (ctypes over doorlib.c, built on first use): candidates as
JSON, their scores and frames, their firing schedules for g1.fire, and harness cases for the server.

A candidate's JSON: geo [w, h, m, phase, cmdt, drive] (a three-number geo has phases of 16 ticks,
toggles in the first 12; drive defaults to 0, see door.h's door_geo); cells, the closed board as {index: rest value} of the non-air region cells; open and
close, toggles [phase tick, cell] in order (close is null when mirrored); or, for a firing candidate,
fire: piston events [global tick, cell, 0 extend or 1 retract] in run order, the close phase's from
tick phase on.
"""

import ctypes
import subprocess
from pathlib import Path

import g1

HERE = Path(__file__).resolve().parent
LIB = HERE / "build" / "doorlib.so"
N, CELLS = g1.N, g1.CELLS
SLOTS, FIRE = 16, 160
PHASE, CMDT = 16, 12  # a three-number geo's
RES = ("flags", "flag_tick", "hit", "door_left", "moving", "mismatch", "open_t", "close_t", "box", "r0", "c0", "r1", "c1",
       "pistons", "blocks", "energy")


class Cand(ctypes.Structure):
    _fields_ = [("cell", ctypes.c_ubyte * CELLS), ("no", ctypes.c_ubyte), ("nc", ctypes.c_ubyte), ("mirror", ctypes.c_ubyte),
                ("pad", ctypes.c_ubyte), ("ot", ctypes.c_ubyte * SLOTS), ("oc", ctypes.c_ubyte * SLOTS),
                ("ct", ctypes.c_ubyte * SLOTS), ("cc", ctypes.c_ubyte * SLOTS),
                ("fire", ctypes.c_ubyte), ("nf", ctypes.c_ubyte), ("fpad0", ctypes.c_ubyte), ("fpad1", ctypes.c_ubyte),
                ("ft", ctypes.c_ubyte * FIRE), ("fc", ctypes.c_ubyte * FIRE), ("fk", ctypes.c_ubyte * FIRE)]


def full(geo) -> tuple:
    """geo as (w, h, m, phase, cmdt, drive)."""
    g = tuple(geo) if len(geo) >= 5 else (*geo, PHASE, CMDT)
    return g if len(g) == 6 else (*g, 0)


def ticks(geo) -> int:
    return 2 * full(geo)[3]


def _g(geo, mat=0, deep=0):
    return (ctypes.c_int * 8)(*full(geo), mat, deep)


def lib():
    if not hasattr(lib, "so"):
        sources = [HERE / "g1.h", HERE / "door.h", HERE / "doorlib.c"]
        if not LIB.exists() or LIB.stat().st_mtime < max(s.stat().st_mtime for s in sources):
            LIB.parent.mkdir(exist_ok=True)
            subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-o", str(LIB), str(HERE / "doorlib.c")], check=True)
        lib.so = ctypes.CDLL(str(LIB))
        sz = (ctypes.c_int * 3)()
        lib.so.door_sizes(sz)
        assert sz[0] == ctypes.sizeof(Cand), (sz[0], ctypes.sizeof(Cand))
    return lib.so


def region(geo, i):
    w, h, m = geo[:3]
    r, c = divmod(i, N)
    return 1 <= r <= h + 2 * m and 1 <= c <= w + 2 * m


def doorway(geo, i):
    w, h, m = geo[:3]
    r, c = divmod(i, N)
    return m < r <= m + h and m < c <= m + w


def cand(geo, cells: dict, open_, close=None, fix=True, fire=None) -> Cand:
    d = Cand()
    for i in range(CELLS):
        d.cell[i] = cells.get(i, g1.K_AIR) if region(geo, i) else g1.K_OBS
    if fire is not None:
        assert len(fire) <= FIRE and not open_ and close is None
        d.fire, d.nf = 1, len(fire)
        for k, (t, c, kind) in enumerate(fire):
            d.ft[k], d.fc[k], d.fk[k] = t, c, kind
        assert [d.ft[k] for k in range(d.nf)] == sorted(d.ft[k] for k in range(d.nf)), "fire events out of tick order"
    else:
        d.no, d.mirror = len(open_), close is None
        for k, (t, c) in enumerate(open_):
            d.ot[k], d.oc[k] = t, c
        if close is not None:
            d.nc = len(close)
            for k, (t, c) in enumerate(close):
                d.ct[k], d.cc[k] = t, c
    if fix:
        lib().door_fix_c(_g(geo), ctypes.byref(d))
    return d


def from_bytes(b: bytes) -> Cand:
    return Cand.from_buffer_copy(b)


def to_json(geo, d: Cand) -> dict:
    j = {"geo": list(full(geo)), "cells": {str(i): d.cell[i] for i in range(CELLS) if region(geo, i) and d.cell[i] != g1.K_AIR}}
    if d.fire:
        return {**j, "fire": [[d.ft[k], d.fc[k], d.fk[k]] for k in range(d.nf)]}
    return {**j, "open": [[d.ot[k], d.oc[k]] for k in range(d.no)],
            "close": None if d.mirror else [[d.ct[k], d.cc[k]] for k in range(d.nc)]}


def from_json(j: dict, fix=False) -> tuple:
    geo = full(j["geo"])
    return geo, cand(geo, {int(i): v for i, v in j["cells"].items()}, j.get("open", []), j.get("close"), fix=fix, fire=j.get("fire"))


def score(geo, d: Cand, frames=False, how=0):
    """The chains' score of d; with frames, its frames too. how: see door_eval (bit 0 a firing candidate as
    driver commands, bit 1 a flat plane); then the result is that run's."""
    o = (ctypes.c_int * 16)()
    n = CELLS * (ticks(geo) + 1)
    fr, fd = ((ctypes.c_ushort * n)(), (ctypes.c_ubyte * n)()) if frames or how else (None, None)
    lib().door_score_c(_g(geo), ctypes.byref(d), o, fr, fd, how)
    r = dict(zip(RES, o))
    r["flags"] = [f for i, f in enumerate(g1.FLAGS) if r["flags"] >> i & 1]
    return (r, fr, fd) if frames else r


def schedules(d: Cand):
    """The toggles of each phase as the evaluator runs them."""
    op = [(d.ot[k], d.oc[k]) for k in range(d.no)]
    if d.mirror:
        last = op[-1][0] if op else 0
        cl = [(last - t, c) for t, c in reversed(op)]
    else:
        cl = [(d.ct[k], d.cc[k]) for k in range(d.nc)]
    return op, cl


def commands(d: Cand, geo=None):
    """[(global tick, cell, on)] in order: a toggle sets the driver behind its cell if none is there; a
    firing candidate's extension sets it and its retraction clears it."""
    if d.fire:
        return [(d.ft[k], d.fc[k], 1 - d.fk[k]) for k in range(d.nf)]
    phase = full(geo)[3] if geo else PHASE
    drv = {i for i in range(CELLS) if d.cell[i] & 7 in (g1.K_PISTON, g1.K_STICKY) and d.cell[i] & g1.C_EXT}
    out = []
    for ph, sched in enumerate(schedules(d)):
        for t, c in sched:
            on = c not in drv
            (drv.add if on else drv.discard)(c)
            out.append((ph * phase + t, c, int(on)))
    return out


def fire_events(d: Cand, geo=None):
    """The firing schedule of a candidate's commands, for g1.fire: each command's event, in order."""
    return [(t, c, 0 if on else 1) for t, c, on in commands(d, geo)]


GLYPH = {g1.K_AIR: "..", g1.K_OBS: "##", g1.K_STONE: "St", g1.K_SLIME: "Sl", g1.K_HONEY: "Ho"}
ARROW = "v^<>"  # facings 0..3: down, up, -col, +col


def glyph(v: int) -> str:
    k = v & 7
    if k in GLYPH:
        return GLYPH[k]
    a = ARROW[v >> 3 & 3]
    if k == g1.K_HEAD:
        return ("H" if v & g1.C_EXT else "h") + a
    return ("P" if k == g1.K_STICKY else "p") + a + ("+" if v & g1.C_EXT else "")


def picture(geo, d: Cand, box=None) -> list[str]:
    """The closed board, top row first. p/P piston/sticky (+ extended and driven), h/H heads,
    St stone, Sl slime, Ho honey; arrows give facing; the doorway's cells are in brackets."""
    w, h, m = geo[:3]
    r0, c0, r1, c1 = box or (1, 1, h + 2 * m, w + 2 * m)
    rows = []
    for r in range(r1, r0 - 1, -1):
        cells = []
        for c in range(c0, c1 + 1):
            i = r * N + c
            s = glyph(d.cell[i])
            cells.append(f"[{s:3}]" if doorway(geo, i) else f" {s:3} ")
        rows.append("".join(cells).rstrip())
    return rows


# ---- harness cases ----------------------------------------------------------------------------

def case(geo, d: Cand, plane: str, origin) -> dict:
    """The candidate as one harness case: the closed board and its drivers placed strict, then the
    open and close commands on one timeline of 2 * phase ticks. A firing candidate's events become
    driver commands; check them with how_of(plane) on the twin first."""
    w, h, m = geo[:3]
    faces, at = g1.PLANES[plane]
    rw, rh = w + 2 * m, h + 2 * m
    blocks = []
    for i in range(CELLS):
        r, c = divmod(i, N)
        if c > rw + 1 or r > rh + 1 or d.cell[i] == g1.K_AIR:
            continue
        blocks.append([*at(c, r, 1), g1.state_of(d.cell[i], faces)])
        if d.cell[i] & 7 in (g1.K_PISTON, g1.K_STICKY) and d.cell[i] & g1.C_EXT:
            blocks.append([*at(c, r, 0), "redstone_block"])
    blocks.sort()
    inputs = [[t, *at(c % N, c // N, 0), "redstone_block" if on else "air", False] for t, c, on in commands(d, geo)]
    return {"origin": list(origin), "place": "strict", "ticks": ticks(geo), "tripwire": True, "blocks": blocks, "inputs": inputs,
            "box": [[0, 0, 0], list(at(rw + 1, rh + 1, 1))], "g1": {"profile": "door" if plane == "flat" else "wall", "plane": plane}}


def how_of(d: Cand, plane: str) -> int:
    """door_eval's `how` for a harness case of d on plane: drivers, flat or standing."""
    return (1 if d.fire else 0) | (2 if plane == "flat" else 0)


def as_drivers(geo, d: Cand, plane: str) -> dict:
    """Whether a firing candidate's events, run as the driver commands a case places, move every
    block as its firing run does, frame for frame (cells only), with no flag."""
    r0, f0, _ = score(geo, d, frames=True)
    r1, f1, _ = score(geo, d, how=how_of(d, plane), frames=True)
    n = CELLS * (ticks(geo) + 1)
    return {"same": not r0["flags"] and not r1["flags"] and all(f0[i] == f1[i] for i in range(n)), "flags": r1["flags"],
            "flag_tick": r1["flag_tick"]}


def twin_frames(geo, d: Cand, plane: str):
    """The twin's frames of the case, as g1.run gives them: {local cell: view} per frame, up to the
    end or the tick a flag was raised in; and the score."""
    w, h, m = geo[:3]
    faces, at = g1.PLANES[plane]
    r, fr, fd = score(geo, d, frames=True, how=how_of(d, plane))
    last = ticks(geo) if not r["flags"] else r["flag_tick"]
    out = []
    for k in range(last + 1):
        f = {}
        for rr in range(h + 2 * m + 2):
            for c in range(w + 2 * m + 2):
                i = rr * N + c
                if (v := g1._model_view(fr[k * CELLS + i], k, faces)) != g1.AIR:
                    f[at(c, rr, 1)] = v
                if fd[k * CELLS + i]:
                    f[at(c, rr, 0)] = ("redstone_block", ())
        out.append(f)
    return out, r


def _rank(r):
    return (r["box"], r["pistons"], r["open_t"] + r["close_t"], r["blocks"])


def trim(geo, d: Cand) -> Cand:
    """A hit pared down greedily on the twin: drop any block (its head or base goes with it), toggle
    or piston event whose loss keeps it a hit and ranks no worse on box, pistons, ticks, blocks."""
    best = score(geo, d)
    assert best["hit"]
    changed = True
    while changed:
        changed = False
        tries = [("cell", i) for i in range(CELLS) if region(geo, i) and not doorway(geo, i) and d.cell[i] != g1.K_AIR]
        tries += [("fire", k) for k in range(d.nf)] if d.fire else (
            [("open", k) for k in range(d.no)] + ([] if d.mirror else [("close", k) for k in range(d.nc)]))
        for kind, k in tries:
            e = Cand.from_buffer_copy(bytes(d))
            if kind == "cell":
                if e.cell[k] == g1.K_AIR:
                    continue
                e.cell[k] = g1.K_AIR
                lib().door_fix_c(_g(geo), ctypes.byref(e))
            elif kind == "fire":
                for j in range(k, e.nf - 1):
                    e.ft[j], e.fc[j], e.fk[j] = e.ft[j + 1], e.fc[j + 1], e.fk[j + 1]
                e.nf -= 1
                e.ft[e.nf] = e.fc[e.nf] = e.fk[e.nf] = 0
            else:
                t, c, n = (e.ot, e.oc, "no") if kind == "open" else (e.ct, e.cc, "nc")
                m = getattr(e, n)
                if m <= 1 or k >= m:
                    continue
                for j in range(k, m - 1):
                    t[j], c[j] = t[j + 1], c[j + 1]
                t[m - 1] = c[m - 1] = 0
                setattr(e, n, m - 1)
            r = score(geo, e)
            if r["hit"] and _rank(r) <= _rank(best):  # every removal shrinks blocks or toggles, so this ends
                d, best, changed = e, r, True
                break
    return d
