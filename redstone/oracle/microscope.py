"""The microscope: a read-only Java agent (tools/microscope/) in a Docker satellite's server.
It looks at what commands cannot show, and is never the judge: a difference found with it is
run again on a server without it.

    python -m redstone.oracle.microscope build          # server/microscope/microscope.jar
    python -m redstone.oracle.microscope start dsatN    # a fresh container whose server loads the agent

While /srv/microscope/on exists in the container the agent appends a line a tick to
/srv/microscope/ticks.jsonl: {"g": game time, "block_ticks": [{i, x, y, z, t, p, o}]}, the
block ticks pending when the tick ended in the order they will run (t: ticks until due, p:
priority, o: sub-tick order).

While /srv/microscope/log exists it appends to /srv/microscope/events.log what the overworld
does, in the order it does it, a line each:

    S x y z block                       a scheduled tick runs
    P x y z block delay priority order  a tick is scheduled
    Q x y z block a b                   a block event is queued
    E x y z block a b                   a block event runs
    N x y z block changed               the block at x y z is told a neighbour, of block `changed`, changed
    U x y z direction nx ny nz block    the block at x y z is told its neighbour at nx ny nz is now `block`
    L                                   a level tick that will run begins: what precedes it in its
                                        server tick, a function or a command did
    T time                              a server tick ended at this game time
"""

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ..servers import ROOT

REPO = Path(__file__).resolve().parent.parent.parent
SOURCE = REPO / "tools" / "microscope" / "src"
JAR = ROOT / "microscope" / "microscope.jar"
REMOTE_JAR = "/srv/microscope.jar"
DIR = Path("/srv/microscope")  # in the container; there only if the server loaded the agent
# The image has a Java 25 runtime and no compiler.
RELEASE = "25"
JDK = Path(os.environ.get("JAVA_HOME") or "/opt/homebrew/opt/openjdk")


def build() -> Path:
    """Compile the agent against the server's own jar and libraries, which stay where they are."""
    version = next((ROOT / "versions").iterdir())
    classpath = [*version.glob("*.jar"), *sorted((ROOT / "libraries").rglob("*.jar"))]
    JAR.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        manifest = Path(tmp) / "manifest"
        manifest.write_text("Premain-Class: microscope.Agent\n")
        subprocess.run([JDK / "bin" / "javac", "--release", RELEASE, "-Xlint:-options", "-cp", ":".join(map(str, classpath)),
                        "-d", f"{tmp}/classes", *sorted(SOURCE.rglob("*.java"))], check=True)
        subprocess.run([JDK / "bin" / "jar", "--create", "--file", JAR, "--manifest", manifest, "-C", f"{tmp}/classes", "."], check=True)
    return JAR


def start(name: str, timeout: float = 120) -> str:
    """Replace satellite `name`'s container with one whose server loads the agent."""
    from .. import docker_sats
    from ..rcon import read_password

    sat = docker_sats.BY_NAME[name]
    sat.dir.mkdir(parents=True, exist_ok=True)
    with open(sat.lock, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        began = time.time()
        sat.stop()
        docker_sats.docker("create", "--name", name, "-e", "RCON_PASSWORD", "-e", f"MEMORY={sat.memory}",
                           "-e", f"JAVA_OPTS=-javaagent:{REMOTE_JAR}={DIR}", "-p", f"127.0.0.1:{sat.rcon_port}:25575",
                           docker_sats.IMAGE, env={**os.environ, "RCON_PASSWORD": read_password()}, retry=False, timeout=60)
        docker_sats.docker("cp", str(JAR), f"{name}:{REMOTE_JAR}", timeout=60)
        docker_sats.docker("start", name, timeout=60)
        sat.forward()
        while not docker_sats.rcon_ready(sat.rcon_port, timeout=2):
            if time.time() > began + timeout:
                raise TimeoutError(f"{name} with the agent did not answer RCON in {timeout:.0f}s")
            time.sleep(0.3)
        os.utime(sat.lock)
        return f"{name}: started with the agent in {time.time() - began:.1f}s"


def loaded(name: str) -> bool:
    """Whether satellite `name`'s server took the agent's hooks, in all three classes."""
    from .. import docker_sats

    return docker_sats.docker("logs", name, merge=True, check=False).stdout.count(b"[microscope] hooked") == 3


# ---- in the container -----------------------------------------------------------------------

def arm(ticks: bool, events: bool = False) -> None:
    """Start or stop the agent's two lists. A list starts empty, and is there to read once this returns."""
    if not DIR.is_dir():
        raise RuntimeError("this server runs without the agent: start it with redstone.oracle.microscope")
    for wanted, flag, out in ((ticks, "on", "ticks.jsonl"), (events, "log", "events.log")):
        if not wanted:
            (DIR / flag).unlink(missing_ok=True)
            continue
        (DIR / out).unlink(missing_ok=True)
        (DIR / flag).touch()
        # The agent looks at the end of each server tick, frozen or not.
        deadline = time.time() + 5
        while not (DIR / out).exists():
            if time.time() > deadline:
                raise RuntimeError(f"the agent did not start {out}")
            time.sleep(0.001)


def listed() -> dict[int, list[dict]]:
    """The agent's pending block ticks by game time, each list in the order the ticks will run."""
    return {entry["g"]: entry["block_ticks"] for entry in map(json.loads, (DIR / "ticks.jsonl").read_text().splitlines())}


def pending(gametime: int, chunks: list[tuple[int, int]]) -> list[dict]:
    """The agent's block ticks at the end of the tick that made the game time `gametime`, as a
    region file lists them: {i, p, t, x, y, z}, chunk by chunk, each chunk's in sub-tick order."""
    found = listed().get(gametime)
    if found is None:
        raise RuntimeError(f"the agent wrote nothing for game time {gametime}")
    return [{k: v for k, v in tick.items() if k != "o"} for chunk in chunks
            for tick in sorted((t for t in found if (t["x"] >> 4, t["z"] >> 4) == chunk), key=lambda t: t["o"])]


def events(start: int) -> dict[int, list[str]]:
    """The agent's event lines by level tick, for a run armed at game time `start`: -1 holds
    what happened before the first tick (the placement), k what happened between frame k and
    frame k + 1: tick k's inputs and level tick k, then its `T` line, then whatever commands
    did before the next tick, each server tick of them closed by a `T` line of its own."""
    out: dict[int, list[str]] = {}
    held: list[str] = []
    for line in (DIR / "events.log").read_text().splitlines():
        held.append(line)
        if line.startswith("T "):
            out.setdefault(int(line[2:]) - start - 1, []).extend(held)
            held = []
    return out


def run_order(start: int, ticks: int, due: dict[int, list[dict]], seen: dict[int, list[str]]) -> dict:
    """The agent's two lists against each other: the scheduled ticks level tick k ran, in the
    order it ran them, must be the ticks listed as one tick from due when the tick before
    ended, with those scheduled a tick ahead or less since (by the placement, a command or an
    input, before the level tick began), in order of priority and then of scheduling. A tick
    before which one was overdue is left out of the count."""
    checked = skipped = wrong = ran = 0
    for k in range(ticks + 1):
        lines, before, listing = seen.get(k, []), seen.get(k - 1, []), due.get(start + k)
        if listing is None or any(t["t"] < 1 for t in listing):
            skipped += 1
            continue
        since = before[next((n for n, line in enumerate(before) if line[0] == "T"), len(before)):]
        since += lines[:next((n for n, line in enumerate(lines) if line[0] == "L"), 0)]
        late = [line.split() for line in since if line[0] == "P"]
        expected = sorted([(t["p"], t["o"], [str(t["x"]), str(t["y"]), str(t["z"]), t["i"]]) for t in listing if t["t"] == 1]
                          + [(int(f[6]), int(f[7]), f[1:5]) for f in late if int(f[5]) <= 1])
        runs = [line.split()[1:5] for line in lines if line[0] == "S"]
        checked += 1
        ran += len(runs)
        wrong += runs != [tick for _, _, tick in expected]
    return {"ticks_checked": checked, "ticks_skipped": skipped, "ticks_out_of_order": wrong, "scheduled_ticks_run": ran,
            "events": sum(line[0] not in "LT" for lines in seen.values() for line in lines)}


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        print(build())
    elif len(sys.argv) == 3 and sys.argv[1] == "start":
        print(start(sys.argv[2]))
    else:
        sys.exit(__doc__)
