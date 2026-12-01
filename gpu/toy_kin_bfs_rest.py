"""Toy 2D kinematics, rest-state model: like toy_kin_bfs.py but every move is a whole piston
pulse from rest, so the state is the block mask alone (<= C(R, N^2)). Per edge piston:
cell 0 full: 'shift' (line +1, piston back empty: a normal piston, or a sticky spitting) or
'pulse' (sticky: line +1 then the first block pulled back, leaving a gap at cell 1);
cell 0 empty, cell 1 full: 'pull' (cell 1 -> cell 0). Push limit 12."""
import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import sys, time
from math import comb
from collections import deque

def run(N, m, cap):
    W = N + 2 * m
    idx = lambda x, y: y * W + x
    lines = []
    for x in range(W):
        lines.append([idx(x, y) for y in range(W)]); lines.append([idx(x, y) for y in reversed(range(W))])
    for y in range(W):
        lines.append([idx(x, y) for x in range(W)]); lines.append([idx(x, y) for x in reversed(range(W))])
    door = 0
    for x in range(m, m + N):
        for y in range(m, m + N):
            door |= 1 << idx(x, y)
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
                    if k >= 1:
                        outs.append(sh & ~(1 << ln[1]) | (1 << ln[0]) if k > 1 else b)
            elif len(ln) > 1 and (b >> ln[1] & 1):
                outs.append(b & ~(1 << ln[1]) | (1 << ln[0]))
            for nb in outs:
                if nb not in seen:
                    seen[nb] = d + 1; q.append(nb)
                    if len(seen) >= cap:
                        return len(seen), goal, d, time.time() - t, True
    return len(seen), goal, max(seen.values()), time.time() - t, False

cap = int(sys.argv[1])
for N, m in [(2, 1), (3, 1), (3, 2), (4, 1), (4, 2)]:
    R = (N + 2 * m) ** 2
    n, g, depth, dt, capped = run(N, m, cap)
    print(f"{N}x{N} margin {m}: R={R} bound C(R,{N*N})={comb(R, N*N):.3g}; {'>=' if capped else ''}{n} reachable, open at depth {g}, max depth {depth}, {dt:.1f}s")
