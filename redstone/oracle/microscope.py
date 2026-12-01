"""The microscope: a read-only Java agent (tools/microscope/) in a Docker satellite's server.
It looks at what commands cannot show, and is never the judge: a difference found with it is
run again on a server without it.

    python -m redstone.oracle.microscope build          # server/microscope/microscope.jar
    python -m redstone.oracle.microscope start dsatN    # a fresh container whose server loads the agent

While /srv/microscope/on exists in the container the agent appends a line a tick to
/srv/microscope/ticks.jsonl: {"g": game time, "block_ticks": [{i, x, y, z, t, p, o}]}, the
block ticks pending when the tick ended in the order they will run (t: ticks until due, p:
priority, o: sub-tick order).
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
    """Whether satellite `name`'s server hooked the level tick."""
    from .. import docker_sats

    return b"[microscope] hooked" in docker_sats.docker("logs", name, merge=True, check=False).stdout


# ---- in the container -----------------------------------------------------------------------

def arm(on: bool) -> None:
    if not DIR.is_dir():
        raise RuntimeError("this server runs without the agent: start it with redstone.oracle.microscope")
    (DIR / "on").touch() if on else (DIR / "on").unlink(missing_ok=True)


def pending(gametime: int, chunks: list[tuple[int, int]]) -> list[dict]:
    """The agent's block ticks at the end of the tick that made the game time `gametime`, as a
    region file lists them: {i, p, t, x, y, z}, chunk by chunk, each chunk's in sub-tick order."""
    lines = (DIR / "ticks.jsonl").read_text().splitlines()
    found = next((entry for entry in map(json.loads, reversed(lines)) if entry["g"] == gametime), None)
    if found is None:
        raise RuntimeError(f"the agent wrote nothing for game time {gametime}")
    return [{k: v for k, v in tick.items() if k != "o"} for chunk in chunks
            for tick in sorted((t for t in found["block_ticks"] if (t["x"] >> 4, t["z"] >> 4) == chunk), key=lambda t: t["o"])]


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        print(build())
    elif len(sys.argv) == 3 and sys.argv[1] == "start":
        print(start(sys.argv[2]))
    else:
        sys.exit(__doc__)
