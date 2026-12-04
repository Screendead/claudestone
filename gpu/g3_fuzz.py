"""G3 twin against redsim on random small cases, one family profile at a time.

Each base case fills a fixed region (REGION, above a sandstone floor) with states drawn from the
profile's palette, puts the input redstone block in the middle of the region's bottom layer, makes
every other region cell a slot and the palette the alphabet, and runs `g3ref draw --k 3` candidates
over it. Each base is emitted as four variants: at three absolute origins (one with negative x and z,
so Java's hash order differs) and mirrored in x at the second. Every variant is judged on redsim
(`g3ref judge`) and on the twin (`g3_twin judge`), every frame of the whole schedule.

  python3 gpu/g3_fuzz.py [--profiles dust,torch,...] [--bases N] [--draws D --budget B] [--jobs J]
                         [--work DIR] [--header gpu/g3.h] [--twin-src gpu/g3_twin.c] [--g3ref PATH]

The work directory (default $TMPDIR/g3fuzz; everything in it is regenerated) keeps the cases, candidates and judge files, and `manifest.json`, which
`g3_mutants.py` reads to judge mutated twins against the same redsim files.
"""
import argparse
import json
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

REGION = (6, 3, 7)          # x, y, z: 6 * 3 * 7 = 126 cells, under G3_MAXCMD (128) with the input cell out
SCHEDULE = (20, 2, 30)      # settle, cycles, half
ORIGINS = [(370, 56, 210), (-1234, 56, -777), (53, 56, -4001)]
MIRROR_AT = 1               # the mirrored variant's origin
FLUSH = 3
HORIZ = ['north', 'east', 'south', 'west']
DIRS = ['down', 'up', 'north', 'south', 'west', 'east']

# ---- states -----------------------------------------------------------------------------------
# A state is (block, ((prop, value), ...)) with props sorted, so equal states are equal text.


def st(block, **p):
    return (block, tuple(sorted((k, str(v).lower()) for k, v in p.items())))


def text(s):
    b, p = s
    t = b + ('[' + ','.join(f'{k}={v}' for k, v in p) + ']' if p else '')
    return t + '{OutputSignal:0}' if b == 'comparator' else t


def mirror(s):
    b, p = s
    d = dict(p)
    if 'facing' in d:
        d['facing'] = {'east': 'west', 'west': 'east'}.get(d['facing'], d['facing'])
    if b == 'redstone_wire':
        d['east'], d['west'] = d['west'], d['east']
    return (b, tuple(sorted(d.items())))


def wire(power=0, **sides):
    return st('redstone_wire', power=power, **{h: sides.get(h, 'none') for h in HORIZ})


AIR = st('air')
STONE, GLASS, RBLOCK = st('stone'), st('glass'), st('redstone_block')
SLIME, HONEY = st('slime_block'), st('honey_block')

DUST = [wire(), wire(**{h: 'side' for h in HORIZ}), wire(north='side', south='side'), wire(east='side', west='side'),
        wire(north='side'), wire(east='side', south='side'), wire(15, **{h: 'side' for h in HORIZ}),
        wire(west='up', east='side'), wire(north='up', south='side'), wire(7, north='side', south='side'),
        wire(north='side', west='side'), wire(east='side', north='side')]
REPEATERS = [st('repeater', facing=f, delay=d, powered=p, locked='false')
             for f in HORIZ for d, p in ((1, 'false'), (2, 'false'), (4, 'false'), (1, 'true'))]
OBSERVERS = [st('observer', facing=f, powered='false') for f in DIRS]
TRAPDOORS = [st('iron_trapdoor', facing=f, half=h, open=o, powered='false', waterlogged='false')
             for f in ('north', 'east') for h in ('bottom', 'top') for o in ('false', 'true')]
TORCHES = [st('redstone_torch', lit=l) for l in ('true', 'false')]
WTORCHES = [st('redstone_wall_torch', facing=f, lit=l) for f in HORIZ for l in ('true', 'false')]
COMPARATORS = [st('comparator', facing=f, mode=m, powered=p) for f in HORIZ for m in ('compare', 'subtract') for p in ('false', 'true')]
LAMPS = [st('redstone_lamp', lit=l) for l in ('true', 'false')]
TARGETS = [st('target', power=p) for p in (0, 1, 7, 15)]
LEVERS = [st('lever', face=fa, facing=f, powered=p) for fa in ('floor', 'wall', 'ceiling') for f in HORIZ for p in ('false', 'true')]
BUTTONS = [st(b, face=fa, facing=f, powered=p) for b in ('stone_button', 'oak_button') for fa in ('floor', 'wall', 'ceiling')
           for f in HORIZ for p in ('false', 'true')]
PISTONS = [st(b, facing=f, extended='false') for b in ('piston', 'sticky_piston') for f in DIRS]

# profile: [(weight, states)], the weight shared by the group
PROFILES = {
    'dust': [(48, [AIR]), (12, [STONE]), (4, [GLASS]), (3, TRAPDOORS), (4, [RBLOCK]), (7, REPEATERS), (4, OBSERVERS),
             (30, DUST)],
    'torch': [(48, [AIR]), (15, [STONE]), (3, [GLASS]), (8, TORCHES), (9, WTORCHES), (14, DUST), (3, [RBLOCK]),
              (5, REPEATERS), (3, LAMPS), (2, OBSERVERS)],
    'comparator': [(46, [AIR]), (12, [STONE]), (3, [GLASS]), (16, COMPARATORS), (6, REPEATERS), (12, DUST),
                   (5, TORCHES + WTORCHES), (5, [RBLOCK]), (2, LAMPS)],
    'lamp_target': [(46, [AIR]), (10, [STONE]), (3, [GLASS]), (12, LAMPS), (9, TARGETS), (10, DUST), (5, TORCHES + WTORCHES),
                    (4, REPEATERS), (3, [RBLOCK]), (2, OBSERVERS), (3, LEVERS), (3, PISTONS)],
    'lever_button': [(46, [AIR]), (14, [STONE]), (3, [GLASS]), (12, LEVERS), (12, BUTTONS[::3]), (8, DUST[:6]), (4, LAMPS),
                     (3, REPEATERS[::4]), (3, PISTONS[1::2]), (3, TORCHES + WTORCHES[::3]), (2, TARGETS)],
    'moving_support': [(40, [AIR]), (8, [STONE]), (8, [SLIME]), (6, [HONEY]), (14, PISTONS), (7, DUST[:6]),
                       (5, TORCHES + WTORCHES[::3]), (4, REPEATERS[::4]), (3, COMPARATORS[::4]), (3, LEVERS[::3]),
                       (3, BUTTONS[::5]), (3, TARGETS), (3, OBSERVERS), (3, [RBLOCK]), (2, LAMPS)],
}
# mixed: a sample of everything, kept under G3_MAXALPHA (96)
_ALL = [AIR, STONE, GLASS, RBLOCK, SLIME, HONEY] + DUST + REPEATERS[::2] + OBSERVERS + TRAPDOORS[::3] + TORCHES + WTORCHES \
    + COMPARATORS[::3] + LAMPS + TARGETS + LEVERS[::3] + BUTTONS[::5] + PISTONS
PROFILES['mixed'] = [(44, [AIR])] + [(56 / (len(_ALL) - 1), [s]) for s in _ALL[1:]]

SOLID = {'stone', 'glass', 'redstone_block', 'slime_block', 'observer', 'piston', 'sticky_piston', 'redstone_lamp',
         'target', 'sandstone'}


def support_offset(s):
    """The cell a state hangs on, relative to it, or None."""
    b, p = s
    d = dict(p)
    off = {'north': (0, 0, -1), 'south': (0, 0, 1), 'east': (1, 0, 0), 'west': (-1, 0, 0)}
    if b in ('redstone_wire', 'redstone_torch', 'repeater', 'comparator'):
        return (0, -1, 0)
    if b == 'redstone_wall_torch':
        o = off[d['facing']]
        return (-o[0], 0, -o[2])
    if b in ('lever', 'stone_button', 'oak_button'):
        if d['face'] == 'floor':
            return (0, -1, 0)
        if d['face'] == 'ceiling':
            return (0, 1, 0)
        o = off[d['facing']]
        return (-o[0], 0, -o[2])
    return None


def pick(rng, profile):
    groups = PROFILES[profile]
    r = rng.random() * sum(w for w, _ in groups)
    for w, states in groups:
        r -= w
        if r < 0:
            return rng.choice(states)
    return groups[-1][1][-1]


def palette(profile):
    seen = []
    for _, states in PROFILES[profile]:
        for s in states:
            if s not in seen:
                seen.append(s)
    return seen


def torch_clock(cells):
    """A torch burnout clock: a wall torch beside the input (whose first update lights it) on a block,
    its signal back into the block through dust and a repeater. Needs a region of at least 6 x 1 x 7."""
    cells[(4, 0, 3)] = st('redstone_wall_torch', facing='north', lit='false')
    cells[(4, 0, 4)] = STONE
    for z in (3, 4, 5, 6):
        cells[(5, 0, z)] = wire(north='side', south='side')
    cells[(4, 0, 6)] = wire(east='side', north='side')
    cells[(4, 0, 5)] = st('repeater', facing='south', delay=1, powered='false', locked='false')


def input_cell():
    return (REGION[0] // 2, 0, REGION[2] // 2)


def generate(profile, seed):
    """A base case's cells: {(x, y, z): state} over the region, the input cell left out."""
    rng = random.Random(f'{profile}:{seed}')
    W, H, D = REGION
    cells = {}
    for y in range(H):
        for z in range(D):
            for x in range(W):
                cells[(x, y, z)] = pick(rng, profile)
    if profile in ('torch', 'mixed') and rng.random() < 0.5:
        torch_clock(cells)
    # most hanging states get their support; a few are left to pop
    for p, s in list(cells.items()):
        o = support_offset(s)
        if o is None:
            continue
        q = (p[0] + o[0], p[1] + o[1], p[2] + o[2])
        held = q[1] < 0 or (q in cells and cells[q][0] in SOLID)
        if not held and rng.random() < 0.85:
            cells[p] = AIR
    del cells[input_cell()]
    return cells


def case_text(cells, profile, origin, mirrored):
    W, H, D = REGION
    pal = palette(profile)
    mx = (lambda p: (W - 1 - p[0], p[1], p[2])) if mirrored else (lambda p: p)
    ms = mirror if mirrored else (lambda s: s)
    ox, oy, oz = origin
    out = [f'origin {ox} {oy} {oz}',
           f'floor sandstone {ox - 2} {ox + W + 1} {oz - 2} {oz + D + 1} {oy - 1} {oy - 1}',
           f'flush {FLUSH}']
    order = sorted(cells, key=lambda p: (p[1], p[2], p[0]))
    for p in order:
        q = mx(p)
        out.append(f'cmd setblock ~{q[0]} ~{q[1]} ~{q[2]} {text(ms(cells[p]))} strict')
    i = mx(input_cell())
    out.append(f'input ~{i[0]} ~{i[1]} ~{i[2]}')
    out.append('schedule {} {} {}'.format(*SCHEDULE))
    for w in [(0, 0, 0), (W - 1, 0, D - 1), (1, 1, 1), (W - 2, 1, D - 2)]:
        q = mx(w)
        out.append(f'watch ~{q[0]} ~{q[1]} ~{q[2]}')
    for p in order:
        q = mx(p)
        out.append(f'slot {q[0]} {q[1]} {q[2]} {text(ms(cells[p]))}')
    for s in pal:
        out.append(f'alpha {text(ms(s))}')
    return '\n'.join(out) + '\n'


# ---- tools ------------------------------------------------------------------------------------
def run(cmd, timeout=None):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def dims_of(g3):
    with open(g3) as f:
        for line in f:
            if line.startswith('dims'):
                return tuple(int(v) for v in line.split()[1:4])
    raise SystemExit(f'{g3}: no dims')


def build_twin(header, twin_src, dims, out):
    """The twin built from `header` for a box; the header is copied beside the twin's source."""
    d = os.path.dirname(out)
    os.makedirs(d, exist_ok=True)
    # Builds for several boxes share d and run at once: a copy lands whole (os.replace) and only when
    # it changes, so no compile reads a half-written source.
    for src, name in ((header, 'g3.h'), (twin_src, 'g3_twin.c')):
        dst = os.path.join(d, name)
        if os.path.abspath(src) == dst or (os.path.exists(dst) and open(src, 'rb').read() == open(dst, 'rb').read()):
            continue
        tmp = f'{dst}.{os.getpid()}.{threading.get_ident()}'
        shutil.copy(src, tmp)
        os.replace(tmp, dst)
    r = run(['cc', '-O2', '-DG3_DX=%d' % dims[0], '-DG3_DY=%d' % dims[1], '-DG3_DZ=%d' % dims[2], '-o', out,
             os.path.join(d, 'g3_twin.c')])
    if r.returncode:
        raise RuntimeError(f'twin build failed:\n{r.stderr[-2000:]}')
    return out


REFUSED, FLAGGED = 2**64 - 1, 2**64 - 2


def compare(ref_bin, twin_bin, nf):
    """g3_judge.py's comparison, with the details kept: per run agree / flagged / refused / differ
    (run index with the original first as -1, first differing frame), and how many runs are live
    (redsim's frames take more than 3 distinct hashes) and how many redsim frames hold a state G3 has
    no code for (hash 0)."""
    a, b = open(ref_bin, 'rb').read(), open(twin_bin, 'rb').read()
    if len(a) != len(b):
        raise RuntimeError(f'{ref_bin} and {twin_bin} cover different runs')
    n = len(a) // 8
    A, B = struct.unpack(f'<{n}Q', a), struct.unpack(f'<{n}Q', b)
    res = {'runs': n // nf, 'agree': 0, 'flagged': 0, 'refused': 0, 'differ': [], 'live': 0, 'uncoded': 0}
    for r in range(n // nf):
        ra, rb = A[r * nf:(r + 1) * nf], B[r * nf:(r + 1) * nf]
        if ra[0] == REFUSED:
            res['refused'] += 1
            continue
        res['live'] += len(set(ra)) > 3
        res['uncoded'] += 0 in ra
        fl = rb.index(FLAGGED) if FLAGGED in rb else nf
        res['flagged'] += fl < nf
        d = next((f for f in range(fl) if ra[f] != rb[f]), None)
        if d is None:
            res['agree'] += 1
        else:
            res['differ'].append((r - 1, d, fl))
    return res


FLAG_RE = re.compile(r'flagged \(by flag bit: ([\d ]+)\)')


def twin_judge(twin, g3, cands, out, timeout=300):
    """Runs the twin's judge. Returns ('ok', flag bit counts), ('base flagged', msg), ('died', msg)."""
    try:
        r = run([twin, 'judge', g3, cands, out], timeout=timeout)
    except subprocess.TimeoutExpired:
        return 'died', 'timeout'
    if r.returncode == 0:
        m = FLAG_RE.search(r.stderr)
        return 'ok', [int(v) for v in m.group(1).split()] if m else [0] * 8
    if 'original door is flagged' in r.stderr:
        return 'base flagged', r.stderr.strip()
    return 'died', (r.stderr.strip() or f'exit {r.returncode}')[-300:]


# ---- one profile ------------------------------------------------------------------------------
def prepare(args, profile, base, seed, twin_for):
    """Writes a base case's four variants; None if any variant's original run is flagged (or not all
    of the palette is in G3)."""
    cells = generate(profile, seed)
    vs = [(o, False) for o in ORIGINS] + [(ORIGINS[MIRROR_AT], True)]
    entries = []
    for v, (origin, mirrored) in enumerate(vs):
        stem = os.path.join(args.work, profile, f'b{base:03d}_v{v}')
        os.makedirs(os.path.dirname(stem), exist_ok=True)
        txt = case_text(cells, profile, origin, mirrored)
        if not os.path.exists(stem + '.txt') or open(stem + '.txt').read() != txt:
            if os.path.exists(stem + '.rbin'):
                os.remove(stem + '.rbin')
            with open(stem + '.txt', 'w') as f:
                f.write(txt)
        r = run([args.g3ref, 'compile', stem + '.txt', stem + '.g3'])
        m = re.search(r'alphabet (\d+) \((\d+) not in G3\)', r.stderr)
        if r.returncode or not m:
            raise RuntimeError(f'compile {stem}: {r.stderr}')
        if int(m.group(2)) or int(m.group(1)) != len(palette(profile)):
            raise RuntimeError(f'{stem}: alphabet {m.group(1)}, {m.group(2)} not in G3, palette {len(palette(profile))}')
        twin = twin_for(dims_of(stem + '.g3'))
        open(stem + '.none', 'w').close()
        status, msg = twin_judge(twin, stem + '.g3', stem + '.none', stem + '.tnone')
        if status == 'died':
            raise RuntimeError(f'{stem}: the twin died on the base run: {msg}')
        if status != 'ok':
            return None, status
        r = run([args.g3ref, 'draw', stem + '.txt', '--k', '3', '--draws', str(args.draws), '--budget', str(args.budget),
                 '--seed', str(seed), stem + '.cands.new'])
        if r.returncode:
            raise RuntimeError(f'draw {stem}: {r.stderr}')
        new = open(stem + '.cands.new').read()
        if not os.path.exists(stem + '.cands') or open(stem + '.cands').read() != new:
            if os.path.exists(stem + '.rbin'):
                os.remove(stem + '.rbin')
        os.replace(stem + '.cands.new', stem + '.cands')
        nf = 1 + SCHEDULE[0] + SCHEDULE[1] * 2 * (1 + SCHEDULE[2])
        entries.append({'set': profile, 'case': stem + '.txt', 'g3': stem + '.g3', 'cands': stem + '.cands',
                        'ref': stem + '.rbin', 'twin': stem + '.tbin', 'frames': nf, 'base': base, 'variant': v,
                        'seed': seed, 'dims': dims_of(stem + '.g3')})
    return entries, 'ok'


def judge_entry(args, e, twin_for):
    if not os.path.exists(e['ref']):
        r = run([args.g3ref, 'judge', e['case'], e['cands'], e['ref'] + '.part', '--threads', '1'])
        if r.returncode:
            raise RuntimeError(f"g3ref judge {e['case']}: {r.stderr[-500:]}")
        os.replace(e['ref'] + '.part', e['ref'])
    status, flags = twin_judge(twin_for(tuple(e['dims'])), e['g3'], e['cands'], e['twin'])
    if status != 'ok':
        return e, status, flags, None
    return e, status, flags, compare(e['ref'], e['twin'], e['frames'])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--profiles', default=','.join(list(PROFILES)))
    ap.add_argument('--bases', type=int, default=50)
    ap.add_argument('--draws', type=int, default=10)
    ap.add_argument('--budget', type=int, default=5)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--jobs', type=int, default=6)
    ap.add_argument('--work', default=os.path.join(tempfile.gettempdir(), 'g3fuzz'))
    ap.add_argument('--header', default=os.path.join(HERE, 'g3.h'))
    ap.add_argument('--twin-src', default=os.path.join(HERE, 'g3_twin.c'))
    ap.add_argument('--g3ref', default=os.path.join(REPO, 'redsim', 'target', 'release', 'g3ref'))
    ap.add_argument('--show', type=int, default=5, help='differences listed per profile')
    args = ap.parse_args()
    os.makedirs(args.work, exist_ok=True)
    twins = {}

    def twin_for(dims):
        if dims not in twins:
            twins[dims] = build_twin(args.header, args.twin_src, dims,
                                     os.path.join(args.work, 'twin', 'g3_twin_%dx%dx%d' % dims))
        return twins[dims]

    manifest_path = os.path.join(args.work, 'manifest.json')
    manifest = json.load(open(manifest_path)) if os.path.exists(manifest_path) else []
    failed = False
    for profile in args.profiles.split(','):
        manifest = [e for e in manifest if e['set'] != profile]
        entries, resampled, base, seed = [], {}, 0, args.seed * 1000003
        while base < args.bases:
            es, status = prepare(args, profile, base, seed, twin_for)
            seed += 1
            if es is None:
                resampled[status] = resampled.get(status, 0) + 1
                continue
            entries += es
            base += 1
        tot = {'runs': 0, 'agree': 0, 'flagged': 0, 'refused': 0, 'differ': [], 'live': 0, 'uncoded': 0}
        flags, died = [0] * 8, []
        with ThreadPoolExecutor(args.jobs) as pool:
            for e, status, fl, res in pool.map(lambda e: judge_entry(args, e, twin_for), entries):
                if status != 'ok':
                    died.append((e['case'], status, fl))
                    continue
                flags = [a + b for a, b in zip(flags, fl)]
                for k in ('runs', 'agree', 'flagged', 'refused', 'live', 'uncoded'):
                    tot[k] += res[k]
                tot['differ'] += [(e['case'], r, f, ff) for r, f, ff in res['differ']]
        manifest += entries
        print(f"{profile}: {args.bases} bases x 4 variants, {tot['runs']} runs: agree {tot['agree']}, flagged {tot['flagged']} "
              f"(by flag bit {flags}), refused by redsim {tot['refused']}, differ {len(tot['differ'])}; "
              f"live {tot['live']}, frames redsim has no G3 code for in {tot['uncoded']} runs; "
              f"bases resampled {resampled or 0}; twin died {len(died)}", flush=True)
        for d in tot['differ'][:args.show]:
            print(f'  differ: {d[0]} candidate {d[1]} (line {d[1] + 1} of the .cands, -1 the base) frame {d[2]} (flag frame {d[3]})', flush=True)
        for d in died[:args.show]:
            print(f'  twin died: {d}', flush=True)
        failed |= bool(tot['differ']) or bool(died)
        with open(manifest_path, 'w') as f:
            json.dump(manifest, f, indent=0)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
