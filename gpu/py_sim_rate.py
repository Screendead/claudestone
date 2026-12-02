"""Rate of scripts/door2/sim.py: a row of 9 sticky pistons each pushing 2 quartz,
driven by redstone blocks set/removed every 6 ticks through a repeater. Run from the repo root."""
import sys, time
sys.path.insert(0, '.')
from scripts.door2.sim import World, B
blocks = {}
pist = []
for x in range(9):
    y, z = 1, 0
    blocks[(x, y, z)] = B('sticky_piston', facing='south', extended=False)
    blocks[(x, y, z + 1)] = B('quartz')
    blocks[(x, y, z + 2)] = B('quartz')
    pist.append((x, y, z))
# driver: repeater behind each piston, powered from a cell we toggle
for (x, y, z) in pist:
    blocks[(x, y, z - 1)] = B('repeater', facing='north', delay=1, powered=False, locked=False)
    blocks[(x, y - 1, z - 1)] = B('stone')
w = World(); w.load(blocks)
N = 3000; t = time.perf_counter(); on = False
for k in range(N):
    if k % 6 == 0:
        on = not on
        for (x, y, z) in pist:
            w.cmd_set((x, y, z - 2), B('rb') if on else B('air'))
    w.tick()
dt = time.perf_counter() - t
print(f'{N} ticks in {dt:.3f}s: {N/dt:.0f} contraption-ticks/s; blocks now {len(w.b)}, BE {len(w.be)}; log {len(w.log)}')
ext = [e for e in w.log if e[2].startswith('EXTEND')]
print(f'{len(ext)} extends over {N // 12} on-toggles: {len(ext) / (N // 12):.2f} per toggle')
