"""G3 on the GPU: one thread per probe candidate, the whole run from g3.h (the CPU twin g3_twin.c
compiles the same text). The case is `g3ref compile`'s, the candidates `g3ref draw`'s.

  python3 g3_gpu.py verify CASE CANDS OUT        the 16-byte result of every candidate (cmp with g3_twin verify)
  python3 g3_gpu.py bench CASE CANDS [--reps R]  candidates/s, with the probe's early exit

--sched static: each thread runs whole candidates, grid-stride. --sched refill (default): each thread
runs one frame per pass and takes the next candidate from a shared counter when its own ends, so a
warp's lanes stay busy while one of them runs a door that works to the end of the schedule.
Timing excludes the NVRTC compile and a warm-up launch, and synchronises before each clock read."""
import sys; sys.stdout.reconfigure(line_buffering=True)
import argparse, ctypes, time
import numpy as np
import cudaenv  # noqa: F401
import cupy as cp

ap = argparse.ArgumentParser()
ap.add_argument('mode', choices=['verify', 'bench'])
ap.add_argument('case')
ap.add_argument('cands')
ap.add_argument('out', nargs='?')
ap.add_argument('--reps', type=int, default=3)
ap.add_argument('--block', type=int, default=128)
ap.add_argument('--blocks-per-sm', type=int, default=8)
ap.add_argument('--sched', choices=['static', 'refill'], default='refill')
ap.add_argument('--limit', type=int, default=0, help='first N candidates only')
a = ap.parse_args()

MAXCMD, MAXWATCH, MAXALPHA, MAXFRAMES = 128, 16, 96, 512


class Case(ctypes.Structure):
    _fields_ = [('ax', ctypes.c_int), ('ay', ctypes.c_int), ('az', ctypes.c_int), ('lo', ctypes.c_int * 3), ('hi', ctypes.c_int * 3),
                ('flush', ctypes.c_int), ('ncmd', ctypes.c_int), ('input', ctypes.c_int), ('settle', ctypes.c_int),
                ('cycles', ctypes.c_int), ('half', ctypes.c_int), ('nwatch', ctypes.c_int), ('nalpha', ctypes.c_int),
                ('cmd_cell', ctypes.c_ushort * MAXCMD), ('cmd_code', ctypes.c_ushort * MAXCMD),
                ('watch', ctypes.c_ushort * MAXWATCH), ('alpha', ctypes.c_ushort * MAXALPHA),
                ('nframes', ctypes.c_int), ('nrows', ctypes.c_int), ('ref', ctypes.c_ubyte * (MAXFRAMES * MAXWATCH))]


def load_case(path):
    c = Case()
    words = open(path).read().split()
    i = 0
    dims = None
    ground = None

    def take(n):
        nonlocal i
        v = [int(x) for x in words[i:i + n]]
        i += n
        return v
    while i < len(words):
        w = words[i]; i += 1
        if w == 'g3case': take(1)
        elif w == 'dims': dims = take(3); ground = np.zeros(dims[0] * dims[1] * dims[2], np.uint16)
        elif w == 'abs': c.ax, c.ay, c.az = take(3)
        elif w == 'allow':
            v = take(6); c.lo[:] = [v[0], v[2], v[4]]; c.hi[:] = [v[1], v[3], v[5]]
        elif w == 'flush': c.flush, = take(1)
        elif w == 'floor':
            code, n = take(2); ground[take(n)] = code
        elif w == 'cmds':
            c.ncmd, = take(1)
            v = take(2 * c.ncmd); c.cmd_cell[:c.ncmd] = v[0::2]; c.cmd_code[:c.ncmd] = v[1::2]
        elif w == 'input': c.input, = take(1)
        elif w == 'schedule': c.settle, c.cycles, c.half = take(3)
        elif w == 'watch': c.nwatch, = take(1); c.watch[:c.nwatch] = take(c.nwatch)
        elif w == 'alpha': c.nalpha, = take(1); c.alpha[:c.nalpha] = take(c.nalpha)
        else: raise SystemExit(f'case: {w}')
    c.nframes = 1 + c.settle + c.cycles * 2 * (1 + c.half)
    c.nrows = c.cycles * 2 * c.half
    return c, dims, ground


def load_cands(path):
    rows = []
    for line in open(path):
        v = [int(x) for x in line.split()]
        if not v: continue
        k = v[1]
        rec = np.zeros(12, np.uint8)
        rec[0:4] = np.frombuffer(np.int32(k).tobytes(), np.uint8)
        rec[4:4 + k] = v[2::2][:k]
        rec[8:8 + k] = v[3::2][:k]
        rows.append(rec)
    return np.stack(rows)


case, dims, ground = load_case(a.case)
cands = load_cands(a.cands)
if a.limit: cands = cands[:a.limit]
N = len(cands)

src = (f'#define G3_FN __device__ static inline\n#define G3_DX {dims[0]}\n#define G3_DY {dims[1]}\n#define G3_DZ {dims[2]}\n'
       + open('g3.h').read() + r'''
extern "C" __global__ void reference(g3_case *C, const unsigned short *ground, g3_level *L, int *flags) {
  g3_cand none; none.k = 0;
  int row;
  L->ndirty = -1;
  g3_begin(L, C, ground, &none);
  while (g3_advance(L, C, &row))
    if (row >= 0) for (int w = 0; w < C->nwatch; w++) C->ref[row * G3_MAXWATCH + w] = (unsigned char)KIND(AT(L, C->watch[w]));
  *flags = L->flags;
}
__device__ static inline void acc_add(unsigned long long *acc, unsigned long long sum, unsigned long long hits, unsigned long long flagged) {
  for (int s = 16; s; s >>= 1) {
    sum += __shfl_xor_sync(0xffffffffu, sum, s); hits += __shfl_xor_sync(0xffffffffu, hits, s);
    flagged += __shfl_xor_sync(0xffffffffu, flagged, s);
  }
  if ((threadIdx.x & 31) == 0) { atomicAdd(acc, sum); atomicAdd(acc + 1, hits); atomicAdd(acc + 2, flagged); }
}
extern "C" __global__ void run_static(const g3_case *C, const unsigned short *ground, const g3_cand *cands, long long n,
                                      g3_out *out, unsigned long long *acc) {
  g3_level L;
  L.ndirty = -1;
  unsigned long long sum = 0, hits = 0, flagged = 0;
  for (long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x; i < n; i += (long long)gridDim.x * blockDim.x) {
    g3_out o;
    g3_probe_one(&L, C, ground, &cands[i], &o);
    if (out) out[i] = o;
    sum += g3_check(&o, (unsigned long long)i); hits += o.outcome == -1; flagged += o.outcome == -2;
  }
  acc_add(acc, sum, hits, flagged);
}
// One frame per pass; a lane whose candidate is decided writes its result and takes the next.
extern "C" __global__ void run_refill(const g3_case *C, const unsigned short *ground, const g3_cand *cands, long long n,
                                      g3_out *out, unsigned long long *acc, unsigned long long *next) {
  g3_level L;
  L.ndirty = -1;
  unsigned long long sum = 0, hits = 0, flagged = 0;
  long long cur = (long long)atomicAdd(next, 1ULL);
  int outcome = -1;
  if (cur < n) g3_begin(&L, C, ground, &cands[cur]);
  while (cur < n) {
    int row, done = 0;
    if (!g3_advance(&L, C, &row)) done = 1;
    else if (row >= 0 && !L.flags && g3_row_differs(&L, C, row)) { outcome = row; done = 1; }
    if (done) {
      g3_out o;
      o.outcome = (short)(L.flags ? -2 : outcome); o.flags = (unsigned short)L.flags; o.flag_frame = (short)L.flag_frame;
      o.frames = (unsigned short)L.frame; o.hash = g3_frame_hash(&L, C);
      if (out) out[cur] = o;
      sum += g3_check(&o, (unsigned long long)cur); hits += o.outcome == -1; flagged += o.outcome == -2;
      cur = (long long)atomicAdd(next, 1ULL);
      outcome = -1;
      if (cur < n) g3_begin(&L, C, ground, &cands[cur]);
    }
  }
  acc_add(acc, sum, hits, flagged);
}''')
mod = cp.RawModule(code=src, options=('-std=c++14',))
k_ref, k_static, k_refill = mod.get_function('reference'), mod.get_function('run_static'), mod.get_function('run_refill')
cp.cuda.runtime.deviceSetLimit(0, 16384)  # cudaLimitStackSize: the updater's calls recurse through setBlock
props = cp.cuda.runtime.getDeviceProperties(0)
SMS = props['multiProcessorCount']
GRID = SMS * a.blocks_per_sm
print(props['name'].decode(), 'SMs', SMS, 'block', a.block, 'grid', GRID, 'sched', a.sched,
      'regs', k_refill.num_regs, 'local bytes', k_refill.local_size_bytes, 'candidates', N)

level_bytes = k_refill.local_size_bytes
d_case = cp.asarray(np.frombuffer(bytes(case), np.uint8))
d_ground = cp.asarray(ground)
d_cands = cp.asarray(cands.reshape(-1))
d_level = cp.zeros(max(level_bytes, 64 * 1024), cp.uint8)
d_flag = cp.zeros(1, cp.int32)
k_ref((1,), (1,), (d_case, d_ground, d_level, d_flag))
cp.cuda.Device().synchronize()
if int(d_flag.get()[0]):
    raise SystemExit(f'the original door is flagged on the GPU: {int(d_flag.get()[0]):#x}')


def run(n, out=None):
    acc = cp.zeros(3, cp.uint64)
    o = out if out is not None else np.uint64(0)
    if a.sched == 'static':
        k_static((GRID,), (a.block,), (d_case, d_ground, d_cands, np.int64(n), o, acc))
    else:
        nxt = cp.zeros(1, cp.uint64)
        k_refill((GRID,), (a.block,), (d_case, d_ground, d_cands, np.int64(n), o, acc, nxt))
    cp.cuda.Device().synchronize()
    return [int(x) for x in acc.get()]


run(min(N, 4096))  # warm up
if a.mode == 'verify':
    out = cp.zeros(N * 16, cp.uint8)
    t0 = time.perf_counter()
    h = run(N, out)
    dt = time.perf_counter() - t0
    out.get().tofile(a.out)
    print(f'verify: {N} candidates, checksum {h[0]:016x}, hits {h[1]}, flagged {h[2]}; {dt:.3f} s, {N / dt:.4g}/s')
else:
    for r in range(a.reps):
        cp.cuda.Device().synchronize(); t0 = time.perf_counter()
        h = run(N)
        dt = time.perf_counter() - t0
        print(f'bench: {N} candidates, {dt:.3f} s, {N / dt:.4g}/s, checksum {h[0]:016x}, hits {h[1]}, flagged {h[2]}')
