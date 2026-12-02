"""Static checks of the extender's layout: wiring above the floor, the lever's surroundings, and volume.

    python -m scripts.extender.checks

Volume is the box of every wiring block over both rest states, leaving out the moved block, the floor and
the lever; it is given with and without the honey rod's travel above the floor.
"""

from scripts.extender import layout, stack


def wiring(lay, extended: bool) -> dict:
    cells = lay.states() | stack.column(True, extended)
    cells[lay.input_block] = "stone"
    return {q: s for q, s in cells.items() if s != "quartz_block"}


def box(cells) -> tuple:
    lo = [min(c[i] for c in cells) for i in range(3)]
    hi = [max(c[i] for c in cells) for i in range(3)]
    size = [h - l + 1 for l, h in zip(lo, hi)]
    return lo, hi, size, size[0] * size[1] * size[2]


def report(p=None) -> dict:
    lay = layout.Layout(p or layout.Params()).build().solve()
    both = list(wiring(lay, False)) + list(wiring(lay, True))
    below = [c for c in both if c[1] < stack.FLOOR]
    out = {"volume": box(both), "volume_below_floor": box(below)}
    out["wiring_at_or_above_floor_outside_column"] = sorted(
        {c for c in both if c[1] >= stack.FLOOR and (c[0], c[2]) != (0, 0)})
    out["column_cells_above_floor"] = sorted({c for c in both if c[1] >= stack.FLOOR and (c[0], c[2]) == (0, 0)})
    zi = lay.z_in
    lever = (0, layout.Y_D, zi + 1)
    near = [(lever[0] + dx, lever[1] + dy, lever[2] + dz) for dx, dy, dz in
            ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]
    out["lever_neighbours"] = {q: s for q in near for s in [wiring(lay, False).get(q)] if s}
    out["lever_support"] = lay.input_block
    out["delays"] = lay.D
    return out


if __name__ == "__main__":
    for k, v in report().items():
        print(f"{k}: {v}")
