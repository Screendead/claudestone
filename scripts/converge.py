"""Simulator convergence: random contraptions, tier by tier, on the real server and on the Rust
simulator (redstone.oracle.redsim), until the two agree on a long run of them.

    python -m scripts.converge run [--sats a,b] [--target N] [--budget S] [--rounds N]
    python -m scripts.converge status [--write]        # --write: oracle/results/convergence.json
    python -m scripts.converge bank [FILE ...] [--sats a]   # found cases the simulator now gets right
    python -m scripts.converge shrink FILE.raw.json ... [--sats a,b]   # shrink cases kept whole
    python -m scripts.converge directed [--sats a,b]   # hand-made sets; those that agree are banked, a file a set
    python -m scripts.converge events [FILE ...] [--tier T --seed N --count N] --sats a   # the order of every update
    python -m scripts.converge doors [SPEC ...] [--sats a,b] [--write]  # library/door, every cell of every tick
    python -m scripts.jobs start converge . --local -- .venv/bin/python -m scripts.converge run   # day and night

`run` never ends by itself. Each round takes the tier with the shortest clean run, generates
250 cases a satellite from the tier's next seed (a seed is never used twice), and has the
satellites run and judge them. A case that differs is written at once to
oracle/found/<signature>/<digest>.raw.json; the first few of a signature are then shrunk,
run again alone, and written beside it with the server's trace. A tier's count of
consecutive agreeing cases starts again at a difference, and when the simulator's binary or
the generator changes. The state is server/oracle/convergence.json, written after every
round, so a restart goes on where it stopped; a desktop that stops answering ends the run
with exit 255, which scripts.jobs waits out.

`doors` makes a case of every test in library/door it can (cases.from_spec: drive, wait,
repeat and setblock steps, and a door_cycle through a repeater input) and has a satellite run
and judge each alone; with --write the table goes to oracle/results/doors.json. A test that
makes no case, or holds a block the simulator does not port, is listed with the reason.

`events` is for finding where a difference begins, and a stricter check than the frames: on a
satellite whose server runs the microscope (`python -m redstone.oracle.microscope start dsatN`)
it logs every scheduled tick, block event, neighbour update and shape update of the cases
(found files, or a generated batch), has the simulator journal the same lines, and prints
per case the first line at which the two orders part. The microscope is not the judge: what
`events` shows is where to look. With --write a file's case whose orders agree is kept with the
server's lines in oracle/orders/, and redsim's tests hold the simulator's journal to them: for
a fix that no frame shows.

`bank` runs each found case again on a server with the simulator as built now. One that
agrees moves to oracle/regressions/, which redsim's tests replay (redsim/tests/regressions.rs)
against the server's trace stored in it; one that still differs stays.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from redstone import fileformat, library
from redstone.oracle import cases as cases_module
from redstone.oracle import client, diff, generate, microscope, pack, redsim, states
from redstone.servers import ROOT as SERVER
from scripts import oracle, remote_keep

SUBJECT = "redstone.oracle.redsim"
STATE = SERVER / "oracle" / "convergence.json"
FOUND = oracle.DATA / "found"
REGRESSIONS = oracle.DATA / "regressions"
ORDERS = oracle.DATA / "orders"
PER = 250
SHRINKS = 2  # cases shrunk per signature and simulator
RAW = 20  # unshrunk cases kept per signature
RETRIES = 3


def slug(signature: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", signature.lower()).strip("_")[:60]


def versions() -> dict:
    return {"simulator": redsim.version(),
            "generator": hashlib.sha256(Path(generate.__file__).read_bytes()).hexdigest()[:12]}


def fresh() -> dict:
    return {"consecutive": 0, "best": 0, "same": 0, "differ": 0, "skipped": 0, "escaped": 0, "buckets": {}, "skips": {},
            "seconds": 0.0}


def read_state() -> dict:
    try:
        return oracle.load(STATE)
    except FileNotFoundError:
        return {"versions": None, "cursor": {}, "tiers": {}, "shrunk": {}, "history": []}


def write_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    tmp.replace(STATE)


def decoded(trace: dict) -> dict:
    """A server trace with its state codes as text, as redsim-case writes its own."""
    def value(v):
        return states.decode(v) if isinstance(v, int) else [states.decode(v[0]), v[1]]

    return {"first": [value(v) for v in trace["first"]], "changes": [[k, i, value(v)] for k, i, v in trace["changes"]]}


def entry(case: dict, trace: dict, **more) -> dict:
    return {"case": case, "commands": pack.build_of(case).to_commands(case.get("place", "strict")),
            "server": decoded(trace), **more}


def say(text: str) -> None:
    print(f"converge {time.strftime('%m-%d %H:%M:%S')}: {text}", flush=True)


def shrink_one(case: dict, verdict: dict, tier: str, sats: list[str], budget: float, simulator: str) -> None:
    signature, name = verdict["signature"], diff.digest(case)
    s = oracle.shrunk(case, verdict, sats, budget, SUBJECT)
    alone = oracle.solo([s.case], sats[:1], SUBJECT, traces=True)[0]
    ok = s.keeps(alone["verdict"])
    small, shown = (s.case, alone) if ok else (case, oracle.solo([case], sats[:1], SUBJECT, traces=True)[0])
    oracle.save(FOUND / slug(signature) / f"{name}.json",
                entry(small, shown["trace"], signature=signature, verdict=shown["verdict"], tier=tier, of=name, simulator=simulator))
    say(f"  {signature}: {name} shrunk from {len(case['blocks'])} to {len(small['blocks'])} blocks, {s.tested} candidates"
        + ("" if ok else "; the shrunk case did not differ alone, the whole case is kept"))


def one_round(state: dict, tier: str, sats: list[str], budget: float) -> None:
    seed = state["cursor"].get(tier, 0)
    # A batch has a slot a case, half of them along each wall.
    room = 2 * len(generate.slots("x", generate.CORES.get(tier, generate.CORE)))
    cases = generate.batch(seed, min(PER * len(sats), room), tier)
    began = time.time()
    results = oracle.packed(cases, sats, SUBJECT, traces=False)
    took = time.time() - began
    t = state["tiers"].setdefault(tier, fresh())
    state["cursor"][tier] = seed + 1
    counts = {"same": 0, "differ": 0, "skipped": 0, "escaped": 0}
    found, skipped = [], []
    for case, result in zip(cases, results):
        verdict = result["verdict"]
        if verdict.get("same"):
            counts["same"] += 1
            t["consecutive"] += 1
        elif verdict.get("skip", "").startswith("escaped"):
            counts["escaped"] += 1
        elif "skip" in verdict:
            counts["skipped"] += 1
            reasons = t.setdefault("skips", {})
            reasons[verdict["skip"]] = reasons.get(verdict["skip"], 0) + 1
            skipped.append(verdict["skip"])
        else:
            counts["differ"] += 1
            t["consecutive"] = 0
            t["buckets"][verdict["signature"]] = t["buckets"].get(verdict["signature"], 0) + 1
            found.append((case, verdict))
        t["best"] = max(t["best"], t["consecutive"])
    for key, n in counts.items():
        t[key] += n
    t["seconds"] += took
    for case, verdict in found:
        folder = FOUND / slug(verdict["signature"])
        if len(list(folder.glob("*.raw.json"))) < RAW:
            oracle.save(folder / f"{diff.digest(case)}.raw.json", {"case": case, "verdict": verdict, "tier": tier,
                                                                 "simulator": state["versions"]["simulator"]})
    write_state(state)
    say(f"{tier} seed {seed}: {counts['same']} same, {counts['differ']} differ, {counts['skipped']} skipped, "
        f"{counts['escaped']} escaped in {took:.0f} s (a world: sprint {results[0]['timing']['sprint_s']:.0f} s, "
        f"read {results[0]['timing']['read_s']:.0f} s); {t['consecutive']} consecutive"
        + "".join(f"\n  skipped: {reason}" for reason in sorted(set(skipped))))
    for case, verdict in found:
        signature = verdict["signature"]
        if state["shrunk"].get(signature, 0) >= SHRINKS:
            continue
        state["shrunk"][signature] = state["shrunk"].get(signature, 0) + 1
        write_state(state)
        try:
            shrink_one(case, verdict, tier, sats, budget, state["versions"]["simulator"])
        except (client.JobFailed, OSError, subprocess.SubprocessError) as e:
            say(f"  {signature}: shrink failed: {str(e).splitlines()[-1][:200]}")


def run(sats: list[str], target: int, budget: float, rounds: int | None) -> int:
    state, now = read_state(), versions()
    if state["versions"] != now:
        if state["tiers"]:
            state["history"].append({"versions": state["versions"], "tiers": state["tiers"], "ended": time.strftime("%Y-%m-%d %H:%M")})
            say(f"the simulator or the generator changed ({state['versions']} to {now}): every tier counts from 0")
        state |= {"versions": now, "tiers": {}, "shrunk": {}}
        write_state(state)
    say(f"simulator {now['simulator']}, generator {now['generator']}, satellites {', '.join(sats)}, target {target} a tier")
    failures, reached = 0, set()
    while rounds is None or rounds > 0:
        tier = min(generate.TIERS, key=lambda name: state["tiers"].get(name, fresh())["consecutive"])
        try:
            one_round(state, tier, sats, budget)
        except (client.JobFailed, OSError, subprocess.SubprocessError) as e:
            failures += 1
            say(f"round failed ({failures}): {str(e).splitlines()[-1][:300]}")
            if not remote_keep.docker_answers():
                return remote_keep.LOST
            if failures >= RETRIES:
                return 1
            time.sleep(15)
            continue
        failures = 0
        if rounds is not None:
            rounds -= 1
        done = {name for name in generate.TIERS if state["tiers"].get(name, fresh())["consecutive"] >= target}
        if done == set(generate.TIERS) and reached != done:
            say(f"every tier has {target} consecutive cases with no difference")
        reached = done
    return 0


def rate(t: dict) -> float | None:
    judged = t["same"] + t["differ"]
    return round(t["differ"] / judged * 1e5, 2) if judged else None


def summary(state: dict) -> dict:
    def tiers(found: dict) -> dict:
        return {name: {**t, "judged": t["same"] + t["differ"], "differ_per_1e5": rate(t),
                       "cases_per_second": round((t["same"] + t["differ"] + t["skipped"] + t["escaped"]) / t["seconds"], 1) if t["seconds"] else None}
                for name, t in found.items()}

    return {"versions": state["versions"], "tiers": tiers(state["tiers"]), "seeds_used": state["cursor"],
            "earlier": [{"versions": h["versions"], "ended": h["ended"], "tiers": tiers(h["tiers"])} for h in state["history"]],
            "found": sorted(str(p.relative_to(oracle.DATA)) for p in FOUND.glob("*/*.json") if not p.name.endswith(".raw.json")),
            "regressions": sorted(str(p.relative_to(oracle.DATA)) for p in REGRESSIONS.glob("*/*.json"))}


def status(write: bool) -> int:
    out = summary(read_state())
    print(json.dumps(out, indent=1))
    if write:
        oracle.save(oracle.DATA / "results" / "convergence.json", out)
    return 0


def bank(files: list[str], sats: list[str]) -> int:
    """Found cases (or bare cases, as oracle/controls holds them) the simulator agrees on, run
    again on a server and moved to oracle/regressions/ with that run's trace."""
    paths = [Path(f) for f in files] or sorted(p for p in FOUND.glob("*/*.json") if not p.name.endswith(".raw.json"))
    left = 0
    for path in paths:
        held = oracle.load(path)
        if "case" not in held:
            held = {"case": held, "signature": path.parent.name}
        again = oracle.solo([held["case"]], sats[:1], SUBJECT, traces=True)[0]
        if again["verdict"] != {"same": True}:
            print(f"{path}: still differs: {again['verdict']}")
            left += 1
            continue
        kept = {k: v for k, v in held.items() if k in ("signature", "tier", "of")}
        to = REGRESSIONS / slug(held["signature"]) / path.name
        oracle.save(to, entry(held["case"], again["trace"], **kept))
        print(f"{path}: agrees; banked as {to.relative_to(oracle.ROOT)}")
        if FOUND in path.parents:
            for stale in (path, path.with_name(path.stem + ".raw.json")):
                stale.unlink(missing_ok=True)
    return 1 if left else 0


def moving_shapes() -> dict[str, dict]:
    """A honey block or a trapdoor pushed by a sticky piston and pulled back, and a dust, a
    diode or a torch set on it or against it by a command while it moves, on the way out or on
    the way back: only the moving block's own shape, where it is at that tick, can hold it up."""
    movers = {"honey": "honey_block"} | {f"trapdoor_{facing}_{half}_{'open' if is_open == 'true' else 'shut'}":
                                         f"oak_trapdoor[facing={facing},half={half},open={is_open}]"
                                         for facing in ("north", "east", "south", "west") for half in ("top", "bottom")
                                         for is_open in ("true", "false")}
    along = {"dust_over_target": ([2, 1, 0], "redstone_wire"), "repeater_over_target": ([2, 1, 0], "repeater[facing=east]"),
             "torch_over_target": ([2, 1, 0], "redstone_torch"), "wall_torch_past_target": ([3, 0, 0], "redstone_wall_torch[facing=east]"),
             "dust_over_source": ([1, 1, 0], "redstone_wire")}
    upward = {"dust_over_target": ([0, 3, 0], "redstone_wire"), "wall_torch_beside_target": ([1, 2, 0], "redstone_wall_torch[facing=east]")}
    out = {}
    for name, mover in movers.items():
        for facing, riders, base, power in (("east", along, [1, 0, 0], [0, 1, 0]), ("up", upward, [0, 1, 0], [-1, 0, 0])):
            for rider, (where, block) in riders.items():
                for move, tick in (("out", 3), ("back", 13)):
                    out[f"{name}_{facing}_{rider}_{move}"] = {
                        "blocks": sorted([[0, 0, 0, f"sticky_piston[facing={facing},extended=false]"], [*base, mover]]),
                        "inputs": sorted([[2, *power, "redstone_block", False], [12, *power, "air", False], [tick, *where, block, False]])}
    slots = generate.slots("x")
    return {name: {**case, "origin": list(slots[i]), "place": "strict", "ticks": 24, "box": [[-2, -2, -2], [9, 9, 2]]}
            for i, (name, case) in enumerate(out.items())}


DIRECTED = {"moving_shapes": moving_shapes}


def directed(sats: list[str]) -> int:
    failed = 0
    for name, make in DIRECTED.items():
        cases = make()
        results = oracle.packed(list(cases.values()), sats, SUBJECT, traces=True)
        kept = [entry(case, r["trace"], name=key, signature=name) for (key, case), r in zip(cases.items(), results)
                if r["verdict"] == {"same": True}]
        for key, r in zip(cases, results):
            if r["verdict"] != {"same": True}:
                print(f"{name}/{key}: {r['verdict']}")
        failed += len(cases) - len(kept)
        oracle.save(REGRESSIONS / name / "cases.json", kept)
        print(f"{name}: {len(kept)} of {len(cases)} agree and are banked")
    return 1 if failed else 0


def _lines(lines: list[str], lo, hi) -> list[str]:
    """Event lines at positions inside a box, without the markers of the log and without the
    sub-tick counter of a `P` line, which counts from the world's start."""
    out = []
    for line in lines:
        word = line.split()
        if word[0] in "LT#":
            continue
        if all(a <= int(v) <= b for a, v, b in zip(lo, word[1:4], hi)):
            out.append(" ".join(word[:-1] if word[0] == "P" else word))
    return out


def events(files: list[str], sats: list[str], tier: str, seed: int, count: int, write: bool) -> int:
    sat = sats[0]
    if not microscope.loaded(sat):
        print(f"{sat} does not run the microscope: python -m redstone.oracle.microscope start {sat}")
        return 2
    cases = [held.get("case", held) for held in (oracle.load(Path(f)) for f in files)] or generate.batch(seed, count, tier)
    names = files or [f"{tier} {seed}/{i}" for i in range(len(cases))]
    # Files may hold cases at one place, so each runs alone; a batch has a slot a case.
    groups = [[i] for i in range(len(cases))] if files else [list(range(len(cases)))]
    runs = client.run(sat, {"cases": cases, "runs": [{"cases": group, "microscope": "events", "traces": False} for group in groups]},
                      timeout=3600)["runs"]
    parted = compared = total = 0
    for i, (name, case) in enumerate(zip(names, cases)):
        seen = runs[i if files else 0]["events"]
        reply = redsim.ask({**case, "journal": True})
        if "journal" not in reply:
            print(f"{name}: no journal: {reply}")
            continue
        lo, hi = pack.world_box(case, 1)
        compared += 1
        kept = []
        for k, mine in reply["journal"]:
            theirs, mine = _lines(seen.get(str(k), []), lo, hi), _lines(mine, lo, hi)
            total += len(theirs)
            kept.append([k, theirs])
            if theirs != mine:
                at = next((i for i, (a, b) in enumerate(zip(theirs, mine)) if a != b), min(len(theirs), len(mine)))
                parted += 1
                print(f"{name}: tick {k}, event {at} of {len(theirs)} on the server and {len(mine)} in the simulator")
                for line in theirs[max(0, at - 6):at]:
                    print(f"      both       {line}")
                for side, lines in (("server", theirs), ("simulator", mine)):
                    for line in lines[at:at + 4]:
                        print(f"      {side:10} {line}")
                break
        else:
            if write and files:
                oracle.save(ORDERS / Path(name).name, {"case": case, "events": kept,
                                                       "commands": pack.build_of(case).to_commands(case.get("place", "strict"))})
    print(f"{compared} cases, {total} of the server's events: {compared - parted} cases with every update in the server's order, {parted} parted")
    return 1 if parted else 0


def shrink(files: list[str], sats: list[str], budget: float) -> int:
    for path in map(Path, files):
        held = oracle.load(path)
        shrink_one(held["case"], held["verdict"], held.get("tier", "doors"), sats, budget, redsim.version())
    return 0


def cells(case: dict) -> int:
    lo, hi = case["box"]
    return (hi[0] - lo[0] + 1) * (hi[1] - lo[1] + 1) * (hi[2] - lo[2] + 1)


def doors(names: list[str], sats: list[str], write: bool) -> int:
    # Our own doors: a rebuilt community design (ref_*) stands in the references plot.
    paths = [library.path_of(n) for n in names] or [p for p in library.paths(extra=False)
                                                    if p.parent.name == "door" and not p.name.startswith("ref_")]
    rows, todo, simulator = {}, [], redsim.version()  # the binary the first job's bundle will carry
    for path in sorted(paths):
        spec = fileformat.load(path)
        for test in spec.tests:
            name = f"{library.name_of(path)}::{test['name']}"
            try:
                case = cases_module.from_spec(spec, test)
                if "unsupported" in (reply := redsim.ask({**case, "ticks": 0})):
                    raise diff.Unsupported(f"{reply['unsupported']} is not ported")
            except diff.Unsupported as e:
                rows[name] = {"skip": str(e)}
                continue
            rows[name] = {"blocks": len(case["blocks"]), "ticks": case["ticks"], "cells": cells(case)}
            todo.append((name, spec, test))
    todo.sort(key=lambda item: rows[item[0]]["cells"] * rows[item[0]]["ticks"])

    def work(sat: str) -> None:
        while todo:
            name, spec, test = todo.pop()
            # A spec says nothing of how far its parts travel: the box grows until nothing leaves it.
            for margin in (1, 4, pack.REACH):
                case = cases_module.from_spec(spec, test, margin)
                report = client.run(sat, {"cases": [case], "subject": SUBJECT, "runs": [{"cases": [0], "traces": False}]}, timeout=7200)
                verdict = report["runs"][0]["verdicts"]["0"]
                if not verdict.get("skip", "").startswith("escaped"):
                    break
            rows[name] |= {"verdict": verdict, "cells": cells(case), "simulator": simulator}
            say(f"{name}: {verdict if 'same' not in verdict else 'same'} ({report['total_s']:.0f} s on {sat})")
            if "signature" in verdict:
                oracle.save(FOUND / slug(verdict["signature"]) / f"{diff.digest(case)}.raw.json",
                            {"case": case, "verdict": verdict, "tier": name, "simulator": redsim.version()})

    with ThreadPoolExecutor(len(sats)) as pool:
        for f in [pool.submit(work, sat) for sat in sats]:
            f.result()
    path = oracle.DATA / "results" / "doors.json"
    if names and path.exists():
        rows = {k: v for k, v in oracle.load(path)["tests"].items() if not k.startswith("ref_")} | rows
    counts = {"same": sum(1 for r in rows.values() if r.get("verdict", {}).get("same")),
              "differ": sum(1 for r in rows.values() if "signature" in r.get("verdict", {})),
              "escaped or refused on the run": sum(1 for r in rows.values() if "skip" in r.get("verdict", {})),
              "no case": sum(1 for r in rows.values() if "skip" in r)}
    out = {"counts": counts, "tests": dict(sorted(rows.items()))}
    print(json.dumps(counts, indent=1))
    if write:
        oracle.save(path, out)
    return 1 if counts["differ"] else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.converge")
    parser.add_argument("action", choices=("run", "status", "bank", "shrink", "doors", "directed", "events"))
    parser.add_argument("files", nargs="*")
    parser.add_argument("--sats", default=",".join(oracle.SATS))
    parser.add_argument("--target", type=int, default=100_000)
    parser.add_argument("--budget", type=float, default=300, help="seconds a shrink may take")
    parser.add_argument("--rounds", type=int, default=None)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--tier", default="door", choices=generate.TIERS)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--count", type=int, default=PER)
    args = parser.parse_args(argv)
    sats = args.sats.split(",")
    if args.action == "run":
        return run(sats, args.target, args.budget, args.rounds)
    if args.action == "bank":
        return bank(args.files, sats)
    if args.action == "events":
        return events(args.files, sats, args.tier, args.seed, args.count, args.write)
    if args.action == "directed":
        return directed(sats)
    if args.action == "shrink":
        return shrink(args.files, sats, args.budget)
    if args.action == "doors":
        return doors(args.files, sats, args.write)
    return status(args.write)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
