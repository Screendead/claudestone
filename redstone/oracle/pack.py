"""The data pack of one job: every case's placement, capture and clearing, every run's tick
function, and decoders shared by all cells. Namespace `o`, objective `o`, storage `o:f`.

The tick function (in #minecraft:tick, so it runs before the level tick and never while the
world is frozen) counts ticks in #k and, per case of the current run, appends
{i: case, k: tick, c: [code per cell], be: [block entities], e: escaped} to `fr`.
"""

import json
import shutil
from collections import Counter
from pathlib import Path

from ..build import DATA_PACK_FORMAT, Build
from . import states

NAME = "oracle"
NS = "o"
STORE = f"{NS}:f"
# Blocks a case can come to hold without placing them.
DERIVED = ("piston_head", "moving_piston")
# Decoders that also copy the block entity: its NBT is part of the cell's value.
BLOCK_ENTITIES = ("moving_piston", "comparator")
# The air slab a shell slab is compared with lies this far above it, in the same chunks.
REFERENCE_DY = 128
FILL_LIMIT = 32768


def cells(case: dict) -> list[tuple[int, int, int]]:
    """World positions of the captured cells, in frame order."""
    (x0, y0, z0), (x1, y1, z1) = case["box"]
    ox, oy, oz = case["origin"]
    return [(ox + x, oy + y, oz + z) for y in range(y0, y1 + 1) for z in range(z0, z1 + 1) for x in range(x0, x1 + 1)]


def world_box(case: dict, grow: int = 0) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    lo, hi = case["box"]
    return (tuple(o + a - grow for o, a in zip(case["origin"], lo)),
            tuple(o + b + grow for o, b in zip(case["origin"], hi)))


def build_of(case: dict) -> Build:
    build = Build()
    for x, y, z, state in case["blocks"]:
        build.place((x, y, z), state)
    return build


def vocabulary(cases: list[dict]) -> list[str]:
    """Block ids to decode, the commonest first."""
    seen = Counter()
    for case in cases:
        seen.update(states.split(b[3])[0] for b in case["blocks"])
        seen.update(states.split(e[4])[0] for e in case["inputs"])
    seen.pop("air", None)
    return [name for name, _ in seen.most_common()] + [d for d in DERIVED if d not in seen]


def decoders(vocab: list[str]) -> dict[str, str]:
    table = states.table()
    lines = [f"execute if block ~ ~ ~ minecraft:air run return {table['air'][0]}"]
    out = {}
    for name in vocab:
        base, props = table[name]
        if not props and name not in BLOCK_ENTITIES:
            lines.append(f"execute if block ~ ~ ~ minecraft:{name} run return {base}")
            continue
        lines.append(f"execute if block ~ ~ ~ minecraft:{name} run return run function {NS}:d_{name}")
        body = [f"scoreboard players set #v {NS} {base}"]
        for prop, values, mult in props:
            body += [f"execute if block ~ ~ ~ minecraft:{name}[{prop}={v}] run scoreboard players add #v {NS} {i * mult}"
                     for i, v in enumerate(values) if i]
        if name in BLOCK_ENTITIES:
            body.append(f"data modify storage {STORE} w.be append from block ~ ~ ~")
        body.append(f"return run scoreboard players get #v {NS}")
        out[f"d_{name}"] = "\n".join(body) + "\n"
    lines.append(f"return {states.UNKNOWN}")
    out["dec"] = "\n".join(lines) + "\n"
    return out


def _fills(lo, hi, state: str = "air") -> list[str]:
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    step = max(1, FILL_LIMIT // ((x1 - x0 + 1) * (z1 - z0 + 1)))
    return [f"fill {x0} {y} {z0} {x1} {min(y + step - 1, y1)} {z1} {state} strict" for y in range(y0, y1 + 1, step)]


def _shell(case: dict) -> list[str]:
    (x0, y0, z0), (x1, y1, z1) = world_box(case)
    slabs = [((x0 - 1, y0, z0), (x0 - 1, y1, z1)), ((x1 + 1, y0, z0), (x1 + 1, y1, z1)),
             ((x0, y0 - 1, z0), (x1, y0 - 1, z1)), ((x0, y1 + 1, z0), (x1, y1 + 1, z1)),
             ((x0, y0, z0 - 1), (x1, y1, z0 - 1)), ((x0, y0, z1 + 1), (x1, y1, z1 + 1))]
    return [f"execute unless blocks {a[0]} {a[1]} {a[2]} {b[0]} {b[1]} {b[2]} {a[0]} {a[1] + REFERENCE_DY} {a[2]} all "
            f"run data modify storage {STORE} w.e set value 1b" for a, b in slabs]


def case_functions(j: int, case: dict) -> dict[str, str]:
    lo, hi = case["box"]
    outside = [p[:3] for p in [*case["blocks"], *(e[1:4] for e in case["inputs"])]
               if not all(a <= v <= b for a, v, b in zip(lo, p[:3], hi))]
    if outside:
        # Clearing a case clears its box: a block outside it would stay for the next run.
        raise ValueError(f"case {j}: {outside[:3]} outside its box {case['box']}")
    where = cells(case)
    cap = [f"data modify storage {STORE} w set value {{i:{j},c:[{','.join('0' * len(where))}],be:[],e:0b}}",
           f"execute store result storage {STORE} w.k int 1 run scoreboard players get #k {NS}"]
    cap += [f"execute positioned {x} {y} {z} store result storage {STORE} w.c[{i}] int 1 run function {NS}:dec"
            for i, (x, y, z) in enumerate(where)]
    if case.get("tripwire", True):
        cap += _shell(case)
    cap.append(f"data modify storage {STORE} fr append from storage {STORE} w")
    lo, hi = world_box(case, 1 if case.get("tripwire", True) else 0)
    return {f"c{j}_place": "\n".join(build_of(case).to_commands(case.get("place", "strict"))) + "\n",
            f"c{j}_cap": "\n".join(cap) + "\n",
            f"c{j}_clear": "\n".join(_fills(lo, hi)) + "\n"}


def run_functions(i: int, members: list[int], cases: list[dict]) -> dict[str, str]:
    inputs: dict[int, list[str]] = {}
    for j in members:
        ox, oy, oz = cases[j]["origin"]
        for tick, x, y, z, state, strict in cases[j]["inputs"]:
            inputs.setdefault(tick, []).append(f"setblock {ox + x} {oy + y} {oz + z} {state}{' strict' if strict else ''}")
    out = {f"r{i}_in{tick}": "\n".join(commands) + "\n" for tick, commands in inputs.items()}
    out[f"r{i}_inputs"] = "".join(f"execute if score #k {NS} matches {tick} run function {NS}:r{i}_in{tick}\n"
                                  for tick in sorted(inputs))
    # #in: 1 sets a tick's inputs after its capture, 2 before it, 0 leaves them to the driver.
    out[f"r{i}_tick"] = (f"execute if score #in {NS} matches 2 run function {NS}:r{i}_inputs\n"
                         f"execute if score #cap {NS} matches 1 run function {NS}:r{i}_cap\n"
                         f"execute if score #in {NS} matches 1 run function {NS}:r{i}_inputs\n")
    out[f"r{i}_cap"] = "".join(f"function {NS}:c{j}_cap\n" for j in members)
    out[f"r{i}_place"] = "".join("execute positioned {} {} {} run function {}:c{}_place\n".format(*cases[j]["origin"], NS, j)
                                 for j in members)
    out[f"r{i}_clear"] = "".join(f"function {NS}:c{j}_clear\n" for j in members)
    return out


FIXED = {
    "tick": f"""\
execute if score #c1 {NS} matches 1 run function {NS}:calls
execute unless score #on {NS} matches 1 run return 0
execute store result score #now {NS} run time query gametime
execute if score #now {NS} = #last {NS} run return 0
scoreboard players operation #last {NS} = #now {NS}
scoreboard players add #k {NS} 1
execute if score #k {NS} > #end {NS} run return 0
function {NS}:go with storage {STORE} ctl
""",
    "go": f"$function {NS}:r$(r)_tick\n",
    # Every call, with no gate: what the tick tag does under freeze, step and sprint.
    "calls": f"""\
data modify storage {STORE} calls append value 0L
execute store result storage {STORE} calls[-1] long 1 run time query gametime
""",
}


def functions(cases: list[dict], runs: list[list[int]]) -> dict[str, str]:
    out = dict(FIXED)
    out.update(decoders(vocabulary(cases)))
    for j, case in enumerate(cases):
        out.update(case_functions(j, case))
    for i, members in enumerate(runs):
        out.update(run_functions(i, members, cases))
    return out


def write(datapacks: Path, fns: dict[str, str]) -> Path:
    root = datapacks / NAME
    shutil.rmtree(root, ignore_errors=True)
    fn_dir = root / "data" / NS / "function"
    fn_dir.mkdir(parents=True)
    meta = {"pack": {"description": NAME, "min_format": DATA_PACK_FORMAT, "max_format": DATA_PACK_FORMAT}}
    (root / "pack.mcmeta").write_text(json.dumps(meta))
    for key, body in fns.items():
        (fn_dir / f"{key}.mcfunction").write_text(body)
    tag = root / "data" / "minecraft" / "tags" / "function"
    tag.mkdir(parents=True)
    (tag / "tick.json").write_text(json.dumps({"values": [f"{NS}:tick"]}))
    return root
