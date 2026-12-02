"""Sketches: a spec whose `holes:` cells are unknown (fileformat), and the fills of them.

A hole's `states` list mixes block states, wildcards (`repeater[facing=*,delay=1]` takes every
value of each `*` property from blocks.json) and groups (GROUPS, written `@name`). A hole with
`same: true` is one variable over all its cells; otherwise each of its cells is its own.

A hole with `grow: N` and a `region` (`{box: [[x0,y0,z0],[x1,y1,z1]]}` or a list of cells) may
also turn up to N air cells of the region into its non-air states. Each region cell is a Var
with air first and `limit` N; a choice with more than N of them non-air is not a fill.
"""

import dataclasses
import heapq
import json
import math
import re
from dataclasses import dataclass
from itertools import combinations, product
from pathlib import Path

from .build import Build, Pos, block_id, namespaced

BLOCKS = Path(__file__).with_name("blocks.json")

# One state stands for a class of blocks that behave alike for redstone: `@solid` is any
# full conductive block, so stone stands for concrete, smooth stone and the rest.
GROUPS = {
    "air": ["air"],
    "solid": ["stone"],
    "glass": ["glass"],
    "dust": ["redstone_wire"],
    "air_or_dust": ["air", "@dust"],
    "air_or_solid": ["air", "@solid"],
    "repeater": ["repeater[facing=*,delay=*]"],
    "repeater1": ["repeater[facing=*,delay=1]"],
    "comparator": ["comparator[facing=*,mode=*]"],
    "diode": ["@repeater", "@comparator"],
    "torch": ["redstone_torch", "redstone_wall_torch[facing=*]"],
    "observer": ["observer[facing=*]"],
    "piston": ["piston[facing=*]"],
    "sticky_piston": ["sticky_piston[facing=*]"],
    "redstone_block": ["redstone_block"],
    "sticky": ["slime_block", "honey_block"],
    "wiring": ["air", "@solid", "@dust", "@torch", "@repeater1", "@comparator"],
    # Cells of the pattern book's idioms (docs/PATTERNS.md).
    "stroke_column": ["@solid", "redstone_block", "composter[level=4]"],
    "pulse_row": ["@solid", "observer[facing=*]"],
    "reporter": ["air", "observer[facing=*]"],
    "line_stop": ["air", "@solid", "obsidian"],
    "any": ["air", "@solid", "glass", "obsidian", "redstone_block", "@sticky", "@dust", "@torch", "@diode",
            "@observer", "@piston", "@sticky_piston"],
}


def _properties() -> dict:
    return json.loads(BLOCKS.read_text())["blocks"]


def short(state: str) -> str:
    return state.removeprefix("minecraft:")


def expand(word: str, props: dict | None = None, seen: tuple = ()) -> list[str]:
    """The states one `states:` entry stands for, in order, without the minecraft: prefix."""
    if word.startswith("@"):
        name = word[1:]
        if name not in GROUPS:
            raise ValueError(f"unknown group {word}: one of {', '.join('@' + g for g in GROUPS)}")
        if name in seen:
            raise ValueError(f"group {word} includes itself")
        return [s for w in GROUPS[name] for s in expand(w, props, seen + (name,))]
    m = re.fullmatch(r"([\w:]+)(?:\[([^\]]*)\])?(\{.*\})?", word.strip())
    if not m:
        raise ValueError(f"not a block state: {word!r}")
    block, body, nbt = short(m[1]), m[2] or "", m[3] or ""
    pairs = [kv.split("=", 1) for kv in body.split(",") if kv]
    if not any(v == "*" for _, v in pairs):
        return [short(word.strip())]
    props = props if props is not None else _properties()
    known = props.get(block, {})
    choices = []
    for k, v in pairs:
        if v != "*":
            choices.append([(k, v)])
        elif k not in known:
            raise ValueError(f"{word}: {block} has no property {k}")
        else:
            choices.append([(k, x) for x in known[k]])
    return [f"{block}[{','.join(f'{k}={v}' for k, v in combo)}]{nbt}" for combo in product(*choices)]


@dataclass
class Var:
    """One unknown: the cells that take its state, its alphabet and each state's cost."""
    hole: str
    cells: list[Pos]
    states: list[str]
    costs: list[float]
    dropped: list[str] = dataclasses.field(default_factory=list)
    limit: int | None = None  # a region cell of a `grow: limit` hole: states[0] is air

    @property
    def label(self) -> str:
        where = " ".join("({},{},{})".format(*c) for c in self.cells)
        return f"{self.hole} {where}"


def _cost(hole: dict, state: str, members: dict) -> float:
    weights = hole.get("cost") or {}
    for key, w in weights.items():
        if key != "default" and state in members[key]:
            return float(w)
    if block_id(namespaced(state)) == "minecraft:air":
        return 0.0
    return float(weights.get("default", 1))


def region(spec, name: str, hole: dict) -> list[Pos]:
    """A growing hole's region: its air cells that are no hole, reserved cell or doorway cell."""
    r = hole.get("region")
    if r is None:
        raise ValueError(f"hole {name}: grow needs a region (box or cells)")
    if isinstance(r, dict) and "box" in r:
        (x0, y0, z0), (x1, y1, z1) = r["box"]
        cells = [(x, y, z) for y in range(min(y0, y1), max(y0, y1) + 1) for x in range(min(x0, x1), max(x0, x1) + 1)
                 for z in range(min(z0, z1), max(z0, z1) + 1)]
    else:
        cells = [tuple(c) for c in (r["cells"] if isinstance(r, dict) else r)]
    taken = set(spec.hole_cells) | set(spec.reserved) | set(spec.inputs.values()) | set(doorway(spec))
    taken |= {p for ps in spec.extra_inputs.values() for p in ps}
    taken |= {p for p, s in spec.build.blocks.items() if block_id(s) != "minecraft:air"}
    out = sorted(c for c in cells if c not in taken)
    if not out:
        raise ValueError(f"hole {name}: its region has no free air cell")
    return out


def doorway(spec) -> list[Pos]:
    if not spec.door or "doorway" not in spec.door:
        return []
    from .door import _axes
    d = spec.door["doorway"]
    _, w_axis, h_axis = _axes(d["facing"])
    cells = []
    for h in range(d["height"]):
        for w in range(d["width"]):
            p = list(d["origin"])
            p[w_axis] += w
            p[h_axis] += h
            cells.append(tuple(p))
    return cells


def variables(spec, supported=None) -> list[Var]:
    """The spec's unknowns, in hole order then cell order (a growing hole's region cells after
    its own). `supported(state)` (redsim's, by default) drops states the simulator does not
    port; they are listed in Var.dropped."""
    if supported is None:
        import redsim
        supported = redsim.Sim.supported
    props = _properties()
    out = []
    for name, hole in spec.holes.items():
        words = hole.get("states")
        if not words:
            raise ValueError(f"hole {name}: no states")
        states, dropped = [], []
        for w in words:
            for s in expand(w, props):
                if s in states or s in dropped:
                    continue
                (states if supported(s.split("{")[0]) else dropped).append(s)
        if not states:
            raise ValueError(f"hole {name}: none of its states is simulated ({', '.join(dropped)})")
        members = {k: set(expand(k, props)) for k in (hole.get("cost") or {}) if k != "default"}
        costs = [_cost(hole, s, members) for s in states]
        # Cheapest first, so the screen's walk (by sum of state indices) tries cheap fills first.
        order = sorted(range(len(states)), key=lambda i: costs[i])
        states, costs = [states[i] for i in order], [costs[i] for i in order]
        cells = sorted(p for p, h in spec.hole_cells.items() if h == name)
        grow = hole.get("grow")
        if not cells and not grow:
            raise ValueError(f"hole {name} has no cells in the layers")
        groups = [cells] if hole.get("same") and cells else [[c] for c in cells]
        out += [Var(name, g, states, costs, dropped) for g in groups]
        if grow:
            if hole.get("same"):
                raise ValueError(f"hole {name}: grow and same don't mix (a grown cell is its own unknown)")
            solid = [(s, c) for s, c in zip(states, costs) if block_id(namespaced(s)) != "minecraft:air"]
            if not solid:
                raise ValueError(f"hole {name}: grow needs a non-air state")
            gs, gc = ["air"] + [s for s, _ in solid], [0.0] + [c for _, c in solid]
            out += [Var(name, [c], gs, gc, dropped, limit=int(grow)) for c in region(spec, name, hole)]
    return out


def grow_groups(vs: list[Var]) -> dict[str, tuple[int, list[int]]]:
    """Per growing hole: its limit and the indices of its region Vars."""
    g: dict[str, tuple[int, list[int]]] = {}
    for j, v in enumerate(vs):
        if v.limit is not None:
            g.setdefault(v.hole, (v.limit, []))[1].append(j)
    return g


def added(vs: list[Var], choice) -> int:
    """How many region cells this choice turns from air into a block."""
    return sum(1 for v, i in zip(vs, choice) if v.limit is not None and i)


def space(vs: list[Var]) -> int:
    """The number of fills: every alphabet's product, a growing hole's region counted as up to
    `limit` of its cells non-air."""
    n = 1
    for v in vs:
        if v.limit is None:
            n *= len(v.states)
    for limit, idx in grow_groups(vs).values():
        a = len(vs[idx[0]].states) - 1
        n *= sum(math.comb(len(idx), k) * a ** k for k in range(min(limit, len(idx)) + 1))
    return n


def fill(spec, vs: list[Var], choice: tuple[int, ...], name: str | None = None):
    """The spec with each variable's cells set to its chosen state: a concrete spec."""
    blocks = dict(spec.build.blocks)
    for v, i in zip(vs, choice):
        for c in v.cells:
            if block_id(namespaced(v.states[i])) != "minecraft:air":
                blocks[c] = namespaced(v.states[i])
    return dataclasses.replace(spec, name=name or spec.name, build=Build(blocks, list(spec.build.entities)),
                               holes={}, hole_cells={})


def block_cost(vs: list[Var], choice) -> float:
    return sum(v.costs[i] * len(v.cells) for v, i in zip(vs, choice))


def volume(spec, vs: list[Var], choice) -> int:
    """The design's box volume (fixtures out, reserved air in) with this fill."""
    cells = [p for p in spec.build.blocks if p not in spec.fixtures] + list(spec.reserved)
    cells += [c for v, i in zip(vs, choice) if block_id(namespaced(v.states[i])) != "minecraft:air" for c in v.cells]
    if not cells:
        return 0
    lo = [min(c[k] for c in cells) for k in range(3)]
    hi = [max(c[k] for c in cells) for k in range(3)]
    return (hi[0] - lo[0] + 1) * (hi[1] - lo[1] + 1) * (hi[2] - lo[2] + 1)


def _by_cost(vs: list[Var]):
    order = [sorted(range(len(v.states)), key=lambda i: (v.costs[i] * len(v.cells), i)) for v in vs]
    weight = [[v.costs[i] * len(v.cells) for i in o] for v, o in zip(vs, order)]

    def total(r):
        return sum(w[k] for w, k in zip(weight, r))

    start = (0,) * len(vs)
    heap, seen = [(total(start), start)], {start}
    while heap:
        _, r = heapq.heappop(heap)
        yield total(r), tuple(o[k] for o, k in zip(order, r))
        for j in range(len(vs)):
            if r[j] + 1 < len(order[j]):
                n = r[:j] + (r[j] + 1,) + r[j + 1:]
                if n not in seen:
                    seen.add(n)
                    heapq.heappush(heap, (total(n), n))


def cheapest_first(vs: list[Var]):
    """Every choice, in order of rising block cost (ties in index order): a budget-limited
    search then sees the cheap fills first. With growing holes: every fill with k added cells
    before any with k + 1, and within k by cost."""
    groups = grow_groups(vs)
    if not groups:
        yield from (c for _, c in _by_cost(vs))
        return
    fixed = [j for j, v in enumerate(vs) if v.limit is None]
    pools = list(groups.values())

    def sets(k, g=0):
        """Each way to pick k region cells over the groups, within their limits."""
        if g == len(pools):
            if k == 0:
                yield ()
            return
        limit, idx = pools[g]
        for m in range(min(k, limit, len(idx)) + 1):
            for pick in combinations(idx, m):
                for rest in sets(k - m, g + 1):
                    yield pick + rest

    for k in range(sum(min(lim, len(idx)) for lim, idx in pools) + 1):
        streams = []
        for pick in sets(k):
            sub = [vs[j] for j in fixed] + [dataclasses.replace(vs[j], states=vs[j].states[1:], costs=vs[j].costs[1:])
                                            for j in pick]
            where = fixed + list(pick)

            def full(sub=sub, where=where):
                for cost, c in _by_cost(sub):
                    out = [0] * len(vs)
                    for j, i in zip(where, c):
                        out[j] = i + (vs[j].limit is not None)
                    yield cost, tuple(out)
            streams.append(full())
        for _, c in heapq.merge(*streams):
            yield c
