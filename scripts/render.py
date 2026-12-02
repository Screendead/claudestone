"""Pictures of a spec for a vision model (Read the PNGs). Pillow only, no game assets.

    python -m scripts.render <spec> [--layers] [--iso] [--out DIR] [--cell N] [--y A[-B]]
    python -m scripts.render <spec> --front [--z A[-B]] [--frames ...]  # a vertical build: one picture per z slice
    python -m scripts.render <spec> --frames "<test>" [--sim | --trace] [--iso] [--ticks A:B]
    python -m scripts.render <spec> --colour duty --duty duty.json     # scripts.duty --json, or {"x,y,z": jobs}
    python -m scripts.render --side-by-side <specA> <specB> [--layers] [--iso]

<spec> is a library spec name or a .redstone.yaml path. With neither --layers nor --iso both are
drawn. Outputs go to renders/<spec>/ (gitignored) unless --out says otherwise, and the paths are printed.
Coordinates are the spec's: x east (left to right), z south (top to bottom), y up. Arrows are
signal flow for repeaters and comparators and the facing for pistons and droppers.
--frames writes <test>.gif and <test>_sheet.png (key ticks). It replays a recorded trace
(--trace, the default when one exists; dense traces from `scripts.try --trace` show every signal)
or runs the test on redsim (--sim: also moving pistons, and the only source for door_cycle).
"""

import argparse
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from redstone import fileformat, library, render
from redstone.render import World, auto_cell, font

REPO = Path(__file__).resolve().parent.parent


def load_spec(arg: str):
    path = Path(arg)
    return fileformat.load(path if path.suffix == ".yaml" else library.path_of(arg))


def layer_range(text: str | None, lo: int, hi: int):
    if not text:
        return lo, hi
    a, _, b = text.partition("-")
    return max(lo, int(a)), min(hi, int(b or a))


def duty_of(args) -> dict | None:
    if not args.colour:
        return None
    kind, _, path = args.colour.partition(":")
    if kind != "duty":
        raise SystemExit("--colour takes: duty")
    path = path or args.duty
    if not path:
        raise SystemExit("--colour duty needs the JSON file: --duty FILE")
    raw = json.loads(Path(path).read_text())
    if "blocks" in raw:  # scripts.duty --json
        raw = {",".join(map(str, b["pos"])): b["count"] for b in raw["blocks"]}
    return {tuple(int(v) for v in k.split(",")): int(n) for k, n in raw.items()}


def layers_of(world: World, ys):
    return sorted({p[1] for p in set(world.states) | set(world.inputs) if ys[0] <= p[1] <= ys[1]})


def save(im: Image.Image, path: Path, paths: list):
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    paths.append(f"{path}  ({im.width}x{im.height})")


def sheet(images: list[Image.Image], max_w=2400, gap=12, bg=(255, 255, 255)) -> Image.Image:
    """Tile images in rows, wrapping at max_w."""
    rows, row, w = [], [], 0
    for im in images:
        if row and w + im.width + gap > max_w:
            rows.append(row)
            row, w = [], 0
        row.append(im)
        w += im.width + gap
    rows.append(row)
    out = Image.new("RGB", (max(sum(i.width + gap for i in r) for r in rows), sum(max(i.height for i in r) + gap for r in rows)), bg)
    y = 0
    for r in rows:
        x = 0
        for im in r:
            out.paste(im, (x, y))
            x += im.width + gap
        y += max(i.height for i in r) + gap
    return out


def layer_images(world: World, bounds, ys, cell, duty, legend=True, titles=True, name=""):
    axis = "y" if world.front_top is None else "z"
    return [(y, render.layer_image(world, y, bounds, cell, duty, legend=legend,
                                   title=f"{name} {axis}={y}" if titles else f"{axis}={y}")) for y in layers_of(world, ys)]


def banner(im: Image.Image, text: str, sub: str = "") -> Image.Image:
    out = Image.new("RGB", (max(im.width, 640), im.height + 40), (255, 255, 255))
    out.paste(im, (0, 40))
    d = ImageDraw.Draw(out)
    d.text((8, 20), text, fill=(20, 20, 20), font=font(18), anchor="lm")
    if sub:
        d.text((out.width - 8, 20), sub, fill=(120, 120, 120), font=font(12), anchor="rm")
    return out


def frame_image(world: World, bounds, ys, cell, iso: bool, unit=None) -> Image.Image:
    if iso:
        return render.iso_image(world, bounds, None, unit, ys)
    ims = [im for _, im in layer_images(world, bounds, ys, cell, None, legend=False, titles=False)]
    return sheet(ims, max_w=max(1, 2 * (ims[0].width + 12)) if ims else 1)


def run_frames(spec, test: str, args, out: Path, paths: list):
    from redstone import render_frames
    source = "sim" if args.sim else "trace"
    note = ""
    try:
        if args.sim or "door_cycle" in next((t for t in spec.tests if t["name"] == test), {}):
            frames, note = render_frames.sim_frames(spec, test, args.max_frames)
            source = "sim"
        else:
            frames, note = render_frames.trace_frames(spec, test)
    except SystemExit:
        if args.trace or args.sim:
            raise
        frames, note = render_frames.sim_frames(spec, test, args.max_frames)
        source = "sim"
    if args.ticks:
        a, _, b = args.ticks.partition(":")
        frames = [f for f in frames if int(a or 0) <= f[0] <= int(b or 10**9)]
    if not frames:
        raise SystemExit("no frames in range")
    frames = frames[:args.max_frames]
    if args.front:
        top = max(w.bounds()[1][1] for _, _, w in frames)
        frames = [(t, e, render.front_view(w, top)[0]) for t, e, w in frames]
    base = frames[0][2]
    bounds = base.bounds()
    # a frame's blocks may sit outside the static bounds (a piston head's travel): take the union
    for _, _, w in frames:
        lo, hi = w.bounds()
        bounds = (tuple(map(min, bounds[0], lo)), tuple(map(max, bounds[1], hi)))
    picked = args.z if args.front else args.y
    ys = layer_range(picked, bounds[0][1], bounds[1][1])
    if not picked:  # only layers where something moves or carries signal
        from redstone.harness import signal
        live = {p[1] for _, _, w in frames for p in w.changed} | {p[1] for p in base.inputs} | \
               {p[1] for p, st in base.states.items() if not st.startswith("moving:") and signal(st)}
        ys = (min(live), max(live)) if live else ys
    nx = bounds[1][0] - bounds[0][0] + 1
    cell = args.cell or max(8, min(30, 1700 // max(1, nx * 2)))
    unit = render.iso_unit(bounds, ys)
    images, labels = [], []
    prev_tick = None
    for tick, event, w in frames:
        im = frame_image(w, bounds, ys, cell, args.iso and not args.front, unit)
        gap = "" if prev_tick is None or tick - prev_tick <= 1 else f"  (+{tick - prev_tick - 1} unchanged ticks before)"
        images.append(banner(im, f"{spec.name} / {test}   tick {tick}{gap}   {event}"[:105], f"{source}; orange = changed"))
        labels.append((tick, event))
        prev_tick = tick
    W = max(i.width for i in images)
    H = max(i.height for i in images)
    uniform = []
    for im in images:
        c = Image.new("RGB", (W, H), (255, 255, 255))
        c.paste(im, (0, 0))
        uniform.append(c)
    slug = re.sub(r"[^\w.-]+", "_", test)
    gif = out / f"{slug}.gif"
    gif.parent.mkdir(parents=True, exist_ok=True)
    pal = [im.convert("P", palette=Image.ADAPTIVE) for im in uniform]
    dur = [140] * len(pal)
    dur[0] = dur[-1] = 900
    pal[0].save(gif, save_all=True, append_images=pal[1:], duration=dur, loop=0, disposal=2)
    paths.append(f"{gif}  ({W}x{H}, {len(pal)} frames, ticks {frames[0][0]}..{frames[-1][0]})")
    n = len(uniform)
    keys = sorted({round(i * (n - 1) / max(1, min(7, n - 1))) for i in range(min(8, n))})
    tw = min(W, 1000)
    tiles = [uniform[i].resize((tw, int(H * tw / W)), Image.LANCZOS) for i in keys]
    save(sheet(tiles, max_w=2100), out / f"{slug}_sheet.png", paths)
    return note


def front_slices(spec, args, out: Path, paths: list):
    """One picture per z slice, up at the top: the view a vertical build (a door) is read in."""
    world = world_of_spec(spec)
    world, duty = render.front_view(world, world.bounds()[1][1], duty_of(args))
    bounds = world.bounds()
    zs = layer_range(args.z, bounds[0][1], bounds[1][1])
    cell = args.cell or auto_cell(bounds[1][0] - bounds[0][0] + 1, bounds[1][2] - bounds[0][2] + 1)
    for z in layers_of(world, zs):
        im = render.layer_image(world, z, bounds, cell, duty, title=f"{spec.name} z={z}")
        save(render.duty_legend(im) if duty else im, out / f"front_z{z:02d}.png", paths)
    print(render.summary(world_of_spec(spec)))


def layers_and_iso(spec, args, out: Path, paths: list):
    if args.front:
        return front_slices(spec, args, out, paths)
    world = world_of_spec(spec)
    duty = duty_of(args)
    bounds = world.bounds()
    ys = layer_range(args.y, bounds[0][1], bounds[1][1])
    both = not args.layers and not args.iso
    if args.layers or both:
        nx, nz = bounds[1][0] - bounds[0][0] + 1, bounds[1][2] - bounds[0][2] + 1
        cell = args.cell or auto_cell(nx, nz)
        imgs = layer_images(world, bounds, ys, cell, duty, name=spec.name)
        for y, im in imgs:
            save(render.duty_legend(im) if duty else im, out / f"layer_y{y:02d}.png", paths)
        if len(imgs) > 1 and sum(i.height for _, i in imgs) < 6000:
            allim = sheet([i for _, i in imgs], max_w=2600)
            save(render.duty_legend(allim) if duty else allim, out / "layers_all.png", paths)
    if args.iso or both:
        im = render.iso_image(world, bounds, duty, ys=ys, title=f"{spec.name}  y{ys[0]}..{ys[1]}")
        save(render.duty_legend(im) if duty else im, out / "iso.png", paths)
    print(render.summary(world))


def world_of_spec(spec):
    return render.world_of_spec(spec)


def side_by_side(a, b, args, out: Path, paths: list):
    wa, wb = world_of_spec(a), world_of_spec(b)
    ba, bb = wa.bounds(), wb.bounds()
    both = not args.layers and not args.iso
    tag = f"{a.name}__vs__{b.name}"
    if args.layers or both:
        sizes = [(h[0] - l[0] + 1, h[2] - l[2] + 1) for l, h in (ba, bb)]
        cell = args.cell or min(auto_cell(nx * 2 + 1, nz) for nx, nz in sizes)
        rows = []
        ya = {p[1] for p in set(wa.states) | set(wa.inputs)}
        yb = {p[1] for p in set(wb.states) | set(wb.inputs)}
        # layer y of A beside layer y of B, both at the same cell size (a missing layer is blank)
        for y in sorted(ya | yb):
            ims = []
            for w, bd, nm in ((wa, ba, a.name), (wb, bb, b.name)):
                if any(p[1] == y for p in set(w.states) | set(w.inputs)):
                    ims.append(render.layer_image(w, y, bd, cell, title=f"{nm} y={y}"))
            rows.append(sheet(ims, max_w=10**6, gap=40))
        save(stack(rows), out / f"{tag}_layers.png", paths)
    if args.iso or both:
        unit = min(render.iso_unit(ba), render.iso_unit(bb))
        ims = [render.iso_image(w, bd, unit=unit, title=f"{nm} ({bd[1][0] - bd[0][0] + 1}x{bd[1][1] - bd[0][1] + 1}x{bd[1][2] - bd[0][2] + 1})")
               for w, bd, nm in ((wa, ba, a.name), (wb, bb, b.name))]
        save(sheet(ims, max_w=10**6, gap=30), out / f"{tag}_iso.png", paths)
    for s, w in ((a, wa), (b, wb)):
        print(f"{s.name}: {render.summary(w)}")


def stack(rows):
    W, H = max(r.width for r in rows), sum(r.height + 24 for r in rows)
    out = Image.new("RGB", (W, H), (255, 255, 255))
    y = 0
    for r in rows:
        out.paste(r, (0, y))
        y += r.height + 24
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec", nargs="?")
    ap.add_argument("--layers", action="store_true", help="top-down grid per layer")
    ap.add_argument("--iso", action="store_true", help="isometric 3D view")
    ap.add_argument("--out", help="output directory (default renders/<spec>)")
    ap.add_argument("--cell", type=int, help="pixels per block in the layer view")
    ap.add_argument("--y", help="layers to draw: N or A-B")
    ap.add_argument("--front", action="store_true", help="front view: one picture per z slice, up at the top")
    ap.add_argument("--z", help="--front: slices to draw: N or A-B")
    ap.add_argument("--frames", metavar="TEST", help="GIF and contact sheet of a test")
    ap.add_argument("--sim", action="store_true", help="--frames: run on redsim")
    ap.add_argument("--trace", action="store_true", help="--frames: replay the recorded trace only")
    ap.add_argument("--ticks", help="--frames: A:B window of ticks")
    ap.add_argument("--max-frames", type=int, default=240)
    ap.add_argument("--colour", "--color", metavar="duty", help="colour blocks by job count (duty), or duty:FILE")
    ap.add_argument("--duty", help="JSON {\"x,y,z\": count} for --colour duty")
    ap.add_argument("--side-by-side", nargs=2, metavar=("A", "B"))
    args = ap.parse_args(argv)
    paths: list[str] = []
    if args.side_by_side:
        a, b = (load_spec(n) for n in args.side_by_side)
        out = Path(args.out or REPO / "renders" / f"{a.name}__vs__{b.name}")
        side_by_side(a, b, args, out, paths)
    elif args.spec:
        spec = load_spec(args.spec)
        out = Path(args.out or REPO / "renders" / spec.name)
        if args.frames:
            note = run_frames(spec, args.frames, args, out, paths)
            if note:
                print("note:", note)
        else:
            layers_and_iso(spec, args, out, paths)
    else:
        ap.error("give a spec, or --side-by-side A B")
    print("\n".join(paths))


if __name__ == "__main__":
    main()
