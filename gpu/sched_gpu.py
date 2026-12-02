"""Benchmark 3 (PLAN.md section 6): random 20-pulse schedules replayed over the 224 lines of the 8x8
board, one thread per schedule, from sched.h (the CPU twin sched_twin.c compiles the same text).

  python3 sched_gpu.py verify [N]          writes gpu_1e6.bin: final board of ids 0..N-1 (default 1e6)
  python3 sched_gpu.py bench N [--reps R]  schedules/s over ids 0..N-1, launches of <= --launch ids

Timing excludes the NVRTC compile and a warm-up launch, and synchronises before each clock read."""
import sys; sys.stdout.reconfigure(line_buffering=True)  # progress lines reach remote_run as they happen
import argparse, time
import numpy as np
import cudaenv  # noqa: F401
import cupy as cp

ap = argparse.ArgumentParser()
ap.add_argument('mode', choices=['verify', 'bench'])
ap.add_argument('n', type=float, nargs='?', default=1e6)
ap.add_argument('--reps', type=int, default=3)
ap.add_argument('--launch', type=float, default=2**25)
ap.add_argument('--table', choices=['shared', 'global'], default='shared')
ap.add_argument('--block', type=int, default=256)
a = ap.parse_args()
SEED = 0x5EED

L = np.zeros(256 * 8, np.uint8); LL = np.zeros(256, np.uint8); P = 0
for c in range(64):
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        x, y, ray = c % 8, c // 8, []
        while 0 <= x < 8 and 0 <= y < 8:
            ray.append(y * 8 + x); x += dx; y += dy
        if len(ray) >= 2:
            L[P * 8:P * 8 + len(ray)] = ray; LL[P] = len(ray); P += 1
START = sum(1 << c for c in (0, 3, 13, 17, 18, 31, 32, 36, 43, 47, 48, 53, 54, 57))

hdr = open('kin_expand.h').read() + open('sched.h').read().replace('#include "kin_expand.h"', '')
src = '#define KIN_FN __device__ static inline\n' + hdr + r'''
extern "C" __global__ void replay(const unsigned char *gL, const unsigned char *gLL, int P,
    unsigned long long start, unsigned long long seed, unsigned long long id0, long long n,
    unsigned long long *out, unsigned long long *acc) {
#if SHARED
  __shared__ unsigned char L[256 * 8], LL[256];
  for (int i = threadIdx.x; i < P * 8; i += blockDim.x) L[i] = gL[i];
  for (int i = threadIdx.x; i < P; i += blockDim.x) LL[i] = gLL[i];
  __syncthreads();
#else
  const unsigned char *__restrict__ L = gL, *__restrict__ LL = gLL;
#endif
  unsigned long long sum = 0; int ap = 0;
  for (long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x; i < n; i += (long long)gridDim.x * blockDim.x) {
    unsigned long long b = sched_replay(start, L, LL, P, seed, id0 + i, &ap);
    if (out) out[i] = b;
    sum += sched_mix(b ^ (id0 + i));
  }
  unsigned long long apl = ap;
  for (int o = 16; o; o >>= 1) { sum += __shfl_xor_sync(0xffffffffu, sum, o); apl += __shfl_xor_sync(0xffffffffu, apl, o); }
  if ((threadIdx.x & 31) == 0) { atomicAdd(acc, sum); atomicAdd(acc + 1, apl); }
}'''
kern = cp.RawKernel(src, 'replay', options=('-DSHARED=%d' % (a.table == 'shared'),))
dL, dLL = cp.asarray(L), cp.asarray(LL)
props = cp.cuda.runtime.getDeviceProperties(0)
GRID = props['multiProcessorCount'] * 16

def run(n, out=None):
    """Replays ids 0..n-1 in launches of at most a.launch ids; returns (checksum, pulses applied, kernel times)."""
    acc = cp.zeros(2, cp.uint64); times = []; step = int(a.launch)
    for id0 in range(0, n, step):
        m = min(step, n - id0)
        t0 = time.perf_counter()
        kern((GRID,), (a.block,), (dL, dLL, np.int32(P), np.uint64(START), np.uint64(SEED), np.uint64(id0),
                                   np.int64(m), out[id0:] if out is not None else np.uint64(0), acc))
        cp.cuda.Device().synchronize(); times.append(time.perf_counter() - t0)
    h = acc.get()
    return int(h[0]), int(h[1]), times

print(props['name'].decode(), 'SMs', props['multiProcessorCount'], 'table', a.table, 'block', a.block)
run(1 << 20)   # compile and warm up
n = int(a.n)
if a.mode == 'verify':
    out = cp.zeros(n, cp.uint64)
    s, applied, _ = run(n, out)
    h = out.get(); h.tofile('gpu_1e6.bin')
    print(f'verify: {n} schedules, {applied / n:.4f} pulses applied each, {(h != START).mean():.4f} of final boards differ'
          f' from start, checksum {s:016x}')
else:
    for r in range(a.reps):
        cp.cuda.Device().synchronize(); t0 = time.perf_counter()
        s, applied, times = run(n)
        dt = time.perf_counter() - t0
        print(f'gpu bench: {n} schedules, {dt:.3f}s wall: {n / dt:.4g} schedules/s; kernel-only {n / sum(times):.4g}/s;'
              f' longest launch {max(times) * 1e3:.1f} ms; checksum {s:016x}')
