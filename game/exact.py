"""Library tests through spec.run on GameRig, against the server's own traces of them.

    python -m game.exact [SPEC... | --all] [--traces DIR] [--out FILE]

For each test with a server trace no older than its spec (traces/<spec>/<test>.json, or under
--traces, default this checkout's traces/), the game runs it as a satellite would (dense when
the server's trace is) and the two are compared: pass or fail, and frame by frame the tick,
event, signal levels and command replies. The game's traces go to game/target/traces."""

import argparse
import collections
import json
import subprocess
import sys
from pathlib import Path

from redstone import fileformat, library, spec as spec_module
from redstone.plots import MAIN, PLOTS, plot_for

HERE = Path(__file__).resolve().parent
REPO = HERE.parent


def spec_time(path: Path) -> float:
    """When the spec last changed: its commit time when clean, else its mtime."""
    def git(*a):
        return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True).stdout.strip()
    if str(path).startswith(str(REPO)) and not git("status", "--porcelain", "--", str(path)):
        return float(git("log", "-1", "--format=%ct", "--", str(path)) or path.stat().st_mtime)
    return path.stat().st_mtime


def frame_diff(mine: dict, real: dict) -> str | None:
    """The first frame where tick, event, signals or a command reply differ, or None."""
    for i, (a, b) in enumerate(zip(mine["frames"], real["frames"])):
        if (a["tick"], a["event"], a["signals"], a.get("reply")) != (b["tick"], b["event"], b["signals"], b.get("reply")):
            return (f"frame {i}: game {a['tick']} {a['event']!r} {a['signals']} {a.get('reply')!r} / "
                    f"server {b['tick']} {b['event']!r} {b['signals']} {b.get('reply')!r}")
    if len(mine["frames"]) != len(real["frames"]):
        return f"{len(mine['frames'])} frames / server {len(real['frames'])}"
    return None


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("specs", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--traces", default=str(REPO / "traces"))
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    from game.game import GameRig
    server_dir = Path(a.traces)
    spec_module.TRACE_DIR = HERE / "target" / "traces"
    paths = library.paths() if a.all else [library.path_of(n) for n in a.specs]
    tally, rows = collections.Counter(), []
    for path in paths:
        try:
            s = fileformat.load(path)
        except Exception as e:
            tally["unloadable"] += 1
            continue
        plot = plot_for(path) or MAIN
        for t in s.tests:
            p = server_dir / s.name / f"{t['name']}.json"
            if not p.exists():
                tally["no server trace"] += 1
                continue
            if p.stat().st_mtime < spec_time(path):
                tally["server trace older than the spec"] += 1
                continue
            real = json.loads(p.read_text())
            dense = not real.get("sparse")
            where = PLOTS.get(real.get("plot"), plot)  # where the server ran it: replies name coordinates
            try:
                spec_module._run(GameRig(where.origin, where.size, where.name), s, t, trace=dense)
                ok, why = True, ""
            except AssertionError as e:
                ok, why = False, str(e).splitlines()[0][:160]
            except Exception as e:
                tally["error"] += 1
                rows.append(f"ERROR {s.name}::{t['name']}: {type(e).__name__}: {str(e)[:200]}")
                print(rows[-1], flush=True)
                continue
            mine = json.loads((spec_module.TRACE_DIR / s.name / f"{t['name']}.json").read_text())
            server_ok = not real.get("failures")
            d = frame_diff(mine, real)
            agree = server_ok == ok
            tally["agree" if agree else "DISAGREE"] += 1
            tally[("frames equal" if d is None else "FRAMES DIFFER") + (" (dense)" if dense else " (sparse)")] += 1
            if not agree or d:
                rows.append(f"{'agree' if agree else 'DISAGREE'} game={'pass' if ok else 'fail'} server={'pass' if server_ok else 'fail'} "
                            f"{s.name}::{t['name']} {why} [{d or 'frames equal'}]")
                print(rows[-1], flush=True)
    print(dict(tally))
    if a.out:
        Path(a.out).write_text(json.dumps({"tally": dict(tally), "rows": rows}, indent=1) + "\n")
    return 1 if tally["DISAGREE"] or any(k.startswith("FRAMES DIFFER") for k in tally) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
