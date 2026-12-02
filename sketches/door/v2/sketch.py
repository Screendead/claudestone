"""Writes a fill sketch from a plane picture: a growing hole over a region and a steps test on chosen cells.
    python sketches/door/v2/sketch.py PICTURE.txt x0,y0:x1,y1 N "open: x,y=Q x,y=. ...; closed: ..." [wait] > SKETCH.yaml
Cells are picture columns and rows from the bottom left; Q is smooth_quartz and . is air. The test drives the
input on and off twice and checks the cells after each wait. The door_cycle test is left out, so
scripts.fill screens only these checks (a part of the door can be searched before the rest is wired)."""
import contextlib
import io
import os
import sys

sys.path.insert(0, os.getcwd())
from tools import plane_door

Y0 = 1
BLOCK = {"Q": "smooth_quartz", ".": "air"}
STATES = "[air, 'observer[facing=up]', 'observer[facing=down]', 'observer[facing=east]', 'observer[facing=west]', note_block, stone, iron_trapdoor]"


def main(pic, region, grow, checks, wait="60"):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        plane_door.main(pic)
    text = out.getvalue()
    head = text[:text.index("tests:")]
    (x0, y0), (x1, y1) = (map(int, c.split(",")) for c in region.split(":"))
    want = {}
    for part in checks.split(";"):
        k, cells = part.split(":")
        want[k.strip()] = [(c.split("=")[0].split(","), c.split("=")[1]) for c in cells.split()]
    steps = []
    for _ in range(2):
        for level, k in ((1, "open"), (0, "closed")):
            steps += [f"  - drive: {{door_in: {level}}}", f"  - wait: {wait}"]
            steps += [f"  - check: if block ~{x} ~{int(y) + Y0} ~1 {BLOCK[b]}" for (x, y), b in want[k]]
    name = head.split("\n", 1)[0]
    head = head.replace(name, name + "_sketch", 1)
    print(head + "holes:\n" + f"  wire: {{states: {STATES}, grow: {grow}, region: {{box: [[{x0}, {y0 + Y0}, 1], [{x1}, {y1 + Y0}, 1]]}}}}\n"
          + "tests:\n- name: part\n  steps:\n" + "\n".join(steps))


if __name__ == "__main__":
    main(*sys.argv[1:])
