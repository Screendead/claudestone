"""The real 26.3 server in one JVM (GameBench.java) as a Rig, and the cases it and redsim are timed on.

    python tools/gamebench/gamebench.py exact <spec>...            # spec.run on the in-memory game; frames vs traces/
    python tools/gamebench/gamebench.py case <spec> <test> <out>   # a timing case recorded from redsim's run of a test
    python tools/gamebench/gamebench.py frames <case> <out>        # redsim's frames of a case, one line per tick

SERVER: the checkout's server/ (server.jar's classes and server.properties); defaults to this repo's.
"""
import json
import os
import subprocess
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO), str(REPO / "redsim" / "py")]

import simrig  # noqa: E402
from simrig import SimRig, Unsupported  # noqa: E402
from redstone import fileformat, library, spec as spec_module  # noqa: E402
from redstone.build import Build  # noqa: E402
from redstone.harness import FLUSH_TICKS, Rig, _checks, clear_commands, kill_command, signal  # noqa: E402
from redstone.plots import MAIN, plot_for  # noqa: E402

_REDSIM = simrig.redsim
SERVER = Path(os.environ.get("SERVER", REPO / "server"))


class Game:
    """GameBench serve: the in-memory server over a pipe. Exactness only; never timed."""

    def __init__(self, universe=None):
        self.universe = universe or tempfile.mkdtemp(prefix="gamebench-")
        self.p = subprocess.Popen([str(HERE / "run.sh"), "serve", str(Path(self.universe) / "u"), str(SERVER / "server.properties")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                  env=os.environ | {"SERVER": str(SERVER)})
        line = self.p.stdout.readline().strip()
        assert line == "ready", line
        self.loaded = set()

    def ask(self, line: str) -> str:
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        return self.p.stdout.readline().rstrip("\n")

    def cmd(self, command: str) -> tuple[bool, str]:
        ok, _, said = self.ask("c " + command).partition("\t")
        return ok == "1", said

    def tick(self, n: int) -> int:
        return int(self.ask(f"t {n}"))

    @property
    def game_time(self) -> int:
        return int(self.ask("g"))

    def many(self, queries: list[str]) -> list[bool]:
        if not queries:
            return []
        return [c == "1" for c in self.ask("m " + "\t".join(queries))]

    def forceload(self, origin, size) -> None:
        key = (tuple(origin), tuple(size))
        if key not in self.loaded:
            (ox, _, oz), (sx, _, sz) = origin, size
            assert self.ask(f"f {ox} {oz} {ox + sx - 1} {oz + sz - 1}") == "ok"
            self.loaded.add(key)

    def region(self, lo, hi) -> list[int]:
        return [int(v) for v in self.ask("r " + " ".join(map(str, (*lo, *hi)))).split(",")]

    def close(self):
        self.ask("q")
        self.p.wait()


class GameRig(SimRig):
    """SimRig's surface over the real game: every world change is the command the harness sends."""

    use = Rig.use
    _set_powered = Rig._set_powered
    step = Rig.step

    def __init__(self, game: Game, origin=MAIN.origin, size=MAIN.size, plot=MAIN.name):
        self.game = game
        self.origin, self.size, self.plot = tuple(origin), tuple(size), plot
        self.heading, self.levels, self.pending = [], {}, []
        self.loaded = Build({})

    def gametime(self) -> int:
        return self.game.game_time

    def _advance(self, n: int) -> None:
        if n <= 0:
            return
        if self.on_tick is None:
            self.game.tick(n)
        else:
            for _ in range(n):
                self.game.tick(1)
                self.on_tick(self)

    def load(self, build, probe=None, drivers=frozenset(), update="all", functions=None, tags=None):
        if functions or tags:
            raise Unsupported("data-pack functions (door probes) are not wired into the in-memory rig")
        self.game.forceload(self.origin, self.size)
        for c in clear_commands(self.origin, self.size):
            self.game.cmd(c)
        self.game.tick(FLUSH_TICKS)
        self.game.cmd(kill_command(self.origin, self.size))
        design = {p: b for p, b in build.blocks.items() if p not in drivers}
        self.loaded = Build(design, list(build.entities))
        self.build = Build(dict(design))
        self.probed = [p for p in sorted(self.build.blocks) if signal(self.build.blocks[p]) and (probe is None or p in probe)]
        for c in build.to_commands(update):
            self._command(c)
        self.base = self.game.game_time

    def _local(self, command):
        return self._command(command)

    def _command(self, command):
        return self.game.cmd(f"execute positioned {self.abs((0, 0, 0))} run {command}")

    def _matches(self, pos, predicate):
        return self.game.many([f"{' '.join(map(str, pos))} {predicate}"])[0]

    def _values(self, cells):
        """The probe's reading of each cell: the last of its exclusive checks that matches."""
        queries, owner = [], []
        for i, pos in enumerate(cells):
            state = self.build.blocks[pos]
            block = state.split("[", 1)[0]
            for predicate, value in _checks(*signal(state)):
                queries.append(f"{self.abs(pos)} {block}[{predicate}]")
                owner.append((i, value))
        out = [0] * len(cells)
        for (i, value), hit in zip(owner, self.game.many(queries)):
            if hit:
                out[i] = value
        return out

    def _value(self, pos):
        return self._values([pos])[0]

    def snapshot(self):
        self.levels = {}
        return dict(zip(self.probed, self._values(self.probed)))

    def drive(self, pos, on):
        if any(p < 0 or p >= s for p, s in zip(pos, self.size)):
            raise ValueError(f"driver {pos} outside rig")
        if pos in self.build.blocks:
            raise ValueError(f"driver {pos} overlaps the build")
        self.run(f"setblock {self.abs(pos)} {'redstone_block' if on else 'air'}")

    def run(self, command):
        return self.game.cmd(command)[1]

    def cmd(self, command):
        if command.startswith("data merge entity") or command.startswith("title"):
            return ""
        return self.game.cmd(command)[1]


# ---- exactness: spec.run on the game against the server's traces --------------------------------

def exact(names: list[str]) -> int:
    sys.path.insert(0, str(REPO / "redsim" / "py"))
    import run_specs
    spec_module.TRACE_DIR = HERE / "target" / "game-traces"
    if names == ["--piston-tier"]:
        names = list(run_specs.piston_tier_specs())
    elif names == ["--all-supported"]:
        names = list(run_specs.supported_specs())
    game = Game()
    tally = {"agree": 0, "disagree": 0, "unsupported": 0, "no trace": 0, "frames equal": 0, "frames differ": 0, "stale": 0}
    try:
        for name in names:
            path = library.path_of(name)
            s = fileformat.load(path)
            plot = plot_for(path) or MAIN
            for t in s.tests:
                rig = GameRig(game, plot.origin, plot.size, plot.name)
                real_trace, real_time = run_specs.server_trace(name, t["name"])
                dense = bool(real_trace) and not real_trace.get("sparse")
                try:
                    spec_module._run(rig, s, t, trace=dense)
                    ok, why = True, ""
                except Unsupported as e:
                    print(f"UNSUPPORTED {name}::{t['name']}: {e}")
                    tally["unsupported"] += 1
                    continue
                except AssertionError as e:
                    ok, why = False, str(e).splitlines()[0][:160]
                real = None if real_trace is None else not real_trace.get("failures")
                frames = ""
                if real_trace is not None:
                    mine = json.loads((spec_module.TRACE_DIR / name / f"{t['name']}.json").read_text())
                    if real_time < run_specs.spec_time(path):
                        tally["stale"] += 1
                        frames = "server trace older than the spec"
                    elif (d := run_specs.frame_diff(mine, real_trace)) is None:
                        tally["frames equal"] += 1
                        frames = "frames equal" + (" (dense)" if dense else " (sparse)")
                    else:
                        tally["frames differ"] += 1
                        frames = "FRAMES DIFFER " + d
                verdict = "no trace" if real is None else ("agree" if real == ok else "DISAGREE")
                tally["no trace" if real is None else ("agree" if real == ok else "disagree")] += 1
                print(f"{verdict:9} game={'pass' if ok else 'fail'} server={real} {name}::{t['name']} {why} [{frames}]", flush=True)
    finally:
        game.close()
    print(tally)
    return 1 if tally["disagree"] or tally["frames differ"] else 0


# ---- timing cases: what a test does to the world, recorded from redsim's run of it ---------------

class _Recording:
    """A redsim.Sim that writes each world-changing call as the absolute command the harness sends."""

    def __init__(self, log):
        self.sim, self.log, self.live = _REDSIM.Sim(), log, False

    def __getattr__(self, name):
        return getattr(self.sim, name)

    def setblock(self, p, block, strict=False):
        if self.live:
            self.log.append(("cmd", f"setblock {p[0]} {p[1]} {p[2]} {block}" + (" strict" if strict else "")))
        return self.sim.setblock(p, block, strict)

    def setblock_nbt(self, *a, **k):
        raise Unsupported("block-entity NBT is not recorded")

    def clone(self, start, end, dest, masked=False, mode="normal", strict=False):
        if self.live:
            self.log.append(("cmd", "clone " + " ".join(f"{p[0]} {p[1]} {p[2]}" for p in (start, end, dest))
                             + (" masked " if masked else " replace ") + mode + (" strict" if strict else "")))
        return self.sim.clone(start, end, dest, masked, mode, strict)

    def tick(self, n):
        if not self.live:
            self.live = True  # the floor and FLUSH_TICKS are over: from here on is the candidate
        else:
            self.log.append(("tick", n))
        return self.sim.tick(n)


def record(name: str, test_name: str) -> str:
    path = library.path_of(name)
    s = fileformat.load(path)
    plot = plot_for(path) or MAIN
    test = next(t for t in s.tests if t["name"] == test_name)
    log = []
    real_sim = simrig.redsim.Sim

    def make():
        return _Recording(log)

    make.supported = real_sim.supported
    shim = types.SimpleNamespace(Sim=make)
    simrig.redsim, saved = shim, simrig.redsim
    try:
        rig = SimRig(plot.origin, plot.size, plot.name)
        spec_module._run(rig, s, test, trace=False, write_trace=False)
    finally:
        simrig.redsim = saved
    lo, hi = s.build.bounds()
    o = plot.origin
    box = [o[i] + lo[i] - 2 for i in range(3)] + [o[i] + hi[i] + 2 for i in range(3)]
    clear = [o[i] + lo[i] - 4 for i in range(3)] + [o[i] + hi[i] + 4 for i in range(3)]
    clear[1] = max(clear[1], o[1])  # the plot floor is y < origin: never cleared, as Rig.clear
    box[1] = max(box[1], o[1] - 1)
    out = [f"# {name}::{test_name}", "box " + " ".join(map(str, box)), "clear " + " ".join(map(str, clear)),
           f"flush {FLUSH_TICKS}"]
    t, placing = 0, True
    for kind, v in log:
        if kind == "tick":
            t += v
            placing = False
        elif placing:
            if len(out) == 4:
                out.append("place")
            out.append("> " + v)
        else:
            out.append(f"at {t} {v}")
    out.append(f"ticks {t}")
    return "\n".join(out) + "\n"


def frames(case_path: str, out_path: str) -> None:
    """redsim's frames of a case (floor as SimRig lays it, then the case), as GameBench writes them."""
    import redsim
    lines = Path(case_path).read_text().splitlines()
    box = clear = None
    place, at, ticks = [], {}, 0
    for ln in lines:
        w = ln.split(" ", 1)
        if w[0] == "box":
            box = list(map(int, w[1].split()))
        elif w[0] == "clear":
            clear = list(map(int, w[1].split()))
        elif w[0] == ">":
            place.append(w[1])
        elif w[0] == "at":
            k, c = w[1].split(" ", 1)
            at.setdefault(int(k), []).append(c)
        elif w[0] == "ticks":
            ticks = int(w[1])
    sim = redsim.Sim()
    for x in range(clear[0] - 2, clear[3] + 3):
        for z in range(clear[2] - 2, clear[5] + 3):
            for y in range(simrig.FLOOR_Y - 1, simrig.FLOOR_Y + 1):
                sim.setblock((x, y, z), simrig.FLOOR, True)

    def do(c):
        t = c.split()
        if t[0] == "setblock":
            sim.setblock(tuple(map(int, t[1:4])), t[4], len(t) > 5)
        else:
            p = [tuple(map(int, t[i:i + 3])) for i in (1, 4, 7)]
            sim.clone(*p, t[10] == "masked", t[11], "strict" in t[12:])

    for c in place:
        do(c)
    lo, hi = tuple(box[:3]), tuple(box[3:])
    rows = [sim.region(lo, hi)]
    for k in range(1, ticks + 1):
        for c in at.get(k - 1, []):
            do(c)
        sim.tick(1)
        rows.append(sim.region(lo, hi))
    Path(out_path).write_text("".join(",".join(map(str, r)) + "\n" for r in rows))


if __name__ == "__main__":
    op = sys.argv[1]
    if op == "exact":
        sys.exit(exact(sys.argv[2:]))
    if op == "case":
        Path(sys.argv[4]).write_text(record(sys.argv[2], sys.argv[3]))
    elif op == "frames":
        frames(sys.argv[2], sys.argv[3])
