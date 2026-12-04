"""G3 on the GPU: one thread per probe candidate, the whole run from g3.h (the CPU twin g3_twin.c
compiles the same text). The case is `g3ref compile`'s, the candidates `g3ref draw`'s.

  python3 g3_gpu.py verify CASE CANDS OUT        the 16-byte result of every candidate (cmp with g3_twin verify)
  python3 g3_gpu.py bench CASE CANDS [--reps R]  candidates/s, with the probe's early exit

--sched static (default): each thread runs whole candidates, grid-stride. --sched refill: each thread
runs one frame per pass and takes the next candidate from a shared counter when its own ends.
Static with a grid of several times the resident threads is the fastest measured (gpu/RESULTS.md, G3):
the block scheduler then balances the load a block at a time.
--level local keeps each thread's level in local memory, --level global one per lane in a device buffer.
bench takes comma lists for --sched, --level, --block and --blocks-per-sm and runs every combination.
--chunk N runs the list as successive launches of N candidates each (a long search fed in launches of
about one candidate per thread); the timing covers every launch and its host work.
Timing excludes the NVRTC compile, the candidates' upload and a warm-up launch, and synchronises before
each clock read."""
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
ap.add_argument('--block', default='512', help='threads per block; bench takes a comma list')
ap.add_argument('--blocks-per-sm', default='16', help='bench takes a comma list')
ap.add_argument('--sched', default='static', help='static or refill; bench takes a comma list')
ap.add_argument('--level', default='local',
                help="local: each thread's level in local memory; global: one per lane in a device buffer")
ap.add_argument('--stack', type=int, default=0, help='cudaLimitStackSize in bytes; 0: the kernel frame plus 16384')
ap.add_argument('--limit', type=int, default=0, help='first N candidates only')
ap.add_argument('--chunk', default='0', help='candidates per launch; 0: all in one launch; bench takes a comma list')
a = ap.parse_args()
SCHEDS, LEVELS = a.sched.split(','), a.level.split(',')
BLOCKS, BPS = [int(x) for x in a.block.split(',')], [int(x) for x in a.blocks_per_sm.split(',')]
CHUNKS = [int(x) for x in a.chunk.split(',')]
if not set(SCHEDS) <= {'static', 'refill'} or not set(LEVELS) <= {'local', 'global'}: raise SystemExit('--sched, --level')
if a.mode == 'verify' and len(SCHEDS) * len(LEVELS) * len(BLOCKS) * len(BPS) * len(CHUNKS) > 1: raise SystemExit('verify: one config')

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

def source(level):
    return (f'#define G3_LEVEL_GLOBAL {int(level == "global")}\n#define G3_FN __device__ static inline\n#define G3_BIG __device__ static __noinline__\n#define G3_DX {dims[0]}\n#define G3_DY {dims[1]}\n#define G3_DZ {dims[2]}\n'
       + open('g3.h').read() + r'''
extern "C" __global__ void level_size(int *out) { *out = (int)sizeof(g3_level); }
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
// cands and out start at candidate `base` of the list; the checksum keys each result by its index in the list.
extern "C" __global__ void run_static(const g3_case *C, const unsigned short *ground, const g3_cand *cands, long long n,
                                      g3_out *out, unsigned long long *acc, g3_level *levels, long long base) {
#if G3_LEVEL_GLOBAL
  g3_level &L = levels[(long long)blockIdx.x * blockDim.x + threadIdx.x];
#else
  g3_level L;
#endif
  L.ndirty = -1;
  unsigned long long sum = 0, hits = 0, flagged = 0;
  for (long long i = (long long)blockIdx.x * blockDim.x + threadIdx.x; i < n; i += (long long)gridDim.x * blockDim.x) {
    g3_out o;
    g3_probe_one(&L, C, ground, &cands[i], &o);
    if (out) out[i] = o;
    sum += g3_check(&o, (unsigned long long)(base + i)); hits += o.outcome == -1; flagged += o.outcome == -2;
  }
  acc_add(acc, sum, hits, flagged);
}
// One frame per pass; a lane whose candidate is decided writes its result and takes the next.
extern "C" __global__ void run_refill(const g3_case *C, const unsigned short *ground, const g3_cand *cands, long long n,
                                      g3_out *out, unsigned long long *acc, unsigned long long *next, g3_level *levels,
                                      long long base) {
#if G3_LEVEL_GLOBAL
  g3_level &L = levels[(long long)blockIdx.x * blockDim.x + threadIdx.x];
#else
  g3_level L;
#endif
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
      sum += g3_check(&o, (unsigned long long)(base + cur)); hits += o.outcome == -1; flagged += o.outcome == -2;
      cur = (long long)atomicAdd(next, 1ULL);
      outcome = -1;
      if (cur < n) g3_begin(&L, C, ground, &cands[cur]);
    }
  }
  acc_add(acc, sum, hits, flagged);
}''')
t_compile = time.perf_counter()
MODS = {lv: cp.RawModule(code=source(lv), options=('-std=c++14',)) for lv in LEVELS}
for m in MODS.values(): m.compile()
t_compile = time.perf_counter() - t_compile
mod = MODS[LEVELS[0]]
d_size = cp.zeros(1, cp.int32)
mod.get_function('level_size')((1,), (1,), (d_size,))
LEVEL = int(d_size.get()[0])
props = cp.cuda.runtime.getDeviceProperties(0)
SMS = props['multiProcessorCount']
KERNELS = {(sc, lv): MODS[lv].get_function('run_' + sc) for sc in SCHEDS for lv in LEVELS}
# The updater's calls recurse through setBlock, so the stack is not sized at compile time; with the level
# in local memory the kernel's own frame holds it too.
stack = a.stack or max(k.local_size_bytes for k in KERNELS.values()) + 16384
cp.cuda.runtime.deviceSetLimit(0, stack)
stack_set = cp.cuda.runtime.deviceGetLimit(0)
if stack_set < stack: raise SystemExit(f'stack limit {stack_set} < {stack}')
print(props['name'].decode(), 'SMs', SMS, 'sizeof level', LEVEL, 'stack', stack_set, 'candidates', N, f'compile {t_compile:.1f} s')
for (sc, lv), k in KERNELS.items(): print(f'  run_{sc} level {lv}: regs {k.num_regs}, local bytes {k.local_size_bytes}')

d_case = cp.asarray(np.frombuffer(bytes(case), np.uint8))
d_ground = cp.asarray(ground)
d_cands = cp.asarray(cands.reshape(-1))
d_level = cp.zeros(LEVEL, cp.uint8)
d_flag = cp.zeros(1, cp.int32)
mod.get_function('reference')((1,), (1,), (d_case, d_ground, d_level, d_flag))
cp.cuda.Device().synchronize()
if int(d_flag.get()[0]):
    raise SystemExit(f'the original door is flagged on the GPU: {int(d_flag.get()[0]):#x}')


CAND_BYTES, OUT_BYTES = cands.shape[1], 16


def run(sc, lv, block, grid, levels, n, out=None, chunk=0):
    acc = cp.zeros(3, cp.uint64)
    ls = levels if levels is not None else np.uint64(0)
    k = KERNELS[(sc, lv)]
    step = chunk or n
    nxt = cp.zeros(-(-n // step), cp.uint64) if sc == 'refill' else None
    for j, base in enumerate(range(0, n, step)):
        m = min(step, n - base)
        c = d_cands[base * CAND_BYTES:]
        o = out[base * OUT_BYTES:] if out is not None else np.uint64(0)
        if sc == 'static':
            k((grid,), (block,), (d_case, d_ground, c, np.int64(m), o, acc, ls, np.int64(base)))
        else:
            k((grid,), (block,), (d_case, d_ground, c, np.int64(m), o, acc, nxt[j:], ls, np.int64(base)))
    cp.cuda.Device().synchronize()
    return [int(x) for x in acc.get()]


for sc in SCHEDS:
    for lv in LEVELS:
        for block in BLOCKS:
            for bps, chunk in [(b, c) for b in BPS for c in CHUNKS]:
                grid = SMS * bps
                tag = f'sched {sc} level {lv} block {block} grid {grid}' + (f' chunk {chunk} ({-(-N // chunk)} launches)' if chunk else ' one launch')
                levels = None
                try:
                    if lv == 'global': levels = cp.zeros(grid * block * LEVEL, cp.uint8)
                    run(sc, lv, block, grid, levels, min(N, 4096))  # warm up
                    if a.mode == 'verify':
                        out = cp.zeros(N * 16, cp.uint8)
                        t0 = time.perf_counter()
                        h = run(sc, lv, block, grid, levels, N, out, chunk)
                        dt = time.perf_counter() - t0
                        out.get().tofile(a.out)
                        print(f'verify {tag}: {N} candidates, checksum {h[0]:016x}, hits {h[1]}, flagged {h[2]}; {dt:.3f} s, {N / dt:.4g}/s')
                    else:
                        for r in range(a.reps):
                            t0 = time.perf_counter()
                            h = run(sc, lv, block, grid, levels, N, chunk=chunk)
                            dt = time.perf_counter() - t0
                            print(f'bench {tag}: {N} candidates, {dt:.3f} s, {N / dt:.4g}/s, checksum {h[0]:016x}, hits {h[1]}, flagged {h[2]}')
                except cp.cuda.driver.CUDADriverError as e:
                    print(f'{tag}: {e}')
                    if a.mode == 'verify': raise
                    cp.get_default_memory_pool().free_all_blocks()
                except cp.cuda.memory.OutOfMemoryError as e:
                    print(f'{tag}: out of memory ({e})')
                del levels
