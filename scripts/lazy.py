"""python -m scripts.lazy {case,refill,verify,compare} ...   the lazy searcher (redsim/src/bin/lazy.rs) on a probe case

  case IN OUT [--alpha S,S,...] [--free X0,X1,Y0,Y1,Z] [--pin X,Y,Z ...]
                                          a case from another: --alpha replaces its alpha lines (the slots' own
                                          states always stay in the alphabet); --free makes every cell of that box
                                          a slot (air where the build has nothing) and drops the slots outside it;
                                          --pin takes slots away again

  refill [--out FILE] CASE -- ARGS...     run `lazy CASE refill ARGS...` at the load level; its JSON lines
  verify CASE RESULTS... [--redsim]       run one refill of every result line that has one on the in-memory game
                                          (game/run.sh probe --eval; --redsim: on redsim's probe instead)
                                          and say whether its doorway trace equals the original door's
  compare PROBE_RESULTS LAZY_RESULTS      the probe's complete hit lists against `refill --all`'s, draw by draw
                                          (both run with --keep-hits above the hit count); fails on a difference

A case is what `python -m scripts.probe case SPEC OUT` writes. The searcher leaves every emptied slot
undecided and decides it only as far as the game's code tells its states apart (redsim/src/lazy.rs).
"""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAZY = ROOT / "redsim" / "target" / "release" / "lazy"
PROBE = ROOT / "redsim" / "target" / "release" / "probe"


def gentle() -> list[str]:
    level = Path.home() / "Library/Application Support/ClaudeThrottle/level"
    name = level.read_text().strip() if level.exists() else "full"
    if name == "paused":
        raise SystemExit("load level is paused")
    return {"gentle": ["nice", "-n", "10", "taskpolicy", "-c", "utility", "-d", "utility"], "background": ["taskpolicy", "-b"]}.get(name, [])


def alphabet(case: Path) -> list[str]:
    """The case's states in the searchers' order: the slots' own first, then the alpha lines."""
    names: list[str] = []
    for line in case.read_text().splitlines():
        w = line.split()
        if w and w[0] in ("slot", "alpha"):
            s = w[4] if w[0] == "slot" else w[1]
            if s not in names:
                names.append(s)
    return names


def cmd_case(a) -> int:
    lines = Path(a.source).read_text().splitlines()
    cmds = [line for line in lines if line.startswith("cmd ")]
    built = {tuple(int(v.lstrip("~") or 0) for v in line.split()[2:5]) for line in cmds}
    slots = {tuple(map(int, line.split()[1:4])): line for line in lines if line.startswith("slot ")}
    alpha = [line for line in lines if line.startswith("alpha ")]
    if a.alpha is not None:
        alpha = [f"alpha {s}" for s in a.alpha.split(",") if s]
    if a.free:
        x0, x1, y0, y1, z = map(int, a.free.split(","))
        box = [(x, y, z) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
        cmds += [f"cmd setblock ~{x} ~{y} ~{z} air strict" for x, y, z in box if (x, y, z) not in built]
        slots = {p: slots.get(p, "slot {} {} {} air".format(*p)) for p in box}
    for pin in a.pin:
        slots.pop(tuple(map(int, pin.split(","))))
    head = [line for line in lines if not line.startswith(("cmd ", "slot ", "alpha "))]
    Path(a.out).write_text("\n".join(head + cmds + list(slots.values()) + alpha) + "\n")
    print(f"{a.out}: {len(slots)} slots, {len(alphabet(Path(a.out)))} states")
    return 0


def cmd_compare(a) -> int:
    rows = [[json.loads(line) for line in Path(p).read_text().splitlines() if line.startswith("{")] for p in (a.probe, a.lazy)]
    differ = hits = 0
    for p, q in zip(*rows, strict=True):
        if p["slots"] != q["slots"]:
            raise SystemExit(f"not the same draws: {p['slots']} against {q['slots']}")
        x, y = sorted(map(tuple, p["hit_list"])), sorted(map(tuple, q["hit_list"]))
        hits += len(x)
        if x != y or p["hits"] != q["hits"] or q.get("refused_leaves"):
            differ += 1
            print(f"slots {p['slots']}: probe {p['hits']} hits, lazy {q['hits']}, {q.get('refused_leaves')} refused leaves; only in one: {sorted(set(x) ^ set(y))[:6]}")
    print(f"{len(rows[0])} draws, {hits} hits, {differ} differ")
    return 1 if differ else 0


def cmd_refill(a) -> int:
    if not LAZY.exists():
        raise SystemExit("build it first: (cd redsim && cargo build --release --bin lazy)")
    run = subprocess.run(gentle() + [str(LAZY), a.case, "refill", *a.args], capture_output=True, text=True)
    sys.stdout.write(run.stdout)
    if a.out:
        with open(a.out, "a") as f:
            f.write(run.stdout)
    return run.returncode


def cmd_verify(a) -> int:
    names = alphabet(Path(a.case))
    bad = 0
    with tempfile.TemporaryDirectory() as universe:
        for path in a.results:
            for line in Path(path).read_text().splitlines():
                if not line.startswith("{"):
                    continue
                r = json.loads(line)
                if not r.get("fill"):
                    continue
                fill = ";".join("{},{},{}={}".format(*slot, names[v]) for slot, v in zip(r["slots"], r["fill"]))
                if a.redsim:
                    cmd = [str(PROBE), a.case, "--eval", fill]
                else:
                    cmd = [str(ROOT / "game" / "run.sh"), "probe", universe, str(ROOT / "server" / "server.properties"), a.case, "--eval", fill]
                out = subprocess.run(cmd, capture_output=True, text=True).stdout.strip().splitlines()
                verdict = out[-1] if out else "no answer"
                bad += verdict != "works"
                same = sum(v == o for v, o in zip(r["fill"], r["original"]))
                print(f"k={r['k']} draw={r['draw']} hold={r.get('hold')}: {verdict} ({same} of {r['k']} cells as the original)")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.lazy")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("refill")
    r.add_argument("--out")
    r.add_argument("case")
    r.add_argument("args", nargs=argparse.REMAINDER)
    c = sub.add_parser("case")
    c.add_argument("source")
    c.add_argument("out")
    c.add_argument("--alpha")
    c.add_argument("--free")
    c.add_argument("--pin", action="append", default=[])
    k = sub.add_parser("compare")
    k.add_argument("probe")
    k.add_argument("lazy")
    v = sub.add_parser("verify")
    v.add_argument("case")
    v.add_argument("results", nargs="+")
    v.add_argument("--redsim", action="store_true")
    a = ap.parse_args()
    if a.cmd == "case":
        return cmd_case(a)
    if a.cmd == "compare":
        return cmd_compare(a)
    if a.cmd == "refill":
        a.args = [x for x in a.args if x != "--"]
        return cmd_refill(a)
    return cmd_verify(a)


if __name__ == "__main__":
    sys.exit(main())
