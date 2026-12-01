"""Seeded random cases, one block thick in a vertical plane, and the slots they are packed in.

A wall along x and a wall along z are different tests: neighbour updates go west, east,
down, up, north, south. Every piston, observer and diode faces within the plane, so a case's
blocks stay in it.

Packing: a case's box is its core grown by MARGIN (how far its signals and updates reach
into the air around it) and boxes stand GAP apart, so nothing one case powers, updates or
reads belongs to another. A block that leaves a box trips the wire in the shell around it.

Profiles `full` and `basic` are the calibration's: their draws must not change. The tiers
`logic`, `piston` and `door` hold only blocks the Rust simulator ports, each tier with the
one before it: `logic` is dust, diodes, torches, lamps and note blocks on solids; `piston`
adds pistons, extenders and facing pairs; `door` adds slime, honey, observers, leaves, logs
and trapdoors, and the pieces doors are made of (`mechanisms`). The tiers with pistons have
a 12 x 12 core, so that a piston can meet its push limit, and capture one cell either side of
the plane instead of two.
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
          "logic": ["stone", "cobblestone", "smooth_stone", "glass", "obsidian", "redstone_lamp", "note_block"],
          "piston": ["stone", "cobblestone", "smooth_stone", "glass", "obsidian", "redstone_lamp", "note_block"],
          "door": ["stone", "stone", "smooth_stone", "glass", "obsidian", "redstone_lamp", "note_block", "oak_log",
                   "oak_leaves[persistent=true]", "slime_block", "honey_block"]}
PAYLOADS = {"full": ["stone", "slime_block", "honey_block", "redstone_block", "observer", "glass", "target", "note_block",
                     "obsidian", "redstone_lamp", "oak_leaves[persistent=true]"],
            "basic": ["stone", "cobblestone", "redstone_block", "glass", "obsidian"],
            "piston": ["stone", "cobblestone", "redstone_block", "glass", "obsidian", "redstone_lamp", "note_block"],
            "door": ["stone", "stone", "slime_block", "honey_block", "redstone_block", "observer", "glass", "note_block",
                     "obsidian", "redstone_lamp", "oak_leaves[persistent=true]"]}
TIERS = ("logic", "piston", "door")
CORES = {"piston": (12, 12), "door": (12, 12)}
MOVABLE = {"piston": ["stone", "stone", "glass", "redstone_block", "redstone_lamp", "note_block"],
           "door": ["stone", "stone", "glass", "redstone_block", "slime_block", "honey_block", "note_block", "oak_log"]}
PULSES = (1, 2, 3, 4, 6, 10, 20)


class Plane:
    def __init__(self, wall: str, rng: random.Random, profile: str):
        self.wall, self.rng, self.profile = wall, rng, profile
        self.core = CORES.get(profile, CORE)
        self.wanted: list[tuple[int, int]] = []  # pistons that must get an input beside them
        self.cells: dict[tuple[int, int], str] = {}
        self.dirs = {AXIS[wall][0]: (1, 0), AXIS[wall][1]: (-1, 0), "up": (0, 1), "down": (0, -1)}

    def free(self, a: int, b: int) -> bool:
        return 0 <= a < self.core[0] and 0 <= b < self.core[1] and (a, b) not in self.cells

    def boxed(self, a: int, b: int) -> bool:
        return -MARGIN <= a < self.core[0] + MARGIN and -MARGIN <= b < self.core[1] + MARGIN

    def spot(self) -> tuple[int, int] | None:
        for _ in range(20):
            p = (self.rng.randrange(self.core[0]), self.rng.randrange(self.core[1]))
            if p not in self.cells:
                return p
        return None

    def facing(self, horizontal: bool = False) -> str:
        return self.rng.choice(AXIS[self.wall] if horizontal else list(self.dirs))

    def oriented(self, block: str) -> str:
        return f"observer[facing={self.facing()}]" if block == "observer" else block

    def floors(self) -> None:
        for _ in range(self.rng.randint(3, 7) if self.profile in CORES else self.rng.randint(2, 4)):
            b, a0, n = self.rng.randrange(self.core[1] - 1), self.rng.randrange(self.core[0] - 1), self.rng.randint(2, 6)
            for a in range(a0, min(a0 + n, self.core[0])):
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
        for _ in range(self.rng.randint(2, 6) if self.profile in CORES else self.rng.randint(1, 4)):
            if (p := self.spot()) is None:
                return
            facing = self.facing()
            da, db = self.dirs[facing]
            load = self.rng.randint(0, 3)
            # The pushed line ends one cell further than it starts: keep that inside the box.
            end = (p[0] + da * (load + 2), p[1] + db * (load + 2))
            if not self.boxed(*end):
                load = 0
            line = [(p[0] + da * i, p[1] + db * i) for i in range(1, load + 1)]
            if not all(self.free(*q) for q in line):
                line = []
            self.cells[p] = f"{self.rng.choice(['piston', 'sticky_piston'])}[facing={facing},extended=false]"
            for q in line:
                self.cells[q] = self.oriented(self.rng.choice(PAYLOADS[self.profile]))

    def put(self, cells: dict[tuple[int, int], str]) -> bool:
        """Place all of `cells` if every one is free."""
        if not all(self.free(*q) for q in cells):
            return False
        self.cells.update(cells)
        return True

    def piston(self, facing: str, sticky: float = 0.5) -> str:
        return f"{'sticky_piston' if self.rng.random() < sticky else 'piston'}[facing={facing},extended=false]"

    def mechanisms(self) -> None:
        """What doors are made of, for the tiers with pistons: an extender (a piston that
        pushes a piston), two pistons facing each other across a gap, a power source where only
        quasi-connectivity reaches a piston, and in `door` a sticky piston with a slime or
        honey sheet beside its line and an observer that watches a cell and fires a piston."""
        door = self.profile == "door"
        kinds = ["extender", "pair", "qc", "clash"] + (["sheet", "sheet", "observer", "watchers", "watchers"] if door else [])
        for _ in range(self.rng.randint(3, 7) if door else self.rng.randint(2, 5)):
            if (p := self.spot()) is None:
                return
            kind, facing = self.rng.choice(kinds), self.facing()
            da, db = self.dirs[facing]
            sa, sb = db, da  # across the facing, within the plane
            back = next(f for f, d in self.dirs.items() if d == (-da, -db))

            def at(i: int, j: int = 0) -> tuple[int, int]:
                return (p[0] + da * i + sa * j, p[1] + db * i + sb * j)

            payload = self.oriented(self.rng.choice(PAYLOADS[self.profile]))
            if kind == "extender":
                cells = {at(0): self.piston(facing), at(1): self.piston(facing, 0.7)}
                if self.rng.random() < 0.7:
                    cells[at(2)] = payload
                self.put(cells)
            elif kind == "pair":
                gap = self.rng.randint(1, 3)
                cells = {at(0): self.piston(facing), at(gap + 1): self.piston(back)}
                for i in self.rng.sample(range(1, gap + 1), self.rng.randint(0, gap)):
                    cells[at(i)] = self.oriented(self.rng.choice(PAYLOADS[self.profile]))
                self.put(cells)
            elif kind == "qc":
                source = self.rng.choice(["redstone_block", "redstone_block", "redstone_torch", f"observer[facing={self.facing()}]"]
                                         if door else ["redstone_block", "redstone_block", "redstone_torch"])
                above = (p[0], p[1] + 1)
                where = self.rng.choice([(above[0] + 1, above[1]), (above[0] - 1, above[1]), (above[0], above[1] + 1)])
                self.put({p: self.piston(facing), where: source})
            elif kind == "sheet":
                glue = self.rng.choice(["slime_block", "honey_block"])
                cells = {at(0): self.piston(facing, 0.9), at(1): glue}
                for i, j in self.rng.sample([(1, 1), (1, -1), (2, 0), (2, 1), (2, -1), (1, 2), (1, -2), (3, 0), (3, 1), (2, 2)],
                                            self.rng.randint(1, 6)):
                    cells[at(i, j)] = self.oriented(self.rng.choice([glue, "slime_block", "honey_block", *PAYLOADS[self.profile]]))
                self.put(cells)
            elif kind == "clash":
                # Two pistons at right angles push their blocks into one cell.
                side = self.rng.choice([1, -1])
                cells = {at(-2): self.piston(facing), at(-1): self.rng.choice(MOVABLE[self.profile]),
                         at(0, 2 * side): self.piston(next(f for f, d in self.dirs.items() if d == (-sa * side, -sb * side))),
                         at(0, side): self.rng.choice(MOVABLE[self.profile])}
                self.put(cells)
            elif kind == "watchers":
                # Observers on two sides of one cell, each with a piston at its back.
                (i1, j1), (i2, j2) = self.rng.choice([((1, 0), (-1, 0)), ((0, 1), (0, -1)), ((1, 0), (0, 1)), ((-1, 0), (0, -1))])
                toward = {d: f for f, d in self.dirs.items()}
                cells = {at(i1, j1): f"observer[facing={toward[(-(da * i1 + sa * j1), -(db * i1 + sb * j1))]}]",
                         at(i2, j2): f"observer[facing={toward[(-(da * i2 + sa * j2), -(db * i2 + sb * j2))]}]",
                         at(2 * i1, 2 * j1): self.piston(self.facing()), at(2 * i2, 2 * j2): self.piston(self.facing())}
                if (middle := self.rng.choice([None, "redstone_wire", payload, self.piston(self.facing())])) and not (
                        middle == "redstone_wire" and (p[0], p[1] - 1) not in self.cells):
                    cells[p] = middle
                self.put(cells)
            else:
                # The observer looks along `facing`; its output, behind it, meets a piston.
                watched = self.rng.choice([None, None, "redstone_wire", self.piston(self.facing()), payload])
                cells = {at(0): f"observer[facing={facing}]", at(-1): self.piston(self.facing())}
                if watched and not (watched == "redstone_wire" and facing in ("up", "down")):
                    cells[at(1)] = watched
                self.put(cells)

    def row(self) -> None:
        """A piston at one edge of the box with 9 to 13 blocks in front of it: 12 is the most
        a piston pushes. It starts in the margin, so that 12 pushed blocks stay in the box."""
        facing = self.facing()
        da, db = self.dirs[facing]
        n = self.rng.choice([9, 11, 12, 12, 12, 13, 13])
        line = self.rng.randrange(self.core[1] if da else self.core[0])
        start = -1 if da + db > 0 else (self.core[0] if da else self.core[1])
        cells = [(start + da * i, line) if da else (line, start + db * i) for i in range(n + 1)]
        if any(q in self.cells for q in cells):
            return
        self.cells[cells[0]] = self.piston(facing)
        for q in cells[1:]:
            self.cells[q] = self.rng.choice(MOVABLE[self.profile])
        self.wanted.append(cells[0])

    def vacate(self) -> None:
        """A piston pushes a glue block with a plain block stuck to each side, so one move
        leaves two cells. An observer watches each, and the two pistons behind the observers
        push into one cell: which gets there depends on the order the left cells are updated in."""
        if (p := self.spot()) is None:
            return
        facing = self.facing()
        da, db = self.dirs[facing]
        sa, sb = db, da
        toward = {d: f for f, d in self.dirs.items()}

        def at(i: int, j: int = 0) -> tuple[int, int]:
            return (p[0] + da * i + sa * j, p[1] + db * i + sb * j)

        plain = [b for b in MOVABLE[self.profile] if b not in ("slime_block", "honey_block")]
        if self.put({at(0): self.piston(facing), at(1): self.rng.choice(["slime_block", "honey_block"]),
                     at(1, 1): self.rng.choice(plain), at(1, -1): self.rng.choice(plain),
                     at(0, 1): f"observer[facing={facing}]", at(0, -1): f"observer[facing={facing}]",
                     at(-1, 1): self.piston(toward[(-sa, -sb)]), at(-1, -1): self.piston(toward[(sa, sb)])}):
            self.wanted.append(at(0))

    def burnout(self) -> None:
        """A torch that turns itself off through the dust on its own block: it burns out."""
        if (p := self.spot()) is None:
            return
        side = self.rng.choice([1, -1])
        self.put({p: "stone", (p[0] + side, p[1]): f"redstone_wall_torch[facing={next(f for f, d in self.dirs.items() if d == (side, 0))}]",
                  (p[0] + side, p[1] + 1): "stone", (p[0], p[1] + 1): "redstone_wire"})

    def extras(self) -> None:
        parts = [f"redstone_wall_torch[facing={self.facing(True)}]", "redstone_block"]
        if self.profile in ("logic", "piston"):
            parts += ["note_block", "redstone_lamp"]
        elif self.profile == "door":
            parts += [f"observer[facing={self.facing()}]", f"observer[facing={self.facing()}]", "note_block",
                      f"iron_trapdoor[facing={self.facing(True)},half={self.rng.choice(['top', 'bottom'])}]",
                      f"oak_trapdoor[facing={self.facing(True)},half={self.rng.choice(['top', 'bottom'])}]"]
        elif self.profile == "full":
            parts += [f"observer[facing={self.facing()}]", f"observer[facing={self.facing()}]", "note_block", "target",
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


    def drives(self, ticks: int) -> list[tuple[int, tuple[int, int], str]]:
        """The tiers' inputs: two to four cells, most of them beside a piston, a dust or an
        observer, pulsed up to three times; half the pulses start on one of two shared ticks,
        so that several things change in the same tick."""
        def beside(cells) -> list[tuple[int, int]]:
            return sorted({(a + da, b + db) for (a, b) in cells for da, db in self.dirs.values()
                           if (a + da, b + db) not in self.cells and self.boxed(a + da, b + db)})

        sharp = [p for p, state in self.cells.items() if state.split("[")[0] in ("piston", "sticky_piston", "redstone_wire", "observer")]
        keen, other = beside(sharp), beside(self.cells)
        # A cell that touches two of them sets both off in one tick.
        twice = [c for c in keen if sum((c[0] + da, c[1] + db) in sharp for da, db in self.dirs.values()) >= 2]
        shared = [self.rng.randint(1, 12), self.rng.randint(8, 30)]
        out, taken = [], set()
        for n in range(max(self.rng.randint(2, 4), len(self.wanted))):
            pool = twice if twice and self.rng.random() < 0.3 else keen if keen and self.rng.random() < 0.7 else other
            if n < len(self.wanted):
                pool = beside([self.wanted[n]])
            pool = [c for c in pool if c not in taken]
            if not pool:
                continue
            cell = self.rng.choice(pool)
            taken.add(cell)
            t = self.rng.choice(shared) if self.rng.random() < 0.5 else self.rng.randint(1, 12)
            for _ in range(self.rng.randint(1, 3)):
                d = self.rng.choice(PULSES)
                if t + d >= ticks - 8:
                    break
                out += [(t, cell, "redstone_block"), (t + d, cell, "air")]
                t = self.rng.choice(shared) if self.rng.random() < 0.3 and shared[1] > t + d else t + d + self.rng.randint(1, 12)
        return out


def case(seed: int, origin, wall: str = "x", profile: str = "full", ticks: int = 60) -> dict:
    """A random case in a plane along `wall`, with its core's low corner at `origin`."""
    rng = random.Random(f"{seed}/{wall}/{profile}")
    plane = Plane(wall, rng, profile)
    if profile in CORES and rng.random() < 0.25:
        plane.row()
    if profile == "door" and rng.random() < 0.25:
        plane.vacate()
    if profile in TIERS and rng.random() < 0.1:
        plane.burnout()
    plane.floors()
    if profile != "logic":
        plane.pistons()
    if profile in CORES:
        plane.mechanisms()
    plane.surface()
    plane.extras()
    events = plane.drives(ticks) if profile in TIERS else plane.inputs(ticks)
    place = "all" if profile == "basic" or rng.random() < 0.4 else "strict"

    def pos(a, b):
        return [a, b, 0] if wall == "x" else [0, b, a]

    # One cell thick: nothing in it moves across the plane, and the shell on either side would show it.
    core = plane.core
    lo, hi = pos(-MARGIN, -MARGIN), pos(core[0] - 1 + MARGIN, core[1] - 1 + MARGIN)
    if profile in CORES:
        across = 2 if wall == "x" else 0
        lo[across], hi[across] = -1, 1
    return {"origin": list(origin), "place": place, "ticks": ticks, "seed": seed, "wall": wall,
            "blocks": sorted([*pos(a, b), state] for (a, b), state in plane.cells.items()),
            "inputs": sorted([t, *pos(*cell), state, False] for t, cell, state in events), "box": [lo, hi]}


def slots(wall: str, core: tuple[int, int] = CORE) -> list[tuple[int, int, int]]:
    """Origins for cases along `wall`, in a fixed order: walls along x fill the west half of the
    arena, stacked along z; walls along z the east half, stacked along x."""
    (ox, oy, oz), (sx, sy, sz) = ARENA
    edge = MARGIN + 1
    along, up, across = core[0] + 2 * MARGIN + GAP, core[1] + 2 * MARGIN + GAP, 1 + 2 * MARGIN + GAP
    half = sx // 2
    if wall == "x":
        return [(ox + edge + a * along, oy + edge + b * up, oz + edge + n * across)
                for n in range(sz // across) for b in range(sy // up) for a in range(half // along)]
    return [(ox + half + edge + n * across, oy + edge + b * up, oz + edge + a * along)
            for n in range(half // across) for b in range(sy // up) for a in range(sz // along)]


def batch(seed: int, count: int, profile: str = "full", ticks: int = 60) -> list[dict]:
    """`count` cases, alternating walls, each in its own slot; the same seed gives the same cases."""
    free = {wall: iter(slots(wall, CORES.get(profile, CORE))) for wall in "xz"}
    return [case(seed * 1_000_003 + i, next(free["xz"[i % 2]]), "xz"[i % 2], profile, ticks) for i in range(count)]
