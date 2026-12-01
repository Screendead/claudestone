"""Compares a server trace with a subject's run of the same case.

A subject is a module with `run(case)`, giving for each frame 0..ticks a dict from local
cell to view (cells not in it hold AIR), `view(state, be)`, the same view of a server cell,
and `AIR`. A view is (name, ((property, value), ...)). `run` raises Unsupported for a case
outside what the subject models, and Crashed where the subject fails on one it takes.
"""

import hashlib
import json
import re

from . import pack, states


class Unsupported(Exception):
    pass


class Crashed(Exception):
    """The subject gave no frames for a case it models. It is a difference, bucketed by the
    reason with its numbers taken out."""


def frames(trace: dict):
    """Each frame's cell values in turn; the list is reused."""
    now = list(trace["first"])
    changes, at = trace["changes"], 0
    for k in range(trace["frames"]):
        while at < len(changes) and changes[at][0] == k:
            now[changes[at][1]] = changes[at][2]
            at += 1
        yield k, now


def cell(value) -> tuple[str, str | None]:
    """(state, block entity text or None) of a trace value."""
    return (states.decode(value), None) if isinstance(value, int) else (states.decode(value[0]), value[1])


def signature(server, subject) -> str:
    """What kind of difference two views show: the two blocks, or the block and the
    properties that differ."""
    if server[0] != subject[0]:
        return f"{server[0]}/{subject[0]}"
    a, b = dict(server[1]), dict(subject[1])
    return f"{server[0]}." + "+".join(sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k)))


def judge(case: dict, trace: dict, subject) -> dict:
    """{"same": True}, {"skip": why}, or the first cell in the first frame that differs:
    {"tick", "cell" (local), "server", "subject", "signature"}, and under "fell" the cells
    whose block the server no longer holds in frame 0, if any: it drops a dust or a diode
    placed with nothing under it."""
    if trace["escaped"] is not None:
        return {"skip": f"escaped at tick {trace['escaped']}"}
    try:
        theirs = subject.run(case)
    except Unsupported as e:
        return {"skip": f"unsupported: {e}"}
    except Crashed as e:
        return {"tick": 0, "cell": list(case["blocks"][0][:3]) if case["blocks"] else [0, 0, 0], "server": "",
                "subject": str(e), "signature": "crash: " + re.sub(r"-?\d+", "N", str(e))[:120]}
    origin = case["origin"]
    where = [tuple(a - o for a, o in zip(p, origin)) for p in pack.cells(case)]
    views: dict = {}

    def differs(k: int, i: int, value):
        key = value if isinstance(value, int) else tuple(value)
        if key not in views:
            views[key] = subject.view(*cell(value))
        mine, other = views[key], theirs[k].get(where[i], subject.AIR)
        return None if mine == other else {"tick": k, "cell": list(where[i]), "server": repr(mine), "subject": repr(other),
                                           "signature": signature(mine, other)}

    first = next((d for k, values in frames(trace) for i, value in enumerate(values) if (d := differs(k, i, value))), None)
    if first is None:
        return {"same": True}
    placed, air = {tuple(b[:3]) for b in case["blocks"]}, states.encode("air")
    fell = [list(p) for p, value in zip(where, trace["first"]) if value == air and p in placed]
    return {**first, "fell": fell} if fell else first


def digest(case: dict) -> str:
    """A case's identity: its canonical JSON, origin included."""
    return hashlib.sha256(json.dumps(case, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def same_traces(a: dict, b: dict) -> bool:
    return (a["first"], a["changes"], a["escaped"], a["frames"]) == (b["first"], b["changes"], b["escaped"], b["frames"])


def buckets(verdicts: dict) -> dict[str, list]:
    """Case keys by signature, the fullest bucket first; cases that agree or were skipped are left out."""
    out: dict[str, list] = {}
    for key, verdict in verdicts.items():
        if "signature" in verdict:
            out.setdefault(verdict["signature"], []).append(key)
    return dict(sorted(out.items(), key=lambda kv: (-len(kv[1]), kv[0])))
