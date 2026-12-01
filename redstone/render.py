"""Pictures of builds for a vision model: top-down layers and an isometric view, from
block states alone (Pillow, no game assets).

Everything is drawn from one description: `World` (position -> block state string,
as `Build.blocks` holds, or as the simulator reports it) plus marks (driver cells,
reserved air, fixtures, named cells). A block's look is a base colour plus a "glyph"
drawn on its top face through a mapper from the unit square (u east, v south) to pixels,
so the same glyph code serves the flat layer view and the top face in the isometric view.

Coordinates are the spec's: x east, y up, z south, as in the layer rows (north is the
top of a layer, west the left). The isometric camera looks from the south-east above.
"""

import colorsys
import hashlib
import math
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SS = 2  # supersampling factor for the shapes; text is drawn at the same factor and scaled down with them

DIRS = {"north": (0, -1), "south": (0, 1), "east": (1, 0), "west": (-1, 0)}
OPP = {"north": "south", "south": "north", "east": "west", "west": "east", "up": "down", "down": "up"}

DYES = {"white": (236, 238, 238), "orange": (240, 118, 19), "magenta": (189, 68, 179), "light_blue": (58, 175, 217),
        "yellow": (248, 197, 39), "lime": (112, 185, 25), "pink": (237, 141, 172), "gray": (62, 68, 71),
        "light_gray": (142, 142, 134), "cyan": (21, 137, 145), "purple": (121, 42, 172), "blue": (53, 57, 157),
        "brown": (114, 71, 40), "green": (84, 109, 27), "red": (160, 39, 34), "black": (20, 21, 25)}
NAMED = {"smooth_stone": (158, 158, 158), "stone": (125, 125, 125), "cobblestone": (104, 104, 104),
         "stone_bricks": (118, 118, 118), "smooth_quartz": (232, 226, 214), "quartz_block": (232, 226, 214),
         "obsidian": (36, 24, 56), "iron_block": (214, 214, 214), "glass": (176, 214, 226),
         "redstone_block": (190, 28, 28), "slime_block": (110, 200, 85), "honey_block": (236, 166, 32),
         "target": (226, 216, 206), "observer": (92, 92, 98), "piston": (176, 146, 96), "sticky_piston": (176, 146, 96),
         "piston_head": (176, 146, 96), "hopper": (66, 66, 72), "dropper": (116, 116, 116), "dispenser": (116, 116, 116),
         "note_block": (122, 82, 52), "dirt": (134, 96, 67), "grass_block": (98, 150, 66), "sandstone": (216, 203, 155),
         "netherrack": (110, 54, 52), "bedrock": (60, 60, 60), "barrier": (200, 60, 60), "redstone_lamp": (116, 76, 42),
         "copper_block": (192, 107, 79), "sculk": (14, 40, 48), "tuff": (108, 109, 102), "deepslate": (80, 80, 84),
         "lectern": (170, 135, 85), "daylight_detector": (150, 130, 100), "chest": (160, 110, 40),
         "trapped_chest": (160, 110, 40), "barrel": (130, 95, 55), "composter": (120, 85, 45)}
TRANSLUCENT = {"glass", "slime_block", "honey_block"}
LIT_LAMP = (255, 214, 96)
OFF_TORCH, ON_TORCH = (96, 24, 20), (255, 64, 40)

FLAT = {"redstone_wire": 1 / 16, "repeater": 2 / 16, "comparator": 2 / 16, "rail": 1 / 16, "powered_rail": 1 / 16,
        "detector_rail": 1 / 16, "activator_rail": 1 / 16, "tripwire": 1 / 16, "daylight_detector": 6 / 16}
THIN_SUFFIX = ("_carpet", "_pressure_plate", "_button", "_sign", "_pane")
SMALL = {"lever", "tripwire_hook", "ladder", "redstone_torch", "redstone_wall_torch", "torch", "wall_torch",
         "soul_torch", "end_rod", "lightning_rod", "piston_head", "moving_piston"}


def parse(state: str) -> tuple[str, dict[str, str]]:
    block, _, rest = state.split("{")[0].partition("[")
    props = dict(kv.split("=", 1) for kv in rest.rstrip("]").split(",") if "=" in kv)
    return block.removeprefix("minecraft:"), props


def colour_of(name: str, props: dict | None = None) -> tuple[int, int, int]:
    props = props or {}
    if name == "redstone_lamp":
        return LIT_LAMP if props.get("lit") == "true" else NAMED[name]
    if name in NAMED:
        return NAMED[name]
    for suffix in ("_concrete", "_wool", "_terracotta", "_glazed_terracotta", "_carpet", "_stained_glass", "_concrete_powder"):
        if name.endswith(suffix) and name.removesuffix(suffix) in DYES:
            return DYES[name.removesuffix(suffix)]
    h = int(hashlib.md5(name.encode()).hexdigest()[:6], 16)
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360, 0.35 + (h >> 9) % 30 / 100, 0.62 + (h >> 4) % 25 / 100)
    return int(r * 255), int(g * 255), int(b * 255)


def kind_of(name: str) -> str:
    """cube, or the name of a special shape."""
    if name in FLAT or name.endswith(THIN_SUFFIX) or name in SMALL:
        return name if name in FLAT or name in SMALL else "thin"
    if name.endswith("_slab"):
        return "slab"
    return "cube"


def shade(c, f):
    return tuple(max(0, min(255, int(v * f))) for v in c[:3])


def mix(a, b, t):
    return tuple(int(a[i] * (1 - t) + b[i] * t) for i in range(3))


def power_colour(p: int | None):
    if p is None:
        return (176, 24, 24)
    return mix((62, 0, 0), (255, 44, 36), p / 15)


def heat_colour(n: int):
    """duty: 0 grey; then blue, green, yellow, orange, red from 1 to 5+."""
    return [(200, 200, 204), (70, 120, 220), (60, 190, 110), (240, 214, 60), (240, 150, 40), (220, 50, 40)][min(n, 5)]


_fonts: dict[int, ImageFont.FreeTypeFont] = {}


def font(size: int):
    size = max(6, int(size))
    if size not in _fonts:
        _fonts[size] = ImageFont.load_default(size=size)
    return _fonts[size]


@dataclass
class World:
    """What a picture shows. `states` maps (x, y, z) to a block state string; a moving
    piston block is the pseudo state `moving:<inner state>|<facing>|<progress>|<extending>`."""
    states: dict
    inputs: dict = field(default_factory=dict)      # (x,y,z) -> input name (driver cells, air in the build)
    on: set = field(default_factory=set)            # driver cells currently driven (a redstone block)
    reserved: set = field(default_factory=set)
    fixtures: set = field(default_factory=set)
    named: dict = field(default_factory=dict)       # name -> (x,y,z)
    power: dict | None = None                       # duty: (x,y,z) -> job count, for --colour duty
    title: str = ""
    changed: set = field(default_factory=set)       # cells that differ from the previous frame
    front_top: int | None = None                    # set by front_view: the y drawn as the top row

    def bounds(self):
        cells = set(self.states) | set(self.inputs) | self.reserved
        xs, ys, zs = zip(*cells)
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def get(self, pos):
        s = self.states.get(pos)
        return parse(s) if s and not s.startswith("moving:") else (("moving", {}) if s else ("air", {}))

    def solid(self, pos) -> bool:
        s = self.states.get(pos)
        if not s or s.startswith("moving:"):
            return False
        name = parse(s)[0]
        return kind_of(name) == "cube" and name not in TRANSLUCENT

    def with_states(self, states: dict, on: set | None = None) -> "World":
        return World(states, self.inputs, self.on if on is None else on, self.reserved, self.fixtures, self.named,
                     self.power, self.title, front_top=self.front_top)


def world_of_spec(spec) -> World:
    inputs = {p: n for n, ps in ((n, spec.input_cells(n)) for n in spec.inputs) for p in ps}
    return World(dict(spec.build.blocks), inputs, set(), set(spec.reserved), set(spec.fixtures), dict(spec.named))


FRONT_FACING = {"up": "north", "down": "south", "north": "down", "south": "up"}
SIX_WAY = {"observer", "piston", "sticky_piston", "piston_head", "dropper", "dispenser"}


def front_view(world: World, top: int, duty=None):
    """The world turned so that each z slice is a layer and up is the top of the picture, as seen from
    the south (east on the right). Returns (world, duty). Only the `facing` of blocks that can face up
    and down is turned: a repeater, torch or dust keeps its compass glyph, which then reads wrongly."""
    at = lambda p: (p[0], p[2], top - p[1])

    def turned(state: str) -> str:
        if state.startswith("moving:"):
            inner, facing, *rest = state[7:].split("|")
            return "moving:" + "|".join([turned(inner), FRONT_FACING.get(facing, facing), *rest])
        name, props = parse(state)
        if name in SIX_WAY and props.get("facing") in FRONT_FACING:
            props = {**props, "facing": FRONT_FACING[props["facing"]]}
        return name + ("[" + ",".join(f"{k}={v}" for k, v in props.items()) + "]" if props else "")
    w = World({at(p): turned(s) for p, s in world.states.items()}, {at(p): n for p, n in world.inputs.items()},
              {at(p) for p in world.on}, {at(p) for p in world.reserved}, {at(p) for p in world.fixtures},
              {n: at(p) for n, p in world.named.items()}, world.power, world.title, {at(p) for p in world.changed}, top)
    return w, (None if duty is None else {at(p): n for p, n in duty.items()})


# ---- glyphs -------------------------------------------------------------------------------------------------


class Pane:
    """Draws unit-square shapes through `m(u, v) -> (px, py)`."""

    def __init__(self, d: ImageDraw.ImageDraw, m):
        self.d, self.m = d, m

    def poly(self, pts, fill=None, outline=None):
        self.d.polygon([self.m(u, v) for u, v in pts], fill=fill, outline=outline)

    def rect(self, u0, v0, u1, v1, fill=None, outline=None):
        self.poly([(u0, v0), (u1, v0), (u1, v1), (u0, v1)], fill, outline)

    def circle(self, cu, cv, r, fill=None, outline=None, n=20):
        self.poly([(cu + r * math.cos(2 * math.pi * i / n), cv + r * math.sin(2 * math.pi * i / n)) for i in range(n)],
                  fill, outline)

    def line(self, a, b, w, fill):
        (au, av), (bu, bv) = a, b
        du, dv = bu - au, bv - av
        n = math.hypot(du, dv) or 1
        pu, pv = -dv / n * w / 2, du / n * w / 2
        self.poly([(au + pu, av + pv), (bu + pu, bv + pv), (bu - pu, bv - pv), (au - pu, av - pv)], fill)

    def arrow(self, cu, cv, direction, length, w, fill, outline=None):
        """An arrow centred at (cu, cv) pointing `direction` (a name in DIRS)."""
        du, dv = DIRS[direction]
        pu, pv = -dv, du
        tail = (cu - du * length / 2, cv - dv * length / 2)
        neck = (cu + du * length * 0.1, cv + dv * length * 0.1)
        tip = (cu + du * length / 2, cv + dv * length / 2)
        self.line(tail, neck, w, fill)
        hw = w * 1.9
        self.poly([tip, (neck[0] + pu * hw, neck[1] + pv * hw), (neck[0] - pu * hw, neck[1] - pv * hw)], fill, outline)

    def vertical(self, up: bool, fill, r=0.2):
        """up: a dot in a ring; down: a cross."""
        if up:
            self.circle(0.5, 0.5, r, outline=fill)
            self.circle(0.5, 0.5, r * 0.4, fill=fill)
        else:
            self.line((0.5 - r, 0.5 - r), (0.5 + r, 0.5 + r), 0.09, fill)
            self.line((0.5 + r, 0.5 - r), (0.5 - r, 0.5 + r), 0.09, fill)

    def mark(self, direction, length, w, fill):
        """An arrow for a facing, or the up/down symbol."""
        if direction in DIRS:
            self.arrow(0.5, 0.5, direction, length, w, fill)
        else:
            self.vertical(direction == "up", fill)


def edge_point(direction, inset=0.0, along=0.5):
    """A point on the side of the cell facing `direction`, `inset` in, `along` across it."""
    du, dv = DIRS[direction]
    if du:
        return (1 - inset if du > 0 else inset, along)
    return (along, 1 - inset if dv > 0 else inset)


def wire_links(world: World, pos) -> dict[str, str]:
    """Where dust at pos connects when the state does not say: to dust, powered parts and
    parts facing it, beside it or up/down a step. Returns direction -> side|up."""
    x, y, z = pos
    links = {}
    for d, (dx, dz) in DIRS.items():
        for dy, kind in ((0, "side"), (1, "up"), (-1, "side")):
            if dy == 1 and world.solid((x, y + 1, z)):
                continue
            if dy == -1 and world.solid((x + dx, y, z + dz)):
                continue
            q = (x + dx, y + dy, z + dz)
            if q in world.inputs:
                links[d] = kind
                break
            name, props = world.get(q)
            if name == "redstone_wire" or name in ("redstone_block", "lever", "redstone_torch", "redstone_wall_torch", "observer", "target") \
                    or name.endswith("_button") or name.endswith("_pressure_plate"):
                if dy == 0 or name == "redstone_wire":
                    links[d] = kind
                    break
            elif dy == 0 and name in ("repeater", "comparator") and props.get("facing") in (d, OPP[d]):
                links[d] = kind
                break
    return links


def glyph(p: Pane, world: World, pos, state: str, text=None):
    """The top face of a non-cube part, or a mark on a cube. `text(u, v, s, size, fill)` writes
    text where the view can (the layer view); None in the isometric view."""
    name, props = parse(state)
    lit = props.get("lit") == "true" or props.get("powered") == "true"
    facing = props.get("facing", "north")
    if name == "redstone_wire":
        pw = int(props["power"]) if "power" in props else None
        col = power_colour(pw)
        links = {d: v for d, v in props.items() if d in DIRS and v in ("side", "up")} or \
            (wire_links(world, pos) if "north" not in props else {})
        p.circle(0.5, 0.5, 0.17, fill=col)
        for d, kind in links.items():
            p.line((0.5, 0.5), edge_point(d, 0.0), 0.2, col)
            if kind == "up":
                p.circle(*edge_point(d, 0.06), 0.09, fill=(255, 255, 255), outline=col)
        if text and pw is not None and pw > 0:
            text(0.5, 0.5, str(pw), 0.30, (255, 255, 255))
    elif name in ("repeater", "comparator"):
        out = OPP[facing]
        p.rect(0.04, 0.04, 0.96, 0.96, fill=(168, 168, 164), outline=(90, 90, 90))
        flow = (255, 255, 255) if lit else (50, 50, 54)
        if name == "repeater":
            delay = int(props.get("delay", 1))
            fixed = edge_point(out, 0.2)
            moving = edge_point(facing, 0.14 + 0.13 * (delay - 1))
            for t in (fixed, moving):
                p.circle(*t, 0.11, fill=ON_TORCH if lit else OFF_TORCH, outline=(40, 10, 10))
            p.arrow(0.5, 0.5, out, 0.34, 0.07, flow, outline=(30, 30, 30))
            if props.get("locked") == "true":
                p.rect(0.1, 0.44, 0.9, 0.56, fill=(40, 40, 40))
        else:
            sub = props.get("mode") == "subtract"
            du, dv = DIRS[facing]
            for off in (-0.26, 0.26):
                p.circle(*edge_point(facing, 0.14, 0.5 + off), 0.1, fill=OFF_TORCH, outline=(40, 10, 10))
            p.circle(*edge_point(out, 0.2), 0.11, fill=ON_TORCH if sub or lit else OFF_TORCH, outline=(40, 10, 10))
            p.arrow(0.5, 0.5, out, 0.3, 0.07, flow, outline=(30, 30, 30))
        return
    elif name in ("redstone_torch", "torch"):
        p.circle(0.5, 0.5, 0.2, fill=ON_TORCH if lit or name == "torch" else OFF_TORCH, outline=(40, 10, 10))
        if lit:
            p.circle(0.5, 0.5, 0.09, fill=(255, 190, 90))
    elif name in ("redstone_wall_torch", "wall_torch"):
        c = edge_point(OPP[facing], 0.27)
        p.line(c, edge_point(OPP[facing], 0.0), 0.12, (120, 90, 50))
        p.circle(*c, 0.17, fill=ON_TORCH if lit else OFF_TORCH, outline=(40, 10, 10))
        if lit:
            p.circle(*c, 0.07, fill=(255, 190, 90))
        du, dv = DIRS[facing]
        p.arrow(c[0] + du * 0.28, c[1] + dv * 0.28, facing, 0.2, 0.05, (30, 30, 30))
    elif name in ("piston", "sticky_piston"):
        sticky = name == "sticky_piston"
        p.rect(0.03, 0.03, 0.97, 0.97, fill=(150, 120, 80), outline=(70, 50, 30))
        if facing in DIRS:
            ext = props.get("extended") == "true"
            du, dv = DIRS[facing]
            strip = {(1, 0): (0.72, 0.03, 0.97, 0.97), (-1, 0): (0.03, 0.03, 0.28, 0.97),
                     (0, 1): (0.03, 0.72, 0.97, 0.97), (0, -1): (0.03, 0.03, 0.97, 0.28)}[(du, dv)]
            p.rect(*strip, fill=(60, 40, 25) if ext else ((96, 190, 80) if sticky else (222, 196, 140)))
            p.arrow(0.5 - du * 0.06, 0.5 - dv * 0.06, facing, 0.5, 0.1, (255, 255, 255), outline=(30, 30, 30))
        else:
            p.rect(0.2, 0.2, 0.8, 0.8, fill=(60, 40, 25) if props.get("extended") == "true"
                   else ((96, 190, 80) if sticky else (222, 196, 140)))
            p.vertical(facing == "up", (255, 255, 255))
        if text:
            text(0.5, 0.88 if facing == "north" else 0.14, "S" if sticky else "P", 0.22, (255, 255, 255))
    elif name == "piston_head":
        sticky = props.get("type") == "sticky"
        plate = (96, 190, 80) if sticky else (222, 196, 140)
        if facing in DIRS:
            du, dv = DIRS[facing]
            far, near = edge_point(facing, 0.0), edge_point(OPP[facing], 0.0)
            p.line(near, far, 0.24, (110, 84, 52))
            strip = {(1, 0): (0.72, 0.0, 1.0, 1.0), (-1, 0): (0.0, 0.0, 0.28, 1.0),
                     (0, 1): (0.0, 0.72, 1.0, 1.0), (0, -1): (0.0, 0.0, 1.0, 0.28)}[(du, dv)]
            p.rect(*strip, fill=plate, outline=(70, 50, 30))
            p.arrow(0.5 - du * 0.1, 0.5 - dv * 0.1, facing, 0.34, 0.07, (255, 255, 255), outline=(30, 30, 30))
        else:
            p.rect(0.0, 0.0, 1.0, 1.0, fill=plate, outline=(70, 50, 30))
            p.vertical(facing == "up", (60, 40, 25))
    elif name == "observer":
        p.rect(0.03, 0.03, 0.97, 0.97, fill=(92, 92, 98), outline=(40, 40, 44))
        if facing in DIRS:
            eye = edge_point(facing, 0.2)
            p.circle(*eye, 0.12, fill=(255, 255, 255), outline=(20, 20, 20))
            p.circle(*eye, 0.05, fill=(20, 20, 20))
            out = edge_point(OPP[facing], 0.16)
            p.circle(*out, 0.1, fill=(255, 50, 40) if lit else (110, 30, 30), outline=(20, 20, 20))
            p.arrow(0.5, 0.5, OPP[facing], 0.3, 0.06, (255, 255, 255), outline=(20, 20, 20))
        else:
            p.vertical(facing == "up", (255, 255, 255))
    elif name == "redstone_lamp":
        p.circle(0.5, 0.5, 0.3, fill=(255, 245, 190) if lit else (84, 54, 30))
    elif name == "lever":
        p.rect(0.28, 0.3, 0.72, 0.7, fill=(110, 110, 110), outline=(40, 40, 40))
        p.circle(0.5, 0.5, 0.15, fill=(255, 60, 40) if lit else (60, 60, 64), outline=(20, 20, 20))
        if text:
            text(0.5, 0.86, "lever", 0.2, (30, 30, 30))
    elif name.endswith("_button"):
        p.rect(0.3, 0.32, 0.7, 0.68, fill=(255, 200, 120) if lit else (150, 150, 150), outline=(40, 40, 40))
    elif name.endswith("_pressure_plate"):
        p.rect(0.12, 0.12, 0.88, 0.88, fill=(255, 220, 140) if lit else (170, 170, 170), outline=(60, 60, 60))
    elif name == "target":
        for r, c in ((0.46, (226, 216, 206)), (0.34, (220, 40, 40)), (0.22, (240, 240, 240)), (0.1, (220, 40, 40))):
            p.circle(0.5, 0.5, r, fill=c)
    elif name in ("hopper", "dropper", "dispenser"):
        p.rect(0.03, 0.03, 0.97, 0.97, fill=colour_of(name), outline=(30, 30, 30))
        p.circle(0.5, 0.5, 0.2, fill=(20, 20, 22) if name != "dispenser" else (50, 50, 55))
        p.mark(facing, 0.38, 0.08, (255, 255, 255))
        if text:
            text(0.5, 0.88 if facing == "north" else 0.14, name[0].upper(), 0.22, (255, 255, 255))
    elif name in ("glass",):
        p.line((0.15, 0.15), (0.85, 0.85), 0.05, (255, 255, 255))
        p.line((0.85, 0.15), (0.15, 0.85), 0.05, (255, 255, 255))
    elif name in ("slime_block", "honey_block"):
        p.rect(0.22, 0.22, 0.78, 0.78, fill=shade(colour_of(name), 1.15), outline=shade(colour_of(name), 0.7))
    elif name == "redstone_block":
        p.circle(0.5, 0.5, 0.2, fill=(255, 90, 80))
    elif kind_of(name) == "cube" and name not in NAMED and not name.endswith(("_concrete", "_wool", "_terracotta")) and text:
        text(0.5, 0.5, name[:2], 0.3, (255, 255, 255))
    elif kind_of(name) == "thin":
        p.rect(0.1, 0.1, 0.9, 0.9, fill=colour_of(name, props), outline=shade(colour_of(name, props), 0.6))


# ---- layer view ---------------------------------------------------------------------------------------------

NOTES = {"repeater": "arrow = signal flow; dot spacing = delay",
         "comparator": "arrow = flow; front torch lit = subtract",
         "observer": "eye = watched face; red dot = output",
         "piston": "arrow = push; dark strip = extended", "sticky_piston": "green strip = sticky face; arrow = push",
         "piston_head": "plate at the front; arrow = push",
         "redstone_wall_torch": "disc by its wall; arrow = facing", "redstone_torch": "bright = lit",
         "redstone_wire": "brighter = stronger; white dot = climbs", "redstone_lamp": "yellow = lit",
         "lever": "red = on", "hopper": "arrow = outlet", "dropper": "arrow = facing", "dispenser": "arrow = facing",
         "slime_block": "sticky, translucent", "honey_block": "sticky, translucent"}


def draw_cell(p: Pane, world: World, pos, text, duty=None):
    state = world.states.get(pos)
    d = p.d
    if state is None:
        return
    if state.startswith("moving:"):
        return  # drawn after the grid by draw_moving
    name, props = parse(state)
    col = colour_of(name, props)
    kind = kind_of(name)
    if duty is not None:
        n = duty.get(pos, 0)
        col = heat_colour(n)
    if kind == "cube":
        p.rect(0.0, 0.0, 1.0, 1.0, fill=col, outline=shade(col, 0.6))
        if duty is None:
            glyph(p, world, pos, state, text)
        else:
            text(0.5, 0.5, str(duty.get(pos, 0)), 0.5, (0, 0, 0))
    else:
        p.rect(0.0, 0.0, 1.0, 1.0, fill=ghost(world, pos, 0.5))
        if duty is None:
            glyph(p, world, pos, state, text)
        else:
            p.rect(0.08, 0.08, 0.92, 0.92, fill=col, outline=shade(col, 0.6))
            text(0.5, 0.5, str(duty.get(pos, 0)), 0.5, (0, 0, 0))


def ghost(world: World, pos, strength):
    below = world.states.get((pos[0], pos[1] - 1, pos[2]))
    if not below or below.startswith("moving:"):
        return (246, 246, 246) if strength < 0.4 else (236, 236, 236)
    bn, bp = parse(below)
    if kind_of(bn) != "cube":
        return (240, 240, 240)
    return mix((255, 255, 255), colour_of(bn, bp), strength * 0.55)


def moving_parts(world: World, pos):
    inner, facing, progress, extending = world.states[pos][len("moving:"):].split("|")
    progress = float(progress)
    off = (progress - 1) if extending == "1" else (1 - progress)
    return inner, facing, off


def draw_moving(p: Pane, world: World, pos, text):
    inner, facing, off = moving_parts(world, pos)
    dx, dz = DIRS.get(facing, (0, 0))
    name, props = parse(inner)
    col = colour_of(name, props)
    base = p.m
    p.m = lambda u, v: base(u + dx * off, v + dz * off)
    p.rect(0.0, 0.0, 1.0, 1.0, fill=mix(col, (255, 140, 0), 0.35), outline=(255, 120, 0))
    glyph(p, world, pos, inner if not inner.startswith("piston_head") else inner, None)
    p.m = base


def marks(p: Pane, world: World, pos, text):
    """Drivers, reserved air, fixtures and named cells."""
    d = p.d
    if pos in world.inputs:
        on = pos in world.on
        if on:
            p.rect(0.0, 0.0, 1.0, 1.0, fill=(190, 28, 28), outline=(255, 215, 0))
        else:
            p.rect(0.06, 0.06, 0.94, 0.94, outline=(230, 170, 0))
        text(0.5, 0.5, world.inputs[pos][:3], 0.28, (255, 255, 255) if on else (170, 110, 0))
    elif pos in world.reserved and pos not in world.states:
        p.rect(0.06, 0.06, 0.94, 0.94, outline=(90, 170, 230))
        text(0.5, 0.5, "res", 0.22, (60, 130, 200))
    if pos in world.fixtures:
        p.poly([(0, 0), (0.34, 0), (0, 0.34)], fill=(200, 60, 200))


def named_ring(p: Pane):
    p.rect(0.02, 0.02, 0.98, 0.98, outline=(0, 190, 210))
    p.rect(0.07, 0.07, 0.93, 0.93, outline=(0, 190, 210))


def layer_image(world: World, y: int, bounds, cell: int, duty=None, legend=True, title=None, axes=True) -> Image.Image:
    (x0, _, z0), (x1, _, z1) = bounds
    nx, nz = x1 - x0 + 1, z1 - z0 + 1
    S = cell * SS
    margin_l, margin_t = (38 if axes else 6) * SS, ((44 if title is not None else 8) + (22 if axes else 0)) * SS
    legend_h = 0
    names = []
    if legend:
        seen = {}
        for pos, s in world.states.items():
            if pos[1] == y:
                n = "moving block" if s.startswith("moving:") else parse(s)[0]
                seen.setdefault(n, s)
        names = sorted(seen.items())
    W = margin_l + nx * S + 8 * SS
    colw = 330 * SS
    ncol = max(1, min(3, (W - 8 * SS) // colw)) if legend else 1
    W = max(W, 330 * SS)
    extras = []
    ins = sorted((n, c) for c, n in world.inputs.items() if c[1] == y)
    if ins:
        extras.append("yellow box = input driver (air): "
                      + ", ".join(f"{n} {c}" for n, c in ins[:8]) + (f" +{len(ins) - 8} more" if len(ins) > 8 else ""))
    if any(pos[1] == y for pos in world.reserved if pos not in world.states):
        extras.append("blue box = reserved air (piston travel)")
    if any(pos[1] == y for pos in world.fixtures):
        extras.append("magenta corner = fixture (placed, not part of the design)")
    nm = [(n, c) for n, c in sorted(world.named.items()) if c[1] == y]
    if nm:
        extras.append("cyan ring = named: " + ", ".join(f"{n} {c}" for n, c in nm[:10]) + (f" +{len(nm) - 10} more" if len(nm) > 10 else ""))
    if legend:
        rows = math.ceil(len(names) / ncol)
        legend_h = (rows * 34 + 10 + len(extras) * 22 + 10) * SS
    H = margin_t + nz * S + legend_h
    im = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(im, "RGBA")
    tfont = font(13 * SS)
    if title is not None:
        d.text((margin_l, 8 * SS), title, fill=(20, 20, 20), font=font(17 * SS))

    def pane_for(x, z, ox=0, oy=0):
        return Pane(d, lambda u, v: (margin_l + (x - x0 + u) * S, margin_t + (z - z0 + v) * S))

    def texter(x, z):
        def text(u, v, s, size, fill):
            if not s or cell < 20 or fill is None:
                return
            f = font(max(8, size * S))
            d.text((margin_l + (x - x0 + u) * S, margin_t + (z - z0 + v) * S), s, fill=fill, font=f, anchor="mm")
        return text

    for z in range(z0, z1 + 1):
        for x in range(x0, x1 + 1):
            pos = (x, y, z)
            p = pane_for(x, z)
            if pos not in world.states:
                below = ghost(world, pos, 0.25)
                p.rect(0, 0, 1, 1, fill=below if below != (246, 246, 246) else (255, 255, 255))
            draw_cell(p, world, pos, texter(x, z), duty)
    d_grid = (222, 222, 222, 255)
    for i in range(nx + 1):
        d.line([(margin_l + i * S, margin_t), (margin_l + i * S, margin_t + nz * S)], fill=d_grid, width=SS // 2 or 1)
    for j in range(nz + 1):
        d.line([(margin_l, margin_t + j * S), (margin_l + nx * S, margin_t + j * S)], fill=d_grid, width=SS // 2 or 1)
    for z in range(z0, z1 + 1):
        for x in range(x0, x1 + 1):
            pos = (x, y, z)
            p = pane_for(x, z)
            if pos in world.states and world.states[pos].startswith("moving:"):
                draw_moving(p, world, pos, texter(x, z))
            marks(p, world, pos, texter(x, z))
            if pos in world.changed:
                p.rect(0.03, 0.03, 0.97, 0.97, outline=(255, 140, 0))
                p.rect(0.08, 0.08, 0.92, 0.92, outline=(255, 140, 0))
            if any(c == pos for c in world.named.values()):
                named_ring(p)
    if axes:
        step = 1 if cell >= 20 else (5 if cell >= 9 else 10)
        af = font(max(9, min(13, cell * 0.55)) * SS)
        for x in range(x0, x1 + 1):
            if (x - x0) % step == 0:
                d.text((margin_l + (x - x0 + 0.5) * S, margin_t - 10 * SS), str(x), fill=(60, 60, 60), font=af, anchor="mm")
        for z in range(z0, z1 + 1):
            if (z - z0) % step == 0:
                row = z if world.front_top is None else world.front_top - z
                d.text((margin_l - 6 * SS, margin_t + (z - z0 + 0.5) * S), str(row), fill=(60, 60, 60), font=af, anchor="rm")
        front = world.front_top is not None
        d.text((margin_l - 6 * SS, margin_t - 24 * SS), "y\\x" if front else "z\\x", fill=(120, 120, 120), font=af, anchor="rm")
        d.text((margin_l + nx * S - 2 * SS, margin_t - 24 * SS), "from the south: up is up, E right" if front else "N up, E right",
               fill=(120, 120, 120), font=af, anchor="rm") \
            if nx * cell > 160 else None
    if legend:
        ly = margin_t + nz * S + 10 * SS
        sw = 26 * SS
        rowh = 34 * SS
        for i, (n, s) in enumerate(names):
            col, row = divmod(i, math.ceil(len(names) / ncol))
            lx, lyy = 8 * SS + col * colw, ly + row * rowh
            p = Pane(d, lambda u, v, lx=lx, lyy=lyy: (lx + u * sw, lyy + v * sw))
            tmp = World({(0, y, 0): s}, {}, set(), set(), set(), {})
            if s.startswith("moving:"):
                d.rectangle([lx, lyy, lx + sw, lyy + sw], fill=(255, 200, 120), outline=(255, 120, 0))
            else:
                draw_cell(p, tmp, (0, y, 0), lambda *a: None)
            nm_, props_ = parse(s) if not s.startswith("moving:") else ("moving block", {})
            d.text((lx + sw + 6 * SS, lyy + sw / 2), n, fill=(20, 20, 20), font=tfont, anchor="lm")
            note = NOTES.get(n)
            if note and cell >= 10:
                d.text((lx + sw + 6 * SS, lyy + sw / 2 + 14 * SS), note, fill=(110, 110, 110), font=font(10 * SS), anchor="lm")
        ey = ly + math.ceil(len(names) / ncol) * rowh + 6 * SS
        for t in extras:
            d.text((8 * SS, ey), t, fill=(60, 60, 60), font=tfont, anchor="lm")
            ey += 22 * SS
    return im.resize((im.width // SS, im.height // SS), Image.LANCZOS)


def auto_cell(nx, nz, cap_w=1700, hi=36, lo=7):
    return max(lo, min(hi, (cap_w - 60) // max(1, nx)))


def duty_legend(im: Image.Image) -> Image.Image:
    out = Image.new("RGB", (max(im.width, 480), im.height + 34), (255, 255, 255))
    out.paste(im, (0, 0))
    d = ImageDraw.Draw(out)
    x = 8
    d.text((x, im.height + 17), "jobs per block:", fill=(20, 20, 20), font=font(13), anchor="lm")
    x += 100
    for n in range(6):
        d.rectangle([x, im.height + 8, x + 22, im.height + 26], fill=heat_colour(n), outline=(80, 80, 80))
        d.text((x + 28, im.height + 17), "5+" if n == 5 else str(n), fill=(20, 20, 20), font=font(13), anchor="lm")
        x += 60
    return out


# ---- isometric view -----------------------------------------------------------------------------------------


def iso_box(d, proj, x0, y0, z0, x1, y1, z1, col, faces=("top", "south", "east"), alpha=255, line=True):
    """An axis-aligned box in world coordinates, three visible faces shaded."""
    P = proj
    top = [P(x0, y1, z0), P(x1, y1, z0), P(x1, y1, z1), P(x0, y1, z1)]
    south = [P(x0, y0, z1), P(x1, y0, z1), P(x1, y1, z1), P(x0, y1, z1)]
    east = [P(x1, y0, z0), P(x1, y0, z1), P(x1, y1, z1), P(x1, y1, z0)]
    for face, pts, f in (("south", south, 0.8), ("east", east, 0.6), ("top", top, 1.0)):
        if face in faces:
            c = shade(col, f)
            d.polygon(pts, fill=(*c, alpha), outline=(*shade(col, f * 0.55), 255) if line else None)


def iso_unit(bounds, ys=None, max_px=2400) -> int:
    (x0, y0, z0), (x1, y1, z1) = bounds
    if ys:
        y0, y1 = ys
    nx, ny, nz = x1 - x0 + 1, y1 - y0 + 1, z1 - z0 + 1
    return max(6, int(min(max_px / ((nx + nz) * 0.866 + 2), max_px / ((nx + nz) * 0.5 + ny + 2), 46)))


def iso_image(world: World, bounds=None, duty=None, unit=None, ys=None, title=None, max_px=2400) -> Image.Image:
    if bounds is None:
        bounds = world.bounds()
    (x0, y0, z0), (x1, y1, z1) = bounds
    if ys:
        y0, y1 = ys
    nx, ny, nz = x1 - x0 + 1, y1 - y0 + 1, z1 - z0 + 1
    if unit is None:
        unit = iso_unit(bounds, ys, max_px)
    s = unit * SS
    hw, hh, H = s * 0.866, s * 0.5, s

    def raw(x, y, z):
        return ((x - x0 - (z - z0)) * hw, (x - x0 + z - z0) * hh - (y - y0) * H)

    corners = [raw(x, y, z) for x in (x0, x1 + 1) for y in (y0, y1 + 1) for z in (z0, z1 + 1)]
    minx, maxx = min(c[0] for c in corners), max(c[0] for c in corners)
    miny, maxy = min(c[1] for c in corners), max(c[1] for c in corners)
    pad, top_pad = 46 * SS, (44 if title is not None else 14) * SS
    W, Hh = int(maxx - minx + 2 * pad), int(maxy - miny + pad + top_pad + 30 * SS)
    im = Image.new("RGB", (W, Hh), (255, 255, 255))
    d = ImageDraw.Draw(im, "RGBA")

    def proj(x, y, z):
        px, py = raw(x, y, z)
        return (px - minx + pad, py - miny + top_pad)

    if title is not None:
        d.text((10 * SS, 8 * SS), title, fill=(20, 20, 20), font=font(17 * SS))
    # floor outline under the lowest layer
    d.polygon([proj(x0, y0, z0), proj(x1 + 1, y0, z0), proj(x1 + 1, y0, z1 + 1), proj(x0, y0, z1 + 1)], fill=(244, 244, 244, 255),
              outline=(190, 190, 190, 255))
    cells = sorted((p for p in world.states if x0 <= p[0] <= x1 and y0 <= p[1] <= y1 and z0 <= p[2] <= z1),
                   key=lambda p: (p[0] + p[1] + p[2], p[1]))
    marks_ = sorted([p for p in world.inputs if p not in world.states and y0 <= p[1] <= y1], key=lambda p: (p[0] + p[1] + p[2]))
    for pos in cells:
        x, y, z = pos
        state = world.states[pos]
        if state.startswith("moving:"):
            inner, facing, off = moving_parts(world, pos)
            dx, dz = DIRS.get(facing, (0, 0))
            dy = {"up": 1, "down": -1}.get(facing, 0)
            iso_box(d, proj, x + dx * off, y + dy * off, z + dz * off, x + dx * off + 1, y + dy * off + 1, z + dz * off + 1,
                    mix(colour_of(*parse(inner)), (255, 140, 0), 0.4))
            continue
        name, props = parse(state)
        col = colour_of(name, props)
        if duty is not None:
            col = heat_colour(duty.get(pos, 0))
        kind = kind_of(name)
        lit = props.get("lit") == "true" or props.get("powered") == "true"
        if kind == "cube":
            faces = tuple(f for f, q in (("top", (x, y + 1, z)), ("south", (x, y, z + 1)), ("east", (x + 1, y, z)))
                          if not (world.solid(q) and name not in TRANSLUCENT))
            if not faces:
                continue
            alpha = 150 if name in TRANSLUCENT else 255
            iso_box(d, proj, x, y, z, x + 1, y + 1, z + 1, col, faces, alpha)
            if duty is None and "top" in faces:
                glyph(Pane(d, lambda u, v, x=x, y=y, z=z: proj(x + u, y + 1, z + v)), world, pos, state, None)
        elif kind == "slab":
            h = 1.0 if props.get("type") == "double" else 0.5
            y_lo = y + (0.5 if props.get("type") == "top" else 0)
            iso_box(d, proj, x, y_lo, z, x + 1, y_lo + h, z + 1, col)
        elif kind in ("redstone_torch", "redstone_wall_torch", "torch", "wall_torch", "lever", "end_rod", "lightning_rod", "ladder", "tripwire_hook"):
            if kind.endswith("wall_torch"):
                f = props.get("facing", "north")
                ax, az = DIRS[OPP[f]]
                cx, cz = 0.5 + ax * 0.3, 0.5 + az * 0.3
                yy = 0.25
            else:
                cx, cz, yy = 0.5, 0.5, 0.0
            c = (ON_TORCH if lit else OFF_TORCH) if "torch" in kind else (255, 70, 50) if lit else (110, 110, 110)
            iso_box(d, proj, x + cx - 0.07, y + yy, z + cz - 0.07, x + cx + 0.07, y + yy + 0.62, z + cz + 0.07, (120, 90, 50), line=False)
            iso_box(d, proj, x + cx - 0.1, y + yy + 0.5, z + cz - 0.1, x + cx + 0.1, y + yy + 0.72, z + cz + 0.1, c)
        elif kind in ("piston_head", "moving_piston"):
            f = props.get("facing", "north")
            plate = (96, 190, 80) if props.get("type") == "sticky" else (222, 196, 140)
            if f in DIRS:
                ax, az = DIRS[f]
                lo_x, hi_x = (0.72, 1.0) if ax > 0 else (0.0, 0.28) if ax < 0 else (0.0, 1.0)
                lo_z, hi_z = (0.72, 1.0) if az > 0 else (0.0, 0.28) if az < 0 else (0.0, 1.0)
                iso_box(d, proj, x + 0.38, y + 0.38, z + 0.38, x + 0.62, y + 0.62, z + 0.62, (110, 84, 52))
                iso_box(d, proj, x + lo_x, y, z + lo_z, x + hi_x, y + 1, z + hi_z, plate)
            else:
                yl, yh = (0.72, 1.0) if f == "up" else (0.0, 0.28)
                iso_box(d, proj, x + 0.38, y, z + 0.38, x + 0.62, y + 1, z + 0.62, (110, 84, 52))
                iso_box(d, proj, x, y + yl, z, x + 1, y + yh, z + 1, plate)
        else:
            h = FLAT.get(name, 1 / 16)
            iso_box(d, proj, x, y, z, x + 1, y + h, z + 1, (176, 176, 170) if name in ("repeater", "comparator") else (205, 205, 205))
            if duty is not None:
                iso_box(d, proj, x + 0.1, y + h, z + 0.1, x + 0.9, y + h + 0.01, z + 0.9, col)
            else:
                glyph(Pane(d, lambda u, v, x=x, y=y, z=z, h=h: proj(x + u, y + h, z + v)), world, pos, state, None)
    for pos in marks_:
        x, y, z = pos
        on = pos in world.on
        iso_box(d, proj, x, y, z, x + 1, y + 1, z + 1, (190, 28, 28) if on else (255, 215, 0), alpha=255 if on else 70)
    # coordinates along the south and east edges at the floor, and the layers up the nearest corner
    af = font(12 * SS)
    ticks = max(1, math.ceil(max(nx, nz) / 8))
    for x in range(x0, x1 + 1, ticks):
        px, py = proj(x + 0.5, y0, z1 + 1)
        d.text((px - 8 * SS, py + 8 * SS), str(x), fill=(40, 90, 200, 255), font=af, anchor="mm")
    for z in range(z0, z1 + 1, ticks):
        px, py = proj(x1 + 1, y0, z + 0.5)
        d.text((px + 12 * SS, py + 8 * SS), str(z), fill=(40, 150, 70, 255), font=af, anchor="mm")
    for y in range(y0, y1 + 1, max(1, math.ceil(ny / 10))):
        px, py = proj(x1 + 1, y + 0.5, z1 + 1)
        d.text((px + 14 * SS, py), f"y{y}", fill=(200, 60, 60, 255), font=af, anchor="mm")
    # compass
    cx, cy, L = 70 * SS, Hh - 62 * SS, 30 * SS
    for label, (ux, uy), col in (("N", (hw, -hh), (60, 60, 60)), ("E", (hw, hh), (60, 60, 60)), ("up", (0, -H), (60, 60, 60))):
        n = math.hypot(ux, uy)
        ex, ey = cx + ux / n * L, cy + uy / n * L
        d.line([(cx, cy), (ex, ey)], fill=col, width=2 * SS)
        d.text((ex + ux / n * 12 * SS, ey + uy / n * 12 * SS), label, fill=col, font=af, anchor="mm")
    note = "view from the south-east; x blue (south edge), z green (east edge), y red"
    d.text((10 * SS, Hh - 10 * SS), note, fill=(120, 120, 120, 255), font=font(11 * SS), anchor="lm")
    return im.resize((im.width // SS, im.height // SS), Image.LANCZOS)


def summary(world: World) -> str:
    lo, hi = world.bounds()
    counts: dict[str, int] = {}
    for s in world.states.values():
        n = "moving block" if s.startswith("moving:") else parse(s)[0]
        counts[n] = counts.get(n, 0) + 1
    size = tuple(h - l + 1 for l, h in zip(lo, hi))
    top = ", ".join(f"{n} x{c}" for n, c in sorted(counts.items(), key=lambda kv: -kv[1])[:12])
    return f"{size[0]}x{size[1]}x{size[2]} (x,y,z) from {lo} to {hi}; {len(world.states)} blocks: {top}"
