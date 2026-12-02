"""python -m scripts.synth_events {admit,...}: the event encoding (redstone/synth/events.py).

  admit SPEC... [--slack N] [--pin] [--lmax N]   a known door with every cell pinned: the model's one
      run against the plane machine's, record for record and tick for tick. --pin fixes the
      machine's records too and names the rules that refuse them; --other asks for any run but the
      machine's (infeasible when the model's run is the only one); --slack N spare records a cell.
"""

import argparse
import os
import subprocess
import sys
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
    recs = trace.records(actions)
    for p in m.box:
        got = [(t, ty, v[:4] if v[0] == "MV" else v[:2] if v[0] == "NB" else v) for t, _, ty, v in lines[p]]
        want = [(t, ty, v[:4] if v[0] == "MV" else v[:2] if v[0] == "NB" else v) for t, ty, v, _ in recs.get(p, [])]
        if got != want:
            n = next((i for i, (g, w) in enumerate(zip(got, want)) if g != w), min(len(got), len(want)))
            return f"cell {p} record {n + 1}: model {got[n] if n < len(got) else None}, machine {want[n] if n < len(want) else None}"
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
        recs = trace.records(actions)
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
        line = f"{path.split('/')[-1]}: {status} (build {built:.1f}s, solve {time.time() - t0 - built:.1f}s, {m.stats()})"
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


SPECS = Path.home() / "development" / "redstone-ai-tools" / "synth-events" / "specs"


def on_game(design, name, log=print):
    """Writes the design as a spec outside the repo and runs its tests (toggles, door_cycle) on the
    in-memory game. True when every test passes."""
    path = SPECS / "door" / f"{name}.redstone.yaml"
    door.write_spec(design, path, name)
    env = dict(os.environ, REDSTONE_SPEC_PATH=str(SPECS), REDSTONE_WATCH="0")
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
    recs = trace.records(actions)
    doorway = set(door.doorway_cells(d["doorway"]))
    pool = sorted(p for p, k in d["cells"].items() if k not in ("AIR", "OS") and p not in doorway)
    slots = sorted(random.Random(a.seed).sample(pool, a.k))
    allowed = {p: (ALPHABET if p in slots else (k,)) for p, k in d["cells"].items()}
    K = {p: max(len(recs.get(p, [])) + a.slack, a.free if p in slots else 0) for p in allowed}
    rise = sch["rise"]
    fall = sch["fall"] + a.time_slack
    end = fall + (sch["closed"] - sch["fall"]) + a.time_slack
    t0 = time.time()
    m = events.Model(d["W"], d["H"], allowed, K, rise, fall, end, lmax=a.lmax)
    m.build(sorted(doorway))
    built = time.time() - t0
    print(f"slots {slots}; built in {built:.1f}s: {m.stats()}", flush=True)
    status = m.solve(seconds=a.seconds, workers=a.workers, log=a.log)
    print(f"{status} in {time.time() - t0 - built:.1f}s")
    if status in ("OPTIMAL", "FEASIBLE"):
        got = m.design(d["doorway"])
        print("refill:", {p: (d["cells"][p], got["cells"][p]) for p in slots})
        print(door.picture(got))
        bad = door.verify(got)
        print("machine and redsim, three cycles:", "pass" if bad is None else bad)
        if a.game:
            print("game:", "pass" if on_game(got, f"refill_{Path(a.spec).name.split('.')[0]}_k{a.k}_s{a.seed}") else "FAIL")
    return 0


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
    r.add_argument("--slack", type=int, default=0, help="spare records in every cell that has any")
    r.add_argument("--free", type=int, default=6, help="least records in an emptied cell")
    r.add_argument("--time-slack", type=int, default=0)
    r.add_argument("--lmax", type=int, default=1)
    r.add_argument("--seconds", type=float, default=120)
    r.add_argument("--workers", type=int, default=1)
    r.add_argument("--log", action="store_true")
    r.add_argument("--game", action="store_true", help="run the answer on the in-memory game")
    a = ap.parse_args()
    return {"admit": cmd_admit, "refill": cmd_refill}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
