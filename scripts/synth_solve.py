"""Door synthesis by SAT on the plane machine (redstone/synth/door.py).

    python -m scripts.synth_solve refill SPEC --k K [--seed S] [--slack N] [--seconds S] [--plain] [--build-seconds S]
    python -m scripts.synth_solve solve --door W,H --box W,H --at X,Y --open T --close T [--os X,Y] [--seconds S] [--write NAME]
    python -m scripts.synth_solve minimise --door W,H --open T --close T [--max-area A] [--seconds S] [--conflicts N] [--mirror] [--write NAME]

Coordinates are the plane case's: the box is x 1..W, y 1..H. Solved specs go to sketches/door/synth/.
"""

import argparse
import json
import time
from pathlib import Path

from redstone.synth import door

OUT = Path(__file__).resolve().parents[1] / "sketches" / "door" / "synth"


def pair(s):
    a, b = s.split(",")
    return int(a), int(b)


def report(status, d, stats, name=None, args=None):
    print(f"{status}: rounds {stats.get('rounds')}, conflicts {stats.get('conflicts')}, solve {stats.get('solve_time', 0):.2f}s, "
          f"verify {stats.get('verify_time', 0):.2f}s, rejected {stats.get('rejected')}")
    if d:
        print(door.picture(d))
        print("DESIGN", json.dumps({"W": d["W"], "H": d["H"], "doorway": d["doorway"], "t_open": d["t_open"], "t_close": d["t_close"],
                                    "cells": {f"{x},{y}": k for (x, y), k in d["cells"].items()}, "ins": {f"{x},{y}": k for (x, y), k in d.get("ins", {}).items()}}))
        if name:
            path = OUT / f"{name}.redstone.yaml"
            door.write_spec(d, path, name, f"Synthesised by scripts.synth_solve: box {d['W']}x{d['H']}, opens within {d['t_open']} gt, closes within {d['t_close']} gt.")
            print(f"wrote {path}")


def cmd_refill(a):
    t0 = time.time()
    out, orig = door.refill(a.spec, a.k, a.seed, slack=a.slack, seconds=a.seconds,
                            exhaustive=0 if a.plain else 1 << 20, build_seconds=a.build_seconds, window=a.window)
    d = out.pop("design", None)
    path = "signatures (exhaustive)" if out["exhaustive"] else "plain CNF"
    print(f"k={a.k} seed={a.seed} slots {out['slots']} of {out['pool']}; path {path}; design space {out['space']}")
    print(f"  T_open {out['t_open']} T_close {out['t_close']}; build {out['build_time']:.2f}s ({out['built']}, {out['ticks_built']} ticks); "
          f"{out['vars']} vars, {out['clauses']} clauses; status {out['status']}, conflicts {out['conflicts']}, "
          f"solve {out['solve_time']:.2f}s, verify {out.get('verify_time', 0):.2f}s, rejected {out['rejected']}")
    if out["solutions"] is not None:
        print(f"  designs that pass: {out['solutions']} of {out['space']}")
    if out["divergence"]:
        print(f"  the machine with variables differs from it with bools on the original design: tick, cell, symbolic, concrete = {out['divergence']}")
    if d:
        print("DESIGN", json.dumps({"W": d["W"], "H": d["H"], "doorway": d["doorway"], "t_open": d["t_open"], "t_close": d["t_close"],
                                    "cells": {f"{x},{y}": k for (x, y), k in d["cells"].items()}, "ins": {f"{x},{y}": k for (x, y), k in d.get("ins", {}).items()}}))
        print(f"  refill {out['refill']}; equals the original: {out['equals_original']}")
        print(door.picture(d))
    print(f"  wall {time.time() - t0:.1f}s")


def cmd_solve(a):
    W, H = pair(a.box)
    dw, dh = pair(a.door)
    x, y = pair(a.at)
    pins = {pair(w.split("=")[0]): w.split("=")[1] for w in (a.pins or "").split(";") if w}
    e = door.encode(W, H, (x, y, dw, dh), a.open, a.close, os=pair(a.os) if a.os else None, pins=pins, build_seconds=a.build_seconds)
    print(f"build {e.build_time:.2f}s ({e.status}): {e.n_vars} vars, {len(e.clauses)} clauses")
    status, d, st = door.cegis(e, seconds=a.seconds, conflicts=a.conflicts)
    report(status, d, st, a.write)


def cmd_minimise(a):
    dw, dh = pair(a.door)
    d, results = door.minimise(dw, dh, a.open, a.close, max_area=a.max_area, seconds=a.seconds, conflicts=a.conflicts,
                               mirror=a.mirror, build_seconds=a.build_seconds, min_w=a.min_w, min_h=a.min_h)
    unsat = [r for r in results if r["status"] == "unsat"]
    other = [r for r in results if r["status"] not in ("unsat", "sat")]
    print(f"{len(results)} instances: {len(unsat)} unsat, {len(other)} out of budget ({sorted({r['status'] for r in other})})")
    if d:
        report("sat", d, {}, a.write)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("refill")
    r.add_argument("spec")
    r.add_argument("--k", type=int, required=True)
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--slack", type=int, default=2)
    r.add_argument("--seconds", type=float, default=60)
    r.add_argument("--build-seconds", type=float, default=100)
    r.add_argument("--window", type=int, help="cells further than this from every emptied slot must repeat the original run")
    r.add_argument("--plain", action="store_true", help="plain CNF even where the design space is small enough to enumerate")
    for name in ("solve", "minimise"):
        s = sub.add_parser(name)
        s.add_argument("--door", required=True)
        s.add_argument("--open", type=int, required=True)
        s.add_argument("--close", type=int, required=True)
        s.add_argument("--seconds", type=float, default=30)
        s.add_argument("--conflicts", type=int)
        s.add_argument("--build-seconds", type=float, default=60)
        s.add_argument("--write")
        if name == "solve":
            s.add_argument("--box", required=True)
            s.add_argument("--at", required=True)
            s.add_argument("--os")
            s.add_argument("--pins", help='cells fixed in advance: "x,y=KIND;x,y=KIND"')
        else:
            s.add_argument("--max-area", type=int, default=12)
            s.add_argument("--min-w", type=int)
            s.add_argument("--min-h", type=int)
            s.add_argument("--mirror", action="store_true")
    ap.add_argument("--stream", action="store_true", help="hand clauses to the solver as they are made instead of keeping them")
    ap.add_argument("--no-verify", action="store_true", help="return the solver's model without the redsim check (where redsim is not at hand)")
    ap.add_argument("--machine", default="exact", choices=("exact", "rounds"),
                    help="what the instance is unrolled with: the exact machine, or the conservative rounds machine (smaller, local)")
    a = ap.parse_args()
    door.VERIFY = not a.no_verify
    door.STREAM = a.stream
    if a.machine == "rounds":
        from redstone.synth import rounds
        door.ENCODER = rounds
        door.ALPHABET = tuple(k for k in rounds.DESIGN_KINDS if k not in ("QZ", "OS"))
    {"refill": cmd_refill, "solve": cmd_solve, "minimise": cmd_minimise}[a.cmd](a)


if __name__ == "__main__":
    main()
