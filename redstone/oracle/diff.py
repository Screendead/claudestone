"""Compares a server trace with a subject's run of the same case.

A subject is a module with `run(case)`, giving for each frame 0..ticks a dict from local
cell to view (cells not in it hold AIR), `view(state, be)`, the same view of a server cell,
and `AIR`. A view is (name, ((property, value), ...)). `run` raises Unsupported for a case
outside what the subject models.
"""

import hashlib
import json

from . import pack, states


class Unsupported(Exception):
    pass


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


def judge(case: dict, trace: dict, subject, anchor: dict | None = None) -> dict:
    """{"same": True}, {"skip": why}, or the first cell in the first frame that differs:
    {"tick", "cell" (local), "server", "subject", "signature"}. With an `anchor`
    {"cell", "signature"}, "anchored" is the first tick at which that cell differs with that
    signature, whatever differs elsewhere before it, or None."""
    if trace["escaped"] is not None:
        return {"skip": f"escaped at tick {trace['escaped']}"}
    try:
        theirs = subject.run(case)
    except Unsupported as e:
        return {"skip": f"unsupported: {e}"}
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

    at = where.index(tuple(anchor["cell"])) if anchor and tuple(anchor["cell"]) in where else None
    first, anchored = None, None
    for k, values in frames(trace):
        if first is None:
            first = next((d for i, value in enumerate(values) if (d := differs(k, i, value))), None)
        if at is not None and anchored is None and (d := differs(k, at, values[at])) and d["signature"] == anchor["signature"]:
            anchored = k
        if first is not None and (at is None or anchored is not None):
            break
    if first is None:
        return {"same": True}
    return {**first, "anchored": anchored} if anchor else first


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
