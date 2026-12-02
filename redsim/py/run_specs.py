"""Run library specs through redstone.spec.run on SimRig and compare with the server's last
result (traces/<spec>/<test>.json in the repo, or the dirs in $REDSIM_SERVER_TRACES, first found: no failures = passed).

    python py/run_specs.py <spec>... | --all-supported

$REDSIM_PLOT builds every spec in that plot instead of its folder's (or main), as REDSTONE_PLOT
does on the server. Traces go to target/sim-traces, never the repo's traces/."""
import collections
import json
import subprocess
import sys
import traceback
from pathlib import Path

from simrig import SimRig, Unsupported

from redstone import fileformat, library, spec as spec_module  # noqa: E402
from redstone.plots import MAIN, PLOTS, plot_for  # noqa: E402
from redstone.harness import BUTTON_TICKS  # noqa: E402,F401

import os

REPO = Path(__file__).resolve().parents[2]
# Searched in order: the first that holds a test's trace is used.
SERVER_TRACES = [Path(d) for d in os.environ.get("REDSIM_SERVER_TRACES", str(REPO / "traces")).split(os.pathsep)]
spec_module.TRACE_DIR = Path(__file__).resolve().parent.parent / "target/sim-traces"


def server_trace(name, test):
    p = next((d / name / f"{test}.json" for d in SERVER_TRACES if (d / name / f"{test}.json").exists()), SERVER_TRACES[0] / name / f"{test}.json")
    return (json.loads(p.read_text()), p.stat().st_mtime) if p.exists() else (None, 0)


def spec_time(path):
    """When the spec last changed: its commit time when clean (a fresh checkout's mtimes are
    all new), else its mtime."""
    def git(*a):
        return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True).stdout.strip()
    if git("status", "--porcelain", "--", str(path)):
        return path.stat().st_mtime
    return float(git("log", "-1", "--format=%ct", "--", str(path)) or path.stat().st_mtime)


def frame_diff(sim, real):
    """The first frame where tick, event, signals or a command reply differ, or None."""
    for i, (a, b) in enumerate(zip(sim["frames"], real["frames"])):
        if (a["tick"], a["event"], a["signals"], a.get("reply")) != (b["tick"], b["event"], b["signals"], b.get("reply")):
            return f"frame {i}: sim {a['tick']} {a['event']!r} {a['signals']} {a.get('reply')!r} / server {b['tick']} {b['event']!r} {b['signals']} {b.get('reply')!r}"
    if len(sim["frames"]) != len(real["frames"]):
        return f"{len(sim['frames'])} frames / server {len(real['frames'])}"
    return None


def supported_specs():
    import redsim
    for p in library.paths():
        try:
            s = fileformat.load(p)
        except Exception:
            continue
        if s.build.blocks and not s.build.entities and all(redsim.Sim.supported(b.split("{", 1)[0]) for b in s.build.blocks.values()):
            yield s.name


PISTON_TIER = {"piston", "sticky_piston", "piston_head", "moving_piston", "slime_block", "honey_block", "observer"}


def piston_tier_specs():
    """Every mechanics spec that uses a piston, slime, honey or an observer: the piston tier's corpus."""
    for p in library.paths():
        if p.parent.name != "mechanics":
            continue
        try:
            s = fileformat.load(p)
        except Exception:
            continue
        if {b.split("[")[0].split("{")[0].removeprefix("minecraft:") for b in s.build.blocks.values()} & PISTON_TIER:
            yield s.name


def main(names):
    if names == ["--all-supported"]:
        names = list(supported_specs())
    elif names == ["--piston-tier"]:
        names = list(piston_tier_specs())
    blocked = collections.Counter()
    tally = {"agree": 0, "disagree": 0, "unsupported": 0, "no trace": 0, "frames equal": 0, "frames differ": 0, "stale": 0}
    for name in names:
        path = library.path_of(name)
        s = fileformat.load(path)
        for t in s.tests:
            real_trace, real_time = server_trace(name, t["name"])
            # Where the server ran it, if its trace says; else as the harness builds it:
            # $REDSTONE_PLOT, else the folder's plot, else main.
            plot = PLOTS[os.environ["REDSTONE_PLOT"]] if "REDSTONE_PLOT" in os.environ else plot_for(path) or MAIN
            if real_trace and real_trace.get("plot") in PLOTS:
                plot = PLOTS[real_trace["plot"]]
            if os.environ.get("REDSIM_PLOT"):
                plot = PLOTS[os.environ["REDSIM_PLOT"]]
            rig = SimRig(plot.origin, plot.size, plot.name)
            dense = bool(real_trace) and not real_trace.get("sparse")
            try:
                if "door_cycle" in t:
                    raise Unsupported("door cycles (data-pack probes) are not modelled")
                spec_module.run(rig, s, t, trace=dense)
                sim, why = True, ""
            except (Unsupported, NotImplementedError) as e:
                print(f"UNSUPPORTED {name}::{t['name']}: {e}")
                tally["unsupported"] += 1
                blocked[str(e)[:90]] += 1
                continue
            except AssertionError as e:
                sim, why = False, str(e).splitlines()[0][:160]
            except BaseException as e:  # a panic in the simulator surfaces as PanicException
                if "not implemented" in str(e):
                    print(f"UNSUPPORTED {name}::{t['name']}: {str(e)[:120]}")
                    tally["unsupported"] += 1
                    blocked[str(e)[:90]] += 1
                    continue
                traceback.print_exc()
                sim, why = False, f"error {type(e).__name__}: {e}"[:160]
            real = None if real_trace is None else not real_trace.get("failures")
            frames = ""
            sim_path = spec_module.TRACE_DIR / name / f"{t['name']}.json"
            if real_trace is not None and not sim_path.exists():
                frames = "no simulator trace"
            elif real_trace is not None:
                sim_trace = json.loads(sim_path.read_text())
                if real_time < spec_time(path):
                    tally["stale"] += 1
                    frames = "frames: server trace older than the spec"
                elif (d := frame_diff(sim_trace, real_trace)) is None:
                    tally["frames equal"] += 1
                    frames = "frames equal"
                else:
                    tally["frames differ"] += 1
                    frames = "FRAMES DIFFER " + d
            if real is None:
                tally["no trace"] += 1
                verdict = "no trace"
            elif real == sim:
                tally["agree"] += 1
                verdict = "agree"
            else:
                tally["disagree"] += 1
                verdict = "DISAGREE"
            print(f"{verdict:9} sim={'pass' if sim else 'fail'} server={real} {name}::{t['name']} {why} [{frames}]")
    for why, n in blocked.most_common():
        print(f"blocked {n:3} {why}")
    print(tally)
    return 1 if tally["disagree"] or tally["frames differ"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
