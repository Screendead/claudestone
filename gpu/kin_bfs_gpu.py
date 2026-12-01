"""First GPU kernel: level-synchronous BFS over toy_kin_bfs_3d.py's pulse moves, one thread per
(state, piston), sort-based dedup. The move function is kin_expand.h, the same text kin_bfs.c runs.

Acceptance (run first): `python3 kin_bfs_gpu.py val` must print 2097152 states, open at depth 9,
max depth 21 for 3x3 margin 1 (kin_bfs.c and toy_kin_bfs_3d.py both do). Then
`python3 kin_bfs_gpu.py scale` reports successors/s on kin_bfs_scale.c's load (6.2e7 successors/s on
one Mac core at 2e7 states) until --cap. `--cpu` runs the same driver with numpy and a Python expand (2x2 only; checks the driver).
Desktop: python -m scripts.remote_run <this dir> --jobs 2 --memory 4g --gpus -- python3 kin_bfs_gpu.py val
GPU STATUS: UNTESTED. The driver is tested with --cpu; the kernel has not been compiled yet."""
import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import sys, time, argparse
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument('mode', choices=['val', 'small', 'scale'])
ap.add_argument('--cpu', action='store_true')
ap.add_argument('--cap', type=float, default=5e8, help='stop once this many states are known')
a = ap.parse_args()

def model(mode):
    if mode in ('val', 'small'):
        N, M, layers = (3, 1, 2) if mode == 'val' else (2, 1, 2)
        W = N + 2 * M
        idx = lambda x, y, z: (z * W + y) * W + x
        start = 0
        for x in range(M, M + N):
            for y in range(M, M + N):
                start |= 1 << idx(x, y, 0)
        door = start
    else:  # kin_bfs_scale.c's load: 8x8, a line on every ray (length >= 2) from every cell, 14 blocks
        cells = [0, 3, 13, 17, 18, 31, 32, 36, 43, 47, 48, 53, 54, 57]   # numpy default_rng(7).choice(64, 14)
        start = sum(1 << c for c in cells); door = 0; lines = []
        for c in range(64):
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                x, y, ray = c % 8, c // 8, []
                while 0 <= x < 8 and 0 <= y < 8:
                    ray.append(y * 8 + x); x += dx; y += dy
                if len(ray) >= 2:
                    lines.append(ray)
        return start, door, lines
    lines = []
    for z in range(layers):
        for x in range(W):
            lines.append([idx(x, y, z) for y in range(W)]); lines.append([idx(x, y, z) for y in reversed(range(W))])
        for y in range(W):
            lines.append([idx(x, y, z) for x in range(W)]); lines.append([idx(x, y, z) for x in reversed(range(W))])
    if layers == 2:
        for x in range(W):
            for y in range(W):
                lines.append([idx(x, y, 1), idx(x, y, 0)])
    assert layers * W * W <= 64
    return start, door, lines

start, door, lines = model(a.mode)
P, LMAX = len(lines), max(len(l) for l in lines)
tab = np.zeros((P, LMAX), np.uint8); lens = np.array([len(l) for l in lines], np.int32)
for i, l in enumerate(lines):
    tab[i, :len(l)] = l

if a.cpu:
    xp = np
    def expand(front):
        out = np.zeros(len(front) * P * 2, np.uint64)
        for s, bm in enumerate(front.tolist()):
            for p, l in enumerate(lines):
                res = []
                if bm >> l[0] & 1:
                    k = 0
                    while k < len(l) and (bm >> l[k] & 1): k += 1
                    if k <= 12 and k < len(l):
                        sh = (bm & ~(1 << l[0])) | (1 << l[k]); res.append(sh)
                        if k > 1: res.append((sh & ~(1 << l[1])) | (1 << l[0]))
                elif len(l) > 1 and (bm >> l[1] & 1):
                    res.append((bm & ~(1 << l[1])) | (1 << l[0]))
                for j, v in enumerate(res):
                    out[(s * P + p) * 2 + j] = v
        return out
    sync = lambda: None
else:
    import cudaenv  # noqa: F401  (CUDA_PATH from the pip nvidia-* wheels; see t8g)
    import cupy as xp
    src = '#define KIN_FN __device__ static inline\n' + open('kin_expand.h').read() + r'''
extern "C" __global__ void expand(const unsigned long long *front, long long nf, const unsigned char *tab,
                                  const int *lens, int P, int LMAX, unsigned long long *out) {
  long long t = (long long)blockIdx.x * blockDim.x + threadIdx.x;
  if (t >= nf * P) return;
  long long s = t / P; int p = (int)(t % P);
  unsigned long long o[2] = {0ULL, 0ULL};
  kin_expand(front[s], tab + p * LMAX, lens[p], o);
  out[2 * t] = o[0]; out[2 * t + 1] = o[1];
}'''
    kern = xp.RawKernel(src, 'expand')
    dtab, dlens = xp.asarray(tab), xp.asarray(lens)
    def expand(front):
        out = xp.empty(len(front) * P * 2, xp.uint64)   # one short launch per chunk: WDDM resets kernels near 2 s
        kern(((len(front) * P + 255) // 256,), (256,), (front, np.int64(len(front)), dtab, dlens, np.int32(P),
                                                       np.int32(LMAX), out))
        return out
    sync = lambda: xp.cuda.Device().synchronize()

visited = xp.asarray(np.array([start], np.uint64))
front = visited.copy(); depth = goal = 0; goal = 0 if (start & door) == 0 and door else None
succ = 0; t0 = time.perf_counter()
CHUNK = (1 << 30) // (P * 16)   # states per pass, so the successor buffer stays at 1 GB
while len(front):
    parts = []
    for off in range(0, len(front), CHUNK):
        out = expand(front[off:off + CHUNK])
        out = out[out != 0]; succ += len(out)
        c = xp.unique(out)
        pos = xp.minimum(xp.searchsorted(visited, c), len(visited) - 1)
        parts.append(c[visited[pos] != c])
    new = xp.unique(xp.concatenate(parts)) if parts else parts
    if len(new) == 0:
        break
    depth += 1
    if goal is None and door and bool(((new & np.uint64(door)) == 0).any()):
        goal = depth
    visited = xp.sort(xp.concatenate([visited, new]))
    front = new
    sync()
    print(f'depth {depth}: +{len(new)} states, {len(visited)} known, {succ / (time.perf_counter() - t0):.3g} successors/s')
    if len(visited) >= a.cap:
        print('cap reached'); break
sync(); dt = time.perf_counter() - t0
print(f'{a.mode}: {len(visited)} states, open at depth {goal}, max depth {depth}, {P} pistons, {dt:.3f}s: '
      f'{len(visited) / dt:.3g} states/s, {succ / dt:.3g} successors/s ({"cpu driver" if a.cpu else "GPU"})')
