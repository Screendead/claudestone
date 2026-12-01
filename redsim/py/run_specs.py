"""Run library specs through redstone.spec.run on SimRig and compare with the server's last
observed result (traces/<spec>/<test>.json in the repo: no failures = passed).

    python py/run_specs.py <spec>... | --all-supported

Traces go to target/sim-traces, never the repo's traces/."""
import json
import sys
import traceback
from pathlib import Path

from simrig import SimRig, Unsupported

from redstone import fileformat, library, spec as spec_module  # noqa: E402
from redstone.harness import BUTTON_TICKS  # noqa: E402,F401

REPO = Path.home() / "development/redstone-ai"
spec_module.TRACE_DIR = Path(__file__).resolve().parent.parent / "target/sim-traces"


def server_result(name, test):
    p = REPO / "traces" / name / f"{test}.json"
    if not p.exists():
        return None
    return not json.loads(p.read_text()).get("failures")


def supported_specs():
    import redsim
    for p in library.paths():
        try:
            s = fileformat.load(p)
        except Exception:
            continue
        if s.build.blocks and not s.build.entities and all(redsim.Sim.supported(b) for b in s.build.blocks.values()):
            yield s.name


def main(names):
    if names == ["--all-supported"]:
        names = list(supported_specs())
    tally = {"agree": 0, "disagree": 0, "unsupported": 0, "no trace": 0}
    for name in names:
        s = fileformat.load(library.path_of(name))
        for t in s.tests:
            rig = SimRig()
            try:
                spec_module.run(rig, s, t, trace=False)
                sim, why = True, ""
            except Unsupported as e:
                print(f"UNSUPPORTED {name}::{t['name']}: {e}")
                tally["unsupported"] += 1
                continue
            except NotImplementedError as e:
                print(f"UNSUPPORTED {name}::{t['name']}: {e}")
                tally["unsupported"] += 1
                continue
            except AssertionError as e:
                sim, why = False, str(e).splitlines()[0][:160]
            except BaseException as e:  # a panic in the simulator surfaces as PanicException
                if "not implemented" in str(e):
                    print(f"UNSUPPORTED {name}::{t['name']}: {str(e)[:120]}")
                    tally["unsupported"] += 1
                    continue
                traceback.print_exc()
                sim, why = False, f"error {type(e).__name__}: {e}"[:160]
            real = server_result(name, t["name"])
            if real is None:
                tally["no trace"] += 1
                verdict = "no trace"
            elif real == sim:
                tally["agree"] += 1
                verdict = "agree"
            else:
                tally["disagree"] += 1
                verdict = "DISAGREE"
            print(f"{verdict:9} sim={'pass' if sim else 'fail'} server={real} {name}::{t['name']} {why}")
    print(tally)
    return 1 if tally["disagree"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
