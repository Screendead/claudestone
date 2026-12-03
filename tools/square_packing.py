"""The best known packing of 17 unit squares in a square (side 4.67554, Bidwell 1997),
laid flat on main's ground as block_display entities, for looking at from above.

Coordinates and angles: Inigo Quilez, https://iquilezles.org/maths/squares/ (his last
row prints as "0.204201745750164 | 61.47..."; the 6 is a typo, checked by the overlap
test below).

    python -m tools.square_packing [--remove]
"""
import argparse
import math

from redstone.rcon import Rcon

SQUARES = [  # centre x, centre y, angle (radians)
    (0.0000000000000000, 0.0000000000000000, 0.0),
    (0.0000000000000000, 2.6755315227781047, 0.0),
    (0.0000000000000000, 3.6755389909332270, 0.0),
    (1.0000008688617834, 3.6755389909332270, 0.0),
    (1.8473248398366033, 0.0000000000000000, 0.0),
    (2.6617145214217546, 3.6755389909332270, 0.0),
    (3.6755380924375394, 3.6755389909332270, 0.0),
    (3.6755380924375394, 2.6755378679362884, 0.0),
    (3.6755380924375394, 1.5620779956940087, 0.0),
    (3.6755380924375394, 0.0000000000000000, 0.0),
    (2.7450846468924719, 0.8030208635110467, 0.6393848787276846),
    (2.5271311108445103, 2.0650137825521684, 0.8760638127044440),
    (1.8176733839134585, 2.7757155957220658, 0.8760638127044440),
    (1.7886247981373979, 1.3787193621490645, 0.8760638127044440),
    (1.0755090294321699, 2.0851007078799766, 0.8760638127044440),
    (0.9360434551231871, 0.7874870545544742, 0.8760638127044440),
    (0.2042017457501646, 1.4713285708853723, 0.8760638127044440),
]
SIDE = 4.6755389909332266
LO = -0.5  # the container's corner in packing coordinates

SCALE = 8.0          # blocks per unit square
ORIGIN = (40, 57, 200)  # container's corner on the ground, west of the main plot, clear of every plot
THICK = 0.25
TAG = "square_packing"
COLOURS = {0.0: "white_concrete", 0.6393848787276846: "orange_concrete", 0.8760638127044440: "light_blue_concrete"}


def corners(x, y, a):
    c, s = math.cos(a), math.sin(a)
    return [(x + c * u - s * v, y + s * u + c * v) for u, v in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5))]


def overlap(p, q):
    """Separating axis test; touching edges count as apart (1e-6 slack for the printed digits)."""
    for poly in (p, q):
        for i in range(4):
            (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % 4]
            nx, ny = y1 - y2, x2 - x1
            a = [nx * x + ny * y for x, y in p]
            b = [nx * x + ny * y for x, y in q]
            if max(a) <= min(b) + 1e-6 or max(b) <= min(a) + 1e-6:
                return False
    return True


def check():
    polys = [corners(*s) for s in SQUARES]
    for i in range(len(polys)):
        for j in range(i):
            assert not overlap(polys[i], polys[j]), (i, j)
    for x, y in (pt for p in polys for pt in p):
        assert LO - 1e-6 <= x <= LO + SIDE + 1e-6 and LO - 1e-6 <= y <= LO + SIDE + 1e-6, (x, y)


def display(block, cx, cz, a, sx, sz, y, thick):
    # 26.3 reads block_state as a plain id; the old {Name:...} compound is stored as air.
    """A block_display whose unit cube becomes an sx x thick x sz slab centred on (cx, cz),
    turned by a about the vertical (packing y maps to world z)."""
    c, s = math.cos(a), math.sin(a)
    # world x = c*u - s*w, world z = s*u + c*w for local (u, w); centre the cube first.
    m = [c * sx, 0, -s * sz, 0,
         0, thick, 0, 0,
         s * sx, 0, c * sz, 0,
         0, 0, 0, 1]
    m[3] = cx - (c * sx / 2 - s * sz / 2)
    m[11] = cz - (s * sx / 2 + c * sz / 2)
    mat = ",".join(f"{v:.6f}f" for v in m)
    return (f"summon block_display {ORIGIN[0]} {y} {ORIGIN[2]} {{Tags:[\"{TAG}\"],"
            f"block_state:\"minecraft:{block}\",transformation:[{mat}],view_range:4f}}")


def commands():
    ox, oy, oz = ORIGIN
    out = []
    # Frame: four black bars just outside the container, so the container's edge is their inner edge.
    side, bar = SIDE * SCALE, 0.5
    for cx, cz, sx, sz in ((side / 2, -bar / 2, side + 2 * bar, bar), (side / 2, side + bar / 2, side + 2 * bar, bar),
                           (-bar / 2, side / 2, bar, side), (side + bar / 2, side / 2, bar, side)):
        out.append(display("black_concrete", cx, cz, 0.0, sx, sz, oy, THICK))
    for x, y, a in SQUARES:
        # Packing y runs north (world -z), so from above with north up it reads like the usual picture.
        cx, cz = (x - LO) * SCALE, (LO + SIDE - y) * SCALE
        out.append(display(COLOURS[a], cx, cz, -a, SCALE, SCALE, oy, THICK))
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--remove", action="store_true")
    args = p.parse_args()
    check()
    ox, oy, oz = ORIGIN
    r = Rcon()
    span = int(SIDE * SCALE) + 2
    area = f"{ox - 2} {oz - 2} {ox + span} {oz + span}"
    r.cmd(f"forceload add {area}")
    try:
        print(r.cmd(f"kill @e[type=block_display,tag={TAG}]"))
        if not args.remove:
            for c in commands():
                r.cmd(c)
            print(r.cmd(f"execute if entity @e[type=block_display,tag={TAG}]"))
    finally:
        r.cmd(f"forceload remove {area}")


if __name__ == "__main__":
    main()
