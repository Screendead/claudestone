"""First tick where SimRig's dense trace of a library test differs from the server's.

    python tools/first_diff.py <spec> <test name prefix> <server traces dir>"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
from simrig import SimRig  # noqa: E402
from redstone import fileformat, library, spec as spec_module  # noqa: E402
from redstone.plots import MAIN, plot_for  # noqa: E402

name, prefix, traces = sys.argv[1], sys.argv[2], Path(sys.argv[3])
spec_module.TRACE_DIR = Path(__file__).resolve().parents[1] / "target/sim-traces"
path = library.path_of(name)
s = fileformat.load(path)
t = next(t for t in s.tests if t["name"].startswith(prefix))
real = json.loads((traces / name / f"{t['name']}.json").read_text())
assert not real.get("sparse"), "the server trace is sparse: rerun it with REDSTONE_TRACE=1"
plot = plot_for(path) or MAIN
try:
    spec_module.run(SimRig(plot.origin, plot.size, plot.name), s, t, trace=True)
except AssertionError as e:
    print("sim:", str(e).splitlines()[0][:200])
sim = json.loads((spec_module.TRACE_DIR / name / f"{t['name']}.json").read_text())
for a, b in zip(sim["frames"], real["frames"]):
    if (a["tick"], a["signals"]) != (b["tick"], b["signals"]):
        diff = {k: (a["signals"].get(k), b["signals"].get(k)) for k in sorted(set(a["signals"]) | set(b["signals"])) if a["signals"].get(k) != b["signals"].get(k)}
        print(f"tick sim {a['tick']} server {b['tick']} event {b['event']!r}: (sim, server) {diff}")
        break
else:
    print("frames equal")
