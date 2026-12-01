"""Sends a job to a Docker satellite and returns its report. The job runs in the container,
next to the server (driver.execute), as redstone.remote runs a spec test; this side holds
the satellite's rig.lock and its RCON port's turn meanwhile.

A job {"offline": {"case", "verdict", "budget"}, "subject"} asks no server: it is the
subject-only first cut of a shrink (shrink.offline), run there to keep the work off the laptop.

In the container `serve` prints {"alive": 1} every few seconds and at the end
{"done": base64 of the zlib-compressed JSON report} or {"error": traceback}.
"""

import base64
import fcntl
import importlib
import io
import json
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import zlib
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
CONTAINER_DIR = Path("/srv")
CONTAINER_LOCK = Path("/tmp/redstone-harness.lock")  # redstone.remote's: one test at a time in a container
HEARTBEAT = 5
# Files a subject module needs in the container besides the redstone package.
SUBJECT_FILES = {"scripts.door2.subject": ["scripts/__init__.py", "scripts/door2/__init__.py", "scripts/door2/sim.py",
                                           "scripts/door2/subject.py"],
                 "redstone.oracle.redsim": ["redsim/target/x86_64-unknown-linux-musl/release/redsim-case"]}
BOOT = "exec(__import__('base64').b64decode(__import__('sys').stdin.readline()))"
PROGRAM = """\
import base64, io, json, shutil, sys, tarfile, tempfile, zlib
d = tempfile.mkdtemp(prefix="oracle-")
try:
    tarfile.open(fileobj=io.BytesIO(base64.b64decode(sys.stdin.readline())), mode="r:gz").extractall(d, filter="data")
    sys.path.insert(0, d)
    from redstone.oracle.client import serve
    serve(json.loads(zlib.decompress(base64.b64decode(sys.stdin.readline()))))
finally:
    shutil.rmtree(d, ignore_errors=True)
"""


# ---- in the container -----------------------------------------------------------------------

def serve(job: dict, out=None) -> None:
    from .. import rcon as rcon_module
    from . import driver

    out = out or sys.stdout
    sys.stdout = sys.stderr
    lock = threading.Lock()

    def send(obj) -> None:
        with lock:
            out.write(json.dumps(obj) + "\n")
            out.flush()

    done = threading.Event()

    def beat():
        while not done.wait(HEARTBEAT):
            send({"alive": 1})

    beating = threading.Thread(target=beat, daemon=True)
    beating.start()
    rcon_module.PROPERTIES = CONTAINER_DIR / "server.properties"
    try:
        if "offline" in job:
            from . import shrink
            asked = job["offline"]
            small = shrink.offline(asked["case"], asked["verdict"], importlib.import_module(job["subject"]), asked["budget"])
            done.set()
            return send({"done": base64.b64encode(zlib.compress(json.dumps({"case": small}).encode())).decode()})
        with open(CONTAINER_LOCK, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            rcon = rcon_module.Rcon(port=25575, timeout=600)
            try:
                report = driver.execute(job, rcon, CONTAINER_DIR)
            finally:
                rcon.close()
        message = {"done": base64.b64encode(zlib.compress(json.dumps(report).encode())).decode()}
    except BaseException:
        message = {"error": traceback.format_exc()}
    done.set()
    send(message)


# ---- on the laptop --------------------------------------------------------------------------

@cache
def bundle(subject: str | None) -> bytes:
    """The redstone package and a subject's files, gzipped and base64-encoded, as one line."""
    files = [*sorted((REPO / "redstone").glob("*.py")), REPO / "redstone" / "blocks.json",
             *sorted((REPO / "redstone" / "oracle").glob("*.py")),
             *(REPO / f for f in SUBJECT_FILES.get(subject, []))]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for f in files:
            tar.add(f, arcname=str(f.relative_to(REPO)))
    return base64.b64encode(buf.getvalue()) + b"\n"


class JobFailed(RuntimeError):
    pass


def run(name: str, job: dict, timeout: float = 1800) -> dict:
    """Run a job on Docker satellite `name` (started if it is down) and return its report."""
    from .. import docker_sats, servers
    from ..rcon import port_turn

    sat = docker_sats.BY_NAME[name]
    sat.dir.mkdir(parents=True, exist_ok=True)
    with open(sat.lock, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if name not in docker_sats.running():
            sat.start()
        stdin = (base64.b64encode(PROGRAM.encode()) + b"\n" + bundle(job.get("subject"))
                 + base64.b64encode(zlib.compress(json.dumps(job).encode())) + b"\n")
        with port_turn(sat.rcon_port):
            # The desktop's shell is cmd.exe: nothing on this line needs quoting.
            p = subprocess.Popen(["ssh", "-o", "ConnectTimeout=10", docker_sats.HOST, "docker", "exec", "-i", name,
                                  "python3", "-c", BOOT], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            threading.Thread(target=lambda: (p.stdin.write(stdin), p.stdin.close()), daemon=True).start()
            err: list[bytes] = []
            threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True).start()
            timer = threading.Timer(timeout, p.kill)
            timer.start()
            message = None
            try:
                for line in p.stdout:
                    if line.startswith(b"{") and b'"alive"' not in line[:12]:
                        message = json.loads(line)
                    servers.os.utime(sat.lock)  # the reaper reads an old lock as an idle satellite
                p.wait()
            finally:
                timer.cancel()
                if p.poll() is None:
                    p.kill()
    if message and "done" in message:
        return json.loads(zlib.decompress(base64.b64decode(message["done"])))
    time.sleep(0.1)
    detail = message["error"] if message else b"".join(err).decode(errors="replace")[-3000:]
    raise JobFailed(f"{name}: {detail}")


def fan(jobs: dict[str, dict], timeout: float = 1800) -> dict[str, dict]:
    """Run one job per satellite at once: {satellite: report}."""
    with ThreadPoolExecutor(len(jobs)) as pool:
        futures = {name: pool.submit(run, name, job, timeout) for name, job in jobs.items()}
        return {name: f.result() for name, f in futures.items()}
