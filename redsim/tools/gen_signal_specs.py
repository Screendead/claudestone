"""Write library/mechanics/container_signal_*.redstone.yaml: for each container, the fewest
items that give each comparator strength 0..15 with 64-, 16- and 1-stackable items, one
container and comparator per strength, plus a test that steps one container through its
strengths with `data merge`; and the blocks a comparator reads without items.

The fills come from AbstractContainerMenu.getRedstoneSignalFromContainer in float32, slot by
slot, so a strength no fill reaches is left out and named in the description.

    python3 tools/gen_signal_specs.py
"""
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "library/mechanics"
CLASSES = [("redstone", 64), ("ender_pearl", 16), ("diamond_sword", 1)]  # none is cooked or a fuel
GLYPHS = ([chr(c) for c in range(0x3b1, 0x3ca)] + [chr(c) for c in range(0x391, 0x3aa) if c != 0x3a2]
          + [chr(c) for c in range(0x430, 0x450)] + [chr(c) for c in range(0xc0, 0x100) if c not in (0xd7, 0xf7)])


def f32(x: float) -> float:
    return struct.unpack("f", struct.pack("f", x))[0]


def signal(counts: list[int], size: int, max_stack: int, container_max: int = 99) -> int:
    total = f32(0.0)
    for c in counts:
        if c:
            total = f32(total + f32(f32(c) / f32(min(container_max, max_stack))))
    total = f32(total / f32(size))
    x = f32(total * f32(14.0))
    return int(x // 1) + (1 if total > 0 else 0)


def fills(slots: list[int], size: int, k: int) -> dict[int, list[tuple[int, int]]]:
    """Strength -> the fewest items reaching it, as (slot, count), filling `slots` in order."""
    out = {0: []}
    for n in range(1, len(slots) * k + 1):
        full, part = divmod(n, k)
        counts = [k] * full + ([part] if part else [])
        s = signal(counts, size, k)
        if s not in out:
            out[s] = list(zip(slots, counts))
    return out


def items_nbt(item: str, fill: list[tuple[int, int]]) -> str:
    return "{Items:[" + ",".join(f'{{Slot:{s}b,id:"minecraft:{item}",count:{c}}}' for s, c in fill) + "]}"


KINDS = {
    # name: (block, slots filled in order, container size, description)
    "chest": ("chest[facing=west]", list(range(27)), 27),
    "trapped_chest": ("trapped_chest[facing=west]", list(range(27)), 27),
    "barrel": ("barrel[facing=up]", list(range(27)), 27),
    "shulker_box": ("shulker_box[facing=up]", list(range(27)), 27),
    "dispenser": ("dispenser[facing=up]", list(range(9)), 9),
    "dropper": ("dropper[facing=up]", list(range(9)), 9),
    "hopper": ("hopper[facing=down]", list(range(5)), 5),
    "furnace": ("furnace[facing=north]", [0, 1, 2], 3),
    "blast_furnace": ("blast_furnace[facing=north]", [0, 1, 2], 3),
    "smoker": ("smoker[facing=north]", [0, 1, 2], 3),
    # Slot 3 is the ingredient: the simulator does not port brewing, so it stays empty.
    "brewing_stand": ("brewing_stand", [0, 1, 2, 4], 5),
}


def block_with(kind: str, base: str, fill: list[tuple[int, int]], item: str) -> str:
    if kind == "brewing_stand":
        bits = ",".join(f"has_bottle_{i}={'true' if any(s == i for s, _ in fill) else 'false'}" for i in range(3))
        base = f"brewing_stand[{bits}]"
    return base + items_nbt(item, fill)


def container_spec(kind: str) -> str:
    base, slots, size = KINDS[kind]
    per = {item: fills(slots, size, k) for item, k in CLASSES}
    palette = {".": "air", "=": "smooth_stone", "c": "comparator[facing=west]", "-": "redstone_wire"}
    glyphs = iter(GLYPHS)
    rows = 32
    grid = [[" "] * 12 for _ in range(rows)]
    checks, gaps = [], []
    for ci, (item, k) in enumerate(CLASSES):
        x = 4 * ci
        for s in range(16):
            z = 2 * s
            if s not in per[item]:
                gaps.append(f"{k}-stackable {s}")
                continue
            g = next(glyphs)
            palette[g] = block_with(kind, base, per[item][s], item)
            grid[z][x], grid[z][x + 1], grid[z][x + 2] = g, "c", "-"
            checks.append(f"  - check: if block ~{x + 2} ~1 ~{z} redstone_wire[power={s}]")
    layer1 = "\n".join("".join(ch if ch != " " else "." for ch in row) for row in grid)
    floor = "\n".join("=" * 12 for _ in range(rows))
    item, k = CLASSES[0]
    steps = []
    for s in list(range(1, 16)) + list(range(14, -1, -1)):
        fill = per[item].get(s)
        if fill is None:
            continue
        nbt = items_nbt(item, fill)
        steps += [f"  - run: 'data merge block ~0 ~1 ~0 {nbt}'", "  - wait: 4", f"  - check: if block ~2 ~1 ~0 redstone_wire[power={s}]"]
    if kind == "brewing_stand":
        steps = []  # its has_bottle states follow the slots a tick later; the placed fills cover it
    desc = (f"A comparator reads a {kind.replace('_', ' ')} by getRedstoneSignalFromContainer, the fewest 64-, 16- and "
            f"1-stackable items that give each strength, as placed and as `data merge` changes them"
            + (f"; no fill gives {', '.join(gaps)}" if gaps else "") + ".")
    lines = [f"name: container_signal_{kind}", f"description: {_val(desc)}",
             "traits: [analog, container_based, comparator_based, pistonless, entityless, flat"
             + ("" if kind in ("dispenser", "dropper") else ", silent") + "]", "palette:"]
    lines += [f"  {_key(g)}: {_val(v)}" for g, v in palette.items()]
    lines += ["layers:", "  0: |"] + ["    " + r for r in floor.splitlines()] + ["  1: |"] + ["    " + r for r in layer1.splitlines()]
    lines += ["tests:", "- name: placed fills give every reachable strength", "  steps:", "  - wait: 4"] + checks
    if steps:
        lines += ["- name: data merge steps one container up and down", "  steps:", "  - wait: 4"] + steps
    return "\n".join(lines) + "\n"


def _key(g: str) -> str:
    return f"'{g}'" if g in "=.-" else g


def _val(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def double_chest_spec() -> str:
    """Two halves facing west: the right half (north) is the first 27 slots."""
    palette = {".": "air", "=": "smooth_stone", "c": "comparator[facing=west]", "-": "redstone_wire", "S": "stone"}
    glyphs = iter(GLYPHS)
    rows = 48
    grid = [["."] * 12 for _ in range(rows)]
    checks = []
    for ci, (item, k) in enumerate(CLASSES):
        x = 4 * ci
        per = fills(list(range(54)), 54, k)
        for s in range(16):
            z = 3 * s + 1
            fill = per[s]
            right = [(sl, c) for sl, c in fill if sl < 27]
            left = [(sl - 27, c) for sl, c in fill if sl >= 27]
            gr, gl = next(glyphs), next(glyphs)
            palette[gr] = "chest[facing=west,type=right]" + items_nbt(item, right)
            palette[gl] = "chest[facing=west,type=left]" + items_nbt(item, left)
            grid[z - 1][x], grid[z][x], grid[z][x + 1], grid[z][x + 2] = gr, gl, "c", "-"
            checks.append(f"  - check: if block ~{x + 2} ~1 ~{z} redstone_wire[power={s}]")
    floor = "\n".join("=" * 12 for _ in range(rows))
    lines = ["name: container_signal_double_chest",
             "description: A comparator at either half of a double chest reads both halves as one 54-slot container (the right half's slots first); a conductor on either half blocks the read.",
             "traits: [analog, container_based, comparator_based, pistonless, entityless, silent]", "palette:"]
    lines += [f"  {_key(g)}: {_val(v)}" for g, v in palette.items()]
    lines += ["layers:", "  0: |"] + ["    " + r for r in floor.splitlines()] + ["  1: |"] + ["    " + "".join(r) for r in grid]
    lines += ["tests:", "- name: placed fills give every strength", "  steps:", "  - wait: 4"] + checks
    one = '{Items:[{Slot:0b,id:"minecraft:redstone",count:1}]}'
    lines += ["- name: a conductor on either half makes the next read 0", "  steps:", "  - wait: 4",
              "  - check: if block ~2 ~1 ~46 redstone_wire[power=15]",
              "  - run: setblock ~0 ~2 ~45 stone", "  - wait: 4",
              "  - check: if block ~2 ~1 ~46 redstone_wire[power=15]",
              "  - run: 'data merge block ~0 ~1 ~46 {Items:[]}'", "  - wait: 4",
              "  - check: if block ~2 ~1 ~46 redstone_wire[power=0]",
              "  - run: setblock ~0 ~2 ~45 glass", "  - wait: 4",
              "  - check: if block ~2 ~1 ~46 redstone_wire[power=0]",
              f"  - run: 'data merge block ~0 ~1 ~46 {one}'", "  - wait: 4",
              "  - check: if block ~2 ~1 ~46 redstone_wire[power=8]",
              "  - run: setblock ~0 ~2 ~46 stone", "  - wait: 4",
              "  - run: 'data merge block ~0 ~1 ~46 {Items:[]}'", "  - wait: 4",
              "  - check: if block ~2 ~1 ~46 redstone_wire[power=0]"]
    return "\n".join(lines) + "\n"


def discs() -> dict[int, str]:
    """Comparator output -> the first music disc (by item id) that gives it, from src/items.rs."""
    import re
    out = {}
    for name, value in re.findall(r'\("(music_disc_\w+)", \d+, \d+, (\d+),', (ROOT / "redsim/src/items.rs").read_text()):
        out.setdefault(int(value), name)
    return out


def book(pages: int) -> str:
    texts = ",".join(f'"p{i}"' for i in range(pages))
    return f'{{id:"minecraft:writable_book",count:1,components:{{"minecraft:writable_book_content":{{pages:[{texts}]}}}}}}'


def constants_spec() -> str:
    """Blocks a comparator reads without a fullness: each value a column of rows."""
    columns = [
        ("jukebox discs", [(f'jukebox[has_record=true]{{RecordItem:{{id:"minecraft:{d}",count:1}}}}', v) for v, d in sorted(discs().items())]
         + [("jukebox", 0)]),
        ("lectern pages", [(f"lectern[facing=north,has_book=true]{{Book:{book(15)},Page:{p}}}", p + 1) for p in range(15)]
         + [("lectern[facing=north,has_book=false]", 0)]),
        ("lectern books", [(f"lectern[facing=north,has_book=true]{{Book:{book(n)},Page:{p}}}", v)
                           for n, p, v in [(1, 0, 15), (0, 0, 15), (10, 5, 8), (10, 9, 15), (2, 1, 15), (3, 1, 8)]]
         + [(f"lectern[facing=north,has_book=false]{{Book:{book(15)},Page:7}}", 0)]
         + [(f'chiseled_bookshelf[facing=north]{{last_interacted_slot:{s}}}', s + 1) for s in range(-1, 6)]),
        ("block states", [(f"waxed_copper_golem_statue[facing=north,copper_golem_pose={p}]", i + 1) for i, p in enumerate(["standing", "sitting", "running", "star"])]
         + [(f"end_portal_frame[facing=north,eye={e}]", v) for e, v in (("true", 15), ("false", 0))]
         + [(f"respawn_anchor[charges={c}]", (c * 15) // 4) for c in range(5)]
         + [(f"beehive[facing=north,honey_level={h}]", h) for h in (0, 3, 5)] + [("bee_nest[facing=north,honey_level=4]", 4)]),
        ("crafter slots", [("crafter{Items:[" + ",".join(f'{{Slot:{i}b,id:"minecraft:stick",count:{i + 1}}}' for i in range(n)) + "]}", n) for n in range(10)]
         + [("crafter{disabled_slots:[I;0,4,8]}", 3), ('crafter{Items:[{Slot:1b,id:"minecraft:stick",count:1}],disabled_slots:[I;0,1,2]}', 3)]
         + [('decorated_pot[facing=north]{item:{id:"minecraft:redstone",count:' + str(c) + "}}", v) for c, v in ((1, 1), (5, 2), (64, 15))]),
    ]
    palette = {".": "air", "=": "smooth_stone", "c": "comparator[facing=west]", "-": "redstone_wire"}
    glyphs = iter(GLYPHS)
    rows = 2 * max(len(c[1]) for c in columns)
    grid = [["."] * (4 * len(columns)) for _ in range(rows)]
    checks = []
    for ci, (_, cells) in enumerate(columns):
        x = 4 * ci
        for r, (block, v) in enumerate(cells):
            g = next(glyphs)
            palette[g] = block
            grid[2 * r][x], grid[2 * r][x + 1], grid[2 * r][x + 2] = g, "c", "-"
            checks.append(f"  - check: if block ~{x + 2} ~1 ~{2 * r} redstone_wire[power={v}]")
    lines = ["name: container_signal_constants",
             "description: " + _val("What a comparator reads from block entities and states without a fullness: a jukebox's disc, a lectern's page of its book, a chiseled bookshelf's last slot, a crafter's filled or disabled slots, a decorated pot's one stack, a copper golem statue's pose, an end portal frame's eye, a respawn anchor's charges and a beehive's honey."),
             "traits: [analog, comparator_based, pistonless, entityless, flat]", "palette:"]
    lines += [f"  {_key(g)}: {_val(v)}" for g, v in palette.items()]
    floor = ["=" * len(grid[0])] * rows
    lines += ["layers:", "  0: |"] + ["    " + r for r in floor] + ["  1: |"] + ["    " + "".join(r) for r in grid]
    lines += ["tests:", "- name: each block's reading", "  steps:", "  - wait: 4"] + checks
    return "\n".join(lines) + "\n"


def main():
    for kind in KINDS:
        (OUT / f"container_signal_{kind}.redstone.yaml").write_text(container_spec(kind))
    (OUT / "container_signal_double_chest.redstone.yaml").write_text(double_chest_spec())
    (OUT / "container_signal_constants.redstone.yaml").write_text(constants_spec())


if __name__ == "__main__":
    main()
