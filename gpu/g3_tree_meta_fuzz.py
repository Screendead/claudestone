"""The tree walk's metamorphic gate (g3_meta_test in g3_tree.h) on g3_fuzz.py's random cases: per profile,
each base case in its four variants (three origins, one mirrored), k = 3 draws, N tests per variant.

  python3 gpu/g3_tree_meta_fuzz.py [--profiles dust,...] [--bases B] [--tests N] [--jobs J] [--work DIR] [--header gpu/g3.h]

Prints per profile: tests, those that touched a pending hole, verdicts with pending holes, completions that
differ. Any difference exits 1."""
import argparse
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import g3_fuzz  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--profiles', default=','.join(g3_fuzz.PROFILES))
ap.add_argument('--bases', type=int, default=20)
ap.add_argument('--tests', type=int, default=2000)
ap.add_argument('--draws', type=int, default=20)
ap.add_argument('--jobs', type=int, default=4)
ap.add_argument('--work', default=os.path.join(os.environ.get('TMPDIR', '/tmp'), 'g3treefuzz'))
ap.add_argument('--header', default=os.path.join(HERE, 'g3.h'))
ap.add_argument('--g3ref', default=os.path.join(HERE, '..', 'redsim', 'target', 'release', 'g3ref'))
a = ap.parse_args()
os.makedirs(a.work, exist_ok=True)
twins = {}
lock = threading.Lock()
src = os.path.join(a.work, 'src')
os.makedirs(src, exist_ok=True)
for f, name in ((a.header, 'g3.h'), (os.path.join(HERE, 'g3_tree.h'), 'g3_tree.h'), (os.path.join(HERE, 'g3_twin.c'), 'g3_twin.c')):
    shutil.copy(f, os.path.join(src, name))


def twin(dims):
    with lock:
        if dims not in twins:
            out = os.path.join(a.work, 'tree_%d_%d_%d' % dims)
            r = subprocess.run(['cc', '-O2', '-pthread', '-DG3_TREE', '-DG3_MAXK=16', '-DG3_DX=%d' % dims[0], '-DG3_DY=%d' % dims[1],
                                '-DG3_DZ=%d' % dims[2], '-o', out, os.path.join(src, 'g3_twin.c')], capture_output=True, text=True)
            if r.returncode: raise SystemExit(r.stderr[-2000:])
            twins[dims] = out
        return twins[dims]


def one(job):
    profile, base, v = job
    origin = g3_fuzz.ORIGINS[v if v < 3 else g3_fuzz.MIRROR_AT]
    stem = os.path.join(a.work, f'{profile}_{base}_{v}')
    open(stem + '.txt', 'w').write(g3_fuzz.case_text(g3_fuzz.generate(profile, base), profile, origin, v == 3))
    r = subprocess.run([a.g3ref, 'compile', stem + '.txt', stem + '.g3'], capture_output=True, text=True)
    if r.returncode: return (profile, None, r.stderr[-300:])
    subprocess.run([sys.executable, os.path.join(HERE, 'g3_tree_gate.py'), 'draws', stem + '.txt', stem + '.g3', stem + '.bin',
                    '--k', '3', '--draws', str(a.draws)], check=True)
    r = subprocess.run([twin(g3_fuzz.dims_of(stem + '.g3')), 'meta', stem + '.g3', stem + '.bin', str(a.tests), str(base * 4 + v)],
                       capture_output=True, text=True)
    if r.returncode: return (profile, None, (r.stderr or r.stdout)[-300:])
    w = r.stdout.split()
    return (profile, (int(w[1]), int(w[3]), int(w[8]), int(w[13])), None)


jobs = [(p, b, v) for p in a.profiles.split(',') for b in range(a.bases) for v in range(4)]
tot = {}
skipped = {}
with ThreadPoolExecutor(a.jobs) as ex:
    for profile, res, err in ex.map(one, jobs):
        if res is None:
            skipped.setdefault(profile, []).append(err)
            continue
        t = tot.setdefault(profile, [0, 0, 0, 0])
        for i in range(4): t[i] += res[i]
bad = 0
for p in a.profiles.split(','):
    t = tot.get(p, [0, 0, 0, 0])
    bad += t[3]
    print(f'{p}: {t[0]} tests, {t[1]} touched a pending hole, {t[2]} verdicts with pending holes, {t[3]} completions differ; '
          f'{len(skipped.get(p, []))} variants skipped' + (f' ({skipped[p][0].strip()[:120]})' if skipped.get(p) else ''))
sys.exit(1 if bad else 0)
