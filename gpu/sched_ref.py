"""Plain-Python replay of sched.h's first K schedules, checked against a board file (gpu or twin):
catches a misreading of the header that both compiled builds would share."""
import sys
import numpy as np
M = (1 << 64) - 1; G = 0x9E3779B97F4A7C15
def mix(z):
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M
    return z ^ (z >> 31)
lines = []
for c in range(64):
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        x, y, ray = c % 8, c // 8, []
        while 0 <= x < 8 and 0 <= y < 8:
            ray.append(y * 8 + x); x += dx; y += dy
        if len(ray) >= 2:
            lines.append(ray)
P = len(lines)
START = sum(1 << c for c in (0, 3, 13, 17, 18, 31, 32, 36, 43, 47, 48, 53, 54, 57))
def replay(i, seed=0x5EED):
    bm, s = START, mix(seed ^ ((i * G) & M))
    for _ in range(20):
        s = (s + G) & M; r = mix(s); l = lines[((r >> 32) * P) >> 32]; res = []
        if bm >> l[0] & 1:
            k = 0
            while k < len(l) and bm >> l[k] & 1: k += 1
            if k <= 12 and k < len(l):
                sh = (bm & ~(1 << l[0])) | (1 << l[k]); res.append(sh)
                if k > 1: res.append((sh & ~(1 << l[1])) | (1 << l[0]))
        elif bm >> l[1] & 1:
            res.append((bm & ~(1 << l[1])) | (1 << l[0]))
        if res:
            bm = res[1] if len(res) == 2 and r & 1 else res[0]
    return bm
K = int(sys.argv[2]) if len(sys.argv) > 2 else 5000
b = np.fromfile(sys.argv[1], np.uint64)
bad = [i for i in range(K) if replay(i) != int(b[i])]
print(f'python reference: {K - len(bad)}/{K} of {sys.argv[1]} agree', 'first bad', bad[:5] if bad else '')
