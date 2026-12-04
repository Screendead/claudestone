"""The volunteer kit (docs/research/gpu_full_repertoire.md section 6): batches of units, the selftest, results.

Volunteers clone the repo and run tools/volunteer/worker.py, which builds redsim's compose and probe with cargo.

  python -m scripts.volunteer sweep BATCH --areas LO HI [--door 2x2] [--nodes 60] [--fan 10] [--max-sims 2e6]
      every box of `scripts.compose sweep`, one unit a case (compose --free --plan, one thread), as files
  python -m scripts.volunteer probe BATCH SPEC... --k K --draws D [--first D0] [--budget B] [--shards S]
      refills of library doors on the probe: a unit a (spec, k, draw), a piece a shard (private, as files)
  python -m scripts.volunteer refill BATCH SPEC... --k K --draws D [--nodes N] [--max-sims N]
      refills of library doors on compose --refill --plan: a unit a (spec, k, draw) (private, as files)
  python -m scripts.volunteer publish BATCH
      a sweep batch (cases made from scratch only) into tools/volunteer/batches/BATCH: parameters and one
      compressed file of cases, for volunteers to git pull
  python -m scripts.volunteer selftest-record
      run the selftest on this machine's build and write tools/volunteer/selftest/expected.json (after a raise of
      redsim/SEARCH_REVISION; redsim must be committed)
  python -m scripts.volunteer ingest RESULTS BATCH [--sample 0.01] [--where desktop|local] [--jobs N]
      RESULTS (a results paste, zip or folder) against our copy of BATCH: every unit's hash, a sample of units
      re-run here or on the desktop with our build and compared line for line; every hit re-run on redsim and
      written as a spec whose SimRig-runnable tests are run (probe hits: all on probe --eval, the first
      --max-specs as specs)

A unit is a pure function of (search revision, case files, arguments): no time limits, one thread, so any unit can
be re-run anywhere and must print the same lines (less "seconds"). Batches as files live outside git
(REDSTONE_VOLUNTEER_UNITS, default ~/development/redstone-ai-tools/volunteer/units): units on record doors stay
private and are never published.
"""
import argparse
import functools
import hashlib
import json
import lzma
import os
import random
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REDSIM = REPO / "redsim"
UNITS_HOME = Path(os.environ.get("REDSTONE_VOLUNTEER_UNITS", Path.home() / "development/redstone-ai-tools/volunteer/units"))
FORMAT = 2
LINUX = "x86_64-unknown-linux-musl"

sys.path.insert(0, str(REPO / "tools" / "volunteer"))
import worker  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def redsim_tree() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD:redsim"], cwd=REPO, text=True).strip()


def redsim_dirty() -> bool:
    return worker.checkout()["dirty"]


@functools.cache
def host_bins() -> dict[str, Path]:
    return worker.cargo_build(quiet=True)


@functools.cache
def linux_bins() -> dict[str, Path]:
    """compose and probe for the desktop's containers (static musl; redsim/.cargo links them with rust-lld)."""
    cmd = ["cargo", "build", "--release", "--locked", "--target", LINUX] + [x for b in worker.BINS for x in ("--bin", b)]
    if subprocess.run(cmd, cwd=REDSIM, stdout=subprocess.DEVNULL).returncode:
        raise SystemExit(f"build for {LINUX} failed")
    return {b: REDSIM / "target" / LINUX / "release" / b for b in worker.BINS}


# ---- units ----------------------------------------------------------------------------------------------------

def new_batch(path: str, description: str) -> Path:
    path = resolve(path)
    if (path / "batch.json").exists():
        raise SystemExit(f"{path} already holds a batch")
    (path / "units").mkdir(parents=True, exist_ok=True)
    (path / "cases").mkdir(exist_ok=True)
    (path / "batch.json").write_text(json.dumps({
        "format": FORMAT, "batch": path.name, "made": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "redsim_tree": redsim_tree(), "needs_revision": worker.revision(), "description": description}, indent=1) + "\n")
    return path


def write_unit(batch: Path, unit: str, binary: str, chunks: list[dict], source: dict) -> None:
    cases = {c["case"]: sha256(batch / c["case"]) for c in chunks}
    (batch / "units" / f"{unit}.json").write_text(json.dumps(
        {"unit": unit, "binary": binary, "cases": cases, "chunks": chunks, "source": source}, indent=1) + "\n")


def cmd_sweep(a):
    batch = new_batch(a.batch, f"compose sweep, areas {a.areas[0]}..{a.areas[1]}, door {a.door}, "
                               f"nodes {a.nodes}, fan {a.fan}, max-sims {a.max_sims:g}")
    staging = batch / "cases"
    subprocess.run([sys.executable, "-m", "scripts.compose", "sweep", str(staging), "--areas", *map(str, a.areas),
                    "--door", a.door], cwd=REPO, check=True)
    names = (staging / "cases.txt").read_text().split()
    for f in ("cases.txt", "run.sh"):
        (staging / f).unlink()
    args = ["--free", "--plan", "--threads", "1", "--nodes", str(a.nodes), "--fan", str(a.fan),
            "--max-sims", str(int(a.max_sims)), "--quiet"]
    for n in names:
        write_unit(batch, n, "compose", [{"case": f"cases/{n}.case", "args": args}], {"kind": "box", "case": n})
    print(f"{batch}: {len(names)} units")


def spec_case(batch: Path, spec: str, compose: bool) -> str:
    out = batch / "cases" / f"{spec}.case"
    if not out.exists():
        mod = "scripts.compose" if compose else "scripts.probe"
        subprocess.run([sys.executable, "-m", mod, "case", spec, str(out)], cwd=REPO, check=True)
    return f"cases/{spec}.case"


def cmd_probe(a):
    batch = new_batch(a.batch, f"probe refills of {', '.join(a.specs)}, k {a.k}, draws {a.first}..{a.first + a.draws - 1}, "
                               f"budget {a.budget:g}, {a.shards} shards")
    n = 0
    for spec in a.specs:
        case = spec_case(batch, spec, compose=False)
        for draw in range(a.first, a.first + a.draws):
            chunks = [{"case": case, "args": ["--k", str(a.k), "--first", str(draw), "--draws", "1", "--seed", str(a.seed),
                                              "--budget", str(int(a.budget)), "--threads", "1", "--keep-hits", "1000000000",
                                              "--shard", f"{s}/{a.shards}"]} for s in range(a.shards)]
            write_unit(batch, f"{spec}_k{a.k}_d{draw}", "probe", chunks, {"kind": "spec", "spec": spec})
            n += 1
    print(f"{batch}: {n} units")


def cmd_refill(a):
    batch = new_batch(a.batch, f"compose refills of {', '.join(a.specs)}, k {a.k}, draws {a.first}..{a.first + a.draws - 1}")
    n = 0
    for spec in a.specs:
        case = spec_case(batch, spec, compose=True)
        for draw in range(a.first, a.first + a.draws):
            args = ["--refill", str(a.k), "--draw", str(draw), "--seed", str(a.seed), "--plan", "--threads", "1",
                    "--nodes", str(a.nodes), "--max-sims", str(int(a.max_sims)), "--quiet"]
            write_unit(batch, f"{spec}_k{a.k}_d{draw}", "compose", [{"case": case, "args": args}], {"kind": "spec", "spec": spec})
            n += 1
    print(f"{batch}: {n} units")




def resolve(batch: str) -> Path:
    p = Path(batch)
    return UNITS_HOME / p if not p.is_absolute() and len(p.parts) == 1 else p


def load(batch: str) -> worker.Batch:
    """A published batch (tools/volunteer/batches) or one as files (UNITS_HOME or a path)."""
    if len(Path(batch).parts) == 1 and (worker.BATCHES / batch / "batch.json").exists():
        return worker.load_public(batch)
    return worker.load_folder(resolve(batch))


def cmd_publish(a):
    """A batch as files into the repo, as parameters and one compressed file of cases."""
    src = worker.load_folder(resolve(a.batch))
    dest = worker.BATCHES / src.name
    if dest.exists():
        raise SystemExit(f"{dest} exists: a published batch never changes; make a new one")
    kinds = {u["source"]["kind"] for u in src.units}
    if kinds != {"box"}:
        raise SystemExit(f"{src.name} holds {sorted(kinds)} units: only cases made from scratch (box) go public; "
                         "units on library or record doors stay private")
    shapes = {(u["binary"], json.dumps(u["chunks"][0]["args"]), len(u["chunks"]), len(u["cases"])) for u in src.units}
    if len(shapes) != 1 or next(iter(shapes))[2:] != (1, 1):
        raise SystemExit(f"{src.name}: units differ in binary or arguments, or have several pieces; publish needs one shape")
    binary, args = next(iter(shapes))[:2]
    cases = {}
    for u in src.units:
        (path,) = u["cases"]
        if path != f"cases/{u['unit']}.case":
            raise SystemExit(f"{u['unit']}: case {path} is not named after the unit")
        cases[u["unit"]] = (src.root / path).read_text()
    dest.mkdir(parents=True)
    blob = lzma.compress(json.dumps(cases, sort_keys=True, separators=(",", ":")).encode(), preset=9 | lzma.PRESET_EXTREME)
    (dest / "cases.json.xz").write_bytes(blob)
    info = {"format": FORMAT, "batch": src.name, "made": src.info.get("made"), "description": src.info["description"],
            "needs_revision": worker.revision(), "binary": binary, "args": json.loads(args), "source": {"kind": "box"},
            "cases": "cases.json.xz", "cases_sha256": hashlib.sha256(blob).hexdigest(), "units": len(cases)}
    (dest / "batch.json").write_text(json.dumps(info, indent=1) + "\n")
    with tempfile.TemporaryDirectory() as d:
        pub = worker.load_public(src.name, root=Path(d))
        mine = {u["unit"]: worker.unit_hash(u) for u in src.units}
        if {u["unit"]: worker.unit_hash(u) for u in pub.units} != mine:
            raise SystemExit(f"{dest}: the published units are not the batch's (remove it with trash)")
    print(f"{dest}: {len(cases)} units, {len(blob) / 1e3:.0f} kB of cases, needs search revision {info['needs_revision']}")


def cmd_selftest_record(a):
    """The selftest run on this machine's build: what every volunteer's build must print."""
    if redsim_dirty():
        raise SystemExit("redsim/ has uncommitted changes: record from a committed tree")
    path = worker.KIT / "selftest" / "expected.json"
    rev = worker.revision()
    build = {"revision": rev}
    with tempfile.TemporaryDirectory() as d:
        r = worker.run_batch(worker.load_folder(worker.KIT / "selftest"), host_bins(), build, os.cpu_count() or 4, False,
                             1.0, Path(d), quiet=True)
        if r["failures"]:
            raise SystemExit(f"selftest failed on this machine: {r['failures']}")
        units = {}
        for p in sorted(Path(d).glob("*.json")):
            got = json.loads(p.read_text())
            units[got["unit"]] = {"checksum": got["checksum"], "lines": [l for c in got["chunks"] for l in c["lines"]],
                                  "hits": len(got["hits"])}
    old = json.loads(path.read_text()) if path.exists() else {}
    if old.get("revision") == rev and old.get("units") != units:
        raise SystemExit(f"this build prints other lines than the ones recorded for search revision {rev}: "
                         "raise redsim/SEARCH_REVISION if the change is meant, else find what changed the output")
    path.write_text(json.dumps({"revision": rev, "redsim_tree": redsim_tree(), "units": units}, indent=1) + "\n")
    print("selftest recorded: " + ", ".join(f"{u} {e['checksum']} ({e['hits']} hits)" for u, e in units.items()))


# ---- ingest -----------------------------------------------------------------------------------------------------

def read_results(path: Path) -> tuple[dict[str, dict], list[dict]]:
    """Results by unit and failed pieces, from a paste, a zip or a folder."""
    out, failed = {}, []
    if path.is_dir():
        docs = [json.loads(p.read_text()) for p in path.glob("*.json") if p.name != "selftest-report.json"]
        failed = [json.loads(p.read_text()) for p in (path / "failed").glob("*.json")]
    elif path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            docs = [json.loads(z.read(n)) for n in z.namelist()
                    if n.endswith(".json") and "/" not in n and n != "selftest-report.json"]
            failed = [json.loads(z.read(n)) for n in z.namelist() if n.startswith("failed/") and n.endswith(".json")]
    else:
        data = worker.read_paste(path.read_text())
        docs, failed = data["results"], data["failed"]
    for d in docs:
        out[d["unit"]] = d
    return out, failed


def rerun(batch: worker.Batch, units: list[str], where: str, jobs: int) -> dict[str, dict]:
    """The units, re-run from our copy of the batch with our own build, here or on the desktop."""
    chosen = [u for u in batch.units if u["unit"] in set(units)]
    if where == "local":
        with tempfile.TemporaryDirectory() as d:
            worker.run_batch(batch, host_bins(), {"revision": worker.revision()}, jobs, False, 12.0, Path(d), chosen, quiet=True)
            return read_results(Path(d))[0]
    (REPO / "dist").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=REPO / "dist") as d:
        kit = Path(d)
        shutil.copy(worker.KIT / "worker.py", kit / "worker.py")
        (kit / "bin").mkdir()
        for b, p in linux_bins().items():
            shutil.copy(p, kit / "bin" / b)
        sub = kit / "batch"
        (sub / "units").mkdir(parents=True)
        (sub / "batch.json").write_text(json.dumps({"format": FORMAT, "batch": batch.name}) + "\n")
        for u in chosen:
            (sub / "units" / f"{u['unit']}.json").write_text(json.dumps(u) + "\n")
            for c in u["cases"]:
                (sub / c).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(batch.root / c, sub / c)
        cmd = [sys.executable, "-m", "scripts.remote_run", str(kit), "--jobs", str(jobs), "--", "python3", "worker.py",
               "run", "--units", "batch", "--bins", "bin", "--results", "results", "--processes", str(jobs)]
        r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"the re-run failed:\n{r.stdout[-2000:]}{r.stderr[-2000:]}")
        return read_results(kit / "results")[0]


@functools.cache
def probe_alphabet(probe: Path, case: Path) -> list[str]:
    return subprocess.check_output([str(probe), str(case), "--alphabet"], text=True).split("\n")


def prove_hit(root: Path, unit: dict, hit: dict, n: int, out: Path, as_spec: bool = True) -> str:
    """The hit as a spec, every test SimRig can run run on it. Returns one line for the report."""
    if not (REDSIM / "py" / "redsim.so").exists():
        raise SystemExit("SimRig needs redsim/py/redsim.so: build it as redsim/README.md says (cargo build --features python)")
    sys.path.insert(0, str(REDSIM / "py"))
    import simrig
    from redstone import fileformat
    from redstone import spec as spec_module
    from scripts.fill import plot_of
    src = unit["source"]
    name = f"vol_{unit['unit'].replace('.', '_').replace('-', '_')}_{n}".lower()
    door_dir = out / "door"
    door_dir.mkdir(parents=True, exist_ok=True)
    path = door_dir / f"{name}.redstone.yaml"
    if "eval" in hit:
        if src["kind"] == "box":
            cmd = ["scripts.compose", "spec", str(root / hit["case"]), hit["eval"], name]
        else:
            cmd = ["scripts.compose", "apply", src["spec"], hit["eval"], name]
    else:
        probe = host_bins()["probe"]
        alphabet = probe_alphabet(probe, root / hit["case"])
        answer = ";".join(f"{x},{y},{z}={alphabet[s]}" for (x, y, z), s in zip(hit["slots"], hit["states"]))
        works = subprocess.check_output([str(probe), str(root / hit["case"]), "--eval", answer],
                                        text=True).strip()
        if works != "works":
            return f"{name}: probe --eval says '{works}'"
        if not as_spec:
            return f"{unit['unit']} draw {hit['draw']} {answer}: probe --eval works"
        cmd = ["scripts.compose", "apply", src["spec"], answer, name]
    path.write_text(subprocess.check_output([sys.executable, "-m", *cmd], cwd=REPO, text=True))
    spec = fileformat.load(path)
    plot = plot_of(path)
    verdicts = []
    for t in spec.tests:
        try:
            spec_module._run(simrig.SimRig(plot.origin, plot.size, plot.name), spec, t, False, write_trace=False)
            verdicts.append(f"{t['name']} passes")
        except simrig.Unsupported:
            verdicts.append(f"{t['name']} not on SimRig")
        except AssertionError as e:
            verdicts.append(f"{t['name']} FAILS ({str(e).splitlines()[0][:80]})")
        except Exception as e:  # noqa: BLE001  a spec SimRig cannot set up is reported, not fatal to the ingest
            verdicts.append(f"{t['name']} NOT RUN ({type(e).__name__}: {str(e)[:160]})")
    return f"{path}: {'; '.join(verdicts)}"




def cmd_ingest(a):
    results_path = Path(a.results)
    batch = load(a.batch)
    results, failed = read_results(results_path)
    units = {u["unit"]: u for u in batch.units}
    problems = []
    for u, r in results.items():
        if u not in units:
            problems.append(f"{u}: not a unit of {batch.name}")
        elif r["unit_sha256"] != worker.unit_hash(units[u]):
            problems.append(f"{u}: ran a different unit than ours")
    machines = {}
    for r in results.values():
        machines.setdefault(r["machine"], []).append(r["unit"])
    print(f"{batch.name}: {len(results)} of {len(units)} units returned from {len(machines)} machine(s); "
          f"{len(failed)} pieces failed")
    # Volunteers build their own binaries, so binary hashes differ by design; the redsim they built is what counts.
    builds = {}
    for r in results.values():
        rs = r.get("redsim") or {}
        key = (rs.get("commit"), rs.get("tree"), rs.get("revision"), rs.get("dirty"), r["platform"], rs.get("rustc"))
        builds[key] = builds.get(key, 0) + 1
    for (commit, tree, rev, dirty, plat, rustc), n in sorted(builds.items(), key=str):
        print(f"  {n} unit(s) from redsim {str(commit)[:12]} (tree {str(tree)[:12]}, revision {rev}{', DIRTY' if dirty else ''}) "
              f"on {plat}, {rustc}")
        if dirty:
            problems.append(f"{n} unit(s) came from a build with local changes to redsim; hold them")
        if rev is not None and rev < batch.needs:
            problems.append(f"{n} unit(s) came from search revision {rev}; the batch needs {batch.needs}")
    for f in failed:
        print(f"  failed: {f['unit']} piece {f['chunk']}: {f['error'][:200]}")
    cpu = sum(r.get("cpu_seconds", 0) for r in results.values())
    print(f"  {cpu / 3600:.1f} CPU hours reported")

    # Every machine gets its own sample, so one bad machine cannot hide behind others.
    rng = random.Random(a.seed)
    sample = []
    for m, us in sorted(machines.items()):
        us = sorted(x for x in us if x in units)
        sample += rng.sample(us, max(1, round(len(us) * a.sample))) if us else []
    if sample and a.sample > 0:
        tree, rev = redsim_tree(), worker.revision()
        theirs = {u: results[u].get("redsim") or {} for u in sample}
        if {r.get("revision") for r in theirs.values()} != {rev} or redsim_dirty():
            commits = sorted({str(r.get("commit"))[:12] for r in theirs.values()})
            problems.append(f"the sample was not re-run: this checkout's search revision ({rev}, committed) is not the one "
                            f"they built; re-run from a checkout of {', '.join(commits)}")
        else:
            print(f"  re-running {len(sample)} unit(s) {'on the desktop' if a.where == 'desktop' else 'here'}")
            ours = rerun(batch, sample, a.where, a.jobs)
            for u in sample:
                mine, theirs_r = ours.get(u), results[u]
                if mine is None:
                    problems.append(f"{u}: our re-run did not finish")
                    continue
                lines = lambda r: [l for c in r["chunks"] for l in c["lines"]]
                if mine["checksum"] != theirs_r["checksum"] or lines(mine) != lines(theirs_r):
                    other = theirs[u].get("tree") != tree
                    problems.append(f"{u}: DIFFERS from our re-run (checksum {theirs_r['checksum']} against ours {mine['checksum']}); "
                                    f"hold every result of machine {theirs_r['machine']}" +
                                    (f" until a re-run from their commit {str(theirs[u].get('commit'))[:12]} says whether "
                                     "their machine or a missed raise of SEARCH_REVISION is at fault" if other else ""))
                else:
                    print(f"    {u}: same ({mine['checksum']})")

    hits = [(u, h) for u, r in sorted(results.items()) if u in units for h in r["hits"]]
    print(f"  {len(hits)} hit(s)")
    out = UNITS_HOME / batch.name / "ingest"
    specs = 0
    for n, (u, h) in enumerate(hits):
        # A probe draw can have hundreds of hits (equivalent refills); each is run on redsim, the first few also as specs.
        as_spec = "eval" in h or specs < a.max_specs
        specs += as_spec
        print("    " + prove_hit(batch.root, units[u], h, n, out, as_spec))
    for p in problems:
        print("  PROBLEM: " + p)
    return 1 if problems else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m scripts.volunteer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sweep")
    s.add_argument("batch")
    s.add_argument("--areas", type=int, nargs=2, required=True)
    s.add_argument("--door", default="2x2")
    s.add_argument("--nodes", type=int, default=60)
    s.add_argument("--fan", type=int, default=10)
    s.add_argument("--max-sims", type=float, default=2e6)
    for name in ("probe", "refill"):
        p = sub.add_parser(name)
        p.add_argument("batch")
        p.add_argument("specs", nargs="+")
        p.add_argument("--k", type=int, required=True)
        p.add_argument("--draws", type=int, required=True)
        p.add_argument("--first", type=int, default=0)
        p.add_argument("--seed", type=int, default=1)
        if name == "probe":
            p.add_argument("--budget", type=float, default=1e7)
            p.add_argument("--shards", type=int, default=8)
        else:
            p.add_argument("--nodes", type=int, default=60)
            p.add_argument("--max-sims", type=float, default=2e6)
    sub.add_parser("publish").add_argument("batch")
    sub.add_parser("selftest-record")
    i = sub.add_parser("ingest")
    i.add_argument("results")
    i.add_argument("batch")
    i.add_argument("--sample", type=float, default=0.01)
    i.add_argument("--seed", type=int, default=0)
    i.add_argument("--where", choices=["desktop", "local"], default="desktop")
    i.add_argument("--jobs", type=int, default=6)
    i.add_argument("--max-specs", type=int, default=10, help="probe hits written as specs and run on SimRig; the rest on probe --eval only")
    a = ap.parse_args(argv)
    return {"sweep": cmd_sweep, "probe": cmd_probe, "refill": cmd_refill, "publish": cmd_publish,
            "selftest-record": cmd_selftest_record, "ingest": cmd_ingest}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
