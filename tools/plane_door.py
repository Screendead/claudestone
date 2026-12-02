"""Writes a one-plane door spec from a picture of the plane, so a layout can be redrawn in seconds:
    python -m tools.plane_door PICTURE.txt > library/door/<name>.redstone.yaml
The picture's header lines are `key: value` (name, description, doorway: x,y,w,h in picture columns and rows
counted from the bottom left, traits, input: x,y of the observer that reads the lever, waits: open,close ticks,
and for a sketch `holes: ?=air,@observer; #=...`, each glyph a hole over those states);
then a blank line and the plane, top row first, one glyph per cell from GLYPHS. The plane is built at z=1
between the hallway's walls at z=0 and z=2; the fixture repeater stands behind the input observer."""
import sys

GLYPHS = {
    ".": "air", "Q": "smooth_quartz", "K": "stone", "N": "note_block", "D": "iron_trapdoor", "O": "obsidian",
    "^": "observer[facing=up]", "v": "observer[facing=down]", ">": "observer[facing=east]", "<": "observer[facing=west]",
    "I": "observer[facing=south]",
    "U": "sticky_piston[facing=up]", "T": "sticky_piston[facing=down]", "E": "sticky_piston[facing=east]",
    "X": "sticky_piston[facing=west]",
    "P": "piston[facing=up]", "H": "piston[facing=down]",
    "1": "repeater[facing=east,delay=1]", "2": "repeater[facing=east,delay=2]", "3": "repeater[facing=east,delay=3]", "4": "repeater[facing=east,delay=4]",
    "5": "repeater[facing=west,delay=1]", "6": "repeater[facing=west,delay=2]", "7": "repeater[facing=west,delay=3]", "8": "repeater[facing=west,delay=4]",
}


def main(path):
    head, _, body = open(path).read().partition("\n\n")
    meta = dict(line.split(": ", 1) for line in head.splitlines())
    rows = [r for r in body.splitlines() if r.strip()][::-1]  # rows[0] is the bottom row
    width = max(map(len, rows))
    dx, dy, dw, dh = map(int, meta["doorway"].split(","))
    ix, iy = map(int, meta["input"].split(","))
    wait_open, wait_close = map(int, meta["waits"].split(","))
    y0 = 1  # room for the fixture's support block under the lowest row
    holes = dict(h.strip().split("=", 1) for h in meta["holes"].split(";")) if "holes" in meta else {}
    used = sorted({g for r in rows for g in r} - {".", "W"} - set(holes))  # W: surface material standing in the plane
    out = [f"name: {meta['name']}", f"description: {meta['description']}", *([f"traits: [{meta['traits']}]"] if "traits" in meta else []), "update_pass: strict", "palette:",
           "  .: air", "  W: white_concrete"]
    out += [f"  {g!r}: {GLYPHS[g]!r}" if g in "^<>12345678" or "[" in GLYPHS[g] else f"  {g}: {GLYPHS[g]}" for g in used]
    out += [f"  {g!r}: {{hole: h{k}}}" for k, g in enumerate(holes)]
    out += ["  r: {name: rep, block: 'repeater[facing=south]', fixture: true}", "  s: {block: stone, fixture: true}",
            "  i: {input: door_in}", "layers:"]
    for y in range(len(rows) + y0):
        py = y - y0
        plane = rows[py].ljust(width, ".") if py >= 0 else "." * width
        wall = "".join("W" if (dx <= x < dx + dw and py in (dy - 1, dy + dh)) or (x in (dx - 1, dx + dw) and dy <= py < dy + dh)
                       else "." for x in range(width))
        behind = list(wall)
        drive = ["."] * width
        if py == iy:
            behind[ix], drive[ix] = "r", "i"
        if py == iy - 1:
            behind[ix] = "s"
        out += [f"  {y}: |", f"    {wall}", f"    {plane}", f"    {''.join(behind)}", f"    {''.join(drive)}"]
    if holes:
        out += ["holes:"] + [f"  h{k}: {{states: [{', '.join(repr(v) for v in states.split(','))}]}}"
                             for k, states in enumerate(holes.values())]
    cells = [(x, y + y0) for y in range(dy, dy + dh) for x in range(dx, dx + dw)]
    is_ = lambda block: [f"  - check: if block ~{x} ~{y} ~1 {block}" for x, y in cells]
    out += ["door:", f"  doorway: {{origin: [{dx}, {dy + y0}, 1], width: {dw}, height: {dh}, facing: north}}", "  depth: 1",
            "  blocks: closed", "  surface: [white_concrete]", "  input: door_in", "  repeater: rep", "tests:",
            "- name: toggles", "  steps:"]
    for _ in range(2):
        out += ["  - drive: {door_in: 1}", f"  - wait: {wait_open}", *is_("air"),
                "  - drive: {door_in: 0}", f"  - wait: {wait_close}", *is_("smooth_quartz")]
    out += ["- name: cycle", f"  door_cycle: {{cycles: 3, max_open: {meta['max_open']}, max_close: {meta['max_close']}, "
            f"max_volume: {meta['max_volume']}}}"]
    print("\n".join(out))


if __name__ == "__main__":
    main(sys.argv[1])
