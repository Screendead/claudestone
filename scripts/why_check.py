"""Cross-checks redsim's causal log against the microscope on a real server: the same library
test (as an oracle case) on a satellite whose server loads the agent, and on redsim with the
full log; per level tick, the scheduled ticks run and queued, block events queued and run,
neighbour and shape updates delivered must be the same lines in the same order.

    python -m redstone.oracle.microscope start dsatN      # a satellite with the agent
    python -m scripts.why_check --sat dsatN <spec>[::<test>]...
    python -m redstone.docker_sats stop dsatN             # when done: pytest takes any running one
"""

import argparse
import re
import sys

from redstone import causes
from redstone.build import Build
from redstone.oracle import cases
from redstone.oracle.diff import Unsupported

KINDS = ("S", "P", "Q", "E", "N", "U")
ORIGIN = (370, 56, -270)  # a mechanics workbench: never the main plot


def norm(line: str) -> str:
    """Without the namespace, and without a P line's sub-tick order, which counts from each
    world's own start (the lines' order is compared instead)."""
    line = re.sub(r"minecraft:", "", line).strip()
    return line.rsplit(" ", 1)[0] if line.startswith("P ") else line


def sim_lines(case: dict) -> dict[int, list[str]]:
    """The case on redsim, as the oracle driver runs it: placed, then per tick its inputs and
    one level tick; microscope lines by level tick."""
    simrig = causes._simrig()
    sim = simrig.redsim.Sim()
    ox, oy, oz = case["origin"]
    rig = simrig.SimRig(tuple(case["origin"]), (192, 64, 192), "check")
    rig.sim = sim
    build = Build()
    for x, y, z, state in case["blocks"]:
        build.place((x, y, z), state)
    (lo, hi) = build.bounds()
    for x in range(lo[0] - 3, hi[0] + 4):
        for z in range(lo[2] - 3, hi[2] + 4):
            for y in range(simrig.FLOOR_Y - 1, simrig.FLOOR_Y + 1):
                sim.setblock((ox + x, y, oz + z), simrig.FLOOR, True)
    sim.tick(20)
    for c in build.to_commands(case.get("place", "strict")):
        rig._local(c)
    sim.cause_on(True)
    inputs: dict[int, list] = {}
    for t, x, y, z, state, strict in case["inputs"]:
        inputs.setdefault(t, []).append(((ox + x, oy + y, oz + z), state, strict))
    out = {}
    for k in range(case["ticks"] + 1):
        start = len(sim.causes())
        for pos, state, strict in inputs.get(k, []):
            sim.setblock(pos, state.removeprefix("minecraft:"), strict)
        sim.tick(1)
        out[k] = [norm(x) for x in sim.microscope_lines(start)]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.why_check", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sat", required=True)
    ap.add_argument("tests", nargs="+", help="<spec> or <spec>::<test>")
    args = ap.parse_args(argv)
    sys.path.insert(0, str(causes.REDSIM_PY.parent.parent))
    from scripts.oracle import solo

    picked = []
    for name in args.tests:
        spec_name, _, test_name = name.partition("::")
        spec = causes.find_spec(spec_name)
        for test in ([causes.pick_test(spec, test_name)] if test_name else spec.tests):
            bad = sorted({b.split("[")[0] for b in spec.build.blocks.values() if not causes.supported(b)})
            if bad:
                print(f"skip {spec.name}: not ported in redsim: {', '.join(bad)}")
                break
            try:
                case = cases.from_spec(spec, test)
                picked.append((f"{spec.name}::{test['name']}", {**case, "origin": list(ORIGIN)}))
            except Unsupported as e:
                print(f"skip {spec.name}::{test['name']}: {e}")
    if not picked:
        return 1
    bad = 0
    total = 0
    compared = 0
    for name, case in picked:
        run, = solo([case], [args.sat], subject=None, microscope="events", inputs="rcon")
        real = {int(k): [norm(x) for x in v if x[:1] in KINDS] for k, v in run["events"].items() if int(k) >= 0}
        try:
            sim = sim_lines(case)
        except Exception as e:  # the simulator refuses a step or block: say so, go on
            print(f"skip   {name}: {e}", flush=True)
            continue
        compared += 1
        # An input sent over RCON before level tick k is logged in the server tick before it,
        # so the two are compared as one sequence; a difference is placed by the sim's tick.
        a = [(k, x) for k in sorted(sim) for x in sim[k]]
        b = [x for k in sorted(real) for x in real[k]]
        n = len(b)
        first = None
        if [x for _, x in a] != b:
            i = next((i for i, (x, y) in enumerate(zip(a, b)) if x[1] != y), min(len(a), len(b)))
            k = a[i][0] if i < len(a) else "end"
            first = (k, i, [x for _, x in a[i:i + 3]], b[i:i + 3], len(a), len(b))
        total += n
        if first:
            bad += 1
            k, i, a, b, la, lb = first
            print(f"DIFFER {name}: at sim tick {k}, line {i} ({la} sim / {lb} server lines): sim {a} / server {b}", flush=True)
        else:
            print(f"same   {name}: {n} lines", flush=True)
    print(f"{compared - bad} of {compared} tests the same, {total} server lines")
    return 1 if bad or not compared else 0


if __name__ == "__main__":
    sys.exit(main())
