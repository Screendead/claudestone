"""The real 26.3 server in one JVM (Game.java) over a pipe, and GameRig: harness.Rig on it.

GameRig is Rig itself, unchanged, with the in-memory game in place of RCON: every command the
harness sends runs as RCON runs it, `tick step` and `tick sprint` run to their end before the
next command, and the data pack (build, probe, door functions) is written into the game's own
world folder and reloaded. So everything a satellite runs (door_cycle included) runs here.

    from game import GameRig
    rig = GameRig(origin, size, plot)      # one shared JVM per process, booted on first use
"""

import atexit
import contextlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

from redstone.harness import Rig  # noqa: E402
from redstone.servers import Server  # noqa: E402

SERVER = Path(os.environ.get("SERVER", REPO / "server"))
LEVEL = "world"
# The satellites' saved world differs from a new one in these (read from a dsat with world_state).
WORLD = ["gamerule advance_time false", "gamerule advance_weather false", "gamerule spawn_mobs false", "weather clear",
         "time set 3"]
RULES = ["advance_time", "advance_weather", "block_drops", "random_tick_speed", "tnt_explodes", "spawn_mobs",
         "spawn_monsters", "spawn_patrols", "spawn_phantoms", "spawn_wandering_traders", "spawn_wardens", "mob_griefing",
         "water_source_conversion", "lava_source_conversion", "max_command_sequence_length", "max_block_modifications",
         "max_minecart_speed", "projectiles_can_break_blocks", "spread_vines", "command_blocks_work", "fire_spread_radius_around_player",
         "max_entity_cramming", "entity_drops", "tnt_explosion_drop_decay", "block_explosion_drop_decay", "max_snow_accumulation_height"]


def world_state(cmd) -> dict:
    """What a world's gamerules, clock and weather are, read with `cmd` (an RCON-like call)."""
    out = {rule: cmd(f"gamerule {rule}") for rule in RULES}
    out["day"] = cmd("time query day")
    return out


class GameError(RuntimeError):
    pass


class Game:
    """Game.java's line protocol over a pipe."""

    def __init__(self, universe: str | None = None, quiet: bool = True):
        self.universe = Path(universe or tempfile.mkdtemp(prefix="game-"))
        self.p = subprocess.Popen([str(HERE / "run.sh"), "serve", str(self.universe), str(SERVER / "server.properties")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL if quiet else None, text=True, bufsize=1,
                                  env=os.environ | {"SERVER": str(SERVER)})
        line = self.p.stdout.readline().strip()
        if line != "ready":
            raise GameError(f"the game did not start: {line!r}")
        for c in WORLD:
            self.cmd(c)

    def ask(self, line: str) -> str:
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()
        reply = self.p.stdout.readline().rstrip("\n")
        if reply.startswith("!\t"):
            raise GameError(reply[2:].replace("\x01", "\n"))
        if not reply and self.p.poll() is not None:
            raise GameError(f"the game exited ({self.p.returncode})")
        return reply

    def cmd(self, command: str) -> str:
        return self.command(command)[1]

    def command(self, command: str) -> tuple[bool, str]:
        ok, _, said = self.ask("c " + command).partition("\t")
        return ok == "1", said.replace("\x01", "\n")

    def turns(self, n: int) -> int:
        return int(self.ask(f"i {n}"))

    def forceload(self, x0: int, z0: int, x1: int, z1: int) -> None:
        self.ask(f"f {x0} {z0} {x1} {z1}")

    def case(self, job: dict) -> dict:
        return json.loads(self.ask("x " + json.dumps(job, separators=(",", ":"))))

    def probe(self, args: list[str]) -> list[str]:
        self.p.stdin.write("p " + " ".join(args) + "\n")
        self.p.stdin.flush()
        lines = []
        while (line := self.p.stdout.readline().rstrip("\n")) != "done":
            if line.startswith("!\t") or (not line and self.p.poll() is not None):
                raise GameError(line[2:].replace("\x01", "\n"))
            lines.append(line)
        return lines

    def close(self) -> None:
        if self.p.poll() is None:
            try:
                self.ask("q")
            except (GameError, BrokenPipeError):
                pass
            self.p.wait(timeout=30)


class GameRcon:
    """An Rcon for Rig: the same replies, from the game in this process's JVM."""

    def __init__(self, game: Game):
        self.game = game

    def cmd(self, command: str) -> str:
        out = self.game.cmd(command)
        if command.startswith("execute if loaded") and not out.startswith("Test passed"):
            # wait_loaded polls while the real server keeps running; here time passes only on request.
            self.game.turns(5)
        return out

    def sequence(self):
        return contextlib.nullcontext()


_GAME: Game | None = None


def shared() -> Game:
    """This process's game, booted on first use and closed at exit."""
    global _GAME
    if _GAME is None or _GAME.p.poll() is not None:
        _GAME = Game()
        atexit.register(_GAME.close)
    return _GAME


class GameRig(Rig):
    """harness.Rig on the in-memory game: what spec.run drives on a satellite, run here."""

    def __init__(self, origin, size, plot: str = "main", game: Game | None = None):
        self.game = game or shared()
        server = Server("game", self.game.universe, 0, 0, "1G")
        level = self.game.universe / LEVEL
        level.mkdir(parents=True, exist_ok=True)
        props = self.game.universe / "server.properties"
        if not props.exists():
            props.write_text(f"level-name={LEVEL}\n")
        super().__init__(GameRcon(self.game), tuple(origin), tuple(size), plot, server=server)
        self.offline = True  # no watch director, showroom or status signs: nobody watches this world


def plot_rig(spec_path, plot_name: str | None = None) -> GameRig:
    from redstone.plots import MAIN, PLOTS, plot_for
    plot = PLOTS[plot_name] if plot_name else (plot_for(spec_path) or MAIN)
    return GameRig(plot.origin, plot.size, plot.name)
