"""scripts.fill's screen: a sketch's tests as fixed schedules for redsim/src/bin/fill.rs.

Each test becomes the build SimRig would load (the fixed blocks, the hole cells, drivers that
`initial` places, a tile test's second copy) and the drives and ticks spec.run would send a
fill that passes, with checks that such a fill must meet: every truth-table row's outputs
SETTLE + HOLD ticks after its drive, and each expect, level and wave step at its tick. A
door_cycle test drives the door's input on and off and wants the doorway all air, then shut
again, DOOR_HALF ticks after each drive (no timing: scripts.try measures that). Steps the
screen can't model (use, run, check, containers, ...) end that test's schedule there, so it
only ever rejects a fill that spec.run would reject too.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from redstone import holes
from redstone import spec as spec_module
from redstone.build import namespaced
from redstone.fileformat import parse_truth_table
from redstone.harness import FLUSH_TICKS, _checks, parse_state, signal

REPO = Path(__file__).resolve().parent.parent
REDSIM = REPO / "redsim"
LOCAL_BIN = REDSIM / "target" / "release" / "fill"
MUSL = "x86_64-unknown-linux-musl"
REMOTE_BIN = REDSIM / "target" / MUSL / "release" / "fill"
FLOOR, FLOOR_Y = "sandstone", 55  # as SimRig builds the world under a plot
# A space whose local screen would take longer than this goes to the desktop when it answers.
REMOTE_AFTER = 60.0
# Near misses kept for the report: the fills that passed the most checks before failing.
NEAR = 8


# Tick 0 of door_cycle is the fixture repeater's output change, DOOR_LEAD ticks after its drive
# cell is set. A door's R time counts to its last block landing; on door_2x2_flush the doorway
# is all air 2 ticks before R on opening and shut on R on closing (redsim, R 4 on a satellite),
# so DOOR_SLACK more ticks keeps the timing check a loose bound, never a tight one.
DOOR_LEAD, DOOR_SLACK = 2, 2


def door_half(dc: dict) -> int:
    return 2 * max(dc.get("max_open", 10), dc.get("max_close", 10), 10) + 20


@dataclass
class Screened:
    hits: list[tuple[int, ...]]
    evaluated: int
    complete: bool
    all_hits: bool
    fails: dict[str, int] = field(default_factory=dict)
    refused: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0
    where: str = "local"
    near: list = field(default_factory=list)  # Near misses, the most checks passed first
    door: bool = False  # a door_cycle was screened: its rejections are not a proof
    wants: int = 0  # the checks a fill must pass
    levels: dict = field(default_factory=dict)  # cells added -> (fills walked, passes)


@dataclass
class Score:
    """How far one fill got through the screen's checks: `passed` of `wants` (run to the end,
    past the first failure), and the first check it failed (`what`) at `tick`."""
    passed: int
    wants: int
    what: str | None = None
    tick: int | None = None
    refused: bool = False

    @property
    def value(self) -> float:
        return 1.0 if self.what is None and not self.refused else self.passed / max(self.wants, 1)

    def __str__(self) -> str:
        if self.refused:
            return "refused by the simulator (behaviour not ported)"
        if self.what is None:
            return f"score 1.000: passes all {self.wants} checks"
        at = "" if "(tick " in self.what else f" at tick {self.tick}"
        return f"score {self.value:.3f}: {self.passed} of {self.wants} checks hold; first failure{at}: {self.what}"


CHECK_BLOCK = re.compile(r"if block ~(-?\d+) ~(-?\d+) ~(-?\d+) ([a-z0-9_:]+(?:\[[a-z0-9_=,]*\])?)")


class Case:
    def __init__(self):
        self.lines: list[str] = []
        self.what: list[str] = []  # op id -> what its check wants, for the failure report
        self.wants = 0
        self.door = False
        self.tick = 0  # ticks since the test's build, for labels

    def op(self, kind: str, *words, what: str = "") -> None:
        self.lines.append(f"{kind} {len(self.what)} " + " ".join(map(str, words)))
        if kind == "tick":
            self.tick += int(words[0])
        self.what.append(what)
        self.wants += kind == "want"


def _want(case: Case, spec, name: str, lo: int, hi: int, what: str) -> None:
    pos = spec.named[name]
    state = spec.build.blocks[pos]
    sig = signal(state)
    if sig is None:
        return
    block = parse_state(state)[0]
    preds = " ".join(f"{block}[{p}]:{v}" for p, v in _checks(*sig))
    case.op("want", *pos, lo, hi, preds, what=what)


def _on(case, spec, name, on: bool, what: str) -> None:
    _want(case, spec, name, 1 if on else 0, 15 if on else 0, what)


def _fmt(d: dict) -> str:
    return " ".join(f"{k}={int(bool(v))}" for k, v in d.items())


def _steps(case: Case, spec, steps: list, label: str) -> bool:
    """Compile steps; False once one can't be modelled (the schedule ends there)."""
    for step in steps:
        (kind, arg), = step.items()
        if kind == "drive":
            for name, on in arg.items():
                for pos in spec.input_cells(name):
                    case.op("drive", *pos, int(bool(on)))
        elif kind == "wait":
            case.op("tick", arg)
        elif kind == "expect":
            for name, v in arg.items():
                _on(case, spec, name, bool(v), f"{label}: expect {name}={int(bool(v))} (tick {case.tick})")
        elif kind == "level":
            if any(signal(spec.build.blocks[spec.named[n]]) is None
                   or signal(spec.build.blocks[spec.named[n]])[1] != "analog" for n in arg):
                return False  # a comparator's level is its block entity's, which the screen can't read
            for name, v in arg.items():
                _want(case, spec, name, int(v), int(v), f"{label}: level {name}={v} (tick {case.tick})")
        elif kind == "wave":
            n = max(map(len, arg.values()))
            for i in range(n):
                if i:
                    case.op("tick", 1)
                for name, wave in arg.items():
                    if i < len(wave) and wave[i] != "x":
                        _on(case, spec, name, wave[i] == "1", f"{label}: wave {name} character {i + 1} of {wave}")
            case.op("tick", 1)
        elif kind == "repeat":
            for _ in range(arg["times"]):
                if not _steps(case, spec, arg["steps"], label):
                    return False
        elif kind == "light_checks":
            if not _steps(case, spec, arg["steps"], label):
                return False
        elif kind == "check" and (m := CHECK_BLOCK.fullmatch(arg.strip())):
            # the one check the screen can read: a block (or block state) at a cell of the spec
            case.op("want", *map(int, m.group(1, 2, 3)), 1, 1, namespaced(m.group(4)) + ":1",
                    what=f"{label}: check {arg} (tick {case.tick})")
        else:
            return False
    return True


def compile_case(spec, vs, plot) -> tuple[Case, list[str]]:
    """The case file's text and the tests it leaves out (with why)."""
    case, left_out = Case(), []
    case.lines.append(f"var {len(vs)}")
    for j, v in enumerate(vs):
        case.lines += [f"state {j} {namespaced(s)}" for s in v.states]
    for limit, idx in holes.grow_groups(vs).values():
        case.lines.append(f"grow {limit} " + " ".join(map(str, idx)))
    var_of = {c: j for j, v in enumerate(vs) for c in v.cells}
    for test in spec.tests:
        label = test["name"]
        s, hole_cells = spec, dict(var_of)
        if "tile" in test:
            off = tuple(test["tile"])
            s = spec_module.tiled(spec, off)
            hole_cells |= {tuple(a + b for a, b in zip(c, off)): j for c, j in var_of.items()}
        blocks = dict(s.build.blocks)
        for name, on in (test.get("initial") or {}).items():
            if on:
                for p in spec_module._cells(s, name, "tile" in test):
                    blocks[p] = "minecraft:redstone_block"
        start = len(case.lines)
        case.tick = 0
        ox, oy, oz = plot.origin
        cells = list(blocks) + list(hole_cells)
        lo = [min(c[k] for c in cells) for k in range(3)]
        hi = [max(c[k] for c in cells) for k in range(3)]
        case.lines += [f"test {label.replace(' ', '_')}", f"origin {ox} {oy} {oz}",
                       f"floor {FLOOR} {ox + lo[0] - 3} {ox + hi[0] + 3} {oz + lo[2] - 3} {oz + hi[2] + 3} "
                       f"{min(FLOOR_Y, oy - 1) - 1} {FLOOR_Y}",
                       f"flush {FLUSH_TICKS}", f"update {spec.update_pass}"]
        case.lines += ["cell {} {} {} {}".format(*p, st) for p, st in blocks.items()]
        case.lines += ["hole {} {} {} {}".format(*p, j) for p, j in hole_cells.items()]
        checks = case.wants
        case.op("tick", test.get("settle", spec_module._settle(test)))
        if "door_cycle" in test:
            if "input" in (spec.door or {}):
                _door(case, spec, test, label, set(hole_cells))
            else:
                left_out.append(f"{label}: a door worked by a lever, which the screen can't click")
        if "truth_table" in test:
            _table(case, s, test, label)
        if "steps" in test:
            if not _steps(case, s, test["steps"], label):
                left_out.append(f"{label}: checked up to its first step the screen can't model")
        if case.wants == checks:
            del case.lines[start:]
            left_out.append(f"{label}: nothing the screen can check")
            continue
        case.lines.append("end")
    return case, left_out


def _table(case, spec, test, label):
    _, _, rows = parse_truth_table(test["truth_table"])
    if "tile" in test:
        b, n = spec_module.TILE_PREFIX, len(rows)
        rows = [(ins | {b + k: v for k, v in rows[(i + 1) % n][0].items()},
                 outs | {b + k: v for k, v in rows[(i + 1) % n][1].items()}) for i, (ins, outs) in enumerate(rows)]
    if test.get("reset", True):
        rows = rows + [rows[0]]
    wait = spec_module._settle(test) + spec_module.HOLD
    for i, (inputs, expected) in enumerate(rows, 1):
        for name, on in inputs.items():
            for pos in spec.input_cells(name):
                case.op("drive", *pos, int(on))
        case.op("tick", wait)
        for o, v in expected.items():
            if v is not None:
                _on(case, spec, o, v, f"{label}: row {i} ({_fmt(inputs)}) wants {o}={int(v)}")


def _door(case, spec, test, label, hole_cells):
    d, dc = spec.door, test["door_cycle"]
    doorway = holes.doorway(spec)
    if hole_cells & set(doorway):
        raise SystemExit("a hole in the doorway: the screen needs the door's own blocks fixed")
    material = d.get("blocks", "closed")
    shut = []
    for p in doorway:
        if material == "closed":
            ids = [parse_state(spec.build.blocks.get(p, "minecraft:air"))[0]]
        else:
            ids = [namespaced(b) for b in material]
        shut.append((p, " ".join(f"{i}:1" for i in ids)))
    half = door_half(dc)
    first_open = d.get("initial", "closed") == "closed"
    timed = dc.get("reading", "R") == "R"
    case.door = True
    for c in range(dc.get("cycles", 1)):
        for on, opened in ((True, first_open), (False, not first_open)):
            for pos in spec.input_cells(d["input"]):
                case.op("drive", *pos, int(on))
            state = "open" if opened else "shut"
            bound = dc.get("max_open" if opened else "max_close")
            waited = 0
            if timed and bound is not None:
                waited = DOOR_LEAD + bound + DOOR_SLACK
                case.op("tick", waited)
                for p, preds in shut:
                    case.op("want", *p, 1, 1, "minecraft:air:1" if opened else preds,
                            what=f"{label}: cycle {c + 1}, doorway {state} within max_{'open' if opened else 'close'} {bound}")
            case.op("tick", half - waited)
            for p, preds in shut:
                what = f"{label}: cycle {c + 1}, doorway {state} {half} ticks after the input {'rose' if on else 'fell'}"
                case.op("want", *p, 1, 1, "minecraft:air:1" if opened else preds, what=what)

# ---- running it -------------------------------------------------------------------------

def _build(target: str | None = None) -> Path:
    cmd = ["cargo", "build", "--release", "--bin", "fill"] + (["--target", target] if target else [])
    r = subprocess.run(["nice", "-n", "10", *cmd], cwd=REDSIM, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("building the screen failed:\n" + r.stderr[-2000:])
    return REMOTE_BIN if target else LOCAL_BIN


def _merge(lines: list[dict], what: list[str], keep_near: int = NEAR) -> Screened:
    hits = sorted({tuple(h) for d in lines for h in d["hits"]})
    fails: dict[str, int] = {}
    for d in lines:
        for k, n in d["fails"].items():
            fails[what[int(k)]] = fails.get(what[int(k)], 0) + n
    refused = sum(d["refused"] for d in lines)
    wants = lines[0]["wants"]
    near = sorted((n for d in lines for n in d["near"]), key=lambda n: -n["passed"])
    near = [(Score(n["passed"], wants, what[n["first"]], n["tick"]), tuple(n["fill"])) for n in near[:keep_near]]
    levels: dict[int, list[int]] = {}
    for d in lines:
        for k, walked, passed in d["levels"]:
            levels.setdefault(k, [0, 0])
            levels[k][0] += walked
            levels[k][1] += passed
    return Screened(hits, sum(d["evaluated"] for d in lines), all(d["complete"] for d in lines),
                    all(d["hits_all"] for d in lines), fails,
                    {"the simulator panicked (behaviour not ported)": refused} if refused else {},
                    max(d["seconds"] for d in lines), near=near, wants=wants,
                    levels={k: tuple(v) for k, v in sorted(levels.items())})


def score(spec, vs, plot, choices: list[tuple[int, ...]]) -> list[Score]:
    """Each fill's Score, every test run to its end: a partial credit to anneal on."""
    case, _ = compile_case(spec, vs, plot)
    if not any(ln == "end" for ln in case.lines):
        raise SystemExit("the screen has nothing to check in any test")
    binary = _build()
    with tempfile.TemporaryDirectory() as tmp:
        cf, ch = Path(tmp) / "case.txt", Path(tmp) / "choices.txt"
        cf.write_text("\n".join(case.lines) + "\n")
        ch.write_text("".join(",".join(map(str, c)) + "\n" for c in choices) if vs else "0\n" * len(choices))
        out = subprocess.run([str(binary), str(cf), "--choices", str(ch)], capture_output=True, text=True)
    if out.returncode:
        raise SystemExit("the screen failed:\n" + out.stderr[-2000:])
    d = json.loads(out.stdout)
    return [Score(0, d["wants"], refused=True) if r.get("refused") else
            Score(r["passed"], d["wants"], None if r["pass"] else case.what[r["first"]], r.get("tick"))
            for r in d["scores"]]


def _remote_ok() -> bool:
    try:
        from redstone import docker_sats
    except Exception:
        return False
    return bool(docker_sats.configured_host()) and not docker_sats.DOWN_FILE.exists() and shutil.which("ssh") is not None


def free_cpus() -> int:
    """Desktop search CPUs free right now (remote_run's slot locks, tried without waiting)."""
    import fcntl
    from scripts.remote_run import SLOTS, TOTAL_CPUS
    free = 0
    for i in range(TOTAL_CPUS):
        path = SLOTS / f"cpu{i}.lock"
        if not path.exists():
            free += 1
            continue
        with open(path, "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(f, fcntl.LOCK_UN)
                free += 1
            except BlockingIOError:
                pass
    return free


def run(path: Path, spec, vs, plot, budget: int | None, remote: bool, local: bool, jobs: int,
        grow_all: bool = False) -> Screened:
    remote_asked = remote
    case, left_out = compile_case(spec, vs, plot)
    for why in left_out:
        print(f"  screen: {why}")
    if not any(ln == "end" for ln in case.lines):
        raise SystemExit("the screen has nothing to check in any test")
    text = "\n".join(case.lines) + "\n"
    n = holes.space(vs)
    want = n if budget is None else min(n, budget)
    binary = _build()
    with tempfile.TemporaryDirectory() as tmp:
        cf = Path(tmp) / "case.txt"
        cf.write_text(text)
        if not remote:
            probe = json.loads(subprocess.run([str(binary), str(cf), "--budget", "256"], capture_output=True,
                                              text=True, check=True).stdout)
            rate = probe["evaluated"] / max(probe["seconds"], 1e-3)
            estimate = want / rate / max(jobs, 1)
            free = free_cpus() if not local and estimate > REMOTE_AFTER and _remote_ok() else 0
            remote = free >= 2
            if estimate > REMOTE_AFTER:
                print(f"  screen: about {estimate:.0f} s here at {rate:,.0f} fills/s a thread; "
                      + (f"sending it to the desktop ({free} search CPUs free)" if remote else
                         "running it here (" + ("--local" if local else "no desktop search CPUs free" if _remote_ok()
                                                 else "the desktop does not answer") + "); --budget cuts it short"))
            jobs_remote = min(jobs, free) if remote else jobs
        if not remote:
            args = [str(binary), str(cf), "--threads", str(jobs), "--near", str(NEAR)] + (["--budget", str(budget)] if budget else [])
            args += ["--grow-all"] if grow_all else []
            out = subprocess.run(["nice", "-n", "10", *args], capture_output=True, text=True)
            if out.returncode:
                raise SystemExit("the screen failed:\n" + out.stderr[-2000:])
            s = _merge([json.loads(out.stdout)], case.what)
            s.door = case.door
            return s
    s = _run_remote(text, case.what, budget, jobs_remote if not remote_asked else jobs, spec.name, grow_all)
    s.door = case.door
    return s


def _run_remote(text: str, what: list[str], budget: int | None, jobs: int, name: str, grow_all: bool) -> Screened:
    """One single-threaded process per CPU on the desktop (musl's allocator serialises
    threads), merged here. With a budget every shard walks the same first fills and runs its
    share of them."""
    from redstone.servers import ROOT
    binary = _build(MUSL)
    cpus = max(2, min(jobs, 8))
    job = ROOT / "fill" / name
    job.mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary, job / "fill")
    (job / "case.txt").write_text(text)
    per = (f" --budget {budget}" if budget else "") + f" --near {NEAR}" + (" --grow-all" if grow_all else "")
    (job / "run.sh").write_text(
        "#!/bin/sh\nN=$1\ni=0\nwhile [ $i -lt $N ]; do ./fill case.txt --shard $i/$N" + per
        + " > out.$i & i=$((i+1)); done\nwait\ncat out.*\n")
    for old in job.glob("out.*"):
        old.unlink()
    print(f"  screen: on the desktop, {cpus} processes", flush=True)
    r = subprocess.run([sys.executable, "-m", "scripts.remote_run", str(job), "--jobs", str(cpus), "--",
                        "sh", "run.sh", str(cpus)], cwd=REPO, stdout=subprocess.PIPE, text=True,
                       env=os.environ | {"PYTHONPATH": str(REPO)})
    lines = [json.loads(ln) for ln in r.stdout.splitlines() if ln.startswith("{")]
    if r.returncode or len(lines) != cpus:
        raise SystemExit(f"remote screen failed ({r.returncode}); its output is above")
    s = _merge(lines, what)
    s.where = "desktop"
    return s
