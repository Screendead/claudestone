"""Searches the gaps of door_3x3_motion's pulse train on redsim for the shortest train that still toggles:
    python sketches/door/door_3x3_gaps.py [step]
Each candidate is replayed open then close; it passes if the doorway is clear after the opening, shut after the
closing, and the world ends as it began."""
import itertools
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from redstone import fileformat  # noqa: E402
from scripts import timing  # noqa: E402

HERE = Path(__file__).parent
spec = fileformat.load(HERE / "door_3x3_motion.redstone.yaml")
RIM = [(0, 3, 1), (0, 4, 1), (0, 5, 1), (6, 3, 1), (6, 4, 1), (6, 5, 1)]
A, B_LOW, B_HIGH, S, T = (3, 0, 1), (3, 1, 1), (3, 2, 1), (1, 2, 1), (3, 7, 1)
ORDER = [S, A, B_HIGH, A, B_LOW, T]
START, PERIOD, W = 24, 60, 2


def schedule(gaps):
    ev = []

    def pulse(t, p):
        ev.append(timing.Event(t, p, 0))
        ev.append(timing.Event(t + W, p, 1))
    for k in range(2):
        t = START + k * PERIOD
        for p in RIM + [B_LOW]:
            pulse(t, p)
        for gap, p in zip(gaps, ORDER):
            t += gap
            pulse(t, p)
    return sorted(ev, key=lambda e: e.tick)


def ok(gaps):
    run = timing.simulate(spec, spec.tests[0], schedule(gaps))
    if run.error or run.ticks < START + 2 * PERIOD:
        return None
    if run.doorway[START + PERIOD - 3][0] or not run.doorway[-1][1] or run.frames[-1] != run.frames[0]:
        return None
    clear = next(t for t in range(START, START + PERIOD) if not run.doorway[t][0]) - START + 1
    shut = next(t for t in range(START + PERIOD, run.ticks) if run.doorway[t][1]) - START - PERIOD + 1
    return clear, shut


if __name__ == "__main__":
    step = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    found = []
    for gaps in itertools.product(range(step, 9, step), repeat=6):
        r = ok(gaps)
        if r:
            found.append((sum(gaps), r, gaps))
    found.sort()
    print(f"{len(found)} trains toggle; shortest:")
    for total, (clear, shut), gaps in found[:12]:
        print(f"  gaps {gaps} total {total}: clear +{clear}, shut +{shut} from the first pulse")
