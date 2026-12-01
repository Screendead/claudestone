"""The Rust simulator (redsim/) as a subject of the differential harness (diff.py).

Every property of every cell is compared, with a moving piston's moved state, progress,
direction and source, and a comparator's output. The simulator runs as one child process,
redsim's `redsim-case` (a case as a line of JSON in, its trace as a line out), which a
Docker satellite gets as a static Linux binary in the job's bundle:

    cd redsim && cargo build --release --bin redsim-case --target x86_64-unknown-linux-musl

A block the simulator does not port, a read it refuses (`unimplemented!`) and a hash bin that
would become a tree make a case Unsupported; any other panic, or no answer in TIMEOUT
seconds, is a Crashed case, which is a difference with a signature of its own.
"""

import hashlib
import json
import os
import select
import subprocess
import sys
from functools import cache
from pathlib import Path

from . import pack, states
from .diff import Crashed, Unsupported

AIR = ("air", ())
TIMEOUT = 60
ROOT = Path(__file__).resolve().parents[2] / "redsim" / "target"
LINUX = ROOT / "x86_64-unknown-linux-musl" / "release" / "redsim-case"
REFUSALS = ("not implemented", "would treeify")
_child: subprocess.Popen | None = None


def binary() -> Path:
    if given := os.environ.get("REDSIM_CASE"):
        return Path(given)
    return LINUX if sys.platform == "linux" else ROOT / "release" / "redsim-case"


def version() -> str:
    """Which simulator the satellites run: a digest of the Linux binary."""
    return hashlib.sha256(LINUX.read_bytes()).hexdigest()[:12]


def _stop() -> None:
    global _child
    if _child is not None:
        _child.kill()
        _child.wait()
        _child = None


def ask(case: dict, timeout: float = TIMEOUT) -> dict:
    """The simulator's reply to a case: {"first", "changes"}, {"unsupported"} or {"panic"}."""
    global _child
    if _child is None or _child.poll() is not None:
        path = binary()
        path.chmod(0o755)
        _child = subprocess.Popen([str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    sent = {"origin": case["origin"], "box": case["box"], "ticks": case["ticks"], "inputs": case["inputs"],
            "commands": pack.build_of(case).to_commands(case.get("place", "strict")), "journal": bool(case.get("journal"))}
    lo, hi = case["box"]
    # A large box over thousands of ticks (a door slice) takes the simulator seconds.
    timeout += (hi[0] - lo[0] + 1) * (hi[1] - lo[1] + 1) * (hi[2] - lo[2] + 1) * case["ticks"] / 1e6
    try:
        _child.stdin.write(json.dumps(sent, separators=(",", ":")).encode() + b"\n")
        reply = b""
        while not reply.endswith(b"\n"):
            if not select.select([_child.stdout], [], [], timeout)[0]:
                _stop()
                raise Crashed("no answer")
            piece = os.read(_child.stdout.fileno(), 1 << 20)
            if not piece:
                _stop()
                raise Crashed("the simulator exited")
            reply += piece
    except BrokenPipeError:
        _stop()
        raise Crashed("the simulator exited") from None
    return json.loads(reply)


@cache
def view(state: str, be: str | None) -> tuple:
    name, props = states.split(state)
    if be is not None and name == "moving_piston":
        moved, progress, extending, source, facing = be.split(";")
        props |= {"be_moved": moved, "be_progress": progress, "be_extending": extending, "be_source": source,
                  "be_facing": facing}
    elif be is not None:
        props["be"] = be
    return (name, tuple(sorted(props.items())))


def _value(v) -> tuple:
    return view(v, None) if isinstance(v, str) else view(*v)


def run(case: dict) -> list[dict]:
    reply = ask(case)
    if "unsupported" in reply:
        raise Unsupported(reply["unsupported"])
    if "panic" in reply:
        if any(r in reply["panic"] for r in REFUSALS):
            raise Unsupported(reply["panic"])
        raise Crashed(reply["panic"])
    ox, oy, oz = case["origin"]
    where = [(x - ox, y - oy, z - oz) for x, y, z in pack.cells(case)]
    now = {p: view_ for p, v in zip(where, reply["first"]) if (view_ := _value(v)) != AIR}
    frames = [now]
    changes, at = reply["changes"], 0
    for k in range(1, case["ticks"] + 1):
        if at < len(changes) and changes[at][0] == k:
            now = dict(now)
            while at < len(changes) and changes[at][0] == k:
                now[where[changes[at][1]]] = _value(changes[at][2])
                at += 1
        frames.append(now)
    return frames
