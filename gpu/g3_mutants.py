"""Every S1 rule of gpu/g3.h broken on purpose: each mutant is one exact text replacement in a copy of
the header; the twin built from the copy is judged against redsim's judge files on
  door      door_3x3_plane's full-alphabet refill case, k = 2, 10 draws x 300 (seed 1)
  <profile> each g3_fuzz.py profile in the fuzz work directory's manifest (run g3_fuzz.py first)
  cases     gpu/g3_cases/*.txt, hand-made or reduced cases (the base run, and k = 1 draws when they
            have slots), and gpu/g3_cases/*.script, hand-written command scripts (g3_specs.py's format)
  specs     the library tests g3_specs.py judged equal (its work directory's manifest), as scripts
A mutant is caught when some run differs on a frame before any flag (g3_judge.py's rule). The
unmutated header runs first and must differ nowhere.

  python3 gpu/g3_mutants.py [--only NAME,...] [--sets door,dust,...,cases] [--jobs J] [--work DIR]
                            [--fuzz-work DIR] [--specs-work DIR] [--header gpu/g3.h] [--twin-src gpu/g3_twin.c] [--g3ref PATH]
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import g3_fuzz as fz  # noqa: E402

# (name, the exact old text (it must occur once), the new text)
MUTANTS = [
    ('dust_set_insertion_order',
     '  for (int b = 0; b < 16; b++)\n    for (int i = 0; i < 7; i++)\n      if (bin[i] == b) g3_update_neighbors(L, C, cell[i], -1);',
     '  for (int i = 0; i < 7; i++) g3_update_neighbors(L, C, cell[i], -1);'),
    ('dust_incoming_no_diagonals',
     '    t = KIND(o) == K_WIRE ? WPOW(o) : 0;',
     '    t = 0; (void)o;'),
    ('dust_no_line_fixup',
     '  if (was_dot && g3_wire_dot(s)) return s;',
     '  return s;'),
    ('dust_no_indirect',
     'G3_BIG void g3_wire_indirect(g3_level *L, const g3_case *C, unsigned short st, int pos, int fl, int limit) {\n',
     'G3_BIG void g3_wire_indirect(g3_level *L, const g3_case *C, unsigned short st, int pos, int fl, int limit) {\n  return;\n'),
    ('dust_sees_own_power',
     '  L->nosig = 1;\n  int target',
     '  L->nosig = 0;\n  int target'),
    ('dust_no_neighbouring_wires',
     'G3_BIG void g3_wire_neighbouring_wires(g3_level *L, const g3_case *C, int pos) {\n',
     'G3_BIG void g3_wire_neighbouring_wires(g3_level *L, const g3_case *C, int pos) {\n  return;\n'),
    ('torch_burnout_9',
     '  return n >= 8;',
     '  return n >= 9;'),
    ('torch_delay_3',
     '      g3_schedule(L, pos, KIND(st), 2, PR_NORMAL);',
     '      g3_schedule(L, pos, KIND(st), 3, PR_NORMAL);'),
    ('torch_prune_59',
     'L->t - L->tog_t[drop] > 60',
     'L->t - L->tog_t[drop] > 59'),
    ('comparator_subtract_as_compare',
     'return side > in ? 0 : BIT(st, 9) ? in - side : in;',
     'return side > in ? 0 : in;'),
    ('comparator_side_diodes_only',
     'only = KIND(st) == K_REPEATER;',
     'only = 1;'),
    ('comparator_priority_swapped',
     'g3_diode_prioritize(L, pos, st) ? PR_HIGH : PR_NORMAL',
     'g3_diode_prioritize(L, pos, st) ? PR_NORMAL : PR_HIGH'),
    ('comparator_output_kept_across_block_change',
     '(KIND(old) == K_COMPARATOR ? (old & G3_OUT_MASK) : 0)',
     '(old & G3_OUT_MASK)'),
    ('comparator_output_reset_on_same_block',
     '(KIND(old) == K_COMPARATOR ? (old & G3_OUT_MASK) : 0)',
     '0'),
    ('lamp_off_delay_2',
     'g3_schedule(L, pos, K_LAMP, 4, PR_NORMAL);',
     'g3_schedule(L, pos, K_LAMP, 2, PR_NORMAL);'),
    ('repeater_locked_by_repeaters_only',
     'if (diodes_only) return g3_is_diode(s) ? g3_direct(L, p, d) : 0;',
     'if (diodes_only) return KIND(s) == K_REPEATER ? g3_direct(L, p, d) : 0;'),
    ('wall_torch_powers_support',
     'case K_WTORCH: return FACE(c) != d && BIT(c, 8) ? 15 : 0;',
     'case K_WTORCH: return BIT(c, 8) ? 15 : 0;'),
    ('moving_face_always_sturdy',
     'return KIND(c) == K_MOVING ? g3_moving_sturdy(L, pos, face, support) :',
     'return KIND(c) == K_MOVING ? 1 :'),
    ('moving_face_never_sturdy',
     'return KIND(c) == K_MOVING ? g3_moving_sturdy(L, pos, face, support) :',
     'return KIND(c) == K_MOVING ? 0 :'),
    ('lever_button_direct_all_sides',
     'return BIT(c, 8) && g3_attached_dir(c) == d ? 15 : 0;',
     'return BIT(c, 8) ? 15 : 0;'),
    ('button_tick_no_support_update',
     '      g3_set_block(L, C, pos, SETBIT(st, 8, 0), 3, 512);\n      g3_attached_updates(L, C, pos, st);',
     '      g3_set_block(L, C, pos, SETBIT(st, 8, 0), 3, 512);\n      g3_update_neighbors(L, C, pos, -1);'),
    ('target_no_on_place_reset',
     '  case K_TARGET:\n    if (KIND(old) != K_TARGET',
     '  case K_TARGET:\n    if (0 && KIND(old) != K_TARGET'),
    # S0's, kept: the vacated cells' hash order, and the observer's delay
    ('vacated_insertion_order',
     '  for (int b = 0; b < 16; b++)\n    for (int j = 0; j < n; j++)\n      if (vac[j] && g3_bucket(C, r.list[j]) == b) g3_set_block',
     '  for (int b = 0; b < 1; b++)\n    for (int j = 0; j < n; j++)\n      if (vac[j]) g3_set_block'),
    ('observer_delay_3',
     '    else { g3_set_block(L, C, pos, SETBIT(st, 8, 1), 2, 512); g3_schedule(L, pos, K_OBSERVER, 2, PR_NORMAL); }',
     '    else { g3_set_block(L, C, pos, SETBIT(st, 8, 1), 2, 512); g3_schedule(L, pos, K_OBSERVER, 3, PR_NORMAL); }'),
]


# Mutants nothing G3 runs can tell apart: the reason replaces NOT CAUGHT and they do not fail the run.
UNREACHABLE = {
    'button_tick_no_support_update':
        'nothing in G3\'s inputs presses a button through the game: the harness releases a button with a setblock',
}


def door_entries(args):
    d = os.path.join(args.work, 'door')
    os.makedirs(d, exist_ok=True)
    case = os.path.join(d, 'door.txt')
    if not os.path.exists(case):
        r = fz.run([sys.executable, '-m', 'scripts.probe', 'case', 'door_3x3_plane', case])
        if r.returncode:
            raise SystemExit(f'scripts.probe case: {r.stderr}')
    return [case_entry(args, 'door', case, d, ['--k', '2', '--draws', '10', '--budget', '300', '--seed', '1'])]


def case_entry(args, name, case, d, draw):
    stem = os.path.join(d, os.path.splitext(os.path.basename(case))[0])
    g3 = stem + '.g3'
    if not os.path.exists(g3):
        r = fz.run([args.g3ref, 'compile', case, g3])
        if r.returncode or ' (0 not in G3)' not in r.stderr:
            raise SystemExit(f'compile {case}: {r.stderr}')
    cands = stem + '.cands'
    if not os.path.exists(cands):
        if draw:
            r = fz.run([args.g3ref, 'draw', case] + draw + [cands])
            if r.returncode:
                raise SystemExit(f'draw {case}: {r.stderr}')
        else:
            open(cands, 'w').close()
    with open(case) as f:
        s = [int(v) for v in re.search(r'^schedule (\d+) (\d+) (\d+)', f.read(), re.M).groups()]
    return {'set': name, 'case': case, 'g3': g3, 'cands': cands, 'ref': stem + '.rbin',
            'frames': 1 + s[0] + s[1] * 2 * (1 + s[2]), 'dims': fz.dims_of(g3)}


def case_entries(args):
    d = os.path.join(args.work, 'cases')
    os.makedirs(d, exist_ok=True)
    out = []
    for case in sorted(glob.glob(os.path.join(HERE, 'g3_cases', '*.txt'))):
        has_slots = any(l.startswith('slot ') for l in open(case))
        out.append(case_entry(args, 'cases', case, d, ['--k', '1', '--draws', '10', '--budget', '1000'] if has_slots else None))
    for case in sorted(glob.glob(os.path.join(HERE, 'g3_cases', '*.script'))):
        out.append(script_entry(args, case, d))
    return out


def script_entry(args, case, d):
    """A hand-written script (g3_specs.py's format): commands and ticks, not a probe case."""
    stem = os.path.join(d, os.path.splitext(os.path.basename(case))[0])
    for cmd, out in (('script-compile', stem + '.g3'), ('script-judge', stem + '.rbin')):
        if not os.path.exists(out):
            r = fz.run([args.g3ref, cmd, case, out])
            if r.returncode:
                raise SystemExit(f'{cmd} {case}: {r.stderr}')
    return {'set': 'cases', 'script': True, 'case': case, 'g3': stem + '.g3', 'cands': '', 'ref': stem + '.rbin',
            'frames': os.path.getsize(stem + '.rbin') // 8, 'dims': fz.dims_of(stem + '.g3')}


def ensure_ref(args, e):
    if not os.path.exists(e['ref']):
        r = fz.run([args.g3ref, 'judge', e['case'], e['cands'], e['ref'] + '.part', '--threads', str(args.ref_threads)])
        if r.returncode:
            raise SystemExit(f"g3ref judge {e['case']}: {r.stderr[-500:]}")
        os.replace(e['ref'] + '.part', e['ref'])


def mutated_header(args, name, old, new):
    src = open(args.header).read()
    if old is not None:
        n = src.count(old)
        if n != 1:
            raise SystemExit(f'mutant {name}: its old text occurs {n} times in {args.header}')
        src = src.replace(old, new)
    d = os.path.join(args.work, 'mut', name)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, 'g3.h')
    with open(path, 'w') as f:
        f.write(src)
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--only', default='')
    ap.add_argument('--sets', default='')
    ap.add_argument('--jobs', type=int, default=6)
    ap.add_argument('--ref-threads', type=int, default=6)
    ap.add_argument('--work', default=os.path.join(tempfile.gettempdir(), 'g3mut'))
    ap.add_argument('--fuzz-work', default=os.path.join(tempfile.gettempdir(), 'g3fuzz'))
    ap.add_argument('--specs-work', default=os.path.join(tempfile.gettempdir(), 'g3specs'))
    ap.add_argument('--header', default=os.path.join(HERE, 'g3.h'))
    ap.add_argument('--twin-src', default=os.path.join(HERE, 'g3_twin.c'))
    ap.add_argument('--g3ref', default=os.path.join(REPO, 'redsim', 'target', 'release', 'g3ref'))
    ap.add_argument('--json', help='write the table here too')
    args = ap.parse_args()
    os.chdir(REPO)

    entries = door_entries(args)
    mpath = os.path.join(args.fuzz_work, 'manifest.json')
    if os.path.exists(mpath):
        entries += json.load(open(mpath))
    else:
        print(f'no fuzz manifest at {mpath}: fuzz sets skipped', file=sys.stderr)
    entries += case_entries(args)
    spath = os.path.join(args.specs_work, 'manifest.json')
    if os.path.exists(spath):
        entries += json.load(open(spath))
    if args.sets:
        keep = set(args.sets.split(','))
        entries = [e for e in entries if e['set'] in keep]
    for e in entries:
        ensure_ref(args, e)
    sets = list(dict.fromkeys(e['set'] for e in entries))
    runs = {s: 0 for s in sets}

    mutants = [('unmutated', None, None)] + [m for m in MUTANTS if not args.only or m[0] in args.only.split(',')]
    dims = sorted({tuple(e['dims']) for e in entries})
    twins = {}
    for name, old, new in mutants:
        h = mutated_header(args, name, old, new)
        for dm in dims:
            twins[name, dm] = os.path.join(args.work, 'mut', name, 'g3_twin_%dx%dx%d' % dm)
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(lambda k: fz.build_twin(os.path.join(args.work, 'mut', k[0], 'g3.h'), args.twin_src, k[1], twins[k]),
                      twins))

    def job(task):
        name, i = task
        e = entries[i]
        out = os.path.join(args.work, 'mut', name, f'{i}.tbin')
        if e.get('script'):
            r = fz.run([twins[name, tuple(e['dims'])], 'script', e['g3'], out])
            status, info = ('ok', None) if r.returncode == 0 else ('died', r.stderr[-300:])
        else:
            status, info = fz.twin_judge(twins[name, tuple(e['dims'])], e['g3'], e['cands'], out)
        res = fz.compare(e['ref'], out, e['frames']) if status == 'ok' else None
        if os.path.exists(out):
            os.remove(out)
        return name, i, status, info, res

    table = {name: {s: {'differ': 0, 'flagged': 0, 'base_flagged': 0, 'died': 0, 'first': None} for s in sets} for name, _, _ in mutants}
    tasks = [(name, i) for name, _, _ in mutants for i in range(len(entries))]
    with ThreadPoolExecutor(args.jobs) as pool:
        for name, i, status, info, res in pool.map(job, tasks):
            e, row = entries[i], table[name][entries[i]['set']]
            if name == 'unmutated' and res:
                runs[e['set']] += res['runs']
            if status == 'base flagged':
                row['base_flagged'] += 1
            elif status != 'ok':
                row['died'] += 1
            else:
                row['differ'] += len(res['differ'])
                row['flagged'] += res['flagged']
                if res['differ'] and row['first'] is None:
                    c, f, _ = res['differ'][0]
                    row['first'] = f"{os.path.relpath(e['case'], REPO) if e['case'].startswith(REPO) else e['case']} cand {c} frame {f}"
    print('runs per set:', ', '.join(f'{s} {runs[s]}' for s in sets))
    print('per set: unflagged runs that differ (flagged runs / variants whose base run flagged / twin died, when not 0)')
    print('%-44s ' % 'mutant' + ' '.join('%14s' % s for s in sets) + '  caught')
    bad = False
    for name, _, _ in mutants:
        cells = []
        for s in sets:
            r = table[name][s]
            extra = '/'.join(str(v) for v in (r['flagged'], r['base_flagged'], r['died']))
            cells.append('%14s' % (f"{r['differ']}" + (f' ({extra})' if extra != '0/0/0' and name != 'unmutated' else '')))
        caught = [s for s in sets if table[name][s]['differ']]
        verdict = ','.join(caught) if caught else '-' if name == 'unmutated' else \
            f'unreachable: {UNREACHABLE[name]}' if name in UNREACHABLE else 'NOT CAUGHT'
        print('%-44s ' % name + ' '.join(cells) + '  ' + verdict)
        if name == 'unmutated':
            bad |= any(table[name][s]['differ'] or table[name][s]['died'] or table[name][s]['base_flagged'] for s in sets)
        else:
            bad |= not caught and name not in UNREACHABLE
    for name, _, _ in mutants:
        for s in sets:
            if table[name][s]['first']:
                print(f'  {name} first in {s}: {table[name][s]["first"]}')
                break
    if args.json:
        json.dump({'runs': runs, 'table': table}, open(args.json, 'w'), indent=1)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
