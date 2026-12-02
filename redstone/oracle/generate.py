"""Seeded random cases, one block thick in a vertical plane, and the slots they are packed in.

The fluids profile adds water, lava, waterlogged blocks, cauldrons and bucket dispensers, and
walls each case in: obsidian sheets on both sides of the plane and a ring at the edge of its box,
so the fluid stays in the box (pistons cannot move obsidian). Its box is three cells thick.

The `inputs` profile adds levers, buttons, pressure plates, lightning rods and tripwire lines,
and inputs that flip them by setblock as Rig.use does. A tripwire hook scans 41 cells along its
row, so its cases stand STRIDE slots (45 cells) apart along that row.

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
                     "magma_block", "waxed_copper_grate[waterlogged=true]"],
          "actuators": ["stone", "smooth_stone", "glass", "dirt", "note_block", "redstone_lamp", "redstone_ore", "waxed_copper_grate",
                        "waxed_copper_bulb", "waxed_oxidized_copper_bulb", "potent_sulfur", "creaking_heart", "command_block"]}
PAYLOADS = {"full": ["stone", "slime_block", "honey_block", "redstone_block", "observer", "glass", "target", "note_block",
                     "obsidian", "redstone_lamp", "oak_leaves[persistent=true]"],
            "basic": ["stone", "cobblestone", "redstone_block", "glass", "obsidian"],
            "fluids": ["stone", "slime_block", "honey_block", "redstone_block", "glass", "obsidian", "observer",
                       "stone_slab[type=bottom,waterlogged=true]", "stone_slab[type=top]", "mangrove_roots[waterlogged=true]",
                       "water_cauldron[level=3]", "oak_leaves[persistent=true,waterlogged=true]"],
            "actuators": ["stone", "slime_block", "redstone_block", "observer", "glass", "note_block", "redstone_lamp", "dirt",
                          "redstone_ore", "waxed_copper_grate", "waxed_exposed_copper_bulb", "oak_fence_gate", "zombie_head",
                          "big_dripleaf", "iron_door", "bell"]}
BUCKETS = ["water_bucket", "water_bucket", "lava_bucket", "bucket", "powder_snow_bucket"]
# Blocks of the actuators profile (redsim/src/blocks/actuator.rs) that stand on their own.
DOORS = ["oak_door", "iron_door", "waxed_copper_door", "spruce_door"]
GATES = ["oak_fence_gate", "crimson_fence_gate"]
HEADS = ["zombie_head", "dragon_head", "piglin_head", "player_head", "skeleton_skull"]
WALL_HEADS = ["zombie_wall_head", "piglin_wall_head", "creeper_wall_head"]
SOLIDS["inputs"], PAYLOADS["inputs"] = SOLIDS["full"], PAYLOADS["full"]
PULSES = (1, 2, 3, 4, 6, 10, 20)
WOODS = ["oak", "spruce", "birch", "jungle", "acacia", "cherry", "dark_oak", "pale_oak", "mangrove", "poplar", "bamboo",
         "crimson", "warped"]
BUTTONS = [f"{w}_button" for w in ["stone", "polished_blackstone", *WOODS]]
PLATES = [f"{w}_pressure_plate" for w in ["stone", "polished_blackstone", *WOODS, "light_weighted", "heavy_weighted"]]
RODS = ["waxed_lightning_rod", "waxed_exposed_lightning_rod", "waxed_weathered_lightning_rod", "waxed_oxidized_lightning_rod",
        "oxidized_lightning_rod"]
STRIDE = {"inputs": 3}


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
            kind = self.rng.choices(["dust", "repeater", "comparator", "torch"], [5, 3, 1 if self.profile != "basic" else 0, 1])[0]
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
        if self.profile != "basic":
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
                                         "bubble_column[drag=false]", "heavy_core[waterlogged=true]", "light[waterlogged=true]",
                                         f"waxed_lightning_rod[facing={self.facing()},waterlogged=true]",
                                         f"ender_chest[facing={self.facing(True)},waterlogged=true]",
                                         f"waxed_copper_trapdoor[facing={self.facing(True)},open=true,waterlogged=true]"])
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
    def solid(self, a: int, b: int) -> bool:
        return self.cells.get((a, b), "").split("[")[0] in SOLIDS["full"] or self.cells.get((a, b)) == "target"

    def attachments(self) -> None:
        """Levers, buttons, plates and rods on, under and beside solids in the plane."""
        along = AXIS[self.wall]
        for (a, b) in sorted(self.cells):
            if not self.solid(a, b) or self.rng.random() < 0.5:
                continue
            spots = [(0, 1, "floor", "up"), (0, -1, "ceiling", "down"), (1, 0, "wall", along[0]), (-1, 0, "wall", along[1])]
            da, db, face, away = self.rng.choice(spots)
            if not self.free(a + da, b + db):
                continue
            kind = self.rng.choice(["lever", "button", "plate", "rod"] if face == "floor" else ["lever", "button", "rod"])
            facing = away if face == "wall" else self.facing(True)
            self.cells[(a + da, b + db)] = {
                "lever": f"lever[face={face},facing={facing},powered=false]",
                "button": f"{self.rng.choice(BUTTONS)}[face={face},facing={facing},powered=false]",
                "plate": self.rng.choice(PLATES),
                "rod": f"{self.rng.choice(RODS)}[facing={away},powered=false]"}[kind]

    def tripwires(self) -> None:
        """A line of string between two hooks facing each other, each on a stone."""
        along = AXIS[self.wall]
        for _ in range(self.rng.randint(0, 2)):
            n, b, a0 = self.rng.randint(1, 4), self.rng.randrange(CORE[1]), self.rng.randrange(CORE[0])
            line = list(range(a0, a0 + n + 4))
            if line[-1] >= CORE[0] or not all(self.free(a, b) for a in line):
                continue
            self.cells[(line[0], b)] = self.cells[(line[-1], b)] = "stone"
            self.cells[(line[1], b)] = f"tripwire_hook[facing={along[0]}]"
            self.cells[(line[-2], b)] = f"tripwire_hook[facing={along[1]}]"
            for a in line[2:-2]:
                self.cells[(a, b)] = "tripwire"

    def flips(self, ticks: int) -> list[tuple[int, tuple[int, int], str]]:
        """Commands that work the inputs: a lever or button set powered or not, a plate's
        signal, a rod set powered where it was not, a target's power, a string broken or
        disarmed, a support swapped for another solid (which updates its neighbours)."""
        out = []
        for p, state in sorted(self.cells.items()):
            name = state.split("[")[0]
            if self.rng.random() < 0.3:
                continue
            t = self.rng.randint(1, ticks // 2)
            if name == "lever" or name.endswith("_button"):
                for _ in range(self.rng.randint(1, 3)):
                    if t >= ticks - 4:
                        break
                    state = state.replace("powered=false", "powered=#").replace("powered=true", "powered=false").replace(
                        "powered=#", "powered=true")
                    out.append((t, p, state))
                    t += self.rng.choice((*PULSES, 30))
            elif name.endswith("_pressure_plate"):
                weighted = "weighted" in name
                for on in (True, False):
                    out.append((t, p, f"{name}[power={self.rng.randint(1, 15) if on else 0}]" if weighted else
                                f"{name}[powered={str(on).lower()}]"))
                    t += self.rng.choice(PULSES)
                    if t >= ticks - 4:
                        break
            elif name.endswith("lightning_rod"):
                if self.rng.random() < 0.5:
                    out.append((t, p, "air"))
                    t += 1
                out.append((t, p, state.replace("powered=false", "powered=true")))
            elif name == "target":
                out.append((t, p, f"target[power={self.rng.randint(1, 15)}]"))
                if t + 20 < ticks - 4:
                    out.append((t + self.rng.randint(1, 20), p, "target[power=0]"))
            elif name == "tripwire":
                if self.rng.random() < 0.3:
                    out.append((t, p, "tripwire[attached=true,disarmed=true]"))
                    t += self.rng.randint(1, 4)
                out.append((t, p, "air"))
            elif name in ("stone", "cobblestone", "smooth_stone") and self.rng.random() < 0.3:
                out.append((t, p, self.rng.choice([n for n in ("stone", "cobblestone", "smooth_stone") if n != name])))
        return [e for e in out if e[0] < ticks - 2]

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
    if profile == "inputs":
        plane.tripwires()
    plane.floors()
    plane.pistons()
    plane.surface()
    plane.extras()
    if profile == "fluids":
        plane.fluids()
        ring = plane.walls()
    if profile == "inputs":
        plane.attachments()
    if profile == "actuators":
        plane.actuators()
    events = plane.inputs(ticks)
    if profile == "inputs":
        flipped = plane.flips(ticks)
        taken = {(t, cell) for t, cell, _ in flipped}
        events = [e for e in events if (e[0], e[1]) not in taken] + flipped
    place = "all" if profile == "basic" or rng.random() < (0.6 if profile == "actuators" else 0.4) else "strict"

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


def slots(wall: str, stride: int = 1) -> list[tuple[int, int, int]]:
    """Origins for cases along `wall`, in a fixed order: walls along x fill the west half of the
    arena, stacked along z; walls along z the east half, stacked along x. With a stride, only
    every stride-th slot along the wall."""
    (ox, oy, oz), (sx, sy, sz) = ARENA
    edge = MARGIN + 1
    along, up, across = CORE[0] + 2 * MARGIN + GAP, CORE[1] + 2 * MARGIN + GAP, 1 + 2 * MARGIN + GAP
    half = sx // 2
    if wall == "x":
        return [(ox + edge + a * along, oy + edge + b * up, oz + edge + n * across)
                for n in range(sz // across) for b in range(sy // up) for a in range(0, half // along, stride)]
    return [(ox + half + edge + n * across, oy + edge + b * up, oz + edge + a * along)
            for n in range(half // across) for b in range(sy // up) for a in range(0, sz // along, stride)]


def batch(seed: int, count: int, profile: str = "full", ticks: int = 60) -> list[dict]:
    """`count` cases, alternating walls, each in its own slot; the same seed gives the same cases."""
    free = {wall: iter(slots(wall, STRIDE.get(profile, 1))) for wall in "xz"}
    return [case(seed * 1_000_003 + i, next(free["xz"[i % 2]]), "xz"[i % 2], profile, ticks) for i in range(count)]
