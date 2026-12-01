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
import shutil
import subprocess
import sys
import tempfile
import time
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


class Case:
    def __init__(self):
        self.lines: list[str] = []
        self.what: list[str] = []  # op id -> what its check wants, for the failure report
        self.wants = 0

    def op(self, kind: str, *words, what: str = "") -> None:
        self.lines.append(f"{kind} {len(self.what)} " + " ".join(map(str, words)))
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
                _on(case, spec, name, bool(v), f"{label}: expect {name}={int(bool(v))}")
        elif kind == "level":
            for name, v in arg.items():
                _want(case, spec, name, int(v), int(v), f"{label}: level {name}={v}")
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
        else:
            return False
    return True


def _doorway(spec) -> list:
    from scripts.probe.case import doorway_cells
    return doorway_cells(spec)


def compile_case(spec, vs, plot) -> tuple[Case, list[str]]:
    """The case file's text and the tests it leaves out (with why)."""
    case, left_out = Case(), []
    case.lines.append(f"var {len(vs)}")
    for j, v in enumerate(vs):
        case.lines += [f"state {j} {namespaced(s)}" for s in v.states]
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
                for p in spec_module._cells(spec, name, "tile" in test):
                    blocks[p] = "minecraft:redstone_block"
        start = len(case.lines)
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
            _door(case, spec, test, label, set(hole_cells))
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
    doorway = _doorway(spec)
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
    for c in range(dc.get("cycles", 1)):
        for on, opened in ((True, first_open), (False, not first_open)):
            for pos in spec.input_cells(d["input"]):
                case.op("drive", *pos, int(on))
            case.op("tick", half)
            state = "open" if opened else "shut"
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


def _merge(lines: list[dict], what: list[str]) -> Screened:
    hits = sorted({tuple(h) for d in lines for h in d["hits"]})
    fails: dict[str, int] = {}
    for d in lines:
        for k, n in d["fails"].items():
            fails[what[int(k)]] = fails.get(what[int(k)], 0) + n
    refused = sum(d["refused"] for d in lines)
    return Screened(hits, sum(d["evaluated"] for d in lines), all(d["complete"] for d in lines),
                    all(d["hits_all"] for d in lines), fails,
                    {"the simulator panicked (behaviour not ported)": refused} if refused else {},
                    max(d["seconds"] for d in lines))


def _remote_ok() -> bool:
    try:
        from redstone import docker_sats
    except Exception:
        return False
    return bool(docker_sats.configured_host()) and not docker_sats.DOWN_FILE.exists() and shutil.which("ssh") is not None


def run(path: Path, spec, vs, plot, budget: int | None, remote: bool, local: bool, jobs: int) -> Screened:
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
            t = time.monotonic()
            probe = json.loads(subprocess.run([str(binary), str(cf), "--budget", "256"], capture_output=True,
                                              text=True, check=True).stdout)
            rate = probe["evaluated"] / max(time.monotonic() - t, 1e-3)
            estimate = want / rate / max(jobs, 1)
            remote = not local and estimate > REMOTE_AFTER and _remote_ok()
            if estimate > REMOTE_AFTER:
                print(f"  screen: about {estimate:.0f} s here at {rate:,.0f} fills/s a thread"
                      + ("; sending it to the desktop" if remote else ""))
        if not remote:
            args = [str(binary), str(cf), "--threads", str(jobs)] + (["--budget", str(budget)] if budget else [])
            out = subprocess.run(["nice", "-n", "10", *args], capture_output=True, text=True)
            if out.returncode:
                raise SystemExit("the screen failed:\n" + out.stderr[-2000:])
            return _merge([json.loads(out.stdout)], case.what)
    return _run_remote(text, case.what, budget, jobs, spec.name)


def _run_remote(text: str, what: list[str], budget: int | None, jobs: int, name: str) -> Screened:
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
    per = f" --budget {budget}" if budget else ""
    (job / "run.sh").write_text(
        "#!/bin/sh\nN=$1\ni=0\nwhile [ $i -lt $N ]; do ./fill case.txt --shard $i/$N" + per
        + " > out.$i & i=$((i+1)); done\nwait\ncat out.*\n")
    for old in job.glob("out.*"):
        old.unlink()
    print(f"  screen: on the desktop, {cpus} processes (remote_run waits for free search CPUs)")
    r = subprocess.run([sys.executable, "-m", "scripts.remote_run", str(job), "--jobs", str(cpus), "--",
                        "sh", "run.sh", str(cpus)], cwd=REPO, capture_output=True, text=True,
                       env=os.environ | {"PYTHONPATH": str(REPO)})
    lines = [json.loads(ln) for ln in r.stdout.splitlines() if ln.startswith("{")]
    if r.returncode or len(lines) != cpus:
        raise SystemExit(f"remote screen failed ({r.returncode}):\n{r.stderr[-2000:]}")
    s = _merge(lines, what)
    s.where = "desktop"
    return s
