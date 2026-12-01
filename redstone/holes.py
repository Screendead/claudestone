"""Sketches: a spec whose `holes:` cells are unknown (fileformat), and the fills of them.

A hole's `states` list mixes block states, wildcards (`repeater[facing=*,delay=1]` takes every
value of each `*` property from blocks.json) and groups (GROUPS, written `@name`). A hole with
`same: true` is one variable over all its cells; otherwise each of its cells is its own.
"""

import dataclasses
import heapq
import json
import re
from dataclasses import dataclass
from itertools import product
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


def variables(spec, supported=None) -> list[Var]:
    """The spec's unknowns, in hole order then cell order. `supported(state)` (redsim's, by
    default) drops states the simulator does not port; they are listed in Var.dropped."""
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
        if not cells:
            raise ValueError(f"hole {name} has no cells in the layers")
        groups = [cells] if hole.get("same") else [[c] for c in cells]
        out += [Var(name, g, states, costs, dropped) for g in groups]
    return out


def space(vs: list[Var]) -> int:
    n = 1
    for v in vs:
        n *= len(v.states)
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


def cheapest_first(vs: list[Var]):
    """Every choice, in order of rising block cost (ties in index order): a budget-limited
    search then sees the cheap fills first."""
    order = [sorted(range(len(v.states)), key=lambda i: (v.costs[i] * len(v.cells), i)) for v in vs]
    weight = [[v.costs[i] * len(v.cells) for i in o] for v, o in zip(vs, order)]

    def total(r):
        return sum(w[k] for w, k in zip(weight, r))

    start = (0,) * len(vs)
    heap, seen = [(total(start), start)], {start}
    while heap:
        _, r = heapq.heappop(heap)
        yield tuple(o[k] for o, k in zip(order, r))
        for j in range(len(vs)):
            if r[j] + 1 < len(order[j]):
                n = r[:j] + (r[j] + 1,) + r[j + 1:]
                if n not in seen:
                    seen.add(n)
                    heapq.heappush(heap, (total(n), n))
