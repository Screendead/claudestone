"""The library gate for G3: every library spec whose blocks G3 has codes for, every test, replayed on the twin
and on redsim, a frame hash of every cell G3 may write after each command and each tick.

Each test runs once through spec._run on SimRig with redsim's Sim replaced by a recorder, which keeps the
commands SimRig sends (setblock, setblock with comparator NBT, clone of a block onto itself, tick) as a
script. `g3ref script-compile` turns the script into the twin's case (exit 3: G3 cannot hold it), the twin
built for that box runs it (`g3_twin script`), `g3ref script-judge` runs it on redsim, and the two hash
files are compared as g3_judge.py does. door_cycle tests are skipped (the door gate covers doors).

  python3 gpu/g3_specs.py [--specs NAME,...] [--jobs J] [--work DIR] [--g3ref PATH] [--cflags '-DG3_MAXST=1024 ...']

--cflags builds the twins with other capacities (g3.h's G3_MAX* defaults suit the GPU's memory per thread).

Prints one line per test (equal, flagged, differ, skipped and why) and a summary. The work directory's
`manifest.json` lists the equal tests for g3_mutants.py's `specs` set.
"""
import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'redsim' / 'py'))

REFUSED, FLAGGED = 2**64 - 1, 2**64 - 2
READ_ONLY = {'get', 'region', 'matches', 'piston_progress', 'piston_data', 'comparator_output', 'sculk_frequency',
             'be_nbt', 'game_time', 'pending_events', 'pending_ticks', 'items_dropped', 'power_sources', 'causes',
             'microscope_lines', 'cause_on', 'cause_command', 'cause_end', 'record_fired', 'take_fired',
             'take_unlanded', 'state_name'}


class NotRecorded(Exception):
    pass


def recorder(real_module):
    """A stand-in for the redsim module whose Sim records what changes the level."""
    logs = []

    class Sim:
        supported = staticmethod(real_module.Sim.supported)
        events_modelled = staticmethod(real_module.Sim.events_modelled)
        state_name = staticmethod(real_module.Sim.state_name)

        def __init__(self):
            self._s = real_module.Sim()
            self._log = []
            logs.append(self._log)

        def setblock(self, p, block, strict):
            self._log.append(f"set {p[0]} {p[1]} {p[2]} {block.removeprefix('minecraft:')} {'strict' if strict else 'update'}")
            return self._s.setblock(p, block, strict)

        def setblock_nbt(self, p, block, nbt, strict):
            if ' ' in nbt:
                raise NotRecorded(f'NBT with spaces: {nbt}')
            self._log.append(f"set {p[0]} {p[1]} {p[2]} {block.removeprefix('minecraft:')} {'strict' if strict else 'update'} {nbt}")
            return self._s.setblock_nbt(p, block, nbt, strict)

        def clone_self(self, p):
            self._log.append(f'clone {p[0]} {p[1]} {p[2]}')
            return self._s.clone_self(p)

        def clone(self, start, end, dest, masked=False, mode='normal', strict=False):
            if not (start == end == dest and not masked and mode == 'force' and not strict):
                raise NotRecorded(f'clone {start} {end} {dest} masked={masked} {mode} strict={strict}')
            self._log.append(f'clone {start[0]} {start[1]} {start[2]}')
            return self._s.clone(start, end, dest, masked, mode, strict)

        def tick(self, n):
            self._log.append(f'tick {n}')
            return self._s.tick(n)

        def __getattr__(self, name):
            if name in READ_ONLY:
                return getattr(self._s, name)
            raise NotRecorded(f'Sim.{name} is not recorded')

    return Sim, logs


def record(path, test_name, out):
    """Runs one test on SimRig with the recorder; writes the script. Returns (status, detail)."""
    import types
    import simrig
    from redstone import fileformat
    from redstone import spec as spec_module
    from redstone.plots import MAIN, plot_for

    spec = fileformat.load(path)
    test = next(t for t in spec.tests if t['name'] == test_name)
    real = simrig.redsim
    Sim, logs = recorder(real)
    simrig.redsim = types.SimpleNamespace(Sim=Sim)
    plot = plot_for(Path(path)) or MAIN
    try:
        spec_module._run(simrig.SimRig(plot.origin, plot.size, plot.name), spec, test, False, write_trace=False)
    except NotRecorded as e:
        return 'skipped', f'not recorded: {e}'
    except simrig.Unsupported as e:
        return 'skipped', f'SimRig: {e}'
    except AssertionError:
        pass  # a failing test is still a script
    except Exception as e:  # noqa: BLE001  redsim panics arrive as PanicException
        if type(e).__name__ == 'PanicException':
            return 'skipped', f'redsim refused: {str(e)[:120]}'
        return 'skipped', f'{type(e).__name__}: {str(e)[:160]}'
    finally:
        simrig.redsim = real
    used = [lg for lg in logs if any(x.startswith('tick ') for x in lg)]
    if len(used) != 1:
        return 'skipped', f'{len(used)} levels ticked'
    Path(out).write_text('\n'.join(used[0]) + '\n')
    return 'ok', ''


def g3_names(g3ref):
    return set(subprocess.run([g3ref, 'names'], capture_output=True, text=True, check=True).stdout.split())


def candidates(names, only):
    """(path, test name) for every test of every spec whose blocks G3 has codes for, and the skipped."""
    from redstone import fileformat, library
    out, skipped = [], []
    for path in library.paths(extra=False):
        name = library.name_of(path)
        if only and name not in only:
            continue
        try:
            spec = fileformat.load(path)
        except Exception as e:  # noqa: BLE001
            skipped.append((name, '*', f'load: {e}'))
            continue
        blocks = {s.split('[')[0].split('{')[0].removeprefix('minecraft:') for s in spec.build.blocks.values()}
        if not blocks <= names or spec.build.entities:
            continue
        for t in spec.tests:
            if t.get('kind') == 'door_cycle' or 'door_cycle' in t:
                skipped.append((name, t['name'], 'door_cycle'))
            else:
                out.append((str(path), name, t['name']))
    return out, skipped


_build_lock = threading.Lock()
_built = {}


def twin_for(work, dims, cflags=()):
    key = 'x'.join(map(str, dims))
    with _build_lock:
        if key in _built:
            return _built[key]
        d = Path(work) / 'twins'
        d.mkdir(parents=True, exist_ok=True)
        exe = d / f'g3_twin_{key}'
        r = subprocess.run(['cc', '-O2', *cflags, f'-DG3_DX={dims[0]}', f'-DG3_DY={dims[1]}', f'-DG3_DZ={dims[2]}', '-I', str(HERE),
                            '-o', str(exe), str(HERE / 'g3_twin.c')], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(r.stderr[-2000:])
        _built[key] = str(exe)
        return _built[key]


def judge(args, script):
    stem = script[:-len('.txt')]
    r = subprocess.run([args.g3ref, 'script-compile', script, stem + '.g3'], capture_output=True, text=True)
    if r.returncode == 3:
        return 'skipped', r.stderr.strip().splitlines()[-1]
    if r.returncode:
        return 'error', r.stderr.strip()[-300:]
    dims = next(tuple(map(int, line.split()[1:])) for line in open(stem + '.g3') if line.startswith('dims '))
    twin = twin_for(args.work, dims, args.cflags.split())
    a = subprocess.run([args.g3ref, 'script-judge', script, stem + '.ref'], capture_output=True, text=True)
    b = subprocess.run([twin, 'script', stem + '.g3', stem + '.tw'], capture_output=True, text=True)
    if a.returncode or b.returncode:
        return 'error', (a.stderr + b.stderr).strip()[-300:]
    x, y = open(stem + '.ref', 'rb').read(), open(stem + '.tw', 'rb').read()
    if len(x) != len(y):
        return 'error', f'frame counts {len(x) // 8} and {len(y) // 8}'
    n = len(x) // 8
    A, B = struct.unpack(f'<{n}Q', x), struct.unpack(f'<{n}Q', y)
    if n and A[0] == REFUSED:
        return 'skipped', 'redsim refused on replay'
    fl = B.index(FLAGGED) if FLAGGED in B else n
    d = next((f for f in range(fl) if A[f] != B[f]), None)
    if d is not None:
        return 'differ', f'frame {d} of {n} (box {dims})'
    if fl < n:
        return 'flagged', f'{b.stderr.strip()} (equal for {fl} of {n} frames)'
    return 'equal', f'{n} frames, box {dims}'


def manifest_entry(name, test, script):
    """An equal test as g3_mutants.py's `specs` set reads it."""
    stem = script[:-len('.txt')]
    dims = next(tuple(map(int, line.split()[1:])) for line in open(stem + '.g3') if line.startswith('dims '))
    return {'set': 'specs', 'script': True, 'case': f'{name} :: {test}', 'g3': stem + '.g3', 'cands': '',
            'ref': stem + '.ref', 'frames': os.path.getsize(stem + '.ref') // 8, 'dims': list(dims)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--specs', default='')
    ap.add_argument('--jobs', type=int, default=4)
    ap.add_argument('--work', default=os.path.join(tempfile.gettempdir(), 'g3specs'))
    ap.add_argument('--cflags', default='')
    ap.add_argument('--g3ref', default=str(REPO / 'redsim' / 'target' / 'release' / 'g3ref'))
    args = ap.parse_args()
    if os.path.exists(args.work):
        shutil.rmtree(args.work)
    os.makedirs(args.work)
    only = set(filter(None, args.specs.split(',')))
    todo, skipped = candidates(g3_names(args.g3ref), only)
    results = [(s, t, 'skipped', why) for s, t, why in skipped]
    scripts = []
    with ProcessPoolExecutor(args.jobs) as ex:
        futs = []
        for i, (path, name, test) in enumerate(todo):
            out = os.path.join(args.work, f'{i:05d}.txt')
            futs.append((name, test, out, ex.submit(record, path, test, out)))
        for name, test, out, f in futs:
            try:
                st, why = f.result()
            except Exception as e:  # noqa: BLE001
                st, why = 'skipped', f'recorder: {type(e).__name__}: {e}'
            if st == 'ok':
                scripts.append((name, test, out))
            else:
                results.append((name, test, st, why))
    manifest = []
    with ThreadPoolExecutor(args.jobs) as ex:
        for (name, test, script), (st, why) in zip(scripts, ex.map(lambda s: judge(args, s[2]), scripts)):
            results.append((name, test, st, why))
            if st == 'equal':
                manifest.append(manifest_entry(name, test, script))
    json.dump(manifest, open(os.path.join(args.work, 'manifest.json'), 'w'), indent=1)
    order = {'differ': 0, 'error': 1, 'flagged': 2, 'equal': 3, 'skipped': 4}
    for name, test, st, why in sorted(results, key=lambda r: (order[r[2]], r[0], r[1])):
        print(f'{st:8} {name} :: {test}: {why}')
    count = {k: sum(1 for r in results if r[2] == k) for k in order}
    specs = {k: len({r[0] for r in results if r[2] == k}) for k in order}
    print('tests: ' + ', '.join(f'{k} {v}' for k, v in count.items()))
    print('specs with a test in each: ' + ', '.join(f'{k} {v}' for k, v in specs.items()))
    sys.exit(1 if count['differ'] or count['error'] else 0)


if __name__ == '__main__':
    main()
