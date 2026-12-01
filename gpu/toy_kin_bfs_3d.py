"""toy_kin_bfs_rest.py's pulse moves in a two-layer box: the doorway plane z=0 and a wall cavity
z=1, each (N+2m)^2; pistons at every edge cell of both layers facing in (x, y) and behind every
(x, y) column facing -z (cell 0 is z=1, cell 1 is z=0), so a block can be pulled back into the
cavity and moved sideways there. State = block mask. Still a toy: no pistons inside the box."""
import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import sys, time
from math import comb
from collections import deque

def run(N, m, cap, tmax):
    W = N + 2 * m
    idx = lambda x, y, z: (z * W + y) * W + x
    lines = []
    for z in (0, 1):
        for x in range(W):
            lines.append([idx(x, y, z) for y in range(W)]); lines.append([idx(x, y, z) for y in reversed(range(W))])
        for y in range(W):
            lines.append([idx(x, y, z) for x in range(W)]); lines.append([idx(x, y, z) for x in reversed(range(W))])
    for x in range(W):
        for y in range(W):
            lines.append([idx(x, y, 1), idx(x, y, 0)])
    door = 0
    for x in range(m, m + N):
        for y in range(m, m + N):
            door |= 1 << idx(x, y, 0)
    seen = {door: 0}; q = deque([door]); goal = None; t = time.time()
    while q:
        b = q.popleft(); d = seen[b]
        if goal is None and b & door == 0:
            goal = d
        for ln in lines:
            outs = []
            if b >> ln[0] & 1:
                k = 0
                while k < len(ln) and (b >> ln[k] & 1): k += 1
                if k <= 12 and k < len(ln):
                    sh = b & ~(1 << ln[0]) | (1 << ln[k]); outs.append(sh)
                    if k > 1:
                        outs.append(sh & ~(1 << ln[1]) | (1 << ln[0]))
            elif len(ln) > 1 and (b >> ln[1] & 1):
                outs.append(b & ~(1 << ln[1]) | (1 << ln[0]))
            for nb in outs:
                if nb not in seen:
                    seen[nb] = d + 1; q.append(nb)
                    if len(seen) >= cap or time.time() - t > tmax:
                        return len(seen), goal, d, time.time() - t, True, len(lines)
    return len(seen), goal, max(seen.values()), time.time() - t, False, len(lines)

cap, tmax = int(sys.argv[1]), float(sys.argv[2])
for N, m in [(2, 1), (3, 1), (4, 1), (3, 2)]:
    R = 2 * (N + 2 * m) ** 2
    n, g, depth, dt, capped, P = run(N, m, cap, tmax)
    print(f"{N}x{N} m{m}: R={R}, {P} pistons, bound C(R,{N*N})={comb(R, N*N):.3g}; {'>=' if capped else ''}{n} reachable, open at depth {g}, depth reached {depth}, {dt:.1f}s, {n/max(dt,1e-9):.0f} states/s")
