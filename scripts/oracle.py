"""The differential harness (redstone/oracle) from the command line, on Docker satellites.

    python -m scripts.oracle directed                 # rewrite oracle/directed/ and oracle/controls/
    python -m scripts.oracle seeded [--sats a,b]      # the seeded-fault test: exit 0 only if every directed
                                                      # case is reported, bucketed, shrunk and confirmed
    python -m scripts.oracle fuzz --seed N --count N [--profile full|basic|rails|rail_floor] [--subject MODULE] [--shrink N] [--sats a,b]
    python -m scripts.oracle fuzz ... --judge-here MODULE [--reuse]   # the server's traces judged on this machine by
                                                      # MODULE (or a file: redsim/py/subject.py); --reuse: the traces kept last time
    python -m scripts.oracle calibrate [C1 ...] [--sats a,b]   # the calibration runs; results in oracle/results/
    python -m scripts.oracle microscope --sats a,b [--count N]  # the agent's gate: a runs with it, b without
"""

import argparse
import collections
import gzip
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from redstone import fileformat, library
from redstone.oracle import cases as cases_module
from redstone.oracle import client, diff, generate, microscope, pack, shrink

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "oracle"
SUBJECT = "scripts.door2.subject"
SATS = ["dsat1", "dsat2", "dsat3", "dsat4"]
# The commit whose close_y12_probe was measured to fail on the server where the simulator passed.
Y12_COMMIT = "2668146"


def save(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")


def load(path: Path):
    return json.loads(path.read_text())


def spread(items: list, sats: list[str]) -> dict[str, list[int]]:
    """Indices of `items` dealt over the satellites in turn."""
    return {sat: list(range(n, len(items), len(sats))) for n, sat in enumerate(sats) if n < len(items)}


def solo(cases: list[dict], sats: list[str], subject: str | None = SUBJECT, traces: bool = False, **run) -> list[dict]:
    """Each case run alone at its own coordinates, shared over the satellites: its run's result,
    with the case's own `verdict` and `trace`."""
    share = spread(cases, sats)
    reports = client.fan({sat: {"cases": [cases[i] for i in mine], "subject": subject,
                                "runs": [{"cases": [n], "traces": traces, **run} for n in range(len(mine))]}
                          for sat, mine in share.items()})
    out: list = [None] * len(cases)
    for sat, mine in share.items():
        for n, i in enumerate(mine):
            run_ = reports[sat]["runs"][n]
            out[i] = {**run_, "verdict": run_.get("verdicts", {}).get(str(n)), "trace": run_.get("traces", {}).get(str(n))}
    return out


def judge(sats: list[str], subject: str = SUBJECT):
    return lambda cases: [r["verdict"] for r in solo(cases, sats, subject)]


# ---- directed cases ---------------------------------------------------------------------------

def _spec_at(commit: str, path: str) -> fileformat.Spec:
    text = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / Path(path).name
        f.write_text(text)
        return fileformat.load(f)


def directed() -> dict[str, dict]:
    y12 = _spec_at(Y12_COMMIT, "library/mechanics/close_y12_probe.redstone.yaml")
    forks = fileformat.load(library.path_of("dust_update_order_locational"))
    pair = cases_module.from_spec(forks, {"steps": [{"drive": {"d0": 1, "far0": 1}}, {"wait": 6}]})
    pair["blocks"] = [b for b in pair["blocks"] if b[0] <= 8 and (b[2] <= 3 or b[2] >= 12)]
    floor = [[x, 0, 0, "stone"] for x in range(5)]
    # A 1-tick repeater turns on for 2 ticks into a comparator that faces another repeater: the
    # comparator and the repeater's turning off are due in the same tick.
    pulse = {"origin": [140, 72, 140], "place": "strict", "ticks": 16,
             "blocks": sorted(floor + [[1, 1, 0, "repeater[facing=west,delay=1]"], [2, 1, 0, "comparator[facing=west]"],
                                       [3, 1, 0, "repeater[facing=west,delay=1]"]]),
             "inputs": [[2, 0, 1, 0, "redstone_block", False], [3, 0, 1, 0, "air", False]], "box": [[-2, -2, -2], [6, 3, 2]]}
    return {"y12_rearm": cases_module.from_spec(y12, y12.tests[0]), "comparator_pulse": pulse,
            "dust_fork_pair": cases_module.boxed(pair)}


def controls() -> dict[str, dict]:
    """Cases the simulator is known to get right: a subject that differs here is misread, not wrong."""
    push = {"origin": [140, 72, 140], "place": "strict", "ticks": 24,
            "blocks": [[1, 0, 0, "sticky_piston[facing=east,extended=false]"], [2, 0, 0, "stone"], [3, 0, 0, "cobblestone"]],
            "inputs": [[2, 0, 0, 0, "redstone_block", False], [12, 0, 0, 0, "air", False]], "box": [[-2, -2, -2], [7, 2, 2]]}
    line = {"origin": [128, 56, 128], "place": "all", "ticks": 50,
            "blocks": sorted([[x, 0, 4, "stone"] for x in range(4, 11)]
                             + [[5, 1, 4, "repeater[facing=west,delay=2]"], [6, 1, 4, "repeater[facing=west,delay=1]"],
                                [7, 1, 4, "redstone_wire"], [8, 1, 4, "redstone_wire"],
                                [9, 1, 4, "piston[facing=east,extended=false]"], [10, 1, 4, "cobblestone"]]),
            "inputs": [[22, 4, 1, 4, "redstone_block", False], [32, 4, 1, 4, "air", False]]}
    return {"piston_push": push, "repeater_line": cases_module.boxed(line)}


def write_directed() -> int:
    for folder, found in (("directed", directed()), ("controls", controls())):
        for name, case in found.items():
            save(DATA / folder / f"{name}.json", case)
            print(f"oracle/{folder}/{name}.json: {len(case['blocks'])} blocks, {case['ticks']} ticks")
    return 0


def shrunk(case: dict, verdict: dict, sats: list[str], budget: float, subject: str = SUBJECT, log=lambda text: None):
    """A finished Shrinker for the case. The subject alone makes the first cut, off the laptop.
    What it needs may leave out the other side of a race, so the cut is tried with the case's
    blocks around it too, the fewest first. The servers judge the rest, from the smallest cut
    that stands and whose first difference has the signature, else from the whole case."""
    s = shrink.Shrinker(case, verdict, judge(sats, subject), budget, log)
    first = client.run(sats[0], {"subject": subject, "offline": {"case": case, "verdict": verdict, "budget": budget / 3}})["case"]
    cuts = [first] + [shrink.grown(case, first, r) for r in shrink.RADII]
    if s.take([c for c in cuts if len(c["blocks"]) < len(case["blocks"])]):
        log(f"the subject alone leaves {len(first['blocks'])} blocks; the server confirms a cut of {len(s.case['blocks'])}")
    s.run()
    return s


# ---- the seeded-fault test ----------------------------------------------------------------------

def seeded(sats: list[str], budget: float, only: list[str]) -> int:
    control = {p.stem: load(p) for p in sorted((DATA / "controls").glob("*.json"))}
    faults = {p.stem: load(p) for p in sorted((DATA / "directed").glob("*.json")) if not only or p.stem in only}
    names = [*control, *faults]
    verdicts = dict(zip(names, judge(sats)([*control.values(), *faults.values()])))
    failed = []
    for name in control:
        print(f"control {name}: {verdicts[name]}")
        if verdicts[name] != {"same": True}:
            failed.append(f"control {name} differs")
    for name in faults:
        print(f"reported {name}: {verdicts[name]}")
        if "signature" not in verdicts[name]:
            failed.append(f"{name} was not reported")
    if failed:
        print("FAILED: " + "; ".join(failed))
        return 1
    found = diff.buckets({name: verdicts[name] for name in faults})
    for signature, members in found.items():
        print(f"bucket {signature}: {', '.join(members)}")
    path = DATA / "results" / "seeded.json"
    summary = load(path) if only and path.exists() else {"buckets": {}, "cases": {}}
    summary["buckets"] = {**summary["buckets"], **found}
    for name, case in faults.items():
        began = time.time()
        s = shrunk(case, verdicts[name], sats, budget, log=lambda text, name=name: print(f"  {name}: {text}", flush=True))
        small = s.case
        confirmed = solo([small], sats[:1], traces=True)[0]
        again = confirmed["verdict"]
        ok = s.keeps(again) and len(small["blocks"]) < len(case["blocks"])
        save(DATA / "shrunk" / f"{name}.json", {"case": small, "verdict": again, "of": diff.digest(case),
                                                "server": confirmed["trace"]})
        summary["cases"][name] = {"signature": verdicts[name]["signature"], "blocks": [len(case["blocks"]), len(small["blocks"])],
                                  "inputs": [len(case["inputs"]), len(small["inputs"])], "ticks": [case["ticks"], small["ticks"]],
                                  "tick": [verdicts[name]["tick"], again.get("tick")], "cell": [verdicts[name]["cell"], again.get("cell")],
                                  "candidates": s.tested, "seconds": round(time.time() - began, 1), "confirmed": ok}
        print(f"shrunk {name}: {summary['cases'][name]}")
        if not ok:
            failed.append(f"{name}: the shrunk case was not confirmed")
    # Once more from the file, each alone in its own job, which starts by sweeping everything
    # the case can reach, on two satellites: the world a shrink leaves must not be what differs.
    for name, entry in summary["cases"].items():
        kept = load(DATA / "shrunk" / f"{name}.json")["case"]
        again = [solo([kept], [sat])[0]["verdict"] for sat in sats[:2]]
        entry["reconfirmed"] = all(v.get("signature") == entry["signature"] and not v.get("fell") for v in again)
        print(f"reconfirmed {name}: {entry['reconfirmed']} {[(v.get('tick'), v.get('cell')) for v in again]}")
        if not entry["reconfirmed"]:
            failed.append(f"{name}: the shrunk case does not differ in a swept world")
    save(path, summary)
    print("FAILED: " + "; ".join(failed) if failed else "seeded-fault test passed")
    return 1 if failed else 0


# ---- fuzzing ------------------------------------------------------------------------------------

def packed(cases: list[dict], sats: list[str], subject: str | None = None, per: int = 250, **run) -> list[dict]:
    """The cases run together, `per` to a world, batches shared over the satellites: per case
    {"trace", "verdict"}, and the timing of its batch."""
    groups = [list(range(i, min(i + per, len(cases)))) for i in range(0, len(cases), per)]
    out: list = [None] * len(cases)
    for start in range(0, len(groups), len(sats)):
        mine = dict(zip(sats, groups[start:start + len(sats)]))
        reports = client.fan({sat: {"cases": [cases[i] for i in group], "subject": subject,
                                    "runs": [{"cases": list(range(len(group))), **run}]} for sat, group in mine.items()})
        for sat, group in mine.items():
            result = reports[sat]["runs"][0]
            for n, i in enumerate(group):
                out[i] = {"trace": result.get("traces", {}).get(str(n)), "verdict": result.get("verdicts", {}).get(str(n)),
                          "timing": result["timing"]}
    return out


KEPT = ROOT / "server" / "oracle"


def judged_here(cases: list[dict], results: list[dict], module: str) -> dict:
    """Each server trace judged by a subject imported here, and what the cases held: how many
    placed a rail, and how many had a rail cell change after frame 0."""
    if module.endswith(".py"):
        # A file (redsim/py/subject.py): its directory's `redsim` is the extension, not the folder.
        spec = importlib.util.spec_from_file_location("judge_subject", module)
        subject = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(subject)
    else:
        subject = importlib.import_module(module)
    verdicts, railed, rails_moved = {}, 0, 0
    for i, (case, r) in enumerate(zip(cases, results)):
        verdicts[i] = diff.judge(case, r["trace"], subject)
        trace = r["trace"]
        if any("rail" in b[3] for b in case["blocks"]):
            railed += 1
            first = trace["first"]
            if any("rail" in diff.cell(v)[0] or "rail" in diff.cell(first[c])[0] for _, c, v in trace["changes"]):
                rails_moved += 1
    return {"verdicts": verdicts, "with_rails": railed, "rail_cells_changed": rails_moved}


def fuzz(sats: list[str], seed: int, count: int, subject: str | None, profile: str, shrinks: int, budget: float,
         here: str | None = None, reuse: bool = False) -> int:
    cases = generate.batch(seed, count, profile)
    began = time.time()
    kept = KEPT / f"fuzz_{seed}_{profile}_{count}.json.gz"
    reused = here and reuse and kept.exists()
    if reused:
        results = json.loads(gzip.decompress(kept.read_bytes()))
    else:
        results = packed(cases, sats, subject, traces=subject is None or here is not None)
        if here:
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_bytes(gzip.compress(json.dumps(results).encode()))
    took = time.time() - began
    if here:
        found = judged_here(cases, results, here)
        for i, r in enumerate(results):
            r["verdict"] = found["verdicts"][i]
    escaped = sum(1 for r in results if (r["trace"] or {}).get("escaped") is not None
                  or "escaped" in (r["verdict"] or {}).get("skip", ""))
    summary = {"seed": seed, "count": count, "profile": profile, "subject": subject or here,
               "seconds": None if reused else round(took, 1), "escaped": escaped}
    if here:
        verdicts = {i: r["verdict"] for i, r in enumerate(results)}
        found_buckets = diff.buckets(verdicts)
        summary |= {"judged": "here", "same": sum(1 for v in verdicts.values() if v.get("same")),
                    "skipped": sum(1 for v in verdicts.values() if "skip" in v),
                    "skips": dict(collections.Counter(v["skip"].split(":")[0] for v in verdicts.values() if "skip" in v)),
                    "with_rails": found["with_rails"], "rail_cells_changed": found["rail_cells_changed"],
                    "buckets": {signature: len(members) for signature, members in found_buckets.items()},
                    "first": {signature: {"case": members[0], **verdicts[members[0]]} for signature, members in found_buckets.items()}}
    elif subject:
        verdicts = {i: r["verdict"] for i, r in enumerate(results)}
        found = diff.buckets(verdicts)
        summary |= {"same": sum(1 for v in verdicts.values() if v.get("same")),
                    "skipped": sum(1 for v in verdicts.values() if "skip" in v),
                    "buckets": {signature: len(members) for signature, members in found.items()}, "shrunk": {}}
        for signature, members in list(found.items())[:shrinks]:
            i = members[0]
            s = shrunk(cases[i], verdicts[i], sats, budget, subject)
            small, verdict = s.case, s.verdict
            name = f"fuzz_{seed}_{i}"
            save(DATA / "shrunk" / f"{name}.json", {"case": small, "verdict": verdict, "of": diff.digest(cases[i])})
            summary["shrunk"][signature] = {"case": name, "blocks": [len(cases[i]["blocks"]), len(small["blocks"])],
                                            "candidates": s.tested}
    print(json.dumps(summary, indent=1))
    save(DATA / "results" / f"fuzz_{seed}_{profile}.json", summary)
    return 0


# ---- calibration --------------------------------------------------------------------------------

def _control() -> dict:
    return load(DATA / "controls" / "piston_push.json")


def c1(sats):
    """The tick tag under freeze, step and sprint."""
    steps = [["wait", 0.5], ["step", 5], ["sprint", 10], ["sprint", 40], ["step", 1]]
    calls = client.run(sats[0], {"cases": [_control()], "runs": [], "calls": steps})["calls"]
    once = all(c["calls"] == list(range(c["before"], c["after"])) for c in calls)
    return {"pass": once and calls[0]["calls"] == [] and calls[0]["after"] == calls[0]["before"],
            "ticks_run": {f"{c['step'][0]} {c['step'][1]}": c["after"] - c["before"] for c in calls}}


def c2(sats):
    """Capture on against capture off: the saved world, mid-run and at the end."""
    cases = generate.batch(2, 100)
    stops = [30, cases[0]["ticks"] + 1]
    runs = [{"cases": list(range(len(cases))), "capture": on, "traces": False, "checkpoints": stops} for on in (True, False)]
    on, off = client.run(sats[0], {"cases": cases, "runs": runs})["runs"]
    same = {k: on["checkpoints"][k]["digest"] == off["checkpoints"][k]["digest"]
            and on["checkpoints"][k]["block_ticks"] == off["checkpoints"][k]["block_ticks"] for k in on["checkpoints"]}
    return {"pass": all(same.values()), "cases": len(cases), "same_at_tick": same,
            "pending_ticks": {k: len(v["block_ticks"]) for k, v in on["checkpoints"].items()}}


def c3_cases(count: int = 50) -> dict[str, dict]:
    """Library specs with inputs, each as a case that turns every input on and then off."""
    out = {}
    for path in library.paths(extra=False):
        name = library.name_of(path)
        if name.startswith("ref_") or len(out) == count:
            continue
        spec = fileformat.load(path)
        cells = {n: spec.input_cells(n) for n in sorted(spec.inputs)}
        if (not cells or spec.build.entities or len(spec.build.blocks) > 400
                or cases_module.excluded(list(spec.build.blocks.values()))):
            continue
        inputs = [[t, *pos, "minecraft:redstone_block" if on else "minecraft:air", False]
                  for i, n in enumerate(cells) for pos in cells[n] for t, on in ((20 + 4 * i, 1), (44 + 4 * i, 0))]
        blocks = sorted([x, y, z, state.removeprefix("minecraft:")] for (x, y, z), state in spec.build.blocks.items())
        out[name] = cases_module.boxed({"origin": cases_module.home(spec), "blocks": blocks, "place": spec.update_pass,
                                        "inputs": sorted(inputs), "ticks": 64 + 4 * len(cells)})
    return out


def c3(sats):
    """Inputs sent over RCON between single steps against inputs set by the tick function."""
    found = c3_cases()
    names = list(found)
    differ, share = [], spread(names, sats)

    def one(sat):
        bad = []
        for i in share[sat]:
            a, b = client.run(sat, {"cases": [found[names[i]]], "runs": [{"cases": [0], "inputs": "early"},
                                                                         {"cases": [0], "inputs": "rcon"}]})["runs"]
            if not diff.same_traces(a["traces"]["0"], b["traces"]["0"]):
                bad.append(names[i])
        return bad

    with client.ThreadPoolExecutor(len(share)) as pool:
        for bad in pool.map(one, share):
            differ += bad
    return {"pass": not differ and len(names) == 50, "specs": len(names), "differ": sorted(differ)}


def c4(sats):
    """The same batch twice."""
    cases = generate.batch(4, 250)
    a, b = client.run(sats[0], {"cases": cases, "runs": [{"cases": list(range(len(cases)))}] * 2})["runs"]
    differ = [j for j in a["traces"] if not diff.same_traces(a["traces"][j], b["traces"][j])]
    return {"pass": not differ, "cases": len(cases), "differ": len(differ)}


def c5(sats):
    """What the capture costs: 300 cases for 1000 ticks, capture on and off."""
    cases = generate.batch(5, 300)
    runs = [{"cases": list(range(len(cases))), "ticks": 1000, "capture": on, "traces": False} for on in (True, False)]
    report = client.run(sats[0], {"cases": cases, "runs": runs}, timeout=3600)
    on, off = (r["timing"] for r in report["runs"])
    n = len(cases) * on["ticks"]
    cost = (on["sprint_s"] - off["sprint_s"]) / n
    return {"pass": cost < 0.005, "cases": len(cases), "ticks": on["ticks"], "cells_per_case": on["cells"] // len(cases),
            "sprint_s": {"capture": round(on["sprint_s"], 2), "no_capture": round(off["sprint_s"], 2)},
            "read_s": round(on["read_s"], 2), "setup_s": round(report["setup_s"], 2), "place_s": round(on["place_s"], 3),
            "capture_ms_per_case_tick": round(cost * 1e3, 4), "capture_us_per_cell_tick": round(cost * 1e6 * len(cases) / on["cells"], 3),
            "server_us_per_case_tick": round(off["sprint_s"] / n * 1e6, 2),
            "read_ms_per_case_tick": round(on["read_s"] / n * 1e3, 4),
            "case_ticks_per_hour": round(n / (on["sprint_s"] + on["read_s"]) * 3600)}


def c6(sats):
    """Two ways to read 25 ticks of frames out: `data get storage`, or a save and the storage's file."""
    cases = generate.batch(6, 250)
    run = client.run(sats[0], {"cases": cases, "runs": [{"cases": list(range(len(cases))), "traces": False, "readouts": True}]})["runs"][0]
    r = run["readouts"]
    get, file = r["get_s"] + r["parse_s"], r["file_s"]
    return {"pass": r["same"], "frames": r["frames"], "megabytes_of_text": round(r["chars"] / 1e6, 2),
            "data_get_s": round(get, 3), "save_and_file_s": round(file, 3), "faster": "data get" if get <= file else "save and file",
            "parts": {k: round(v, 3) for k, v in r.items() if k in ("get_s", "parse_s", "file_s")}}


def c7(sats):
    """One dust fork at several origins: which piston fires first depends on where it stands, as a model of the hash order predicts."""
    pair = load(DATA / "directed" / "dust_fork_pair.json")
    fork = cases_module.boxed({**pair, "blocks": [b for b in pair["blocks"] if b[2] <= 3],
                               "inputs": [e for e in pair["inputs"] if e[3] <= 3]})
    origins = [[128 + dx, 56, 128 + dz] for dx, dz in ((0, 0), (0, 12), (16, 0), (0, 16), (1, 0), (0, 1), (5, 7), (32, 32))]
    sides = {(2, 1, 0): "west", (6, 1, 0): "east"}
    winners = {}
    for origin, result in zip(origins, solo([{**fork, "origin": origin} for origin in origins], sats, None, traces=True)):
        where = [tuple(a - o for a, o in zip(p, origin)) for p in pack.cells({**fork, "origin": origin})]
        last = dict(zip(where, list(diff.frames(result["trace"]))[-1][1])) if result["trace"] else {}
        winners[",".join(map(str, origin))] = next((side for cell, side in sides.items()
                                                    if "extended=true" in diff.cell(last[cell])[0]), "neither")
    # predict(spec path, origin, test) gives the piston whose block event comes first;
    # $REDSTONE_ORACLE_PREDICT names another file with one.
    predicted, model = {}, os.environ.get("REDSTONE_ORACLE_PREDICT", str(ROOT / "redsim" / "py" / "m0_locational.py"))
    if model:
        sys.path.insert(0, str(Path(model).parent))
        module = importlib.import_module(Path(model).stem)
        spec_path = library.path_of("dust_update_order_locational")
        test = fileformat.load(spec_path).tests[0]
        predicted = {",".join(map(str, o)): sides.get(module.predict(spec_path, tuple(o), test)[0], "neither") for o in origins}
    return {"pass": len(set(winners.values()) - {"neither"}) == 2 and predicted == winners, "first_piston_by_origin": winners,
            "predicted_right": sum(1 for o in winners if predicted.get(o) == winners[o]) if predicted else None, "origins": len(origins)}


def ground_escapes(sats) -> dict:
    """On the surface: a block pushed out of a box sideways and a ground block pulled up into
    one must each trip the wire, and an empty box over both, run after them, must find
    nothing left and the ground whole."""
    home = {"origin": [128, 56, 128], "place": "strict"}
    pushed = {**home, "ticks": 10, "box": [[-2, 0, -2], [3, 2, 2]],
              "blocks": [[2, 0, 0, "piston[facing=east,extended=false]"], [3, 0, 0, "stone"]],
              "inputs": [[2, 2, 1, 0, "redstone_block", False]]}
    pulled = {**home, "ticks": 20, "box": [[-2, 0, -2], [2, 3, 2]], "blocks": [[0, 1, 0, "sticky_piston[facing=down,extended=false]"]],
              "inputs": [[2, 0, 2, 0, "redstone_block", False], [8, 0, 2, 0, "air", False]]}
    empty = {**home, "ticks": 2, "box": [[-6, 0, -6], [8, 6, 6]], "blocks": [], "inputs": []}
    out, up, after = (r["trace"] for r in solo([pushed, pulled, empty], sats[:1], None, traces=True))
    return {"pushed_out_at_tick": out["escaped"], "pulled_up_at_tick": up["escaped"],
            "left_whole": after["escaped"] is None and not after["changes"] and all(diff.cell(v)[0] == "air" for v in after["first"])}


def c8(sats):
    """1,000 cases alone against the same cases packed 250 to a world, at the same coordinates."""
    cases = generate.batch(8, 1000)
    # The tripwire itself: a piston at the edge of a box pushes a block out of it.
    out = {"origin": [140, 72, 140], "place": "strict", "ticks": 10, "box": [[-2, -2, -2], [3, 2, 2]],
           "blocks": [[2, 0, 0, "piston[facing=east,extended=false]"], [3, 0, 0, "stone"]],
           "inputs": [[2, 1, 0, 0, "redstone_block", False]]}
    tripped = solo([out], sats[:1], None, traces=True)[0]["trace"]["escaped"]
    ground = ground_escapes(sats)
    began = time.time()
    together = packed(cases, sats)
    middle = time.time()
    # Each case alone on another satellite than the one that ran it packed.
    alone = solo(cases, sats[1:] + sats[:1], None, traces=True)
    escaped = {i for i, r in enumerate(together) if r["trace"]["escaped"] is not None}
    differ = [i for i in range(len(cases)) if i not in escaped and not diff.same_traces(together[i]["trace"], alone[i]["trace"])]
    changing = sum(1 for r in together if r["trace"]["changes"])
    return {"pass": not differ and len(cases) == 1000 and tripped is not None and None not in ground.values() and ground["left_whole"],
            "tripwire_fired_at_tick": tripped, "on_the_ground": ground,
            "cases": len(cases), "compared": len(cases) - len(escaped),
            "escaped": len(escaped), "escaped_alone_too": sum(1 for i in escaped if alone[i]["trace"]["escaped"] is not None),
            "mismatches": len(differ), "first_mismatches": differ[:10], "cases_that_change": changing,
            "packed_s": round(middle - began, 1), "alone_s": round(time.time() - middle, 1)}


def c9(sats):
    """A repeater's pending tick, read from the region file in the middle of its delay."""
    case = {"origin": [140, 72, 140], "place": "strict", "ticks": 14,
            "blocks": [[0, 0, 0, "stone"], [1, 0, 0, "stone"], [1, 1, 0, "repeater[facing=west,delay=4]"]],
            "inputs": [[2, 0, 1, 0, "redstone_block", False]], "box": [[-2, -2, -2], [4, 3, 2]]}
    run = client.run(sats[0], {"cases": [case], "runs": [{"cases": [0], "checkpoints": [5, 8]}]})["runs"][0]
    want = {"i": "minecraft:repeater", "x": 141, "y": 73, "z": 140, "p": -1}
    seen = {k: v["block_ticks"] for k, v in run["checkpoints"].items()}
    lit = next((k for k, i, v in run["traces"]["0"]["changes"] if "powered=true" in diff.cell(v)[0]), None)
    # Set before level tick 2, whose game time is 3, with a delay of 8: due at game time 10, in level tick 9.
    # The checkpoints stand at game times 5 and 8.
    ok = seen.get("5") == [{**want, "t": 5}] and seen.get("8") == [{**want, "t": 2}] and lit == 10
    return {"pass": ok, "pending": seen, "repeater_lit_in_frame": lit,
            "save_s": round(run["checkpoints"]["5"]["save_s"], 3), "read_s": round(run["checkpoints"]["5"]["read_s"], 4)}


CALIBRATIONS = {"C1": c1, "C2": c2, "C3": c3, "C4": c4, "C5": c5, "C6": c6, "C7": c7, "C8": c8, "C9": c9}


def calibrate(sats: list[str], names: list[str]) -> int:
    path = DATA / "results" / "calibration.json"
    results = {}
    for name in names or list(CALIBRATIONS):
        began = time.time()
        results[name] = {"what": CALIBRATIONS[name].__doc__, **CALIBRATIONS[name](sats), "seconds": round(time.time() - began, 1)}
        print(name, json.dumps(results[name]), flush=True)
        # Read again before writing: runs on other satellites write the same file.
        save(path, dict(sorted({**(load(path) if path.exists() else {}), **results}.items())))
    return 0 if all(results[n]["pass"] for n in names or CALIBRATIONS) else 1


# ---- the microscope -----------------------------------------------------------------------------

STOPS = [5, 12, 20, 33, 47]


def microscope_gate(sats: list[str], count: int) -> int:
    """The same cases on a server with the agent listing and logging every tick and on one
    without it: the frames must be the same in every cell and the saved worlds the same at
    each checkpoint, there the agent's pending block ticks must be the region files', in their
    order, and the scheduled ticks its log shows run must be the ones it listed, in their order."""
    with_agent, without = sats[:2]
    if not microscope.loaded(with_agent) or microscope.loaded(without):
        print(f"{with_agent} must run with the agent and {without} without it")
        return 1
    began = time.time()
    summary = {"cases": 0, "frames_differ": 0, "escaped": 0, "checkpoints": 0, "saved_worlds_differ": 0, "checkpoints_with_ticks": 0,
               "pending_ticks": 0, "agent_ticks_differ": 0, "ticks_checked": 0, "ticks_skipped": 0, "ticks_out_of_order": 0,
               "scheduled_ticks_run": 0, "events": 0, "first": []}
    for seed in range(900, 900 + -(-count // 1000)):
        cases = generate.batch(seed, min(1000, count - summary["cases"]))
        groups = [list(range(i, min(i + 250, len(cases)))) for i in range(0, len(cases), 250)]
        jobs = {sat: {"cases": cases, "runs": [{"cases": group, "microscope": sat == with_agent and "check", "checkpoints": STOPS}
                                               for group in groups]}
                for sat in (with_agent, without)}
        reports = client.fan(jobs)
        for n, group in enumerate(groups):
            a, b = (reports[sat]["runs"][n] for sat in (with_agent, without))
            for key, value in a["agent"].items():
                summary[key] += value
            if a["agent"]["ticks_out_of_order"]:
                summary["first"].append(["run order", seed, n])
            for i in group:
                summary["cases"] += 1
                summary["escaped"] += a["traces"][str(i)]["escaped"] is not None
                if not diff.same_traces(a["traces"][str(i)], b["traces"][str(i)]):
                    summary["frames_differ"] += 1
                    summary["first"].append(["frames", seed, i])
            for stop, point in a["checkpoints"].items():
                summary["checkpoints"] += 1
                summary["checkpoints_with_ticks"] += bool(point["block_ticks"])
                summary["pending_ticks"] += len(point["block_ticks"])
                if point["digest"] != b["checkpoints"][stop]["digest"]:
                    summary["saved_worlds_differ"] += 1
                    summary["first"].append(["saved world", seed, n, stop])
                if point["agent_ticks"] != point["block_ticks"]:
                    summary["agent_ticks_differ"] += 1
                    summary["first"].append(["agent ticks", seed, n, stop])
        print(f"seed {seed}: {summary}", flush=True)
    summary |= {"first": summary["first"][:10], "seconds": round(time.time() - began, 1),
                "pass": summary["cases"] == count and not summary["frames_differ"] and not summary["saved_worlds_differ"]
                        and not summary["agent_ticks_differ"] and summary["checkpoints_with_ticks"] > 0
                        and not summary["ticks_out_of_order"] and summary["scheduled_ticks_run"] > 0}
    save(DATA / "results" / "microscope.json", summary)
    print(json.dumps(summary, indent=1))
    return 0 if summary["pass"] else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.oracle")
    parser.add_argument("action", choices=("directed", "seeded", "fuzz", "calibrate", "microscope"))
    parser.add_argument("names", nargs="*")
    parser.add_argument("--sats", default=",".join(SATS))
    parser.add_argument("--budget", type=float, default=600, help="seconds a shrink may take")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--count", type=int, default=250)
    parser.add_argument("--subject", default=None, help="a subject module, e.g. scripts.door2.subject")
    parser.add_argument("--profile", default="full", choices=("full", "basic", "inputs", "actuators", "rails", "rail_floor"))
    parser.add_argument("--judge-here", default=None, help="judge the server's traces on this machine with this subject module")
    parser.add_argument("--reuse", action="store_true", help="with --judge-here: the traces kept from the last run of these cases")
    parser.add_argument("--shrink", type=int, default=0, help="shrink one case from each of this many buckets")
    args = parser.parse_args(argv)
    sats = args.sats.split(",")
    if args.action == "directed":
        return write_directed()
    if args.action == "seeded":
        return seeded(sats, args.budget, args.names)
    if args.action == "microscope":
        return microscope_gate(sats, args.count)
    if args.action == "fuzz":
        return fuzz(sats, args.seed, args.count, args.subject, args.profile, args.shrink, args.budget, args.judge_here, args.reuse)
    return calibrate(sats, args.names)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
