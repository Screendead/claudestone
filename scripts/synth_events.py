"""python -m scripts.synth_events {admit,...}: the event encoding (redstone/synth/events.py).

  admit SPEC... [--slack N] [--pin] [--lmax N]   a known door with every cell pinned: the model's one
      run against the plane machine's, record for record and tick for tick. --pin fixes the
      machine's records too and names the rules that refuse them; --other asks for any run but the
      machine's (infeasible when the model's run is the only one); --slack N spare records a cell.
"""

import argparse
import sys
import time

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
        status = m.solve(seconds=a.seconds, workers=1)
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
                line += f" refused by: {m.core}"
        print(line)
    return 0 if ok else 1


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
    a = ap.parse_args()
    return {"admit": cmd_admit}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
