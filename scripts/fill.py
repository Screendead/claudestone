"""Fill a sketch's holes: every assignment of the holes' alphabets that passes the spec's tests.

    python -m scripts.fill <spec> [--max N] [--minimise blocks|volume] [--budget B] [--jobs N]
                           [--near N] [--grow-all] [--write [PATH]] [--engine auto|python|screen]
                           [--remote|--local]
    python -m scripts.fill <spec> --score     how far a concrete spec gets through the screen

<spec> is a path or a spec name (library/, $REDSTONE_SPEC_PATH, then sketches/). Its `holes:`
section names the unknown cells and what may go in them (redstone/holes.py; the format is in
redstone/fileformat.py). Fills are tried cheapest first. Each is built and tested as
redstone.spec.run would on a server, but on SimRig (redsim) at the spec's plot's origin; a
test SimRig cannot run (door_cycle, levers, entities) is left out and named. With
--engine screen (auto picks it for spaces past SCREEN_FROM), the Rust screen
(redsim/src/bin/fill.rs) first runs every fill on the same simulator against the tests'
necessary conditions (each truth-table row's settled outputs, expect/level/wave steps, a
door's doorway open and shut), early exit at the first one that fails; only the fills it passes
are run through spec.run. A large space goes to the desktop (remote_run) when it is reachable.

Prints the best `--max` fills as glyph layers, which states of each unknown appear in a
passing fill, and how the others failed (the test and row they failed first). A search that
ran every fill and found none says the holes are proved empty for those alphabets; one cut
short by --budget says how many it tried. --write puts the best fill in a concrete spec
(the sketch's own palette and tests) for scripts.try to prove on a satellite.

A hole with `grow: N` and a `region` may also add up to N blocks in the region's air cells:
fills with no added cell are tried first, then one, and so on; the first count that gives a
passing fill ends the search (--grow-all goes on). When nothing passes, the --near fills (3
by default) that held the most of the screen's checks are printed with their score (checks
held of all, every test run to its end) and the check each failed first; --score prints the
same score for a concrete spec, and fill_screen.score gives it to other tools.
"""

import argparse
import collections
import contextlib
import io
import multiprocessing
import os
import sys
import time
from pathlib import Path

import yaml

from redstone import fileformat, holes, library
from redstone import spec as spec_module
from redstone.build import namespaced
from redstone.plots import MAIN, plot_for

REPO = Path(__file__).resolve().parent.parent
SKETCHES = REPO / "sketches"
# Past this many fills, auto runs the Rust screen before spec.run.
SCREEN_FROM = 20_000


def find(name: str) -> Path:
    p = Path(name)
    if p.exists():
        return p
    try:
        return library.path_of(name)
    except LookupError:
        found = sorted(SKETCHES.rglob(name + library.SUFFIX))
        if len(found) == 1:
            return found[0]
        raise SystemExit(f"{name}: no such spec in library/, $REDSTONE_SPEC_PATH or sketches/")


def plot_of(path: Path):
    return plot_for(path) or MAIN


# ---- the exact check: spec.run on SimRig, one fill per call --------------------------

_W = {}


def _init(path: str):
    sys.path.insert(0, str(REPO / "redsim" / "py"))
    import simrig
    spec = fileformat.load(path)
    plot = plot_of(Path(path))
    _W.update(spec=spec, vars=holes.variables(spec), plot=plot, simrig=simrig)
    try:
        os.nice(10)
    except OSError:
        pass


def _tests_simulated(spec, vs, plot, simrig) -> tuple[list[dict], dict[str, str]]:
    """The tests SimRig can run, and why each other one can't (it refuses any fill)."""
    probe = holes.fill(spec, vs, (0,) * len(vs))
    ok, skipped = [], {}
    for t in spec.tests:
        try:
            spec_module._run(simrig.SimRig(plot.origin, plot.size, plot.name), probe, t, False, write_trace=False)
            ok.append(t)
        except simrig.Unsupported as e:
            skipped[t["name"]] = str(e)
        except BaseException as e:  # noqa: BLE001  a failing or refused fill still counts the test in
            if isinstance(e, KeyboardInterrupt):
                raise
            ok.append(t)
    return ok, skipped


def evaluate(choice, tests) -> tuple[str, str | None]:
    """('pass', None), ('fail', where it first failed) or ('refused', why)."""
    spec, vs, plot, simrig = _W["spec"], _W["vars"], _W["plot"], _W["simrig"]
    filled = holes.fill(spec, vs, choice)
    for t in tests:
        try:
            spec_module._run(simrig.SimRig(plot.origin, plot.size, plot.name), filled, t, False, write_trace=False)
        except AssertionError as e:
            return "fail", f"{t['name']}: {str(e).split(' (and ')[0]}"
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # noqa: BLE001  redsim panics arrive as PanicException
            return "refused", f"{t['name']}: {type(e).__name__}: {e}"
    return "pass", None


def _batch(args):
    choices, tests = args
    return [(c, *evaluate(c, tests)) for c in choices]


# ---- output -----------------------------------------------------------------------------

def _layers(raw: dict, at: dict, air: str) -> dict:
    """The raw layers with the cells in `at` set to their glyphs, the grid widened (with air)
    to take any that lie outside it."""
    grids = {int(y): [list(r) for r in g.rstrip("\n").split("\n")] for y, g in raw["layers"].items()}
    rows = max([len(g) for g in grids.values()] + [c[2] + 1 for c in at])
    cols = max([len(r) for g in grids.values() for r in g] + [c[0] + 1 for c in at])
    for y in {c[1] for c in at} - set(grids):
        grids[y] = []
    out = {}
    for y in sorted(grids):
        g = grids[y] + [[] for _ in range(rows - len(grids[y]))]
        g = [r + [air] * (cols - len(r)) for r in g]
        for (x, cy, z), ch in at.items():
            if cy == y:
                g[z][x] = ch
        out[y] = ["".join(r) for r in g]
    return out


def _air_glyph(palette: dict) -> str | None:
    return next((k for k, v in palette.items() if isinstance(v, str) and namespaced(v) == "minecraft:air"), None)


def render(path: Path, spec, vs, choice) -> list[str]:
    """The sketch's layers with each hole's glyph replaced by its fill's, and a key to those
    (grown cells left air are not listed)."""
    raw = yaml.safe_load(path.read_text())
    palette = {str(k): v for k, v in raw["palette"].items()}
    glyph_of = {namespaced(v): k for k, v in palette.items() if isinstance(v, str)}
    used = set(palette)
    spare = iter(c for c in "ABCDEFGHIJKMNOPQSTUVWXYZbcdefghijklmpqrstwxyz0123456789αβγδεζηθλμξπρστφψω"
                 if c not in used and c not in fileformat.GLYPHS.values())
    at, key = {}, []
    for v, i in zip(vs, choice):
        if v.limit is not None and not i:
            continue
        s = namespaced(v.states[i])
        if s not in glyph_of:
            g = fileformat.GLYPHS.get(s)
            glyph_of[s] = g if g and g not in used else next(spare)
            used.add(glyph_of[s])
        for c in v.cells:
            at[c] = glyph_of[s]
        key.append(f"{v.label}{' (added)' if v.limit is not None else ''} = {glyph_of[s]} {holes.short(v.states[i])}")
    blocks = [[f"y={y}"] + rows for y, rows in _layers(raw, at, _air_glyph(palette) or ".").items()]
    width = [max(map(len, b)) for b in blocks]
    lines = ["  " + "   ".join(b[r].ljust(w) if r < len(b) else " " * w for b, w in zip(blocks, width))
             for r in range(max(map(len, blocks)))]
    return lines + ["  " + k for k in key]


def write(path: Path, out: Path, name: str, spec, vs, choice) -> None:
    """The sketch as a concrete spec: its palette, layers and tests, the holes filled."""
    raw = yaml.safe_load(path.read_text())
    palette = {str(k): v for k, v in raw["palette"].items()}
    glyph_of = {namespaced(v): k for k, v in palette.items() if isinstance(v, str)}
    hole_glyph = {k: v["hole"] for k, v in palette.items() if isinstance(v, dict) and "hole" in v}
    spare = iter(c for c in "ABCDEFGHIJKMNOPQSTUVWXYZbcdefghijklmpqrstwxyz0123456789αβγδεζηθλμξπρστφψω"
                 if c not in palette and c not in fileformat.GLYPHS.values())
    at = {}
    for v, i in zip(vs, choice):
        s = namespaced(v.states[i])
        if s not in glyph_of:
            g = fileformat.GLYPHS.get(s)
            glyph_of[s] = g if g and g not in palette else next(spare)
            palette[glyph_of[s]] = holes.short(s)
        for c in v.cells:
            at[c] = glyph_of[s]
    for g in hole_glyph:
        del palette[g]
    air = _air_glyph(palette)
    if air is None:
        air = "." if "." not in palette else next(spare)
        palette[air] = "air"
    layers = {y: "\n".join(rows) + "\n" for y, rows in _layers(raw, at, air).items()}
    doc = {}
    for k, v in raw.items():
        if k == "holes":
            continue
        doc[k] = {"name": name, "palette": palette, "layers": layers}.get(k, v)
    out.write_text(yaml.dump(doc, Dumper=fileformat._Dumper, sort_keys=False, allow_unicode=True, width=1000))
    back = fileformat.load(out)
    want = holes.fill(spec, vs, choice).build.blocks
    if back.build.blocks != want or back.hole_cells:
        raise SystemExit(f"{out}: the written spec does not load back as the fill")


# ---- the search -------------------------------------------------------------------------

def jobs_default() -> int:
    """Half the CPUs: the laptop is in use while this runs (and its workers run niced)."""
    return max(1, (os.cpu_count() or 2) // 2)


def search_python(path: Path, spec, vs, tests, budget: int | None, jobs: int, choices=None):
    """Run spec.run on each fill (cheapest first, or the given choices). Returns
    (passing choices, failure counts, refused counts, tried)."""
    order = choices if choices is not None else holes.cheapest_first(vs)
    passed, fails, refused, tried = [], collections.Counter(), collections.Counter(), 0
    chunk = 64

    def batches():
        nonlocal tried
        buf = []
        for c in order:
            if budget is not None and tried >= budget:
                break
            buf.append(c)
            tried += 1
            if len(buf) == chunk:
                yield (buf, tests)
                buf = []
        if buf:
            yield (buf, tests)

    def take(results):
        for c, verdict, why in results:
            if verdict == "pass":
                passed.append(c)
            elif verdict == "fail":
                fails[why] += 1
            else:
                refused[why] += 1

    if jobs <= 1:
        _init(str(path))
        for b in batches():
            take(_batch(b))
    else:
        ctx = multiprocessing.get_context("spawn")
        with ctx.Pool(jobs, initializer=_init, initargs=(str(path),)) as pool:
            for r in pool.imap(_batch, batches()):
                take(r)
    return passed, fails, refused, tried


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scripts.fill", description=__doc__.split("\n\n")[0])
    ap.add_argument("spec")
    ap.add_argument("--max", type=int, default=3, help="fills to print (default 3)")
    ap.add_argument("--minimise", choices=("blocks", "volume"), default="blocks")
    ap.add_argument("--budget", type=float, help="try at most this many fills (cheapest first)")
    ap.add_argument("--jobs", type=int, help="local processes (default: by the load level)")
    ap.add_argument("--engine", choices=("auto", "python", "screen"), default="auto")
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--remote", action="store_true", help="screen on the desktop (remote_run)")
    where.add_argument("--local", action="store_true", help="never use the desktop")
    ap.add_argument("--near", type=int, metavar="N",
                    help="print the N fills that held the most checks before failing (default 3, when none passes)")
    ap.add_argument("--grow-all", action="store_true",
                    help="with growing holes, go on past the first number of added cells that passes")
    ap.add_argument("--score", action="store_true",
                    help="print how far this concrete spec gets through the screen's checks")
    ap.add_argument("--write", nargs="?", const="", metavar="PATH",
                    help="write the best fill as a concrete spec (default: <name>_filled beside the sketch)")
    a = ap.parse_args(argv)

    path = find(a.spec)
    spec = fileformat.load(path)
    sys.path.insert(0, str(REPO / "redsim" / "py"))
    import simrig
    from scripts import fill_screen
    plot = plot_of(path)
    if a.score:
        if spec.holes:
            raise SystemExit(f"{spec.name} has holes: --score takes a concrete spec (fill it with --write first)")
        sc = fill_screen.score(spec, [], plot, [()])[0]
        print(f"{spec.name}: {sc}")
        return 0 if sc.value == 1 else 1
    if not spec.holes:
        raise SystemExit(f"{spec.name}: no holes: section, nothing to fill")
    vs = holes.variables(spec)
    n = holes.space(vs)
    budget = int(a.budget) if a.budget else None
    groups = holes.grow_groups(vs)
    fixed = [v for v in vs if v.limit is None]
    sizes = " x ".join(str(len(v.states)) for v in fixed)
    sizes = " x ".join(([sizes] if sizes else []) + [f"up to {lim} of {len(idx)} region cells, {len(vs[idx[0]].states) - 1} states each"
                                                    for lim, idx in groups.values()])
    print(f"{spec.name}: {len(fixed)} unknown{'' if len(fixed) == 1 else 's'}"
          + "".join(f" + {len(idx)} region cells for {vs[idx[0]].hole}" for _, idx in groups.values())
          + f", {n:,} fills ({sizes}), simulated at the {plot.name} plot's origin")
    for v in fixed:
        dropped = f"; not simulated, left out: {', '.join(v.dropped)}" if v.dropped else ""
        print(f"  {v.label}: {len(v.states)} states{dropped}")
    for lim, idx in groups.values():
        v = vs[idx[0]]
        cells = " ".join("({},{},{})".format(*vs[j].cells[0]) for j in idx)
        print(f"  {v.hole} grows up to {lim}: {', '.join(holes.short(x) for x in v.states[1:])} into {cells}")

    tests, skipped = _tests_simulated(spec, vs, plot, simrig)
    for name, why in skipped.items():
        print(f"  test {name}: not run (SimRig: {why}); prove it with scripts.try")
    engine = a.engine
    if engine == "auto":
        engine = "screen" if n > SCREEN_FROM or (skipped and not tests) else "python"
    if not tests and engine == "python":
        raise SystemExit("no test SimRig can run: use --engine screen, or scripts.try")

    started = time.monotonic()
    jobs = a.jobs or jobs_default()
    screened = None
    if engine == "screen":
        screened = fill_screen.run(path, spec, vs, plot, budget=budget, remote=a.remote, local=a.local, jobs=jobs,
                                   grow_all=a.grow_all)
        choices = screened.hits
        tried = screened.evaluated
        if tests:
            passed, fails, refused, _ = search_python(path, spec, vs, tests, None, jobs, choices)
        else:
            passed, fails, refused = list(choices), collections.Counter(), collections.Counter()
        fails.update(screened.fails)
        refused.update(screened.refused)
    else:
        passed, fails, refused, tried = search_python(path, spec, vs, tests, budget, jobs)
    near = a.near if a.near is not None else (0 if passed else 3)
    nearest = []
    if near:
        if screened is None:
            # Small spaces run spec.run only; the screen gives the near misses and their scores.
            try:
                quiet = io.StringIO()
                with contextlib.redirect_stdout(quiet):
                    nearest = fill_screen.run(path, spec, vs, plot, budget=budget, remote=False, local=True,
                                              jobs=jobs, grow_all=a.grow_all).near
            except SystemExit:
                nearest = []
        else:
            nearest = screened.near
        # Rescore with every test run to its end: the screen's own count stops at the first failure.
        if nearest:
            nearest = nearest[:near]
            full = fill_screen.score(spec, vs, plot, [c for _, c in nearest])
            nearest = sorted(((sc, c) for sc, (_, c) in zip(full, nearest)), key=lambda e: -e[0].value)
    took = time.monotonic() - started
    complete = tried == n

    how = ("redsim screen" + (", then spec.run on SimRig" if tests else "") if screened else "spec.run on SimRig")
    how += f" on the desktop" if screened and screened.where == "desktop" else f", {jobs} process{'es' if jobs > 1 else ''}"
    print(f"\ntried {tried:,} of {n:,} fills in {took:.1f} s ({how}): {len(passed):,} pass"
          + (" every simulated test" if tests else " the screen")
          + (f", {sum(refused.values()):,} refused by the simulator" if refused else ""))
    if screened and not tests:
        print("  screened only: no test here runs on SimRig, so these fills are unproved; run scripts.try")
    if groups:
        if screened:
            per = screened.levels
        else:
            per = {}
            for c in holes.cheapest_first(vs) if budget is None else []:
                k = holes.added(vs, c)
                per[k] = (per.get(k, (0, 0))[0] + 1, 0)
            for c in passed:
                k = holes.added(vs, c)
                per[k] = (per[k][0], per[k][1] + 1)
        for k, (w, h) in per.items():
            print(f"  {k} added cell{'' if k == 1 else 's'}: {w:,} fills, {h:,} pass")
        top = sum(min(lim, len(idx)) for lim, idx in groups.values())
        if per and max(per) < top and not complete:
            print(f"  stopped after {max(per)} added: " + ("--grow-all searches on" if passed else "--budget"))

    if a.minimise == "volume":
        rank = sorted(passed, key=lambda c: (holes.volume(spec, vs, c), holes.block_cost(vs, c), c))
    else:
        rank = sorted(passed, key=lambda c: (holes.block_cost(vs, c), holes.volume(spec, vs, c), c))
    for k, c in enumerate(rank[:a.max], 1):
        grown = f"  added {holes.added(vs, c)}" if groups else ""
        print(f"\n#{k}  blocks {holes.block_cost(vs, c):g}  volume {holes.volume(spec, vs, c)}{grown}")
        print("\n".join(render(path, spec, vs, c)))

    if screened and not screened.all_hits:
        print(f"  the screen kept only the first {len(screened.hits):,} fills that passed it: "
              "the statistics below cover those")
        complete = False
    proves = not (screened and screened.door)
    if not passed:
        if complete and not refused and proves:
            print("\nno fill: proved empty (every fill of these alphabets fails a test)")
        elif complete and not refused:
            print("\nno fill passes the door screen; it is looser than door_cycle's own reading "
                  "(fixed waits, loose timing), so this is not a proof")
        elif complete:
            print(f"\nno fill among the {tried - sum(refused.values()):,} the simulator ran; "
                  f"{sum(refused.values()):,} were refused, so it is not proved empty")
        else:
            print(f"\nno fill: searched {tried:,} of {n:,} (budget), found none; not proved empty")
    else:
        print(f"\nper unknown, states in passing fills ({'every' if complete else 'the'} {len(passed):,}"
              f"{'' if complete else ' found so far'}):")
        never = 0
        for j, v in enumerate(vs):
            seen = collections.Counter(c[j] for c in passed)
            if v.limit is not None and set(seen) == {0}:
                never += 1
                continue
            print(f"  {v.label}: " + ", ".join(f"{holes.short(v.states[i])} {m}" for i, m in seen.most_common()))
        if never:
            print(f"  ({never} region cell{'' if never == 1 else 's'} never added in a passing fill)")
    if fails:
        print(f"\nfirst failures of the other {sum(fails.values()):,}:")
        for why, m in fails.most_common(8):
            print(f"  {m:8,}  {why}")
        if len(fails) > 8:
            print(f"  {sum(m for _, m in fails.most_common()[8:]):8,}  ({len(fails) - 8} other reasons)")
    if nearest:
        print(f"\nnear misses (the fills that held the most checks; --near N for more, --near 0 for none):")
        for sc, c in nearest:
            print(f"\n{sc}")
            print("\n".join(render(path, spec, vs, c)))
    if refused:
        print("refused:")
        for why, m in refused.most_common(3):
            print(f"  {m:8,}  {why[:160]}")

    if a.write is not None and rank:
        name = spec.name + "_filled"
        out = Path(a.write) if a.write else path.with_name(name + library.SUFFIX)
        name = out.name.removesuffix(library.SUFFIX)
        write(path, out, name, spec, vs, rank[0])
        inside = library.LIBRARY in out.resolve().parents
        hint = "" if inside else f"REDSTONE_SPEC_PATH={out.resolve().parent.parent} "
        print(f"\nwrote {out}: prove it with  {hint}python -m scripts.try {name}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
