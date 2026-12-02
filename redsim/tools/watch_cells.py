"""Print the given cells of a library test on SimRig whenever any of them changes.

    python tools/watch_cells.py <spec> <test name prefix> x,y,z ...   (spec offsets)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "py"))
import simrig  # noqa: E402
from redstone import fileformat, library, spec as spec_module  # noqa: E402
from redstone.plots import MAIN, plot_for  # noqa: E402

name, prefix = sys.argv[1], sys.argv[2]
cells = [tuple(map(int, c.split(","))) for c in sys.argv[3:]]
spec_module.TRACE_DIR = Path(__file__).resolve().parents[1] / "target/sim-traces"
path = library.path_of(name)
s = fileformat.load(path)
t = next(t for t in s.tests if t["name"].startswith(prefix))
plot = plot_for(path) or MAIN
ox, oy, oz = plot.origin
rows = []
base_step = simrig.SimRig.step


def step(self, n=1):
    for _ in range(n):
        base_step(self, 1)
        rows.append((self.sim.game_time, [self.sim.get((ox + x, oy + y, oz + z)) for x, y, z in cells]))


simrig.SimRig.step = step
try:
    spec_module.run(simrig.SimRig(plot.origin, plot.size, plot.name), s, t, trace=False)
except AssertionError as e:
    print("sim:", str(e).splitlines()[0][:160])
prev = None
for gt, st in rows:
    if st != prev:
        print(gt, " | ".join(x.removeprefix("minecraft:")[:44] for x in st))
        prev = st
