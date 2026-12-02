"""Writes the firing schedule for door_3x3_motion, the same pulse train for opening and closing:
    python sketches/door/door_3x3_motion.py [key=tick ...] > F.json
    python -m scripts.timing sketches/door/door_3x3_motion.redstone.yaml --schedule F.json --all --from 20 --to 110
Keys are the pulse starts after the first one: s a1 b1 a2 b2 t rim, and w, the pulse length."""
import json
import sys

RIM = [(0, 3, 1), (0, 4, 1), (0, 5, 1), (6, 3, 1), (6, 4, 1), (6, 5, 1)]
A, B_LOW, B_HIGH, S, T = (3, 0, 1), (3, 1, 1), (3, 2, 1), (1, 2, 1), (3, 7, 1)
args = dict(a.split("=") for a in sys.argv[1:])
g = lambda k, d: int(args.get(k, d))
W = g("w", 2)
events = []


def pulse(t, p):
    events.append({"tick": t, "piston": list(p), "fire": "extend"})
    events.append({"tick": t + W, "piston": list(p), "fire": "retract"})


for start in (24, 24 + g("period", 50)):
    for p in RIM:
        pulse(start + g("rim", 0), p)
    pulse(start, B_LOW)               # b: bottom block down / parked block's neighbour up
    pulse(start + g("s", 4), S)       # s: park it / bring it back under the column
    pulse(start + g("a1", 8), A)      # a: lift the fetcher (and what stands on it)
    pulse(start + g("b1", 12), B_HIGH)  # b: centre block down / both blocks up
    pulse(start + g("a2", 18), A)     # a: fetcher back down
    pulse(start + g("b2", 24), B_LOW)   # b: centre block out / nothing
    pulse(start + g("t", 28), T)      # t: top block up / the whole column down
events.sort(key=lambda e: e["tick"])
json.dump({"events": events}, sys.stdout)
