"""For each plain-profile fuzz case the simulator refuses because a block falls: the simulator
matches the server's every frame up to the tick it refuses, and on the server a gravity block
leaves its cell in the next frame. So the falling block's scheduled tick (its delay, and what
it finds below) is checked against the server, though the fall itself is not modelled.

    PYTHONPATH=.:redsim/py .venv/bin/python redsim/tools/fall_refusals.py 110 118   # seeds, inclusive

Reads the traces `py/oracle_fuzz.py --profile plain --count 250` keeps in target/oracle/."""
import sys
import json
from redstone.oracle import generate, diff, pack, states
import oracle_subject as R
import simrig, redsim
GRAV = {"sand", "gravel", "white_concrete_powder", "dragon_egg", "scaffolding"}
n_ok = n_bad = 0
for seed in range(int(sys.argv[1]), int(sys.argv[2]) + 1):
    cases = generate.batch(seed, 250, "plain")
    traces = json.load(open(f"redsim/target/oracle/plain_{seed}_250.json"))
    for case, trace in zip(cases, traces):
        if trace is None or trace["escaped"] is not None:
            continue
        try:
            R.run(case)
            continue
        except diff.Unsupported as e:
            if "falls: falling block entities" not in str(e):
                continue
        # Rerun frame by frame up to the refusal.
        origin = tuple(case["origin"]); rig = simrig.SimRig(origin)
        for c in pack.build_of(case).to_commands(case.get("place", "strict")):
            rig._local(c)
        inputs = {}
        for t, x, y, z, st, strict in case["inputs"]:
            inputs.setdefault(t, []).append(((origin[0]+x, origin[1]+y, origin[2]+z), st, strict))
        (x0, y0, z0), (x1, y1, z1) = case["box"]
        lo = (origin[0]+x0, origin[1]+y0, origin[2]+z0); hi = (origin[0]+x1, origin[1]+y1, origin[2]+z1)
        where = [(x-origin[0], y-origin[1], z-origin[2]) for x, y, z in pack.cells(case)]
        server = [dict(zip(where, [R.view(*diff.cell(v)) for v in vals])) for _, vals in diff.frames(trace)]
        server = [{p: v for p, v in f.items() if v != R.AIR} for f in server]
        mine, k = [], 0
        try:
            for k in range(case["ticks"] + 1):
                f = {}
                for cell, code in zip(where, rig.sim.region(lo, hi)):
                    if code:
                        st = redsim.Sim.state_name(code); p = tuple(o + c for o, c in zip(origin, cell))
                        f[cell] = R.view(st, R._be(rig.sim, p, states.split(st)[0]))
                mine.append(f)
                for p, st, strict in inputs.get(k, []):
                    rig.sim.setblock(p, st, strict)
                rig.sim.tick(1)
        except BaseException:
            pass
        same_before = all(mine[i] == server[i] for i in range(len(mine)))
        nxt = server[len(mine)] if len(mine) < len(server) else {}
        fell = [p for p, v in server[len(mine) - 1].items() if states.split(v[0])[0] in GRAV and p not in nxt]
        if same_before and fell:
            n_ok += 1
        else:
            n_bad += 1
            print("seed", seed, "same before:", same_before, "fell:", fell, "refused at", len(mine) - 1)
print("refused falls where the server agrees up to that tick and a gravity block leaves its cell the next:", n_ok, "other:", n_bad)
