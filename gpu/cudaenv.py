"""Import before cupy: builds a CUDA_PATH from the pip nvidia-* wheels (cupy-cuda12x[ctk]), which CuPy 14 does not find on its own."""
import glob, os, sys
root = '/tmp/cuda'
if not os.path.isdir(root):
    for sub in ('include', 'lib64'):
        os.makedirs(f'{root}/{sub}', exist_ok=True)
    for d in sys.path:
        for p in glob.glob(d + '/nvidia/*/include/*'):
            q = f'{root}/include/{os.path.basename(p)}'
            if not os.path.exists(q):
                os.symlink(p, q)
        for p in glob.glob(d + '/nvidia/*/lib/*.so*'):
            q = f'{root}/lib64/{os.path.basename(p)}'
            if not os.path.exists(q):
                os.symlink(p, q)
os.environ['CUDA_PATH'] = root
os.environ['LD_LIBRARY_PATH'] = f'{root}/lib64:' + os.environ.get('LD_LIBRARY_PATH', '')
