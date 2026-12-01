"""Writes library/door/extender_up4_compact_qc_drive.redstone.yaml: the 4-piston column
driven cell by cell from harness inputs, to settle the drive waveform before any controller."""
import sys

COL = 2
# column rest states, y = layer
REST = {1: "sticky_piston[facing=up,extended=false]", 2: "sticky_piston[facing=up,extended=false]",
        3: "sticky_piston[facing=up,extended=false]", 4: "sticky_piston[facing=up,extended=false]",
        5: "honey_block", 6: "honey_block", 7: "honey_block", 8: "quartz_block"}
for y in range(9, 13):
    REST[y] = "air"
EXT = {1: "sticky_piston[facing=up,extended=true]", 2: "piston_head[facing=up]",
       3: "sticky_piston[facing=up,extended=true]", 4: "piston_head[facing=up]",
       5: "sticky_piston[facing=up,extended=true]", 6: "piston_head[facing=up]",
       7: "sticky_piston[facing=up,extended=true]", 8: "piston_head[facing=up]",
       9: "honey_block", 10: "honey_block", 11: "honey_block", 12: "quartz_block"}


def check(states):
    return {"check": " ".join(f"if block ~{COL} ~{y} ~1 {s}" for y, s in sorted(states.items()))}


def pulse(name, n=2):
    return [{"drive": {name: 1}}, {"wait": n}, {"drive": {name: 0}}]


steps = []
for name in ("l1", "l3", "l5", "l7"):
    steps += [{"drive": {name: 1}}, {"wait": 5}]
steps += [{"wait": 4}, check(EXT)]
seq = [("off", "l7"), ("off", "l5"), ("pulse", "l6"), ("off", "l3"), ("pulse", "l4"),
       ("pulse", "l5"), ("off", "l1"), ("pulse", "l2"), ("pulse", "l3"), ("pulse", "l4")]
for kind, name in seq:
    if kind == "off":
        steps += [{"drive": {name: 0}}, {"wait": 4}]
    else:
        steps += pulse(name) + [{"wait": 4}]
steps += [{"wait": 6}, check(REST)]

import yaml
spec = {
    "name": "extender_up4_compact_qc_drive",
    "description": "Harness-driven drive test of a 4-piston column under a 3-block honey rod: which cells to power, in what order.",
    "palette": {
        ".": "air", "q": {"block": "quartz_block", "fixture": True}, "g": "white_glazed_terracotta",
        "o": "obsidian", "h": "honey_block", "B": {"name": "blk", "block": "quartz_block"},
        "a": {"name": "p1", "block": "sticky_piston[facing=up,extended=false]"},
        "b": {"name": "p2", "block": "sticky_piston[facing=up,extended=false]"},
        "c": {"name": "p3", "block": "sticky_piston[facing=up,extended=false]"},
        "d": {"name": "p4", "block": "sticky_piston[facing=up,extended=false]"},
        "L": "repeater[facing=west,delay=1]", "R": "repeater[facing=east,delay=1]",
        "_": {"reserve": True},
        **{str(i): {"input": f"l{i}"} for i in range(1, 8)},
    },
    "layers": {
        0: ".....\n.o...\n.....\n",
        1: ".....\n1Lao.\n.....\n",
        2: ".....\n.obR2\n.....\n",
        3: ".....\n3Lco.\n.....\n",
        4: ".....\n.odR4\n.....\n",
        5: ".....\n5Lho.\n.....\n",
        6: ".....\n.ohR6\n.....\n",
        7: ".....\n7Lh..\n.....\n",
        8: "qqgqq\nqgBgq\nqqgqq\n",
        **{y: ".....\n.._..\n.....\n" for y in range(9, 13)},
    },
    "tests": [{"name": "drive 2 cycles", "settle": 10,
               "steps": [{"repeat": {"times": 2, "steps": steps}}]}],
}


class D(yaml.SafeDumper):
    pass


D.add_representer(str, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))
out = sys.argv[1]
with open(out, "w") as f:
    yaml.dump(spec, f, Dumper=D, sort_keys=False, width=4000)
