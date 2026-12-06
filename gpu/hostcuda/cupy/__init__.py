"""The part of CuPy the G3 drivers use, on the CPU: a RawModule's CUDA source is compiled as C++ with
the CUDA keywords stubbed out and called through ctypes as one thread (a grid-stride loop then takes
every item in order). For testing a driver's host logic without a GPU:
  PYTHONPATH=gpu/hostcuda python3 gpu/g3_search.py ... --walk tree --backend gpu
Arrays are numpy arrays with .get(); atomics are plain adds, which one thread makes exact."""
import ctypes
import hashlib
import os
import subprocess
import tempfile

import numpy as np

int8, uint8, int16, uint16, int32, uint32, int64, uint64 = np.int8, np.uint8, np.int16, np.uint16, np.int32, np.uint32, np.int64, np.uint64


class ndarray(np.ndarray):
    def get(self):
        return np.array(self)

    def __getitem__(self, i):
        r = super().__getitem__(i)
        return r if isinstance(r, np.ndarray) else np.asarray(r).view(ndarray)


def _wrap(x):
    return np.ascontiguousarray(x).view(ndarray)


def zeros(shape, dtype=float):
    return _wrap(np.zeros(shape, dtype))


def asarray(x):
    return _wrap(np.array(x))


STUB = r'''
#define __device__
#define __global__
#define __noinline__
struct g3_dim3 { int x; };
static g3_dim3 blockIdx = {0}, threadIdx = {0}, blockDim = {1}, gridDim = {1};
static unsigned long long atomicAdd(unsigned long long *p, unsigned long long v) { unsigned long long o = *p; *p += v; return o; }
static unsigned long long atomicExch(unsigned long long *p, unsigned long long v) { unsigned long long o = *p; *p = v; return o; }
static int atomicAdd(int *p, int v) { int o = *p; *p += v; return o; }
'''


class RawModule:
    def __init__(self, code, options=()):
        self.code = STUB + code
        self.lib = None

    def compile(self):
        if self.lib is not None: return
        h = hashlib.sha256(self.code.encode()).hexdigest()[:16]
        d = os.path.join(tempfile.gettempdir(), 'hostcuda')
        os.makedirs(d, exist_ok=True)
        so = os.path.join(d, h + '.so')
        if not os.path.exists(so):
            src = os.path.join(d, h + '.cpp')
            open(src, 'w').write(self.code)
            subprocess.run(['c++', '-std=c++14', '-O2', '-shared', '-fPIC', '-w', '-o', so + '.tmp', src], check=True)
            os.replace(so + '.tmp', so)
        self.lib = ctypes.CDLL(so)

    def get_function(self, name):
        self.compile()
        return Function(getattr(self.lib, name))


class Function:
    local_size_bytes = 0
    num_regs = 0

    def __init__(self, f):
        self.f = f

    def __call__(self, grid, block, args):
        conv = []
        for x in args:
            if x is None: conv.append(None)
            elif isinstance(x, np.ndarray): conv.append(ctypes.c_void_p(x.ctypes.data))
            elif isinstance(x, np.int32): conv.append(ctypes.c_int32(int(x)))
            elif isinstance(x, np.int64): conv.append(ctypes.c_int64(int(x)))
            elif isinstance(x, np.uint64): conv.append(ctypes.c_uint64(int(x)))
            else: raise TypeError(f'hostcuda: argument of type {type(x)}')
        self.f(*conv)


class _Runtime:
    @staticmethod
    def deviceSetLimit(what, value): pass

    @staticmethod
    def deviceGetLimit(what): return 1 << 40

    @staticmethod
    def getDeviceProperties(dev): return {'multiProcessorCount': 1, 'name': b'host (hostcuda)'}


class _Device:
    def synchronize(self): pass


class _Cuda:
    runtime = _Runtime
    Device = _Device


cuda = _Cuda
