"""A door spec as a probe case: what the Rust searcher loads, runs and compares.

The case runs the build the way SimRig and Rig do (sandstone floor, FLUSH_TICKS, the spec's
update pass), settles, then drives the door's input on and off `cycles` times, `half` ticks
each, and reads the block of every watched cell after every tick. A candidate works when its
doorway trace equals the original door's on every tick.

Text format, one item per line (blank-separated fields; block states carry no spaces):
    origin X Y Z
    floor STATE X0 X1 Z0 Z1 Y0 Y1        absolute, inclusive
    flush N
    cmd setblock ~x ~y ~z STATE[{NBT}] [strict]   the build, in Build.to_commands order
    input x y z                           relative; a redstone block set and removed there
    schedule SETTLE CYCLES HALF
    watch x y z                           relative; the doorway cells compared
    slot x y z ORIGINAL_STATE             a cell the searcher may empty and refill
    refcmd setblock ...                   the whole door, when the build above is cut smaller (compose)
    alpha STATE                           a state the searcher may put in a slot
"""

from pathlib import Path

from redstone import door as door_mod
from redstone import fileformat, library
from redstone.harness import FLUSH_TICKS
from redstone.plots import PLOTS
from redstone.plots import plot_for

FLOOR = "sandstone"
FLOOR_Y = 55


def doorway_cells(spec) -> list[tuple[int, int, int]]:
    d = spec.door["doorway"]
    normal, w_axis, h_axis = door_mod._axes(d["facing"])
    cells = []
    for h in range(d["height"]):
        for w in range(d["width"]):
            p = list(d["origin"])
            p[w_axis] += w
            p[h_axis] += h
            cells.append(tuple(p))
    return cells


def load_spec(name: str):
    spec = fileformat.load(library.path_of(name))
    if spec.update_pass != "strict":
        raise SystemExit("the searcher builds with setblock ... strict only: give the spec update_pass: strict")
    if len(spec.inputs) != 1:
        raise SystemExit("the probe drives exactly one input")
    return spec


def plot_of(spec):
    return plot_for(spec.path) or PLOTS["main"]


def write_case(spec, out: Path, slots: list[tuple[int, int, int]], alphabet: list[str],
               settle: int = 60, cycles: int = 2, half: int = 40, drop=frozenset()) -> None:
    plot = plot_of(spec)
    ox, oy, oz = plot.origin
    (inp,) = spec.inputs.values()
    design = {p: s for p, s in spec.build.blocks.items() if p != inp and p not in drop}
    from redstone.build import Build, namespaced
    build = Build(design)
    lo, hi = build.bounds()
    lines = [f"origin {ox} {oy} {oz}",
             f"floor {FLOOR} {ox + lo[0] - 3} {ox + hi[0] + 3} {oz + lo[2] - 3} {oz + hi[2] + 3} "
             f"{min(FLOOR_Y, oy - 1) - 1} {FLOOR_Y}",
             f"flush {FLUSH_TICKS}"]
    lines += [f"cmd {c}" for c in build.to_commands("strict")]
    if drop:
        whole = Build({p: s for p, s in spec.build.blocks.items() if p != inp})
        lines += [f"refcmd {c}" for c in whole.to_commands("strict")]
    lines.append("input {} {} {}".format(*inp))
    lines.append(f"schedule {settle} {cycles} {half}")
    lines += ["watch {} {} {}".format(*p) for p in doorway_cells(spec)]
    for p in slots:
        lines.append("slot {} {} {} {}".format(*p, design.get(p, "air")))
    # namespaced like the slot states: the searchers drop an alpha line equal to one, as text
    lines += [f"alpha {namespaced(s)}" for s in alphabet]
    out.write_text("\n".join(lines) + "\n")
