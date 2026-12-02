"""Integer codes for block states, from blocks.json: blocks in name order, each block's
states in mixed radix over its properties in name order. The data pack's decoders and the
reader share this table."""

import bisect
import json
from functools import cache
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "blocks.json"
UNKNOWN = -1  # a block the pack has no decoder for


@cache
def table() -> dict[str, tuple[int, list[tuple[str, list[str], int]]]]:
    """block -> (first code, [(property, values, multiplier)])."""
    blocks = json.loads(DATA.read_text())["blocks"]
    out, base = {}, 0
    for name in sorted(blocks):
        props, n = [], 1
        for prop, values in sorted(blocks[name].items(), reverse=True):
            props.append((prop, values, n))
            n *= len(values)
        out[name] = (base, props[::-1])
        base += n
    return out


@cache
def _bases() -> tuple[list[int], list[str]]:
    names = sorted(table(), key=lambda n: table()[n][0])
    return [table()[n][0] for n in names], names


def split(state: str) -> tuple[str, dict[str, str]]:
    """Bare block id and the properties given; block-entity NBT after them is dropped."""
    block, _, rest = state.split("{")[0].partition("[")
    props = dict(kv.split("=") for kv in rest.rstrip("]").split(",") if kv)
    return block.removeprefix("minecraft:"), props


def join(block: str, props: dict[str, str]) -> str:
    return block + ("[" + ",".join(f"{k}={props[k]}" for k in sorted(props)) + "]" if props else "")


@cache
def decode(code: int) -> str:
    """The full state, `id[prop=value,...]` with properties in name order and no namespace."""
    if code == UNKNOWN:
        return "?"
    bases, names = _bases()
    name = names[bisect.bisect_right(bases, code) - 1]
    base, props = table()[name]
    rest = code - base
    return join(name, {prop: values[rest // mult % len(values)] for prop, values, mult in props})


def encode(state: str) -> int:
    """The code of a state that names every property."""
    name, given = split(state)
    base, props = table()[name]
    return base + sum(values.index(given[prop]) * mult for prop, values, mult in props)


def matches(partial: str, full: str) -> bool:
    """Whether `full` is the block of `partial` with every property `partial` names."""
    a, b = split(partial), split(full)
    return a[0] == b[0] and all(b[1].get(k) == v for k, v in a[1].items())
