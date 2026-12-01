"""Toy 2D kinematics: an NxN doorway in a (N+2m)^2 in-plane region; one sticky piston outside
the region at every edge cell, facing in. Macro moves from rest: extend (push <=12, the cell past
the line must be free and inside), sticky retract (pulls the block 2 cells out into the head's
cell). Extended heads are immovable. State = (block mask, extended mask). BFS from closed
(doorway full, all retracted). Counts reachable states and the depth of the first open state
(doorway empty, all retracted). A toy: real doors are 3D, with more pistons inside the region."""
import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import sys, time
from collections import deque

def run(N, m, cap):
    W = N + 2 * m
    idx = lambda x, y: y * W + x
    lines = []  # each piston: list of cell indices from the edge inward
    for x in range(W):
        lines.append([idx(x, y) for y in range(W)])
        lines.append([idx(x, y) for y in reversed(range(W))])
    for y in range(W):
        lines.append([idx(x, y) for x in range(W)])
        lines.append([idx(x, y) for x in reversed(range(W))])
    P = len(lines)
    door = 0
    for x in range(m, m + N):
        for y in range(m, m + N):
            door |= 1 << idx(x, y)
    start = (door, 0)
    heads = [1 << ln[0] for ln in lines]
    seen = {start: 0}
    q = deque([start]); goal_depth = None; t = time.time()
    while q:
        s = q.popleft(); b, e = s; d = seen[s]
        if goal_depth is None and b & door == 0 and e == 0:
            goal_depth = d
        hm = 0
        for i in range(P):
            if e >> i & 1: hm |= heads[i]
        for i, ln in enumerate(lines):
            if e >> i & 1:
                nb = b
                if len(ln) > 1 and (b >> ln[1] & 1):
                    nb = (b & ~(1 << ln[1])) | (1 << ln[0])
                ns = (nb, e & ~(1 << i))
            else:
                if hm >> ln[0] & 1: continue
                k = 0
                while k < len(ln) and (b >> ln[k] & 1): k += 1
                if k > 12 or (k > 0 and k == len(ln)): continue
                if k < len(ln) and (hm >> ln[k] & 1): continue
                if k == 0:
                    nb = b
                else:
                    nb = b & ~(1 << ln[0]) | (1 << ln[k])
                ns = (nb, e | (1 << i))
            if ns not in seen:
                seen[ns] = d + 1; q.append(ns)
                if len(seen) >= cap:
                    return len(seen), goal_depth, d, time.time() - t, True
    return len(seen), goal_depth, max(seen.values()), time.time() - t, False

for N, m in [(2, 1), (3, 1), (3, 2), (4, 1)]:
    n, g, depth, dt, capped = run(N, m, int(sys.argv[1]) if len(sys.argv) > 1 else 3_000_000)
    print(f"{N}x{N} margin {m}: {'>=' if capped else ''}{n} states, open reached at depth {g}, max depth {depth}, {dt:.1f}s ({n/dt:.0f} states/s)")
