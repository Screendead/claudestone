"""python -m scripts.lazy {refill,verify} ...   the lazy searcher (redsim/src/bin/lazy.rs) on a probe case

  refill [--out FILE] CASE -- ARGS...     run `lazy CASE refill ARGS...` at the load level; its JSON lines
  verify CASE RESULTS... [--redsim]       run one refill of every result line that has one on the in-memory game
                                          (game/run.sh probe --eval; --redsim: on redsim's probe instead)
                                          and say whether its doorway trace equals the original door's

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
    v = sub.add_parser("verify")
    v.add_argument("case")
    v.add_argument("results", nargs="+")
    v.add_argument("--redsim", action="store_true")
    a = ap.parse_args()
    if a.cmd == "refill":
        a.args = [x for x in a.args if x != "--"]
        return cmd_refill(a)
    return cmd_verify(a)


if __name__ == "__main__":
    sys.exit(main())
