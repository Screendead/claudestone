"""Seeded random cases, one block thick in a vertical plane, and the slots they are packed in.

The `inputs` profile adds levers, buttons, pressure plates, lightning rods and tripwire lines,
and inputs that flip them by setblock as Rig.use does. A tripwire hook scans 41 cells along its
row, so its cases stand STRIDE slots (45 cells) apart along that row. The `sculk` profile adds
sculk sensors of both kinds, amethyst and wool to it; a tuned sensor hears 16 blocks,
so its cases also stand 30 cells apart vertically and 24 across.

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
# "rails": the full profile's blocks that redsim ports, with rails laid on the floors and
# carried by pistons.
SOLIDS["rails"] = [b for b in SOLIDS["full"] if b != "target"]
PAYLOADS["rails"] = [b for b in PAYLOADS["full"] if b != "target"] + ["powered_rail", "rail"]
RAILS = ["powered_rail", "powered_rail", "activator_rail", "rail", "detector_rail"]
SOLIDS["inputs"], PAYLOADS["inputs"] = SOLIDS["full"], PAYLOADS["full"]
SOLIDS["sculk"], PAYLOADS["sculk"] = SOLIDS["full"] + ["white_wool", "amethyst_block"], PAYLOADS["full"] + ["white_wool"]
# The plain profile adds blocks with no redstone role of their own: plain solids, shapes that
# follow their neighbours, blocks that break when pushed or when their support goes, blocks
# that fall, and heads that take power.
PLAIN = ["lime_wool", "orange_terracotta", "soul_sand", "mud", "iron_ore", "tinted_glass", "glowstone", "hay_block",
         "crying_obsidian", "podzol", "red_mushroom_block", "oak_fence", "nether_brick_fence", "cobblestone_wall",
         "glass_pane", "iron_bars", "smooth_stone_slab[type=top]", "smooth_stone_slab[type=bottom]",
         "lime_glazed_terracotta[facing=north]", "white_carpet", "skeleton_skull"]
# Target blocks are left out: the simulator does not port them, so they would refuse the case.
SOLIDS["plain"] = [b for b in SOLIDS["full"] if b != "target"] + PLAIN + ["stairs"] * 2
PAYLOADS["plain"] = [b for b in PAYLOADS["full"] if b != "target"] + PLAIN + ["stairs", "torch", "lantern",
                                                                            "scaffolding[distance=0]"]
# On top of a solid, besides dust and diodes. Blocks that fall only here, where they stand at
# first, and an obsidian floor under the core keeps a falling block, an entity no shell sees,
# out of the cases below.
ON_TOP = ["white_carpet", "torch", "lantern", "poppy", "oak_sign", "white_banner", "skeleton_skull", "sand", "gravel",
          "white_concrete_powder", "dragon_egg", "stairs", "oak_fence", "cobblestone_wall", "glass_pane", "scaffolding[distance=0]"]
PROFILES = ("full", "basic", "inputs", "actuators", "sculk", "rails", "rail_floor", "plain")
PULSES = (1, 2, 3, 4, 6, 10, 20)
WOODS = ["oak", "spruce", "birch", "jungle", "acacia", "cherry", "dark_oak", "pale_oak", "mangrove", "poplar", "bamboo",
         "crimson", "warped"]
BUTTONS = [f"{w}_button" for w in ["stone", "polished_blackstone", *WOODS]]
PLATES = [f"{w}_pressure_plate" for w in ["stone", "polished_blackstone", *WOODS, "light_weighted", "heavy_weighted"]]
RODS = ["waxed_lightning_rod", "waxed_exposed_lightning_rod", "waxed_weathered_lightning_rod", "waxed_oxidized_lightning_rod",
        "oxidized_lightning_rod"]
FAMILY = ("inputs", "sculk")
# Slots skipped between cases: along the wall, up, across.
STRIDE = {"inputs": (3, 1, 1), "sculk": (3, 2, 3)}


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

    def flat(self) -> str:
        """The rail shape that lies along the plane."""
        return "east_west" if self.wall == "x" else "north_south"

    def oriented(self, block: str) -> str:
        if block.endswith("rail"):
            return f"{block}[shape={self.flat()}]"
        if block == "observer":
            return f"observer[facing={self.facing()}]"
        if block == "stairs":
            return (f"{self.rng.choice(['stone_stairs', 'oak_stairs'])}[facing={self.rng.choice(['north', 'south', 'east', 'west'])},"
                    f"half={self.rng.choice(['top', 'bottom'])}]")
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
                    self.cells[(a, b)] = self.oriented(self.rng.choice(SOLIDS[self.profile]))

    def surface(self) -> None:
        """Dust, diodes and torches on top of what is there."""
        along = AXIS[self.wall]
        shapes = ["", f"[{along[0]}=side,{along[1]}=side]", "[east=side,north=side,south=side,west=side]"]
        for (a, b) in sorted(self.cells):
            if not self.free(a, b + 1) or "[" in self.cells[(a, b)] or self.rng.random() < 0.35:
                continue
            kind = self.rng.choices(["dust", "repeater", "comparator", "torch", "plain"],
                                    [5, 3, 0 if self.profile == "basic" else 1, 1, 4 if self.profile == "plain" else 0])[0]
            if kind == "plain":
                self.cells[(a, b + 1)] = self.oriented(self.rng.choice(ON_TOP))
                continue
            self.cells[(a, b + 1)] = {
                "dust": "redstone_wire" + self.rng.choice(shapes),
                "repeater": f"repeater[facing={self.facing(True)},delay={self.rng.randint(1, 4)}]",
                "comparator": f"comparator[facing={self.facing(True)},mode={self.rng.choice(['compare', 'subtract'])}]",
                "torch": "redstone_torch"}[kind]

    def rails(self) -> None:
        """Rails on top of floors: flat, or climbing onto a block beside them, now and then
        turned across the plane, and some placed powered."""
        up, down = AXIS[self.wall]
        across = "north_south" if self.wall == "x" else "east_west"
        for (a, b) in sorted(self.cells):
            if not self.free(a, b + 1) or "[" in self.cells[(a, b)] or self.rng.random() < 0.3:
                continue
            kind = self.rng.choice(RAILS)
            shape = self.flat()
            if (a + 1, b + 1) in self.cells and self.rng.random() < 0.7:
                shape = f"ascending_{up}"
            elif (a - 1, b + 1) in self.cells and self.rng.random() < 0.7:
                shape = f"ascending_{down}"
            elif self.rng.random() < 0.1:
                shape = across
            powered = f",powered={str(self.rng.random() < 0.25).lower()}" if kind != "rail" else ""
            self.cells[(a, b + 1)] = f"{kind}[shape={shape}{powered}]"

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
            parts += [f"observer[facing={self.facing()}]", f"observer[facing={self.facing()}]", "note_block",
                      *{"rails": [], "plain": ["glowstone"]}.get(self.profile, ["target"]),
                      f"iron_trapdoor[facing={self.facing(True)},half={self.rng.choice(['top', 'bottom'])}]"]
        if self.profile == "plain":
            side = self.facing(True)
            parts += [f"wall_torch[facing={side}]", f"ladder[facing={side}]", f"oak_wall_sign[facing={side}]",
                      f"skeleton_wall_skull[facing={side}]", "lantern[hanging=true]", "dirt_path"]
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
    def solid(self, a: int, b: int) -> bool:
        return self.cells.get((a, b), "").split("[")[0] in SOLIDS["full"] or self.cells.get((a, b)) == "target"

    def sensors(self) -> None:
        """Sculk sensors of both kinds (the tuned one facing along the wall), some beside amethyst."""
        along = AXIS[self.wall]
        for _ in range(self.rng.randint(1, 3)):
            if (p := self.spot()) is None:
                return
            phase = self.rng.choice(["inactive", "inactive", "inactive", "cooldown"])
            if self.rng.random() < 0.5:
                self.cells[p] = f"sculk_sensor[sculk_sensor_phase={phase}]"
            else:
                self.cells[p] = f"calibrated_sculk_sensor[facing={self.rng.choice(along)},sculk_sensor_phase={phase}]"
            a, b = p
            for da, db in self.rng.sample(list(self.dirs.values()), self.rng.randint(0, 2)):
                if self.free(a + da, b + db):
                    self.cells[(a + da, b + db)] = self.rng.choice(["amethyst_block", "white_wool", "redstone_wire"])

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
                         if (a + da, b + db) not in self.cells
                         and -MARGIN <= a + da < CORE[0] + MARGIN and -MARGIN <= b + db < CORE[1] + MARGIN})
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
    if profile in FAMILY:
        plane.tripwires()
    if profile == "sculk":
        plane.sensors()
    plane.floors()
    plane.pistons()
    if profile == "rails":
        plane.rails()
    plane.surface()
    plane.extras()
    if profile == "plain":
        for a in range(-MARGIN, CORE[0] + MARGIN):
            plane.cells[(a, -1)] = "obsidian"
    if profile in FAMILY:
        plane.attachments()
    if profile == "actuators":
        plane.actuators()
    events = plane.inputs(ticks)
    if profile in FAMILY:
        flipped = plane.flips(ticks)
        taken = {(t, cell) for t, cell, _ in flipped}
        events = [e for e in events if (e[0], e[1]) not in taken] + flipped
    place = "all" if profile == "basic" or rng.random() < (0.6 if profile == "actuators" else 0.4) else "strict"

    def pos(a, b):
        return [a, b, 0] if wall == "x" else [0, b, a]

    # One cell thick: nothing in it moves across the plane, and the shell on either side would show it.
    lo, hi = pos(-MARGIN, -MARGIN), pos(CORE[0] - 1 + MARGIN, CORE[1] - 1 + MARGIN)
    return {"origin": list(origin), "place": place, "ticks": ticks, "seed": seed, "wall": wall,
            "blocks": sorted([*pos(a, b), state] for (a, b), state in plane.cells.items()),
            "inputs": sorted([t, *pos(*cell), state, False] for t, cell, state in events), "box": [lo, hi]}


def slots(wall: str, stride: tuple[int, int, int] = (1, 1, 1)) -> list[tuple[int, int, int]]:
    """Origins for cases along `wall`, in a fixed order: walls along x fill the west half of the
    arena, stacked along z; walls along z the east half, stacked along x. With a stride, only
    every stride-th slot along the wall, up and across."""
    (ox, oy, oz), (sx, sy, sz) = ARENA
    edge = MARGIN + 1
    along, up, across = CORE[0] + 2 * MARGIN + GAP, CORE[1] + 2 * MARGIN + GAP, 1 + 2 * MARGIN + GAP
    half = sx // 2
    if wall == "x":
        return [(ox + edge + a * along, oy + edge + b * up, oz + edge + n * across)
                for n in range(0, sz // across, stride[2]) for b in range(0, sy // up, stride[1])
                for a in range(0, half // along, stride[0])]
    return [(ox + half + edge + n * across, oy + edge + b * up, oz + edge + a * along)
            for n in range(0, half // across, stride[2]) for b in range(0, sy // up, stride[1])
            for a in range(0, sz // along, stride[0])]


RAIL_SHAPES = ["north_south", "east_west", "ascending_east", "ascending_west", "ascending_north", "ascending_south"]
CURVES = ["south_east", "south_west", "north_west", "north_east"]
FLOOR = 7


def floor_case(seed: int, origin, ticks: int = 60) -> dict:
    """Rails of every kind and shape on a flat stone floor, with raised stones for slopes:
    corners and junctions need neighbours on both axes, which a plane cannot give. Inputs set
    rails, redstone blocks and air on the floor and take floor blocks away, all with updates."""
    rng = random.Random(f"{seed}/rail_floor")
    cells = {(x, 0, z): "stone" for x in range(FLOOR) for z in range(FLOOR)}
    raised = {(x, z) for x in range(FLOOR) for z in range(FLOOR) if rng.random() < 0.12}
    for x, z in raised:
        cells[(x, 1, z)] = "stone"

    def rail() -> str:
        kind = rng.choice(RAILS)
        shape = rng.choice(RAIL_SHAPES + (CURVES if kind == "rail" else []))
        powered = f",powered={str(rng.random() < 0.25).lower()}" if kind != "rail" else ""
        return f"{kind}[shape={shape}{powered}]"

    for x in range(FLOOR):
        for z in range(FLOOR):
            y = 2 if (x, z) in raised else 1
            if rng.random() < 0.55:
                cells[(x, y, z)] = rail()
            elif rng.random() < 0.08:
                cells[(x, y, z)] = rng.choice(["redstone_block", "redstone_torch", "redstone_wire"])
    inputs = []
    for _ in range(rng.randint(2, 8)):
        x, z, t = rng.randrange(FLOOR), rng.randrange(FLOOR), rng.randint(1, ticks - 8)
        y = 2 if (x, z) in raised else 1
        what = rng.choices(["rail", "redstone_block", "air", "floor"], [4, 3, 2, 1])[0]
        if what == "rail":
            inputs.append((t, x, y, z, rng.choice(RAILS)))
        elif what == "floor":
            inputs.append((t, x, y - 1, z, "air"))
        else:
            inputs.append((t, x, y, z, what))
    place = "all" if rng.random() < 0.5 else "strict"
    return {"origin": list(origin), "place": place, "ticks": ticks, "seed": seed, "wall": "floor",
            "blocks": sorted([*p, state] for p, state in cells.items()),
            "inputs": sorted([t, x, y, z, state, False] for t, x, y, z, state in inputs),
            "box": [[-MARGIN, -MARGIN, -MARGIN], [FLOOR - 1 + MARGIN, 2 + MARGIN, FLOOR - 1 + MARGIN]]}


def floor_slots() -> list[tuple[int, int, int]]:
    (ox, oy, oz), (sx, sy, sz) = ARENA
    edge = MARGIN + 1
    across, up = FLOOR + 2 * MARGIN + GAP, 3 + 2 * MARGIN + GAP
    return [(ox + edge + a * across, oy + edge + b * up, oz + edge + c * across)
            for b in range(sy // up) for c in range(sz // across) for a in range(sx // across)]


def batch(seed: int, count: int, profile: str = "full", ticks: int = 60) -> list[dict]:
    """`count` cases, alternating walls, each in its own slot; the same seed gives the same cases."""
    if profile == "rail_floor":
        return [floor_case(seed * 1_000_003 + i, o, ticks) for i, o in zip(range(count), floor_slots())]
    free = {wall: iter(slots(wall, STRIDE.get(profile, (1, 1, 1)))) for wall in "xz"}
    return [case(seed * 1_000_003 + i, next(free["xz"[i % 2]]), "xz"[i % 2], profile, ticks) for i in range(count)]
