"""G2 on the GPU: one thread per wiring case from (seed, id), the whole run from g2.h (the CPU twin
g2_twin.c compiles the same text).

  python3 g2_gpu.py verify [N]           writes g2_gpu.bin: the 48-byte result of ids 0..N-1
  python3 g2_gpu.py bench N [--reps R]   cases/s over ids 0..N-1, launches of <= --launch ids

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
ap.add_argument('--launch', type=float, default=2**16)  # launches well under 100 ms
ap.add_argument('--block', type=int, default=32)
ap.add_argument('--per-sm', type=int, default=16)  # blocks per SM in the grid
ap.add_argument('--same', action='store_true', help='bench only: each warp runs one id on all its threads (divergence probe)')
ap.add_argument('--ticks', type=int, default=-1, help='bench only: ticks per case (0: build only)')
ap.add_argument('-D', action='append', default=[], help='a NAME=VALUE define for the header')
a = ap.parse_args()
SEED = 0x5EED
OUT = 48

src = ''.join(f'#define {d.replace("=", " ", 1)}\n' for d in a.D) + '#define G2_FN __device__ static inline\n' + open('g2.h').read() + r'''
extern "C" __global__ void run(unsigned long long seed, unsigned long long id0, long long n, g2_out *out,
                               unsigned long long *acc) {
  g2_params p = G2_BASE;
  if (TICKS >= 0) p.ticks = TICKS;
  unsigned long long sum = 0, flagged = 0, lamp = 0, dust = 0, cmds = 0;
  for (long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x; i < n; i += (long long)gridDim.x * blockDim.x) {
    g2_out o;
    g2_one(&p, seed, id0 + (SAME ? i & ~31LL : i), &o);
    if (out) out[i] = o;
    sum += g2_check(&o, id0 + i);
    flagged += (o.flags & 0xFFFF) != 0; lamp += o.lamp != 0; dust += o.dust != 0; cmds += o.cmds;
  }
  for (int s = 16; s; s >>= 1) {
    sum += __shfl_xor_sync(0xffffffffu, sum, s); flagged += __shfl_xor_sync(0xffffffffu, flagged, s);
    lamp += __shfl_xor_sync(0xffffffffu, lamp, s); dust += __shfl_xor_sync(0xffffffffu, dust, s);
    cmds += __shfl_xor_sync(0xffffffffu, cmds, s);
  }
  if ((threadIdx.x & 31) == 0) {
    atomicAdd(acc, sum); atomicAdd(acc + 1, flagged); atomicAdd(acc + 2, lamp); atomicAdd(acc + 3, dust);
    atomicAdd(acc + 4, cmds);
  }
}'''
src = f'#define SAME {int(a.same)}\n#define TICKS {a.ticks}\n' + src
kern = cp.RawKernel(src, 'run')
kern.preferred_shared_memory_carveout = 0  # no shared memory used: all of it as L1, for the per-thread state
props = cp.cuda.runtime.getDeviceProperties(0)
GRID = props['multiProcessorCount'] * a.per_sm
print(props['name'].decode(), 'SMs', props['multiProcessorCount'], 'block', a.block, 'per SM', a.per_sm, 'regs', kern.num_regs,
      'local bytes', kern.local_size_bytes)


def run(n, out=None):
    acc = cp.zeros(5, cp.uint64); times = []; step = int(a.launch)
    for id0 in range(0, n, step):
        m = min(step, n - id0)
        t0 = time.perf_counter()
        kern((GRID,), (a.block,), (np.uint64(SEED), np.uint64(id0), np.int64(m),
                                   out[id0 * OUT:] if out is not None else np.uint64(0), acc))
        cp.cuda.Device().synchronize(); times.append(time.perf_counter() - t0)
    return [int(x) for x in acc.get()], times


def line(n, h):
    return (f'checksum {h[0]:016x}; flagged {h[1] / n:.4f}, a lamp changed {h[2] / n:.4f}, dust changed {h[3] / n:.4f},'
            f' commands {h[4] / n:.2f} each')


run(1 << 14)  # compile and warm up
n = int(a.n)
if a.mode == 'verify':
    out = cp.zeros(n * OUT, cp.uint8)
    h, times = run(n, out)
    out.get().tofile('g2_gpu.bin')
    print(f'verify: {n} cases, longest launch {max(times) * 1e3:.1f} ms, {line(n, h)}')
else:
    for r in range(a.reps):
        cp.cuda.Device().synchronize(); t0 = time.perf_counter()
        h, times = run(n)
        dt = time.perf_counter() - t0
        print(f'gpu bench: {n} cases, {dt:.3f}s wall: {n / dt:.4g} cases/s; longest launch {max(times) * 1e3:.1f} ms; {line(n, h)}')
