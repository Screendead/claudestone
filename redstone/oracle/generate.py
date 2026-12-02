"""Seeded random cases, one block thick in a vertical plane, and the slots they are packed in.

The fluids profile adds water, lava, waterlogged blocks, cauldrons and bucket dispensers, and
walls each case in: obsidian sheets on both sides of the plane and a ring at the edge of its box,
so the fluid stays in the box (pistons cannot move obsidian). Its box is three cells thick.

A wall along x and a wall along z are different tests: neighbour updates go west, east,
down, up, north, south. Every piston, observer and diode faces within the plane, so a case's
blocks stay in it.

Packing: a case's box is its core grown by MARGIN (how far its signals and updates reach
into the air around it) and boxes stand GAP apart, so nothing one case powers, updates or
reads belongs to another. A block that leaves a box trips the wire in the shell around it.
"""

import random

MARGIN = 2
GAP = 3
CORE = (8, 8)
ARENA = ((128, 64, 128), (192, 96, 192))  # origin and size; the reference air is 128 above
AXIS = {"x": ("east", "west"), "z": ("south", "north")}
SOLIDS = {"full": ["stone", "cobblestone", "smooth_stone", "glass", "obsidian", "target", "redstone_lamp", "note_block",
                   "oak_log", "oak_leaves[persistent=true]", "slime_block", "honey_block"],
          "basic": ["stone", "cobblestone", "smooth_stone", "glass", "obsidian"],
          "fluids": ["stone", "cobblestone", "smooth_stone", "glass", "redstone_lamp", "slime_block", "honey_block",
                     "stone_slab[type=bottom]", "stone_slab[type=top]", "oak_leaves[persistent=true]", "soul_sand",
                     "magma_block", "white_concrete_powder", "waxed_copper_grate[waterlogged=true]"]}
PAYLOADS = {"full": ["stone", "slime_block", "honey_block", "redstone_block", "observer", "glass", "target", "note_block",
                     "obsidian", "redstone_lamp", "oak_leaves[persistent=true]"],
            "basic": ["stone", "cobblestone", "redstone_block", "glass", "obsidian"],
            "fluids": ["stone", "slime_block", "honey_block", "redstone_block", "glass", "obsidian", "observer",
                       "stone_slab[type=bottom,waterlogged=true]", "stone_slab[type=top]", "mangrove_roots[waterlogged=true]",
                       "water_cauldron[level=3]", "oak_leaves[persistent=true,waterlogged=true]"]}
BUCKETS = ["water_bucket", "water_bucket", "lava_bucket", "bucket", "powder_snow_bucket"]
PULSES = (1, 2, 3, 4, 6, 10, 20)


class Plane:
    def __init__(self, wall: str, rng: random.Random, profile: str):
        self.wall, self.rng, self.profile = wall, rng, profile
        self.cells: dict[tuple[int, int], str] = {}
        self.dirs = {AXIS[wall][0]: (1, 0), AXIS[wall][1]: (-1, 0), "up": (0, 1), "down": (0, -1)}

    def free(self, a: int, b: int) -> bool:
        return 0 <= a < CORE[0] and 0 <= b < CORE[1] and (a, b) not in self.cells

    def spot(self) -> tuple[int, int] | None:
        for _ in range(20):
            p = (self.rng.randrange(CORE[0]), self.rng.randrange(CORE[1]))
            if p not in self.cells:
                return p
        return None

    def facing(self, horizontal: bool = False) -> str:
        return self.rng.choice(AXIS[self.wall] if horizontal else list(self.dirs))

    def oriented(self, block: str) -> str:
        return f"observer[facing={self.facing()}]" if block == "observer" else block

    def floors(self) -> None:
        for _ in range(self.rng.randint(2, 4)):
            b, a0, n = self.rng.randrange(CORE[1] - 1), self.rng.randrange(CORE[0] - 1), self.rng.randint(2, 6)
            for a in range(a0, min(a0 + n, CORE[0])):
                if self.free(a, b):
                    self.cells[(a, b)] = self.rng.choice(SOLIDS[self.profile])

    def surface(self) -> None:
        """Dust, diodes and torches on top of what is there."""
        along = AXIS[self.wall]
        shapes = ["", f"[{along[0]}=side,{along[1]}=side]", "[east=side,north=side,south=side,west=side]"]
        for (a, b) in sorted(self.cells):
            if not self.free(a, b + 1) or "[" in self.cells[(a, b)] or self.rng.random() < 0.35:
                continue
            kind = self.rng.choices(["dust", "repeater", "comparator", "torch"], [5, 3, 0 if self.profile == "basic" else 1, 1])[0]
            self.cells[(a, b + 1)] = {
                "dust": "redstone_wire" + self.rng.choice(shapes),
                "repeater": f"repeater[facing={self.facing(True)},delay={self.rng.randint(1, 4)}]",
                "comparator": f"comparator[facing={self.facing(True)},mode={self.rng.choice(['compare', 'subtract'])}]",
                "torch": "redstone_torch"}[kind]

    def pistons(self) -> None:
        for _ in range(self.rng.randint(1, 4)):
            if (p := self.spot()) is None:
                return
            facing = self.facing()
            da, db = self.dirs[facing]
            load = self.rng.randint(0, 3)
            # The pushed line ends one cell further than it starts: keep that inside the box.
            end = (p[0] + da * (load + 2), p[1] + db * (load + 2))
            if not (-MARGIN <= end[0] < CORE[0] + MARGIN and -MARGIN <= end[1] < CORE[1] + MARGIN):
                load = 0
            line = [(p[0] + da * i, p[1] + db * i) for i in range(1, load + 1)]
            if not all(self.free(*q) for q in line):
                line = []
            self.cells[p] = f"{self.rng.choice(['piston', 'sticky_piston'])}[facing={facing},extended=false]"
            for q in line:
                self.cells[q] = self.oriented(self.rng.choice(PAYLOADS[self.profile]))

    def extras(self) -> None:
        parts = [f"redstone_wall_torch[facing={self.facing(True)}]", "redstone_block"]
        if self.profile == "full":
            parts += [f"observer[facing={self.facing()}]", f"observer[facing={self.facing()}]", "note_block", "target",
                      f"iron_trapdoor[facing={self.facing(True)},half={self.rng.choice(['top', 'bottom'])}]"]
        for _ in range(self.rng.randint(0, 3)):
            if (p := self.spot()) is not None:
                self.cells[p] = self.rng.choice(parts)

    def fluids(self) -> None:
        """Fluids, waterlogged blocks, cauldrons and bucket dispensers in free cells."""
        along = AXIS[self.wall]
        for _ in range(self.rng.randint(2, 6)):
            if (p := self.spot()) is None:
                return
            r = self.rng.random()
            if r < 0.3:
                block = "water"
            elif r < 0.45:
                block = f"water[level={self.rng.randint(1, 15)}]"
            elif r < 0.53:
                block = self.rng.choice(["lava", f"lava[level={self.rng.randint(1, 15)}]"])
            elif r < 0.65:
                block = f"stone_slab[type={self.rng.choice(['bottom', 'top', 'double'])},waterlogged=true]"
            elif r < 0.73:
                block = (f"iron_trapdoor[facing={self.facing(True)},half={self.rng.choice(['top', 'bottom'])},"
                         f"open={self.rng.choice(['true', 'false'])},waterlogged={self.rng.choice(['true', 'false'])}]")
            elif r < 0.85:
                block = self.rng.choice(["cauldron", "lava_cauldron", f"water_cauldron[level={self.rng.randint(1, 3)}]",
                                         f"powder_snow_cauldron[level={self.rng.randint(1, 3)}]"])
            elif r < 0.9:
                block = self.rng.choice(["mangrove_roots[waterlogged=true]", "powder_snow", "sponge", "white_concrete_powder",
                                         "oak_leaves[persistent=true,waterlogged=true]", f"iron_chain[axis={self.rng.choice('xyz')},waterlogged=true]",
                                         "bubble_column[drag=false]", "heavy_core[waterlogged=true]"])
            else:
                item = self.rng.choice(BUCKETS)
                block = (f"dispenser[facing={self.rng.choice([*along, 'up', 'down'])}]"
                         f'{{Items:[{{Slot:0b,id:"minecraft:{item}",count:1}}]}}')
            self.cells[p] = block

    def walls(self) -> set[tuple[int, int]]:
        """The ring of obsidian at the edge of the box, in the plane."""
        ring = {(a, b) for a in range(-MARGIN, CORE[0] + MARGIN) for b in range(-MARGIN, CORE[1] + MARGIN)
                if a in (-MARGIN, CORE[0] + MARGIN - 1) or b == -MARGIN}
        return {c for c in ring if c not in self.cells}

    def inputs(self, ticks: int) -> list[tuple[int, tuple[int, int], str]]:
        beside = sorted({(a + da, b + db) for (a, b) in self.cells for da, db in self.dirs.values()
                         if (a + da, b + db) not in self.cells})
        out = []
        for cell in self.rng.sample(beside, min(len(beside), self.rng.randint(1, 3))):
            t = self.rng.randint(1, 12)
            for _ in range(self.rng.randint(1, 2)):
                d = self.rng.choice(PULSES)
                if t + d >= ticks - 8:
                    break
                out += [(t, cell, "redstone_block"), (t + d, cell, "air")]
                t += d + self.rng.randint(1, 12)
        return out


def case(seed: int, origin, wall: str = "x", profile: str = "full", ticks: int = 60) -> dict:
    """A random case in a plane along `wall`, with its core's low corner at `origin`."""
    rng = random.Random(f"{seed}/{wall}/{profile}")
    plane = Plane(wall, rng, profile)
    plane.floors()
    plane.pistons()
    plane.surface()
    plane.extras()
    if profile == "fluids":
        plane.fluids()
        ring = plane.walls()
    events = plane.inputs(ticks)
    place = "all" if profile == "basic" or rng.random() < 0.4 else "strict"

    def pos(a, b, c=0):
        return [a, b, c] if wall == "x" else [c, b, a]

    # One cell thick: nothing in it moves across the plane, and the shell on either side would show it.
    lo, hi = pos(-MARGIN, -MARGIN), pos(CORE[0] - 1 + MARGIN, CORE[1] - 1 + MARGIN)
    blocks = [[*pos(a, b), state] for (a, b), state in plane.cells.items()]
    if profile == "fluids":
        # Three thick: obsidian on both sides of the plane, and the ring in it.
        lo, hi = pos(-MARGIN, -MARGIN, -1), pos(CORE[0] - 1 + MARGIN, CORE[1] - 1 + MARGIN, 1)
        blocks += [[*pos(a, b), "obsidian"] for a, b in ring]
        blocks += [[*pos(a, b, c), "obsidian"] for c in (-1, 1) for a in range(-MARGIN, CORE[0] + MARGIN)
                   for b in range(-MARGIN, CORE[1] + MARGIN)]
        events = [e for e in events if e[1] not in ring]
    return {"origin": list(origin), "place": place, "ticks": ticks, "seed": seed, "wall": wall,
            "blocks": sorted(blocks),
            "inputs": sorted([t, *pos(*cell), state, False] for t, cell, state in events), "box": [lo, hi]}


def slots(wall: str) -> list[tuple[int, int, int]]:
    """Origins for cases along `wall`, in a fixed order: walls along x fill the west half of the
    arena, stacked along z; walls along z the east half, stacked along x."""
    (ox, oy, oz), (sx, sy, sz) = ARENA
    edge = MARGIN + 1
    along, up, across = CORE[0] + 2 * MARGIN + GAP, CORE[1] + 2 * MARGIN + GAP, 1 + 2 * MARGIN + GAP
    half = sx // 2
    if wall == "x":
        return [(ox + edge + a * along, oy + edge + b * up, oz + edge + n * across)
                for n in range(sz // across) for b in range(sy // up) for a in range(half // along)]
    return [(ox + half + edge + n * across, oy + edge + b * up, oz + edge + a * along)
            for n in range(half // across) for b in range(sy // up) for a in range(sz // along)]


def batch(seed: int, count: int, profile: str = "full", ticks: int = 60) -> list[dict]:
    """`count` cases, alternating walls, each in its own slot; the same seed gives the same cases."""
    free = {wall: iter(slots(wall)) for wall in "xz"}
    return [case(seed * 1_000_003 + i, next(free["xz"[i % 2]]), "xz"[i % 2], profile, ticks) for i in range(count)]
