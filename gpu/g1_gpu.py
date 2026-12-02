"""G1 on the GPU: one thread per door-sized schedule from (seed, id), the whole run from g1.h (the
CPU twin g1_twin.c compiles the same text).

  python3 g1_gpu.py verify [N] [--profile door|wall]   writes g1_gpu_<profile>.bin: the 32-byte result of ids 0..N-1
  python3 g1_gpu.py bench N [--reps R]                schedules/s over ids 0..N-1, launches of <= --launch ids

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
ap.add_argument('--launch', type=float, default=2**18)  # launches well under 100 ms
ap.add_argument('--block', type=int, default=128)
ap.add_argument('--profile', choices=['door', 'wall'], default='door')
a = ap.parse_args()
SEED = 0x5EED

src = f'#define G1_FN __device__ static inline\n#define G1_PROFILE G1_{a.profile.upper()}\n' + open('g1.h').read() + r'''
extern "C" __global__ void run(unsigned long long seed, unsigned long long id0, long long n, g1_out *out,
                               unsigned long long *acc) {
  const g1_params p = G1_PROFILE;
  unsigned long long sum = 0, flagged = 0, moved = 0, branched = 0, cmds = 0;
  for (long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x; i < n; i += (long long)gridDim.x * blockDim.x) {
    g1_out o;
    g1_one(&p, seed, id0 + i, &o);
    if (out) out[i] = o;
    sum += g1_check(&o, id0 + i);
    flagged += (o.flags & 0xFF00FF) != 0; moved += o.moved != 0; branched += o.branched != 0; cmds += o.cmds;
  }
  for (int s = 16; s; s >>= 1) {
    sum += __shfl_xor_sync(0xffffffffu, sum, s); flagged += __shfl_xor_sync(0xffffffffu, flagged, s);
    moved += __shfl_xor_sync(0xffffffffu, moved, s); branched += __shfl_xor_sync(0xffffffffu, branched, s);
    cmds += __shfl_xor_sync(0xffffffffu, cmds, s);
  }
  if ((threadIdx.x & 31) == 0) {
    atomicAdd(acc, sum); atomicAdd(acc + 1, flagged); atomicAdd(acc + 2, moved); atomicAdd(acc + 3, branched);
    atomicAdd(acc + 4, cmds);
  }
}'''
kern = cp.RawKernel(src, 'run')
props = cp.cuda.runtime.getDeviceProperties(0)
GRID = props['multiProcessorCount'] * 16
print(props['name'].decode(), 'SMs', props['multiProcessorCount'], 'block', a.block, 'regs', kern.num_regs,
      'local bytes', kern.local_size_bytes)


def run(n, out=None):
    acc = cp.zeros(5, cp.uint64); times = []; step = int(a.launch)
    for id0 in range(0, n, step):
        m = min(step, n - id0)
        t0 = time.perf_counter()
        kern((GRID,), (a.block,), (np.uint64(SEED), np.uint64(id0), np.int64(m),
                                   out[id0 * 32:] if out is not None else np.uint64(0), acc))
        cp.cuda.Device().synchronize(); times.append(time.perf_counter() - t0)
    return [int(x) for x in acc.get()], times


def line(n, h):
    return (f'checksum {h[0]:016x}; flagged {h[1] / n:.4f}, moved {h[2] / n:.4f}, branched {h[3] / n:.4f},'
            f' commands {h[4] / n:.2f} each')


run(1 << 16)  # compile and warm up
n = int(a.n)
if a.mode == 'verify':
    out = cp.zeros(n * 32, cp.uint8)
    h, _ = run(n, out)
    out.get().tofile(f'g1_gpu_{a.profile}.bin')
    print(f'verify {a.profile}: {n} schedules, {line(n, h)}')
else:
    for r in range(a.reps):
        cp.cuda.Device().synchronize(); t0 = time.perf_counter()
        h, times = run(n)
        dt = time.perf_counter() - t0
        print(f'gpu bench {a.profile}: {n} schedules, {dt:.3f}s wall: {n / dt:.4g} schedules/s; longest launch {max(times) * 1e3:.1f} ms;'
              f' {line(n, h)}')
