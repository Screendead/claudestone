"""python -m scripts.synth_events {admit,...}: the event encoding (redstone/synth/events.py).

  refill SPEC --k K [--seed S]   k of a known door's mechanism cells emptied and solved for again.
  solve --box WxH --at X,Y [--door WxH] [--open T --close T]   a door from nothing in that box.
      --skeleton pins the side-on pistons by rule; --wiring keeps pistons out of every other cell.
  check DESIGN [--game]   a design solve printed, on the machine, redsim and the in-memory game.
  admit SPEC... [--slack N] [--pin] [--lmax N]   a known door with every cell pinned: the model's one
      run against the plane machine's, entry for entry and tick for tick. --pin fixes the
      machine's entries too and names the rules that refuse them; --other asks for any run but the
      machine's (infeasible when the model's run is the only one); --slack N spare entries a cell.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from redstone import fileformat
from redstone.synth import door, events, trace


def witness(spec_path):
    spec = fileformat.load(spec_path)
    d, t_open, t_close = door.steady(door.spec_design(spec))
    sch = door.schedule(t_open, t_close)
    d = dict(d, t_open=t_open, t_close=t_close)
    first, actions, raised, ends = trace.run(d, sch["closed"] + 2, (sch["rise"], sch["fall"]))
    return d, sch, actions, ends


def compare(m, d, sch, actions, ends):
    """None, or the first difference between the model's solution and the machine's run."""
    design, lines = m.decode()
    recs = trace.entries(actions)
    for p in m.box:
        got = [(t, ty, v[:4] if v[0] == "MV" else v[:2] if v[0] == "NB" else v) for t, _, ty, v in lines[p]]
        want = [(t, ty, v[:4] if v[0] == "MV" else v[:2] if v[0] == "NB" else v) for t, ty, v, _ in recs.get(p, [])]
        if got != want:
            n = next((i for i, (g, w) in enumerate(zip(got, want)) if g != w), min(len(got), len(want)))
            return f"cell {p} entry {n + 1}: model {got[n] if n < len(got) else None}, machine {want[n] if n < len(want) else None}"
    order = sorted((t, off, p) for p in m.box for t, off, ty, _ in lines[p] if ty in "FSEB")
    mine = [(t, "FSEB"[off // m.R], p) for t, off, p in order]
    theirs = [(a["tick"], a["phase"], a["cell"]) for a in actions]
    if mine != theirs:
        n = next((i for i, (g, w) in enumerate(zip(mine, theirs)) if g != w), min(len(mine), len(theirs)))
        return f"action {n}: model {mine[n] if n < len(mine) else None}, machine {theirs[n] if n < len(theirs) else None}"
    return None


def cmd_admit(a):
    ok = True
    for path in a.spec:
        d, sch, actions, ends = witness(path)
        recs = trace.entries(actions)
        allowed = {p: (k,) for p, k in d["cells"].items()}
        K = {p: len(recs.get(p, [])) + (a.slack if recs.get(p) or a.all_slack else 0) for p in allowed}
        t0 = time.time()
        m = events.Model(d["W"], d["H"], allowed, K, sch["rise"], sch["fall"], sch["closed"], lmax=a.lmax, groups=a.pin)
        m.build(door.doorway_cells(d["doorway"]))
        if a.pin:
            m.pin({p: [(g[0], g[1]) for g in v] for p, v in recs.items()})
        if a.other:
            m.differs(recs, actions)
        built = time.time() - t0
        print(f"built in {built:.1f}s: {m.stats()}\n  per step (bools, clauses, linear): {m.sizes}", flush=True)
        status = m.solve(seconds=a.seconds, workers=a.workers, log=a.log, presolve=not a.no_presolve)
        line = f"{path.split('/')[-1]}: {status} (build {built:.1f}s, solve {time.time() - t0 - built:.1f}s, {peak()})"
        if status in ("OPTIMAL", "FEASIBLE"):
            diff = compare(m, d, sch, actions, ends)
            line += " same run as the machine" if diff is None else f" DIFFERS: {diff}"
            ok &= diff is None
        elif a.other and status == "INFEASIBLE":
            line += " (no other run)"
        else:
            ok = False
            if a.pin:
                line += f" refused by: {getattr(m, "core", None)}"
        print(line)
    return 0 if ok else 1


def specs_dir():
    """Where answers are written as specs: outside the repo, laid out like library/."""
    return Path(os.environ.get("SYNTH_SPECS") or tempfile.mkdtemp(prefix="synth-specs-"))


def on_game(design, name, log=print):
    """Writes the design as a spec outside the repo and runs its tests (toggles, door_cycle) on the
    in-memory game. True when every test passes."""
    specs = specs_dir()
    door.write_spec(design, specs / "door" / f"{name}.redstone.yaml", name)
    env = dict(os.environ, REDSTONE_SPEC_PATH=str(specs), REDSTONE_WATCH="0")
    out = subprocess.run([sys.executable, "-m", "scripts.try", name, "--game"], env=env, capture_output=True, text=True)
    lines = [ln for ln in out.stdout.splitlines() if ln.startswith(("PASS", "FAIL", "ERROR"))]
    for ln in lines or out.stdout.splitlines()[-5:] + out.stderr.splitlines()[-5:]:
        log("  game: " + ln)
    return bool(lines) and all(ln.startswith("PASS") for ln in lines)


ALPHABET = ("AIR", "ST", "OB", "RB", "NB", "TD") + events.OBSK + events.PK


def cmd_refill(a):
    """A known door with k of its mechanism cells emptied (every non-air cell but the doorway's
    and the input), the same door constraints and the original's open and close times plus slack."""
    import random
    d, sch, actions, ends = witness(a.spec)
    recs = trace.entries(actions)
    doorway = set(door.doorway_cells(d["doorway"]))
    pool = sorted(p for p, k in d["cells"].items() if k not in ("AIR", "OS") and p not in doorway and not (a.wiring and k in events.PK))
    slots = sorted(random.Random(a.seed).sample(pool, a.k))
    free = tuple(k for k in ALPHABET if not (a.wiring and k in events.PK))
    allowed = {p: (free if p in slots else (k,)) for p, k in d["cells"].items()}
    K = {p: max(len(recs.get(p, [])) + a.slack, a.free if p in slots else 0) for p in allowed}
    rise = sch["rise"]
    fall = sch["fall"] + a.time_slack
    end = fall + (sch["closed"] - sch["fall"]) + a.time_slack
    t0 = time.time()
    m = events.Model(d["W"], d["H"], allowed, K, rise, fall, end, lmax=a.lmax)
    m.build(sorted(doorway))
    if a.doorway_trace:
        m.pin(recs, sorted(doorway))
    built = time.time() - t0
    print(f"pool {len(pool)}, slots {slots}; built in {built:.1f}s: {m.stats()}", flush=True)
    status = m.solve(seconds=a.seconds, workers=a.workers, log=a.log, presolve=not a.no_presolve)
    print(f"{status} in {time.time() - t0 - built:.1f}s, {peak()}", flush=True)
    if status in ("OPTIMAL", "FEASIBLE"):
        got = m.design(d["doorway"])
        print("refill:", {p: (d["cells"][p], got["cells"][p]) for p in slots})
        print(door.picture(got))
        print("design:", json.dumps({"W": got["W"], "H": got["H"], "doorway": got["doorway"], "t_open": got["t_open"], "t_close": got["t_close"],
                                     "cells": {f"{x},{y}": k for (x, y), k in got["cells"].items() if k != "AIR"}}), flush=True)
        if not a.no_check:
            check(got, a.game, f"refill_{Path(a.spec).name.split('.')[0]}_k{a.k}_s{a.seed}")
    return 0


def side_on(W, H, doorway):
    """The side-on skeleton for a doorway two cells wide: each doorway cell's block is worked along
    its row by a sticky piston two cells out on its own side, the cell between left empty (where
    the block parks)."""
    dx, dy, dw, dh = doorway
    if dw != 2:
        raise SystemExit("the side-on skeleton is for doorways two cells wide")
    if dx - 2 < 1 or dx + 3 > W:
        raise SystemExit("no room for the side-on skeleton in this box")
    pins = {}
    for y in range(dy, dy + dh):
        pins.update({(dx - 2, y): "PE1", (dx - 1, y): "AIR", (dx + 3, y): "PW1", (dx + 2, y): "AIR"})
    return pins


def cmd_solve(a):
    """A door from nothing: every cell of a W x H box free but the doorway's, the input cell free."""
    W, H = a.box
    doorway = (a.at[0], a.at[1], a.door[0], a.door[1])
    cells = set(door.doorway_cells(doorway))
    osc = set(door.os_candidates(W, H, doorway))
    box = [(x, y) for y in range(1, H + 1) for x in range(1, W + 1)]
    pins = {}
    for item in a.pin or ():
        xy, k = item.split("=")
        pins[tuple(int(v) for v in xy.split(","))] = k
    free = tuple(k for k in ALPHABET if not (a.wiring and k in events.PK))
    if a.skeleton:
        pins.update(side_on(W, H, doorway))
    allowed = {p: ("QZ",) if p in cells else (pins[p],) if p in pins else free + (("OS",) if p in osc else ()) for p in box}
    K = {p: a.entries for p in box}
    rise, fall = 2, 2 + a.open + 2
    t0 = time.time()
    m = events.Model(W, H, allowed, K, rise, fall, fall + a.close, lmax=a.lmax)
    m.build(sorted(cells))
    built = time.time() - t0
    print(f"box {W}x{H} doorway {doorway}; built in {built:.1f}s: {m.stats()}", flush=True)
    status = m.solve(seconds=a.seconds, workers=a.workers, log=a.log, presolve=not a.no_presolve)
    print(f"{status} in {time.time() - t0 - built:.1f}s, {peak()}", flush=True)
    if status in ("OPTIMAL", "FEASIBLE"):
        got = m.design(doorway)
        print(door.picture(got))
        print("design:", json.dumps({"W": W, "H": H, "doorway": doorway, "t_open": got["t_open"], "t_close": got["t_close"],
                                     "cells": {f"{x},{y}": k for (x, y), k in got["cells"].items() if k != "AIR"}}), flush=True)
        if not a.no_check:
            check(got, a.game, a.name or f"synth_{a.door[0]}x{a.door[1]}_{W}x{H}")
    return 0


def check(got, game, name):
    bad = door.verify(got)
    print("machine and redsim, three cycles:", "pass" if bad is None else bad)
    if game:
        print("game:", "pass" if on_game(got, name) else "FAIL")
    return bad is None


def cmd_check(a):
    """A design printed by solve (its JSON) on the machine, redsim and, with --game, the game."""
    j = json.loads(Path(a.design).read_text() if Path(a.design).exists() else a.design)
    cells = {(x, y): "AIR" for x in range(1, j["W"] + 1) for y in range(1, j["H"] + 1)}
    cells.update({tuple(int(v) for v in k.split(",")): kind for k, kind in j["cells"].items()})
    ins = {}
    for p, k in cells.items():
        if k == "NB":
            below = cells.get((p[0], p[1] - 1), "AIR")
            ins[p] = "iB" if below == "NB" else "iD" if below in ("ST", "QZ", "OB", "OS") + events.OBSK else "iH"
    got = {"W": j["W"], "H": j["H"], "doorway": tuple(j["doorway"]), "cells": cells, "ins": ins, "t_open": j["t_open"], "t_close": j["t_close"]}
    print(door.picture(got))
    return 0 if check(got, a.game, a.name) else 1


def peak():
    import resource
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return f"peak memory {r / (1 << 30 if sys.platform == 'darwin' else 1 << 20):.1f} GB"


def pair(s):
    return tuple(int(v) for v in s.replace("x", ",").split(","))


def main():
    ap = argparse.ArgumentParser(prog="python -m scripts.synth_events")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("admit")
    c.add_argument("spec", nargs="+")
    c.add_argument("--slack", type=int, default=0)
    c.add_argument("--all-slack", action="store_true")
    c.add_argument("--pin", action="store_true")
    c.add_argument("--other", action="store_true", help="require a run other than the machine's: must be infeasible")
    c.add_argument("--lmax", type=int, default=1)
    c.add_argument("--seconds", type=float, default=120)
    c.add_argument("--workers", type=int, default=1)
    c.add_argument("--log", action="store_true")
    c.add_argument("--no-presolve", action="store_true")
    r = sub.add_parser("refill")
    r.add_argument("spec")
    r.add_argument("--k", type=int, default=4)
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--slack", type=int, default=0, help="spare entries in every cell that has any")
    r.add_argument("--free", type=int, default=6, help="least entries in an emptied cell")
    r.add_argument("--time-slack", type=int, default=0)
    r.add_argument("--lmax", type=int, default=1)
    r.add_argument("--seconds", type=float, default=120)
    r.add_argument("--workers", type=int, default=1)
    r.add_argument("--log", action="store_true")
    r.add_argument("--game", action="store_true", help="run the answer on the in-memory game")
    r.add_argument("--doorway-trace", action="store_true",
                   help="the doorway's cells change exactly as in the original, tick for tick (scripts.probe's criterion)")
    r.add_argument("--no-presolve", action="store_true")
    r.add_argument("--no-check", action="store_true")
    r.add_argument("--wiring", action="store_true", help="pistons are neither emptied nor put in")
    v = sub.add_parser("solve")
    v.add_argument("--box", type=pair, required=True, help="WxH")
    v.add_argument("--door", type=pair, default=(2, 2), help="WxH of the doorway")
    v.add_argument("--at", type=pair, required=True, help="x,y of the doorway's low corner (cells count from 1)")
    v.add_argument("--open", type=int, default=12)
    v.add_argument("--close", type=int, default=12)
    v.add_argument("--entries", type=int, default=6, help="entries a cell")
    v.add_argument("--pin", action="append", help="x,y=KIND")
    v.add_argument("--lmax", type=int, default=1)
    v.add_argument("--seconds", type=float, default=300)
    v.add_argument("--workers", type=int, default=4)
    v.add_argument("--log", action="store_true")
    v.add_argument("--game", action="store_true")
    v.add_argument("--name")
    v.add_argument("--no-check", action="store_true", help="print the design only (a desktop run has no redsim)")
    v.add_argument("--no-presolve", action="store_true")
    v.add_argument("--wiring", action="store_true", help="free cells are never pistons (pin the pistons)")
    v.add_argument("--skeleton", action="store_true", help="pin the side-on pistons and their parking cells")
    k = sub.add_parser("check")
    k.add_argument("design", help="solve's design JSON, or a file holding it")
    k.add_argument("--game", action="store_true")
    k.add_argument("--name", default="synth_check")
    a = ap.parse_args()
    return {"admit": cmd_admit, "refill": cmd_refill, "solve": cmd_solve, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
