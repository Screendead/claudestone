"""What every G3 GPU driver shares: the case `g3ref compile` writes, as the g3_case struct of g3.h, and
the kernel source's prelude (the box, the level's home, g3.h, the level size and the original door's
reference rows). Imported by g3_gpu.py and g3_search.py; the CPU twin reads the same file in C."""
import ctypes
import numpy as np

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


def source(dims, level='local', defines=()):
    """g3.h for NVRTC with the case's box and `defines` (e.g. 'G3_MAXK 16'), and the two kernels every
    driver needs: level_size and reference (fills C->ref, the original door's doorway rows)."""
    head = [f'G3_LEVEL_GLOBAL {int(level == "global")}', 'G3_FN __device__ static inline',
            'G3_BIG __device__ static __noinline__', f'G3_DX {dims[0]}', f'G3_DY {dims[1]}', f'G3_DZ {dims[2]}', *defines]
    return ''.join(f'#define {h}\n' for h in head) + open('g3.h').read() + r'''
extern "C" __global__ void level_size(int *out) { *out = (int)sizeof(g3_level); }
extern "C" __global__ void reference(g3_case *C, const unsigned short *ground, g3_level *L, int *flags) {
  g3_cand none; none.k = 0;
  int row;
  L->ndirty = -1;
  g3_begin(L, C, ground, &none);
  while (g3_advance(L, C, &row))
    if (row >= 0) for (int w = 0; w < C->nwatch; w++) C->ref[row * G3_MAXWATCH + w] = (unsigned char)KIND(AT(L, C->watch[w]));
  *flags = L->flags;
}\n'''
