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
          "actuators": ["stone", "smooth_stone", "glass", "dirt", "note_block", "redstone_lamp", "redstone_ore", "waxed_copper_grate",
                        "waxed_copper_bulb", "waxed_oxidized_copper_bulb", "potent_sulfur", "creaking_heart", "command_block"]}
PAYLOADS = {"full": ["stone", "slime_block", "honey_block", "redstone_block", "observer", "glass", "target", "note_block",
                     "obsidian", "redstone_lamp", "oak_leaves[persistent=true]"],
            "basic": ["stone", "cobblestone", "redstone_block", "glass", "obsidian"],
            "actuators": ["stone", "slime_block", "redstone_block", "observer", "glass", "note_block", "redstone_lamp", "dirt",
                          "redstone_ore", "waxed_copper_grate", "waxed_exposed_copper_bulb", "oak_fence_gate", "zombie_head",
                          "big_dripleaf", "iron_door", "bell"]}
# Blocks of the actuators profile (redsim/src/blocks/actuator.rs) that stand on their own.
DOORS = ["oak_door", "iron_door", "waxed_copper_door", "spruce_door"]
GATES = ["oak_fence_gate", "crimson_fence_gate"]
HEADS = ["zombie_head", "dragon_head", "piglin_head", "player_head", "skeleton_skull"]
WALL_HEADS = ["zombie_wall_head", "piglin_wall_head", "creeper_wall_head"]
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
        if block == "observer":
            return f"observer[facing={self.facing()}]"
        if block == "oak_fence_gate":
            return f"oak_fence_gate[facing={self.facing(True)}]"
        if block == "iron_door":
            return f"iron_door[facing={self.facing(True)},half={self.rng.choice(['lower', 'upper'])}]"
        if block == "bell":
            return f"bell[facing={self.facing(True)},attachment={self.rng.choice(['floor', 'ceiling'])}]"
        return block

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
            kind = self.rng.choices(["dust", "repeater", "comparator", "torch"], [5, 3, 1 if self.profile in ("full", "actuators") else 0, 1])[0]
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
        if self.profile in ("full", "actuators"):
            parts += [f"observer[facing={self.facing()}]", f"observer[facing={self.facing()}]", "note_block",
                      *(["target"] if self.profile == "full" else []),
                      f"iron_trapdoor[facing={self.facing(True)},half={self.rng.choice(['top', 'bottom'])}]"]
        for _ in range(self.rng.randint(0, 3)):
            if (p := self.spot()) is not None:
                self.cells[p] = self.rng.choice(parts)

    def actuators(self) -> None:
        """Doors (both halves), gates, bells, heads, dripleaf, command blocks and bulbs, each
        facing within the plane, some placed powered or open."""
        for _ in range(self.rng.randint(2, 6)):
            if (p := self.spot()) is None:
                return
            a, b = p
            kind = self.rng.choice(["door", "door", "gate", "bell", "head", "wall_head", "note", "leaf", "command", "bulb"])
            powered = self.rng.choice(["true", "false", "false"])
            h = self.facing(True)
            if kind == "door" and self.free(a, b + 1):
                block, hinge, open_ = self.rng.choice(DOORS), self.rng.choice(["left", "right"]), self.rng.choice(["true", "false"])
                for half, q in (("lower", (a, b)), ("upper", (a, b + 1))):
                    self.cells[q] = f"{block}[facing={h},half={half},hinge={hinge},open={open_},powered={powered}]"
            elif kind == "gate":
                self.cells[p] = f"{self.rng.choice(GATES)}[facing={h},open={self.rng.choice(['true', 'false'])},powered={powered}]"
            elif kind == "bell":
                attachment = self.rng.choice(["floor", "ceiling", "single_wall", "double_wall"])
                self.cells[p] = f"bell[attachment={attachment},facing={h},powered={powered}]"
            elif kind == "head":
                self.cells[p] = f"{self.rng.choice(HEADS)}[powered={powered},rotation={self.rng.randrange(16)}]"
            elif kind == "wall_head":
                self.cells[p] = f"{self.rng.choice(WALL_HEADS)}[facing={h},powered={powered}]"
            elif kind == "note" and self.free(a, b + 1):
                self.cells[p] = "note_block"
                self.cells[(a, b + 1)] = f"{self.rng.choice(HEADS)}[rotation={self.rng.randrange(16)}]"
            elif kind == "leaf":
                tilt = self.rng.choice(["none", "unstable", "partial", "full"])
                if self.free(a, b - 1) and b > 0:
                    self.cells[(a, b - 1)] = self.rng.choice(["dirt", "dirt", "stone"])
                self.cells[p] = f"big_dripleaf[facing={h},tilt={tilt}]"
                if self.rng.random() < 0.4 and self.free(a, b + 1):
                    self.cells[(a, b + 1)] = f"big_dripleaf[facing={h}]"
            elif kind == "command":
                block = self.rng.choice(["command_block", "repeating_command_block", "chain_command_block"])
                self.cells[p] = f"{block}[facing={self.facing()},conditional={self.rng.choice(['true', 'false'])}]"
            elif kind == "bulb":
                self.cells[p] = f"{self.rng.choice(['waxed_copper_bulb', 'waxed_weathered_copper_bulb'])}[lit={self.rng.choice(['true', 'false'])},powered={powered}]"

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
    if profile == "actuators":
        plane.actuators()
    events = plane.inputs(ticks)
    place = "all" if profile == "basic" or rng.random() < (0.6 if profile == "actuators" else 0.4) else "strict"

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
