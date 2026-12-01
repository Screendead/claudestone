"""SimRig: the surface of redstone.harness.Rig that redstone.spec.run uses, on the simulator.

Like Rig it builds at an absolute origin (default: the main plot's), on the world's floor
(sandstone up to y=55 under the plot), after a clear and FLUSH_TICKS ticks, with the build's
own commands (Build.to_commands, so the spec's update pass). Inputs are redstone blocks set by
`setblock` between ticks; snapshots read the same block predicates as Rig's probe functions.
What the simulator does not port (levers, buttons, comparators' NBT, entities, data packs) raises
Unsupported instead of guessing.

Build the extension first: cargo build --release --features python, then
cp target/release/libredsim.dylib py/redsim.so
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import redsim  # noqa: E402
from redstone.build import Build  # noqa: E402
from redstone.harness import FLUSH_TICKS, _checks, parse_state, signal  # noqa: E402
from redstone.plots import MAIN  # noqa: E402


class Unsupported(Exception):
    pass


FLOOR = "sandstone"  # the world's top layer (server.properties generator-settings), y <= 55
FLOOR_Y = 55


class SimRig:
    server = None  # not on a server: spec.run reports to no watch director
    owner = None

    def __init__(self, origin=MAIN.origin, size=MAIN.size, plot=MAIN.name):
        self.origin, self.size, self.plot = tuple(origin), tuple(size), plot
        self.heading, self.levels, self.pending = [], {}, []
        self.loaded = Build({})
        self.sim = redsim.Sim()

    def abs(self, pos) -> str:
        return " ".join(str(o + p) for o, p in zip(self.origin, pos))

    def _at(self, pos):
        return tuple(o + p for o, p in zip(self.origin, pos))

    def load(self, build, probe=None, drivers=frozenset(), update="all", functions=None, tags=None):
        if functions or tags:
            raise Unsupported("data-pack functions (door probes) are not modelled")
        if build.entities:
            raise Unsupported("entities are not modelled")
        bad = sorted({parse_state(s)[0] for s in build.blocks.values() if not redsim.Sim.supported(s)})
        if bad:
            raise Unsupported("blocks not ported: " + ", ".join(bad))
        (lo, hi) = build.bounds()
        for a, b, s in zip(lo, hi, self.size):
            if a < 0 or b >= s:
                raise ValueError(f"build bounds {lo}..{hi} exceed rig size {self.size}")
        self.sim = redsim.Sim()
        ox, oy, oz = self.origin
        for x in range(lo[0] - 3, hi[0] + 4):
            for z in range(lo[2] - 3, hi[2] + 4):
                for y in range(min(FLOOR_Y, oy - 1) - 1, FLOOR_Y + 1):
                    self.sim.setblock((ox + x, y, oz + z), FLOOR, True)
        self.sim.tick(FLUSH_TICKS)  # Rig.clear waits FLUSH_TICKS after clearing
        design = {p: b for p, b in build.blocks.items() if p not in drivers}
        self.loaded = Build(design, list(build.entities))
        self.build = Build(dict(design))
        self.probed = [p for p in sorted(self.build.blocks) if signal(self.build.blocks[p]) and (probe is None or p in probe)]
        for c in build.to_commands(update):
            self._local(c)

    def _local(self, command: str) -> tuple[bool, str]:
        """A command with `~` at the build origin."""
        t = command.split()
        if t[0] == "execute":
            t = t[1:]

        def rel(i):
            if not all(v.startswith("~") for v in t[i:i + 3]):
                raise Unsupported(f"absolute coordinates: {command}")
            return tuple(o + int(v[1:] or 0) for o, v in zip(self.origin, t[i:i + 3]))

        if t[0] == "setblock":
            if "{" in t[4] or not redsim.Sim.supported(t[4]):
                raise Unsupported(f"block not ported: {t[4]}")
            ok = self.sim.setblock(rel(1), t[4], len(t) > 5 and t[5] == "strict")
            return ok, "Changed the block" if ok else "Could not set the block"
        if t[0] == "clone":
            words = t[10:]
            masked = bool(words) and words[0] == "masked"
            if words and words[0] in ("replace", "masked"):
                words = words[1:]
            mode = words[0] if words and words[0] in ("force", "move", "normal") else "normal"
            strict = "strict" in words
            if words and words[0] == "filtered":
                raise Unsupported(f"command not modelled: {command}")
            n = self.sim.clone(rel(1), rel(4), rel(7), masked, mode, strict)
            return (n is not None), f"Successfully cloned {n} block(s)" if n else "No blocks were cloned"
        if t[:2] == ["data", "get"] and t[2] == "block" and t[6:] == ["progress"]:
            x, y, z = rel(3)
            v = self.sim.piston_progress((x, y, z))
            if v is None:
                return False, "The target block is not a block entity"
            return True, f"{x}, {y}, {z} has the following block data: {v!r}f"
        if t[0] in ("if", "unless"):
            # A chain of `if|unless block <x y z> <predicate>` clauses, optionally then `run ...`.
            i = 0
            while i < len(t) and t[i] in ("if", "unless"):
                if t[i + 1] != "block":
                    raise Unsupported(f"command not modelled: {command}")
                if self.sim.matches(rel(i + 2), t[i + 5]) != (t[i] == "if"):
                    return False, "Test failed"
                i += 6
            if i == len(t):
                return True, "Test passed"
            if t[i] == "run":
                return self._local(" ".join(t[i + 1:]))
        raise Unsupported(f"command not modelled: {command}")

    def step(self, n: int = 1) -> None:
        if self.pending:
            raise Unsupported("button release is not modelled")
        self.sim.tick(n)

    def _value(self, pos) -> int:
        state = self.build.blocks[pos]
        block = parse_state(state)[0]
        for predicate, value in reversed(_checks(*signal(state))):
            if self.sim.matches(self._at(pos), f"{block}[{predicate}]"):
                return value  # the probe's last matching write wins; the checks are exclusive
        return 0

    def snapshot(self) -> dict:
        self.levels = {}
        return {p: self._value(p) for p in self.probed}

    def level(self, pos) -> int:
        state = self.build.blocks.get(pos, "")
        sig = signal(state) if state else None
        if not sig or sig[1] != "analog":
            raise Unsupported(f"level of {state or 'air'} is not modelled")
        return self._value(pos)

    def drive(self, pos, on: bool) -> None:
        if any(p < 0 or p >= s for p, s in zip(pos, self.size)):
            raise ValueError(f"driver {pos} outside rig")
        if pos in self.build.blocks:
            raise ValueError(f"driver {pos} overlaps the build")
        self.sim.setblock(self._at(pos), "redstone_block" if on else "air", False)

    def use(self, pos) -> None:
        raise Unsupported("levers and buttons are not ported")

    def run(self, command: str) -> str:
        m = re.match(r"execute positioned (-?\d+) (-?\d+) (-?\d+) (.*)$", command)
        if m and tuple(map(int, m.groups()[:3])) == self.origin:
            return self._local(m.group(4))[1]
        if command.startswith("title") or command.startswith("data merge entity"):
            return ""
        raise Unsupported(f"command not modelled: {command}")

    def command(self, command: str) -> tuple[bool, str]:
        return self._local(command)

    @property
    def display(self):
        """Where spec.run sends a plot's status-sign text: nowhere."""
        return self

    def cmd(self, command: str) -> str:
        if command.startswith("data merge entity") or command.startswith("title"):
            return ""
        raise Unsupported(f"command not modelled: {command}")
