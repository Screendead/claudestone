"""Brute force over the centre train's pulse starts (ticks after the first pulse, 2 gt pulses) on a
motion layout, scripted on redsim: which schedules open and close the door and how soon.
    python sketches/door/v2/gaps.py SPEC.yaml
Pistons are named in the layout's own cells (A, B low/high, S, T below)."""
import itertools
import os
import sys
from multiprocessing import Pool

sys.path.insert(0, os.getcwd())
from redstone import fileformat
from scripts import timing
from redstone import spec as spec_module

RIM = [(0, 5, 1), (0, 6, 1), (0, 7, 1), (6, 5, 1), (6, 6, 1), (6, 7, 1)]
A, B_LOW, B_HIGH, S, T = (3, 2, 1), (3, 3, 1), (3, 4, 1), (1, 4, 1), (3, 9, 1)
T0 = spec_module.SETTLE + 4
PERIOD = 70
SPEC = None


def events(s, a1, bh, a2, bl, t):
    evs = []
    for start in (T0, T0 + PERIOD):
        for p in RIM:
            evs += [(start, p, 0), (start + 2, p, 1)]
        for off, p in ((0, B_LOW), (s, S), (a1, A), (bh, B_HIGH), (a2, A), (bl, B_LOW), (t, T)):
            evs += [(start + off, p, 0), (start + off + 2, p, 1)]
    evs.sort(key=lambda e: e[0])
    return [timing.Event(*e) for e in evs]


def run(times):
    spec = fileformat.load(SPEC)
    test = next(t for t in spec.tests if "door_cycle" in t)
    r = timing.simulate(spec, test, events(*times))
    if r.error or r.unfired:
        return times, None
    way = r.doorway
    t1 = T0 + PERIOD
    if way[t1 - 2][0] or not way[-1][1] or r.frames[-1] != r.frames[spec_module.SETTLE - 1]:
        return times, None
    a = t1 - 1
    while a > T0 and not way[a - 2][0]:
        a -= 1
    b = r.ticks
    while b > t1 and way[b - 2][1]:
        b -= 1
    return times, (a - T0, b - t1)


def main(path):
    global SPEC
    SPEC = path
    grid = []
    for ds, da1, dbh, da2, dbl in itertools.product((2, 4), (2, 4), (2, 4, 6), (2, 4, 6, 8), (2, 3, 4, 5, 6)):
        s = ds
        a1 = s + da1
        bh = a1 + dbh
        a2 = bh + da2
        bl = a2 + dbl
        for t in sorted({bh + 2, bh + 4, bh + 6, a2 + 2, a2 + 4, bl, bl + 2}):
            grid.append((s, a1, bh, a2, bl, t))
    with Pool(4, initializer=init, initargs=(path,)) as pool:
        out = pool.map(run, grid, chunksize=16)
    good = sorted(((max(r), sum(r), t) for t, r in out if r), key=lambda x: x[:2])
    print(f"{len(good)} of {len(grid)} schedules work (s a1 bh a2 bl t -> open, close after the first pulse)")
    for worst, _, t in good[:25]:
        print(" ", t, dict(out)[t])


def init(path):
    global SPEC
    SPEC = path


if __name__ == "__main__":
    main(sys.argv[1])
