"""Seeded random cases, one block thick in a vertical plane, and the slots they are packed in.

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
          "containers": ["stone", "smooth_stone", "glass", "obsidian", "barrel[facing=up]", "redstone_lamp"]}
PAYLOADS = {"full": ["stone", "slime_block", "honey_block", "redstone_block", "observer", "glass", "target", "note_block",
                     "obsidian", "redstone_lamp", "oak_leaves[persistent=true]"],
            "basic": ["stone", "cobblestone", "redstone_block", "glass", "obsidian"],
            "containers": ["stone", "redstone_block", "glass", "obsidian", "barrel", "white_shulker_box", "hopper"]}
PULSES = (1, 2, 3, 4, 6, 10, 20)
# Items by stack size (none is cooked or burnt), and what a composter takes at any level.
ITEMS = [("redstone", 64), ("cobblestone", 64), ("ender_pearl", 16), ("snowball", 16), ("diamond_sword", 1), ("shears", 1)]
SLOTS = {"chest": 27, "trapped_chest": 27, "barrel": 27, "white_shulker_box": 27, "hopper": 5, "dropper": 9,
         "dispenser": 9, "furnace": 3, "smoker": 3, "decorated_pot": 1}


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
        if block == "observer":
            return f"observer[facing={self.facing()}]"
        if block in ("barrel", "white_shulker_box"):
            return f"{block}[facing={self.facing()}]" + self.items(block, 0.5)
        if block == "hopper":
            return self.hopper()
        return block

    def items(self, block: str, empty: float = 0.3, slots: int | None = None) -> str:
        """Random contents: a few stacks of one stack class, in random slots."""
        name = block.split("[")[0]
        n = SLOTS[name] if slots is None else slots
        if self.rng.random() < empty:
            return ""
        item, k = self.rng.choice(ITEMS)
        if name in ("furnace", "smoker"):
            item, k = self.rng.choice([("redstone", 64), ("ender_pearl", 16), ("diamond_sword", 1)])
        chosen = sorted(self.rng.sample(range(n), self.rng.randint(1, min(n, 4))))
        if name == "decorated_pot":
            return f'{{item:{{id:"minecraft:{item}",count:{self.rng.randint(1, k)}}}}}'
        return "{Items:[" + ",".join(f'{{Slot:{s}b,id:"minecraft:{item}",count:{self.rng.randint(1, k)}}}' for s in chosen) + "]}"

    def hopper(self) -> str:
        facing = self.rng.choice(["down", *AXIS[self.wall]])
        return f"hopper[facing={facing},enabled=true]" + self.items("hopper", 0.4)

    def containers(self) -> None:
        """Containers in the plane, comparators reading them, hoppers feeding them, droppers
        moving one item into them, and composters fed with pumpkin pie."""
        along = AXIS[self.wall]
        for _ in range(self.rng.randint(2, 6)):
            if (p := self.spot()) is None:
                return
            kind = self.rng.choices(["hopper", "dropper", "container", "composter", "crafter"], [5, 2, 4, 1, 1])[0]
            if kind == "hopper":
                self.cells[p] = self.hopper()
            elif kind == "dropper":
                # It faces a container that nothing can break: an item it spat would be an
                # entity, and could land in another case's hopper.
                facing = self.facing()
                q = (p[0] + self.dirs[facing][0], p[1] + self.dirs[facing][1])
                if not self.free(*q):
                    continue
                item, k = self.rng.choice(ITEMS)
                stack = f'{{Items:[{{Slot:{self.rng.randrange(9)}b,id:"minecraft:{item}",count:{self.rng.randint(1, min(k, 8))}}}]}}'
                self.cells[p] = f"dropper[facing={facing}]" + (stack if self.rng.random() < 0.8 else "")
                self.cells[q] = self.rng.choice(["barrel[facing=up]", "chest[facing=north]", "hopper[facing=down]"])
            elif kind == "composter":
                self.cells[p] = f"composter[level={self.rng.randint(0, 8)}]"
            elif kind == "crafter":
                # Every slot disabled: it never holds a recipe, so never spits a result.
                self.cells[p] = (f"crafter[orientation={self.rng.choice(['north_up', 'up_east', 'down_east'])}]"
                                 "{disabled_slots:[I;0,1,2,3,4,5,6,7,8]}")
            else:
                name = self.rng.choice(["chest", "trapped_chest", "barrel", "white_shulker_box", "furnace", "smoker",
                                        "decorated_pot", "dispenser"])
                state = {"chest": f"chest[facing={self.rng.choice(['north', 'south', 'east', 'west'])}]",
                         "trapped_chest": "trapped_chest[facing=north]", "barrel": f"barrel[facing={self.facing()}]",
                         "white_shulker_box": f"white_shulker_box[facing={self.facing()}]",
                         "furnace": "furnace[facing=north]", "smoker": "smoker[facing=south]",
                         "decorated_pot": "decorated_pot[facing=north]", "dispenser": f"dispenser[facing={self.facing()}]"}[name]
                # A dispenser's item would leave as an entity: it stays empty.
                self.cells[p] = state + ("" if name == "dispenser" else self.items(name, 0.25))
            # Something to fill it from above, and a comparator reading it beside, on a floor.
            above = (p[0], p[1] + 1)
            if self.free(*above) and self.rng.random() < 0.4:
                self.cells[above] = self.hopper() if self.rng.random() < 0.6 else "barrel[facing=down]" + self.items("barrel", 0.2)
            side = self.rng.choice([-1, 1])
            c, o = (p[0] + side, p[1]), (p[0] + 2 * side, p[1])
            if self.free(*c) and self.free(*o) and self.rng.random() < 0.7:
                facing = along[1] if side == 1 else along[0]
                self.cells[c] = f"comparator[facing={facing},mode={self.rng.choice(['compare', 'subtract'])}]"
                self.cells[o] = "redstone_wire"
                for q in ((c[0], c[1] - 1), (o[0], o[1] - 1)):
                    if self.free(*q):
                        self.cells[q] = "smooth_stone"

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
        for _ in range(self.rng.randint(0, 2) if self.profile == "containers" else self.rng.randint(1, 4)):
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
        if self.profile != "basic":
            parts += [f"observer[facing={self.facing()}]", f"observer[facing={self.facing()}]", "note_block",
                      "target" if self.profile == "full" else "note_block",
                      f"iron_trapdoor[facing={self.facing(True)},half={self.rng.choice(['top', 'bottom'])}]"]
        for _ in range(self.rng.randint(0, 3)):
            if (p := self.spot()) is not None:
                self.cells[p] = self.rng.choice(parts)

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
    if profile == "containers":
        plane.containers()
    plane.pistons()
    plane.surface()
    plane.extras()
    events = plane.inputs(ticks)
    place = "all" if profile == "basic" or rng.random() < 0.4 else "strict"

    def pos(a, b):
        return [a, b, 0] if wall == "x" else [0, b, a]

    # One cell thick: nothing in it moves across the plane, and the shell on either side would show it.
    lo, hi = pos(-MARGIN, -MARGIN), pos(CORE[0] - 1 + MARGIN, CORE[1] - 1 + MARGIN)
    return {"origin": list(origin), "place": place, "ticks": ticks, "seed": seed, "wall": wall,
            "blocks": sorted([*pos(a, b), state] for (a, b), state in plane.cells.items()),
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
