"""A design's run on the concrete plane machine as a list of actions and per-cell change
entries: the witness the event encoding (events.py) is checked against, and its sizing.

An action is one slot of machine.step: the input flip (F), a scheduled tick (S), a block
event (E) or a landing (B) at one cell, with every cell whose visible state it changed.
"""

from . import door, plane
from .machine import DN, INS, KINDS, PAY

PHASES = "FSEB"


def view(c):
    """A cell's state as its neighbours can see it (no pending flags, no ages)."""
    kind = [k for k in KINDS if c.get(k) is True]
    assert len(kind) == 1, c
    k = kind[0]
    if k == "NB":
        return (k, bool(c.get("on")), [i for i in INS if c.get(i)][0])
    if k in ("TD", "OS") or k[0] == "O" and k != "OB":
        return (k, bool(c.get("on"))) + ((bool(c.get("fx")),) if k == "OS" else ())
    if k[0] == "P":
        return (k, bool(c.get("ext")))
    if k == "MV":
        pay = [x for x in PAY if c.get("m" + x)]
        d = [x for x in DN if c.get("md" + x)]
        return (k, pay[0], d[0], bool(c.get("mext")), bool(c.get("msrc")))
    return (k,)


def pending(c):
    return tuple(n for n in ("d0", "d1", "eX", "e1", "e2") if c.get(n) is True)


def run(design, ticks, flips):
    """design: door.py's; flips: the ticks (machine steps) at which the input changes.
    Returns (initial state, actions, forbids raised); an action is a dict."""
    _, ring = door.grid(design["W"], design["H"])
    osc = door.os_of(design)
    st = door.place(design)
    first, actions, raised, ends = st, [], [], [st]
    for t in range(1, ticks + 1):
        tr = []
        new, F = plane.step(st, {osc: True} if t in flips else {}, ring, trace=tr)
        raised += [(t, n, p) for n, p, lit in F if lit is True]
        prev = st
        for phase, slot, cells, after in tr:
            ch = {p: (view(prev[p]), view(after[p])) for p in after if view(prev[p]) != view(after[p])}
            pe = {p: (pending(prev[p]), pending(after[p])) for p in after if pending(prev[p]) != pending(after[p])}
            assert len(cells) == 1, (t, phase, slot, cells)
            actions.append({"tick": t, "phase": phase, "slot": slot, "cell": cells[0], "changes": ch, "pending": pe,
                            "before": prev, "after": after})
            prev = after
        st = new
        ends.append(st)
    return first, actions, raised, ends


def entries(actions):
    """{cell: [(tick, type letter, view after, machine bits after)]}: each cell's entries in order. The acting cell's
    type is the action's phase; another cell's is T (a note block or trapdoor follows its power)
    or P (its content replaced)."""
    out = {}
    for a in actions:
        cells = [a["cell"]] + [p for p in a["changes"] if p != a["cell"]]
        for p in cells:
            v = view(a["after"][p])
            ty = a["phase"] if p == a["cell"] else ("T" if v[0] in ("NB", "TD") else "P")
            out.setdefault(p, []).append((a["tick"], ty, v, a["after"][p]))
    return out


def sizing(design, ticks, flips):
    first, actions, raised, _ = run(design, ticks, flips)
    per_cell, per_phase, kinds = {}, {}, {}
    feats = {"instrument": 0, "moved observer": 0, "moved piston": 0, "noop event": 0, "toggles": 0, "longest line": 0}
    for a in actions:
        k = (a["tick"], a["phase"])
        per_phase[k] = per_phase.get(k, 0) + 1
        if a["phase"] == "E" and a["cell"] not in a["changes"]:
            feats["noop event"] += 1
        line = 0
        for p, (b, n) in a["changes"].items():
            per_cell[p] = per_cell.get(p, 0) + 1
            if b[0] == "NB" and n[0] == "NB" and b[2] != n[2]:
                feats["instrument"] += 1
            if b[0] in ("NB", "TD") and n[0] == b[0] and b[1] != n[1]:
                feats["toggles"] += 1
            if n[0] == "MV" and n[1][0] == "O":
                feats["moved observer"] += 1
            if n[0] == "MV" and n[1][0] == "P" and not n[4]:
                feats["moved piston"] += 1
            if n[0] == "MV" and n[3]:
                line += 1
        feats["longest line"] = max(feats["longest line"], line - 1)
    for p, n in per_cell.items():
        k = view(first[p])[0]
        kinds[k] = max(kinds.get(k, 0), n)
    by_phase = {ph: max([n for (t, q), n in per_phase.items() if q == ph] or [0]) for ph in PHASES}
    return {"actions": len(actions), "by phase": {ph: sum(1 for a in actions if a["phase"] == ph) for ph in PHASES},
            "max per tick-phase": by_phase, "entries": sum(per_cell.values()), "max entries in a cell": max(per_cell.values()),
            "max entries by kind": dict(sorted(kinds.items())), "features": feats, "forbids": raised[:5]}
