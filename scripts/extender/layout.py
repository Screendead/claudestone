"""The whole extender: one input block, a falling-edge pulse generator and 13 delay chains, all below the floor.

Build coordinates as in stack.py (column x=0, z=0; floor y=0). Each side of the column is a vertical wall
in the column's plane: every driver's shelf (a repeater line at the driver's height) runs straight out,
and a dust staircase drops from the shelf's end to the board at y=-10, higher shelves ending further out.
On the board a trunk two cells beside the wall runs inward from the far end and feeds each staircase's
foot through a tap repeater, so no foot can feed back into the trunk. Under the board, at y=-12, rows
carry the input (up and down taps) and the pulse (pull taps) out to each trunk's far end, where a two-step
riser climbs to the trunk. The driver at y=-5 gives two pulses: one through its trunk tap, one through a
second tap on the far side of its foot, fed by its own line.

Every repeater's delay is solved so each driver's feeder (the repeater behind it) switches at the tick the
driver-level schedule (stack.schedule) asks for, shifted by one constant per input edge.

Mechanics relied on (docs/MECHANICS.md): piston_landed_powered_extends_next_tick, pull_origin_air_at_event,
sticky_piston_short_pulse_drops_block, piston_quasi_connectivity_bud and piston_qc_shared_side_input for the
stack; repeater_extends_short_pulses (an 8 gt pulse passes delays 1-4 unchanged); dust_diagonal_cut_needs_conductor
(every staircase corner stays air); weak_powered_block_skips_dust (rows pass under the board's supports);
dust_update_order_locational (no driver is fed by a same-tick dust race); honey_block_does_not_conduct.
"""

from dataclasses import dataclass, field
import json
from itertools import product
from pathlib import Path

from redstone.build import Build
from redstone.fileformat import Spec
from redstone.rotate import rotate_pos, rotate_state
from scripts.extender import stack

Y_B = -10   # board: trunks, taps, staircase feet
Y_D = -12   # rows, the input line and the pulse generator
NAME = {(1, 0): "east", (-1, 0): "west", (0, 1): "south", (0, -1): "north"}
DUST = "redstone_wire[north=side,south=side,east=side,west=side]"
SUPPORT = "stone"
MAXD = 4  # repeater delays 1..4; pulses are 8 gt wide, so no repeater lengthens them

# side -> outward axis, the perpendicular toward its trunk, its chains from the lowest driver up
SIDES = {
    "up": ((1, 0), (0, 1), ["u1", "u2", "u3", "u4"]),
    "dn": ((0, 1), (-1, 0), ["d1", "d2", "d3", "d4"]),
    "px": ((-1, 0), (0, -1), ["px7", "px5", "px3"]),
    "pz": ((0, -1), (1, 0), ["pz6", "pz4"]),
}
EDGE = {"up": "rise", "dn": "fall", "px": "fall", "pz": "fall"}
GEN = 3  # units of 2 gt from J to the comparator's output: side repeater, side repeater, comparator


@dataclass
class Params:
    G: int = 12
    first: int = 14
    s: int = 4
    plen: int = 8
    e1: dict = field(default_factory=lambda: {"up": 3, "dn": 5, "px": 5, "pz": 5})
    delta: int = 2       # extra shelf length per chain up a side
    gap_reps: int = 3    # trunk repeaters between two taps
    second: str = "late"  # which of px5's two pulses its second line gives
    every: dict = field(default_factory=lambda: {"up": 6, "dn": 6, "px": 1, "pz": 1})  # row repeater spacing


def targets(p: Params) -> dict:
    """Feeder switch time (gt) of each chain after its edge's zero, from the driver-level schedule."""
    sch = stack.schedule(p.G, p.first, p.s, p.plen)
    t = {}
    for when, name, on in sch["rise"]:
        if on and name.startswith("u"):
            t[name] = when
    for when, name, on in sch["fall"]:
        if not on and name.startswith("d"):
            t[name] = when
        if on and name.startswith("p"):
            t.setdefault(name, []).append(when) if name == "px5" else t.__setitem__(name, when)
    return t


class Layout:
    def __init__(self, p: Params):
        self.p = p
        self.blocks: dict = {}
        self.delay: dict = {}      # repeater position -> delay
        self.seg: dict = {}        # segment -> repeater positions
        self.chain: dict = {}      # chain -> its segments from the input to its feeder
        self.feet: dict = {}
        self.far: dict = {}

    # -- placing ---------------------------------------------------------------------------------
    def put(self, pos, state):
        old = self.blocks.get(pos)
        if old is not None and old != state:
            raise ValueError(f"{pos}: {old} vs {state}")
        self.blocks[pos] = state

    def under(self, pos, state=SUPPORT):
        below = (pos[0], pos[1] - 1, pos[2])
        if below not in self.blocks:
            self.blocks[below] = state
        elif self.blocks[below] not in (SUPPORT, "obsidian"):
            raise ValueError(f"{below}: support wanted under {pos}, found {self.blocks[below]}")

    def rep(self, seg, pos, flow, delay=1):
        """A repeater in segment `seg` whose signal flows in direction `flow` (dx, dz)."""
        self.put(pos, f"repeater[facing={NAME[(-flow[0], -flow[1])]}]")
        self.under(pos)
        self.delay[pos] = delay
        self.seg.setdefault(seg, []).append(pos)

    def dust(self, pos):
        self.put(pos, DUST)
        self.under(pos)

    def line(self, seg, cells, flows, reps):
        for i, c in enumerate(cells):
            if i in reps:
                self.rep(seg, c, flows(i))
            else:
                self.dust(c)

    # -- the parts ---------------------------------------------------------------------------------
    def build(self):
        for pos, state in stack.drivers().items():
            self.put(pos, state)
        for side, (ax, pv, chains) in SIDES.items():
            self.side(side, ax, pv, chains)
        self.sources()
        return self

    def side(self, side, ax, pv, chains):
        p = self.p
        C = lambda u, y, v: (u * ax[0] + v * pv[0], y, u * ax[1] + v * pv[1])
        inward = (-ax[0], -ax[1])
        toward_wall = (-pv[0], -pv[1])
        feet = {}
        for i, name in enumerate(chains):
            y = stack.DRIVERS[name][0][1]
            e = p.e1[side] + p.delta * i
            for u in range(e - 1, 1, -1):
                self.rep(f"shelf_{name}", C(u, y, 0), inward)
            for j in range(y - Y_B + 1):
                self.dust(C(e + j, y - j, 0))
            feet[e + y - Y_B] = name
        far = max(feet) + 2
        self.far[side] = far
        self.dust(C(far, Y_D, 4))
        self.dust(C(far, Y_B - 1, 3))
        self.dust(C(far, Y_B, 2))
        gap, gaps = 0, []
        row = f"row_{side}"
        for u in range(far - 1, min(feet) - 1, -1):
            if u in feet:
                name = feet[u]
                self.dust(C(u, Y_B, 2))
                tap = "tap5a" if name == "px5" else f"ex_{name}"
                self.rep(tap, C(u, Y_B, 1), toward_wall)
                gaps.append(f"gap_{side}{gap}")
                shelf = ["tap5a", "shelf_px5"] if name == "px5" else [tap, f"shelf_{name}"]
                self.chain[name] = [row] + list(gaps) + shelf
                self.feet[name] = C(u, Y_B, 0)
                gap += 1
            elif u == far - 1 or any(f < u <= f + p.gap_reps for f in feet):
                self.rep(f"gap_{side}{gap}", C(u, Y_B, 2), inward)
            else:
                self.dust(C(u, Y_B, 2))
        for name in chains:
            if name != "px5" and f"shelf_{name}" in self.seg:
                self.seg[f"ex_{name}"] += self.seg.pop(f"shelf_{name}")
                self.chain[name].remove(f"shelf_{name}")

    def sources(self):
        far = self.far
        north, south, east, west = (0, -1), (0, 1), (1, 0), (-1, 0)
        # the input block south of the dn riser; its line runs north along x=0 to J at (0, Y_D, 4)
        self.z_in = far["dn"] + 2
        cells = [(0, Y_D, z) for z in range(self.z_in - 1, 4, -1)]
        self.line("iline", cells, lambda i: north, {0, len(cells) - 1} | set(range(0, len(cells), 8)))
        self.put((0, Y_D, self.z_in), "stone")
        self.input_block = (0, Y_D, self.z_in)
        self.dust((0, Y_D, 4))
        # up row: east along z=4 to the up riser
        cells = [(x, Y_D, 4) for x in range(1, far["up"])]
        self.line("row_up", cells, lambda i: east, {0, 1} | set(range(2, len(cells), self.p.every["up"])))
        # dn row: west along z=4 to x=-4, then south along x=-4 to the dn riser
        cells = [(x, Y_D, 4) for x in (-1, -2, -3, -4)] + [(-4, Y_D, z) for z in range(5, far["dn"])]
        self.line("row_dn", cells, lambda i: west if i < 4 else south,
                  {0} | set(range(4, len(cells), self.p.every["dn"])))
        # pulse generator: J -> (0,Y_D,3); rear: two repeaters into a subtract comparator at (0,Y_D,0);
        # side: a repeater east, dust down x=2, a repeater west into the comparator's east side
        self.dust((0, Y_D, 3))
        self.rep("gen_rear", (0, Y_D, 2), north, 2)
        self.rep("gen_rear", (0, Y_D, 1), north, 4)
        self.put((0, Y_D, 0), "comparator[facing=south,mode=subtract]")
        self.under((0, Y_D, 0))
        self.rep("gen_side", (1, Y_D, 3), east)
        for z in (3, 2, 1, 0):
            self.dust((2, Y_D, z))
        self.rep("gen_side", (1, Y_D, 0), west)
        # pulse out of the comparator, north to the pulse junction (0, Y_D, -4)
        self.rep("pout", (0, Y_D, -1), north)
        for z in (-2, -3, -4):
            self.dust((0, Y_D, z))
        # px row: west along z=-4
        cells = [(-x, Y_D, -4) for x in range(1, far["px"])]
        self.line("row_px", cells, lambda i: west, set(range(0, len(cells), self.p.every["px"])))
        # px5's second line: west from the pulse line along z=-2, south along x=-6, west along z=6, north to a
        # riser climbing north at x5 and a tap south-to-north into px5's foot
        x5 = self.feet["px5"][0]
        legs = [([(x, Y_D, -2) for x in range(-1, -6, -1)], west), ([(-6, Y_D, z) for z in range(-1, 6)], south),
                ([(x, Y_D, 6) for x in range(-7, x5, -1)], west), ([(x5, Y_D, 5)], north)]
        corners = [(-6, Y_D, -2), (-6, Y_D, 6), (x5, Y_D, 6)]
        for i, (cells, flow) in enumerate(legs):
            for c in cells:
                self.rep("line2", c, flow)
            if i < len(corners):
                self.dust(corners[i])
        self.dust((x5, Y_D, 4))
        self.dust((x5, Y_B - 1, 3))
        self.dust((x5, Y_B, 2))
        self.rep("line2", (x5, Y_B, 1), north)
        # pz row: east along z=-4 to x=4, then north along x=4
        cells = [(x, Y_D, -4) for x in (1, 2, 3, 4)] + [(4, Y_D, -z) for z in range(5, far["pz"])]
        self.line("row_pz", cells, lambda i: east if i < 4 else north, {0} | set(range(4, len(cells), self.p.every["pz"])))
        self.chain["px5b"] = ["line2", "shelf_px5"]
        for name in SIDES["up"][2] + SIDES["dn"][2]:
            self.chain[name] = ["iline"] + self.chain[name]
        for name in SIDES["px"][2] + SIDES["pz"][2] + ["px5b"]:
            self.chain[name] = ["iline", "pout"] + self.chain[name]

    # -- delays ------------------------------------------------------------------------------------
    def n(self, seg):
        return len(self.seg.get(seg, []))

    def solve(self):
        """Choose every segment's total delay (units of 2 gt) so each chain meets its target."""
        p = self.p
        t = targets(p)
        px5 = sorted(t["px5"])
        t5, t5b = (px5[1], px5[0]) if p.second == "early" else (px5[0], px5[1])
        t = {**t, "px5": t5, "px5b": t5b}
        fixed = {"iline": self.n("iline"), "pout": self.n("pout")}
        base = {"rise": fixed["iline"], "fall": fixed["iline"]}
        pbase = fixed["iline"] + GEN + fixed["pout"]
        choice = {}
        windows = {}
        for side, (_, _, chains) in SIDES.items():
            gaps = sorted({g for c in chains for g in self.chain[c] if g.startswith("gap_")})
            row = "row_px" if side == "px" else f"row_{side}"
            b = pbase if side in ("px", "pz") else base[EDGE[side]]
            opts = []
            ranges = [range(self.n(g), MAXD * self.n(g) + 1) for g in gaps]
            for gv in product(*ranges):
                gd = dict(zip(gaps, gv))
                lo, hi = -10 ** 9, 10 ** 9
                for c in chains:
                    G_c = sum(gd.get(s, 0) for s in self.chain[c])
                    ex = [s for s in self.chain[c] if s.startswith(("ex_", "tap5a", "shelf_"))]
                    m = sum(self.n(s) for s in ex)
                    lo = max(lo, m - t[c] // 2 + G_c)
                    hi = min(hi, MAXD * m - t[c] // 2 + G_c)
                if lo <= hi:
                    opts.append((lo, hi, gd))
            if not opts:
                raise ValueError(f"{side}: no trunk delays fit")
            windows[side] = (b, row, opts)
        # w = Dh - base - row: each side's feasible Dh, then the smallest Dh every side of an edge meets
        feas = {}
        for side, (b, row, opts) in windows.items():
            rlo, got = self.n(row), {}
            for Dh in range(-150, 400):
                for lo, hi, gd in opts:
                    hit = next((w for w in range(lo, hi + 1) if rlo <= Dh - b - w <= MAXD * rlo
                                and self.second_ok(side, gd, w, Dh - b - w, t, pbase, Dh)), None)
                    if hit is not None:
                        got[Dh] = (hit, Dh - b - hit, gd)
                        break
            feas[side] = got
        best = {}
        for edge in ("rise", "fall"):
            sides = [sd for sd in SIDES if EDGE[sd] == edge]
            common = sorted(set.intersection(*(set(feas[sd]) for sd in sides)))
            if edge == "fall":
                # the up taps must fall no later than the down taps on the same piston
                need = max(best["rise"][0] * 2 + t[f"u{k}"] - t[f"d{k}"] for k in range(1, 5))
                common = [Dh for Dh in common if 2 * Dh >= need]
            if not common:
                spans = {sd: (min(feas[sd]), max(feas[sd])) if feas[sd] else None for sd in sides}
                raise ValueError(f"no constant for the {edge} edge: {spans}")
            best[edge] = (common[0], {sd: feas[sd][common[0]] for sd in sides})
        # the up taps must fall no later than the down taps on the same piston
        Du, Dr = best["rise"][0] * 2, best["fall"][0] * 2
        for k in range(4):
            if Du + t[f"u{k + 1}"] > Dr + t[f"d{k + 1}"]:
                raise ValueError(f"u{k + 1} falls after d{k + 1}: raise first")
        totals = {"iline": fixed["iline"], "pout": fixed["pout"]}
        for edge, (Dh, pick) in best.items():
            for side, (w, R, gd) in pick.items():
                totals.update(gd)
                b = windows[side][0]
                totals[f"row_{side}"] = R
                for c in SIDES[side][2]:
                    G_c = sum(gd.get(s, 0) for s in self.chain[c])
                    E = t[c] // 2 + w - G_c
                    if c == "px5":
                        self.px5_split(totals, E, t, pbase, Dh)
                    else:
                        totals[f"ex_{c}"] = E
        self.totals, self.D = totals, {"rise": Du, "fall": Dr}
        for seg, total in totals.items():
            self.spread(seg, total)
        return self

    def second_ok(self, side, gd, w, R, t, pbase, Dh):
        if side != "px":
            return True
        G5 = sum(gd.get(s, 0) for s in self.chain["px5"])
        E5 = t["px5"] // 2 + w - G5
        for shelf in range(self.n("shelf_px5"), MAXD * self.n("shelf_px5") + 1):
            tap = E5 - shelf
            L2 = t["px5b"] // 2 + Dh - pbase - shelf
            if 1 <= tap <= MAXD and self.n("line2") <= L2 <= MAXD * self.n("line2"):
                return True
        return False

    def px5_split(self, totals, E5, t, pbase, Dh):
        for shelf in range(self.n("shelf_px5"), MAXD * self.n("shelf_px5") + 1):
            tap = E5 - shelf
            L2 = t["px5b"] // 2 + Dh - pbase - shelf
            if 1 <= tap <= MAXD and self.n("line2") <= L2 <= MAXD * self.n("line2"):
                totals.update({"shelf_px5": shelf, "tap5a": tap, "line2": L2})
                return
        raise ValueError("px5 split")

    def spread(self, seg, total):
        reps = self.seg.get(seg, [])
        if not reps:
            assert total == 0, (seg, total)
            return
        q, r = divmod(total, len(reps))
        for i, pos in enumerate(reps):
            d = q + (1 if i < r else 0)
            assert 1 <= d <= MAXD, (seg, total, len(reps))
            self.delay[pos] = d

    # -- checks and output -------------------------------------------------------------------------
    def times(self) -> dict:
        """Each chain's feeder switch time (gt) after the input edge, from the placed delays."""
        out = {}
        for c, segs in self.chain.items():
            units = sum(self.delay[pos] for s in segs for pos in self.seg.get(s, []))
            if c.startswith("p"):
                units += GEN - 0  # comparator output; pout is counted in segs
            out[c] = 2 * units
        return out

    def states(self) -> dict:
        b = dict(self.blocks)
        for pos, d in self.delay.items():
            b[pos] = b[pos].replace("]", f",delay={d}]")
        return b



TIMELINE = Path(__file__).with_name("timeline.json")
CODE = {"M": "moving_piston", "E": "sticky_piston[facing=up,extended=true]",
        "p": "sticky_piston[facing=up,extended=false]", "h": "piston_head[facing=up,type=sticky]",
        "H": "honey_block", "Q": "quartz_block", "O": "obsidian", ".": "air"}
COLUMN_Y0 = -9  # the timeline's columns start at the obsidian under P1


def chunks(conds, limit=900):
    out, cur = [], ""
    for c in conds:
        if cur and len(cur) + len(c) + 1 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur} {c}".strip()
    return out + ([cur] if cur else [])


def full_spec(p: Params, lever: bool, name: str, turns: int = 0, cycles: int = 3,
              reload: bool = False) -> tuple[Spec, "Layout"]:
    """The whole build, its input a lever (clicked as a player does) or a fixture repeater, turned
    `turns` quarter turns. Its test runs `cycles` full cycles and checks, at every tick where the column
    changes and the tick before, every column cell against the timeline the game gave (timeline.json);
    at rest it checks every repeater's state, that nothing stands above the floor outside the column,
    and that nothing has moved 100 ticks later."""
    lay = Layout(p).build().solve()
    design = lay.states() | stack.column(True)
    xs = [q[0] for q in design]
    zs = [q[2] for q in design]
    floor = {}
    for x in range(min(xs), max(xs) + 1):
        for z in range(min(zs), max(zs) + 1):
            if (x, z) != (0, 0):
                floor[(x, stack.FLOOR, z)] = "obsidian" if abs(x) + abs(z) == 1 else "quartz_block"
    zi = lay.z_in
    lever_cell, in_cell = (0, Y_D, zi + 1), (0, Y_D, zi + 2)
    extra = {lever_cell: "lever[face=wall,facing=south]"} if lever else {
        lever_cell: "repeater[facing=south,delay=1]", (0, Y_D - 1, zi + 1): "stone"}
    R = lambda q: rotate_pos(q, turns)
    blocks = {R(q): rotate_state(st, turns) for q, st in (design | floor | extra).items()}
    allc = list(blocks) + [R(in_cell)]
    lo = [min(c[i] for c in allc) for i in range(3)]
    at = lambda q: (lambda r: (r[0] - lo[0], r[1] - lo[1], r[2] - lo[2]))(R(q))
    spec = Spec(name, Build(), description=(
        "A fast upward 4-block sticky-piston extender: the block rides a 4-block honey rod, so every piston "
        f"and wire stays below the floor. Retraction 174 gt, extension 58 gt after the {'lever click' if lever else 'input repeater'}."
        + (f" Turned {90 * turns} degrees." if turns else "")))
    for q, st in (design | floor | extra).items():
        spec.build.place(at(q), rotate_state(st, turns))
    spec.fixtures |= {at(q) for q in floor}
    if lever:
        spec.named["lever"] = at(lever_cell)
    else:
        spec.fixtures |= {at(q) for q in extra}
        spec.named["rep"] = at(lever_cell)
        spec.inputs["in"] = at(in_cell)
    for n, (rep, _, _) in stack.DRIVERS.items():
        spec.named[f"t_{n}"] = at(rep)
    spec.tests = [{"name": f"{cycles} cycles", "settle": 20,
                   "steps": [{"repeat": {"times": cycles, "steps": cycle_steps(spec, lay, lever, at, design)}}]}]
    if reload:
        spec.tests.append({"name": "chunk reload at rest", "settle": 20, "steps": [{"repeat": {
            "times": 2, "steps": cycle_steps(spec, lay, lever, at, design, reload=True)}}]})
    return spec, lay


def cycle_steps(spec, lay, lever, at, design, reload: bool = False) -> list:
    tl = json.loads(TIMELINE.read_text())["lever" if lever else "repeater"]
    cell = lambda y: "~{} ~{} ~{}".format(*at((0, y, 0)))
    column = lambda col: chunks([f"if block {cell(COLUMN_Y0 + i)} {CODE[c]}" for i, c in enumerate(col)])
    # every repeater and the comparator at rest: on along the input's chains when the input is on
    on_segs = {"iline", "row_up", "row_dn", "gen_rear", "gen_side"} | {
        sg for sg in lay.seg if sg.startswith(("gap_up", "gap_dn", "ex_u", "ex_d"))}
    on_reps = {q for sg in on_segs for q in lay.seg[sg]} | {
        stack.DRIVERS[n][0] for n in stack.DRIVERS if n[0] in "ud"}
    reps = [q for q, st in design.items() if st.startswith("repeater")]

    def rest(rising):
        conds = [f"if block ~{a} ~{b} ~{c} repeater[powered={'true' if rising and q in on_reps else 'false'}]"
                 for q in reps for a, b, c in [at(q)]]
        conds.append("if block ~{} ~{} ~{} comparator[powered=false]".format(*at((0, Y_D, 0))))
        return [{"check": c} for c in chunks(conds)]

    def above_floor():
        # every cell above the floor except the column's own: air (compared with the empty sky 40 above)
        xs = [q[0] for q in design]
        zs = [q[2] for q in design]
        y0, y1 = stack.FLOOR + 1, stack.FLOOR + 5
        boxes = [((min(xs), y0, min(zs)), (-1, y1, max(zs))), ((1, y0, min(zs)), (max(xs), y1, max(zs))),
                 ((0, y0, min(zs)), (0, y1, -1)), ((0, y0, 1), (0, y1, max(zs)))]
        out = []
        for a, b in boxes:
            pa, pb = at(a), at(b)
            lo = [min(u, v) for u, v in zip(pa, pb)]
            hi = [max(u, v) for u, v in zip(pa, pb)]
            out.append({"check": "if blocks ~{} ~{} ~{} ~{} ~{} ~{} ".format(*lo, *hi)
                        + "~{} ~{} ~{} all".format(lo[0], lo[1] + 40, lo[2])})
        return out

    steps = []
    for rising, hold in ((True, 200), (False, 300)):
        changes = tl["rise" if rising else "fall"]
        steps.append({"use": "lever"} if lever else {"drive": {"in": int(rising)}})
        now = 0
        if not lever:
            steps.append({"wave": {"rep": "001" if rising else "110"}})
            now = 3
        state = dict((t, col) for t, col in changes)
        ticks = sorted({t for t, _ in changes[1:]} | {t - 1 for t, _ in changes[1:]})
        end = changes[-1][0]
        ticks = sorted(set(ticks) | set(range(end, end + 6)) | {end + 100})
        col = changes[0][1]
        for t in ticks:
            col = max(((tt, c) for tt, c in changes if tt <= t), default=(0, changes[0][1]))[1]
            if t < now:
                continue
            if t > now:
                steps.append({"wait": t - now})
                now = t
            steps += [{"check": c} for c in column(col)]
        steps += rest(rising) + above_floor()
        if reload:
            # Satellites only: `forceload remove all` on main would drop every plot's forceload, so this test
            # stays out of the library. Unload every chunk (a satellite has no players), check one is gone, load the build back and
            # check the column and every repeater again a tick and 100 ticks later
            hi = [max(q[i] for q in spec.build.blocks) for i in range(3)]
            probe = "~{} ~{} ~{}".format(*at((0, -8, 0)))
            steps += [{"run": "forceload remove all"}, {"wait": 5}, {"check": f"unless loaded {probe}"},
                      {"run": f"forceload add ~-1 ~-1 ~{hi[0] + 1} ~{hi[2] + 1}"},
                      # loading runs off the tick, so give it single ticks (wall time) rather than a sprint
                      {"repeat": {"times": 200, "steps": [{"wait": 1}]}},
                      {"check": f"if loaded {probe}"}]
            again = [{"check": c} for c in column(col)] + rest(rising)
            steps += again + [{"wait": 100}] + again + [{"wait": 20}]
            continue
        steps.append({"wait": hold - now})
    return steps
