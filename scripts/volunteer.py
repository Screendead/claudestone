"""The volunteer kit (docs/research/gpu_full_repertoire.md section 6): build it, make batches of units, read results.

  python -m scripts.volunteer kit [--out dist] [--host]
      dist/claudestone-volunteer-<rev>.zip: tools/volunteer/worker.py and README, Windows builds of redsim's
      compose and probe, and a selftest whose expected outputs come from this machine's build (--host also
      ships this machine's binaries, to try the kit here)
  python -m scripts.volunteer sweep BATCH --areas LO HI [--door 2x2] [--nodes 60] [--fan 10] [--max-sims 2e6]
      every box of `scripts.compose sweep`, one unit a case (compose --free --plan, one thread)
  python -m scripts.volunteer probe BATCH SPEC... --k K --draws D [--first D0] [--budget B] [--shards S]
      refills of library doors on the probe: a unit a (spec, k, draw), a piece a shard
  python -m scripts.volunteer refill BATCH SPEC... --k K --draws D [--nodes N] [--max-sims N]
      refills of library doors on compose --refill --plan: a unit a (spec, k, draw)
  python -m scripts.volunteer split BATCH [--parts 2 | --sample N [--seed S]]
      sub-batches to send, each a folder and a zip beside BATCH (ingest reads their results against BATCH)
  python -m scripts.volunteer ingest RESULTS BATCH [--sample 0.01] [--where desktop|local] [--jobs N]
      RESULTS (a results zip or folder) against our copy of BATCH: every file's unit and binary, a sample of
      units re-run here or on the desktop and compared line for line; every hit re-run on redsim and written as a
      spec whose SimRig-runnable tests are run (probe hits: all on probe --eval, the first --max-specs as specs)

A unit is a pure function of (binary, case files, arguments): no time limits, one thread, so any unit can be
re-run anywhere and must print the same lines (less "seconds"). Batches live outside git
(REDSTONE_VOLUNTEER_UNITS, default ~/development/redstone-ai-tools/volunteer/units): units on record doors stay
private.
"""
import argparse
import functools
import hashlib
import json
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
KIT_SRC = REPO / "tools" / "volunteer"
REDSIM = REPO / "redsim"
UNITS_HOME = Path(os.environ.get("REDSTONE_VOLUNTEER_UNITS", Path.home() / "development/redstone-ai-tools/volunteer/units"))
FORMAT = 1
BINS = ("compose", "probe")
TARGETS = {
    "windows-x86_64": ("x86_64-pc-windows-gnu", ".exe"),
    "linux-x86_64": ("x86_64-unknown-linux-musl", ""),
}
# Windows gives the main thread 1 MB of stack, macOS and Linux 8 MB; a deep run that fits here must fit there.
WINDOWS_FLAGS = "-C link-arg=-Wl,--stack,8388608"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def host_key() -> str:
    sys.path.insert(0, str(KIT_SRC))
    import worker
    return worker.platform_key()


def redsim_tree() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD:redsim"], cwd=REPO, text=True).strip()


def redsim_dirty() -> bool:
    return bool(subprocess.check_output(["git", "status", "--porcelain", "--", "redsim/src", "redsim/Cargo.toml"],
                                        cwd=REPO, text=True).strip())


@functools.cache
def build(platform: str) -> dict[str, Path]:
    """compose and probe for one platform, paths of this checkout taken out of the binaries."""
    remap = f"--remap-path-prefix={REDSIM}=redsim --remap-path-prefix={Path.home()}=~"
    env = dict(os.environ)
    if platform == host_key():
        env["RUSTFLAGS"] = remap
        cmd = ["cargo", "build", "--release", "--target-dir", "target/kit-host"]
        out = REDSIM / "target/kit-host/release"
        ext = ".exe" if platform.startswith("windows") else ""
    else:
        triple, ext = TARGETS[platform]
        var = "CARGO_TARGET_" + triple.upper().replace("-", "_") + "_RUSTFLAGS"
        env[var] = remap + (" " + WINDOWS_FLAGS if platform.startswith("windows") else "")
        if platform.startswith("windows"):
            env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env['PATH']}"
            cmd = ["cargo", "zigbuild", "--release", "--target", triple]
        else:
            cmd = ["cargo", "build", "--release", "--target", triple]
        out = REDSIM / "target" / triple / "release"
    for b in BINS:
        cmd += ["--bin", b]
    if subprocess.run(cmd, cwd=REDSIM, env=env).returncode:
        raise SystemExit(f"build for {platform} failed" + (" (pip install -e '.[kit]' for cargo-zigbuild)" if "zigbuild" in cmd else ""))
    return {b + ext: out / (b + ext) for b in BINS}


def stage(dest: Path, platforms: list[str]) -> dict:
    """A kit folder: worker, README, binaries, kit.json. Returns kit.json."""
    (dest / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copy(KIT_SRC / "worker.py", dest / "worker.py")
    shutil.copy(KIT_SRC / "README.md", dest / "README.md")
    kit = {"kit": f"redsim-{redsim_tree()[:12]}", "redsim_tree": redsim_tree(), "binaries": {}}
    for platform in platforms:
        d = dest / "bin" / platform
        d.mkdir(parents=True, exist_ok=True)
        kit["binaries"][platform] = {}
        for name, path in build(platform).items():
            shutil.copy(path, d / name)
            kit["binaries"][platform][name] = sha256(d / name)
    (dest / "kit.json").write_text(json.dumps(kit, indent=1) + "\n")
    return kit


# ---- units ----------------------------------------------------------------------------------------------------

def new_batch(path: str, description: str) -> Path:
    path = resolve(path)
    if (path / "batch.json").exists():
        raise SystemExit(f"{path} already holds a batch")
    (path / "units").mkdir(parents=True, exist_ok=True)
    (path / "cases").mkdir(exist_ok=True)
    (path / "batch.json").write_text(json.dumps({
        "format": FORMAT, "batch": path.name, "made": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "redsim_tree": redsim_tree(), "description": description}, indent=1) + "\n")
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


def cmd_split(a):
    """Sub-batches to send: N parts that share the work out, or one random sample. Each is a folder and a zip."""
    batch = resolve(a.batch)
    info = json.loads((batch / "batch.json").read_text())
    names = sorted(p.stem for p in (batch / "units").glob("*.json"))
    if a.sample:
        groups = {f"{batch.name}-sample{a.sample}": sorted(random.Random(a.seed).sample(names, a.sample))}
    else:
        groups = {f"{batch.name}-{chr(97 + i)}": names[i::a.parts] for i in range(a.parts)}
    for name, units in groups.items():
        sub = batch.parent / name
        if sub.exists():
            raise SystemExit(f"{sub} exists")
        (sub / "units").mkdir(parents=True)
        (sub / "batch.json").write_text(json.dumps(info | {"batch": name, "part_of": info["batch"]}, indent=1) + "\n")
        for u in units:
            shutil.copy(batch / "units" / f"{u}.json", sub / "units" / f"{u}.json")
            for c in json.loads((batch / "units" / f"{u}.json").read_text())["cases"]:
                (sub / c).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(batch / c, sub / c)
        with zipfile.ZipFile(sub.with_suffix(".zip"), "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(sub.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(batch.parent).as_posix())
        print(f"{sub.with_suffix('.zip')}: {len(units)} units ({sub.with_suffix('.zip').stat().st_size / 1e6:.1f} MB)")


# ---- the kit ----------------------------------------------------------------------------------------------------

def selftest_batch(dest: Path) -> None:
    """Known searches, fast, that cover both binaries, a found door, a cap and shards."""
    b = dest / "selftest"
    (b / "units").mkdir(parents=True)
    (b / "cases").mkdir()
    (b / "batch.json").write_text(json.dumps({"format": FORMAT, "batch": "selftest", "description": "known searches"}) + "\n")
    subprocess.run([sys.executable, "-m", "scripts.compose", "box", "8", "3", "--door", "4,0,2,2", "--reader", "0,2",
                    str(b / "cases/box8x3.case")], cwd=REPO, check=True, stdout=subprocess.DEVNULL)
    subprocess.run([sys.executable, "-m", "scripts.probe", "case", "door_3x3_plane", str(b / "cases/door_3x3_plane.case")],
                   cwd=REPO, check=True, stdout=subprocess.DEVNULL)
    plan = ["--free", "--plan", "--threads", "1", "--quiet"]
    write_unit(b, "box8x3_found", "compose", [{"case": "cases/box8x3.case", "args": plan + ["--nodes", "25"]}], {"kind": "box"})
    write_unit(b, "box8x3_capped", "compose", [{"case": "cases/box8x3.case", "args": plan + ["--nodes", "25", "--max-sims", "30000"]}],
               {"kind": "box"})
    probe = ["--k", "2", "--draws", "2", "--threads", "1", "--keep-hits", "1000000000"]
    write_unit(b, "door3_k2", "probe", [{"case": "cases/door_3x3_plane.case", "args": probe}], {"kind": "spec"})
    write_unit(b, "door3_k3_shards", "probe",
               [{"case": "cases/door_3x3_plane.case", "args": ["--k", "3", "--first", "5", "--draws", "1", "--budget", "6000",
                                                              "--threads", "1", "--keep-hits", "1000000000", "--shard", f"{s}/3"]}
                for s in range(3)], {"kind": "spec"})


def record_expected(kit_dir: Path) -> None:
    """Run the selftest with this machine's build; its outputs become what every other build must print."""
    sys.path.insert(0, str(KIT_SRC))
    import worker
    host = host_key()
    bins = {n.removesuffix(".exe"): p for n, p in build(host).items()}
    with tempfile.TemporaryDirectory() as d:
        worker.KIT = kit_dir
        r = worker.run_batch(kit_dir / "selftest", os.cpu_count() or 4, False, 1.0, results=Path(d), quiet=True, bins=bins)
        if r["failures"]:
            raise SystemExit(f"selftest failed on this machine: {r['failures']}")
        expected = {}
        for p in sorted(Path(d).glob("*.json")):
            got = json.loads(p.read_text())
            expected[got["unit"]] = {"checksum": got["checksum"], "lines": [l for c in got["chunks"] for l in c["lines"]],
                                     "hits": len(got["hits"])}
    (kit_dir / "machine.txt").unlink(missing_ok=True)
    (kit_dir / "selftest" / "expected.json").write_text(json.dumps(expected, indent=1) + "\n")
    print("selftest recorded: " + ", ".join(f"{u} {e['checksum']} ({e['hits']} hits)" for u, e in expected.items()))


def cmd_kit(a):
    if redsim_dirty():
        raise SystemExit("redsim/ has uncommitted changes: the kit names its source by the committed tree")
    out = REPO / a.out
    out.mkdir(exist_ok=True)
    platforms = ["windows-x86_64"] + ([host_key()] if a.host and host_key() != "windows-x86_64" else [])
    with tempfile.TemporaryDirectory() as d:
        kit_dir = Path(d) / "claudestone-volunteer"
        kit = stage(kit_dir, platforms)
        selftest_batch(kit_dir)
        record_expected(kit_dir)
        name = f"claudestone-volunteer-{kit['kit'].removeprefix('redsim-')}{'-host' if a.host else ''}.zip"
        zpath = out / name
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(kit_dir.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(kit_dir.parent).as_posix())
    print(f"{zpath} ({zpath.stat().st_size / 1e6:.1f} MB)")


# ---- ingest -----------------------------------------------------------------------------------------------------

def read_results(path: Path) -> dict[str, dict]:
    out = {}
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.endswith(".json") and "/" not in n and n != "selftest-report.json":
                    d = json.loads(z.read(n))
                    out[d["unit"]] = d
    else:
        for p in path.glob("*.json"):
            if p.name != "selftest-report.json":
                d = json.loads(p.read_text())
                out[d["unit"]] = d
    return out


def failed_pieces(path: Path) -> list[dict]:
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            return [json.loads(z.read(n)) for n in z.namelist() if n.startswith("failed/") and n.endswith(".json")]
    return [json.loads(p.read_text()) for p in (path / "failed").glob("*.json")]


def rerun(batch: Path, units: list[str], where: str, jobs: int) -> dict[str, dict]:
    """The units, re-run from our copy of the batch with our own build, here or on the desktop."""
    platform = "linux-x86_64" if where == "desktop" else host_key()
    with tempfile.TemporaryDirectory(dir=REPO / "dist") as d:
        kit_dir = Path(d) / "kit"
        stage(kit_dir, [platform])
        sub = kit_dir / "batch"
        (sub / "units").mkdir(parents=True)
        shutil.copy(batch / "batch.json", sub / "batch.json")
        for u in units:
            spec = json.loads((batch / "units" / f"{u}.json").read_text())
            shutil.copy(batch / "units" / f"{u}.json", sub / "units" / f"{u}.json")
            for c in spec["cases"]:
                (sub / c).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(batch / c, sub / c)
        cmd = ["python3", "worker.py", "run", "batch", "--processes", str(jobs), "--skip-selftest"]
        if where == "desktop":
            cmd = [sys.executable, "-m", "scripts.remote_run", str(kit_dir), "--jobs", str(jobs), "--", *cmd]
            cwd = REPO
        else:
            cmd[0] = sys.executable
            cwd = kit_dir
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"the re-run failed:\n{r.stdout[-2000:]}{r.stderr[-2000:]}")
        return read_results(sub / "results")


@functools.cache
def probe_alphabet(probe: Path, case: Path) -> list[str]:
    return subprocess.check_output([str(probe), str(case), "--alphabet"], text=True).split("\n")


def prove_hit(batch: Path, unit: dict, hit: dict, n: int, out: Path, as_spec: bool = True) -> str:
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
            cmd = ["scripts.compose", "spec", str(batch / hit["case"]), hit["eval"], name]
        else:
            cmd = ["scripts.compose", "apply", src["spec"], hit["eval"], name]
    else:
        probe = build(host_key())["probe" + (".exe" if os.name == "nt" else "")]
        alphabet = probe_alphabet(probe, batch / hit["case"])
        answer = ";".join(f"{x},{y},{z}={alphabet[s]}" for (x, y, z), s in zip(hit["slots"], hit["states"]))
        works = subprocess.check_output([str(probe), str(batch / hit["case"]), "--eval", answer],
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
    batch = resolve(a.batch)
    info = json.loads((batch / "batch.json").read_text())
    results = read_results(results_path)
    units = {p.stem: p for p in (batch / "units").glob("*.json")}
    problems = []
    for u, r in results.items():
        if u not in units:
            problems.append(f"{u}: not a unit of {info['batch']}")
        elif r["unit_sha256"] != sha256(units[u]):
            problems.append(f"{u}: ran a different unit file than ours")
    kits = {r["kit"] for r in results.values()}
    machines = {}
    for r in results.values():
        machines.setdefault(r["machine"], []).append(r["unit"])
    failed = failed_pieces(results_path)
    print(f"{info['batch']}: {len(results)} of {len(units)} units returned from {len(machines)} machine(s), "
          f"kits {', '.join(sorted(kits))}; {len(failed)} pieces failed")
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
        tree = redsim_tree()
        if any(r["kit"] != f"redsim-{tree[:12]}" for u, r in results.items() if u in sample) or redsim_dirty():
            problems.append(f"the sample was not re-run: this checkout's redsim ({tree[:12]}, committed) is not the kit's; "
                            "check out the kit's revision to verify")
        else:
            print(f"  re-running {len(sample)} unit(s) {'on the desktop' if a.where == 'desktop' else 'here'}")
            ours = rerun(batch, sample, a.where, a.jobs)
            for u in sample:
                mine, theirs = ours.get(u), results[u]
                if mine is None:
                    problems.append(f"{u}: our re-run did not finish")
                    continue
                lines = lambda r: [l for c in r["chunks"] for l in c["lines"]]
                if mine["checksum"] != theirs["checksum"] or lines(mine) != lines(theirs):
                    problems.append(f"{u}: DIFFERS from our re-run (checksum {theirs['checksum']} against ours {mine['checksum']}); "
                                    f"hold every result of machine {theirs['machine']}")
                else:
                    print(f"    {u}: same ({mine['checksum']})")

    hits = [(u, h) for u, r in sorted(results.items()) if u in units for h in r["hits"]]
    print(f"  {len(hits)} hit(s)")
    out = batch / "ingest"
    specs = 0
    for n, (u, h) in enumerate(hits):
        unit = json.loads(units[u].read_text())
        # A probe draw can have hundreds of hits (equivalent refills); each is run on redsim, the first few also as specs.
        as_spec = "eval" in h or specs < a.max_specs
        specs += as_spec
        print("    " + prove_hit(batch, unit, h, n, out, as_spec))
    for p in problems:
        print("  PROBLEM: " + p)
    return 1 if problems else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m scripts.volunteer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("kit")
    k.add_argument("--out", default="dist")
    k.add_argument("--host", action="store_true", help="also ship this machine's binaries")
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
    sp = sub.add_parser("split")
    sp.add_argument("batch")
    sp.add_argument("--parts", type=int, default=2)
    sp.add_argument("--sample", type=int, help="instead: one sub-batch of this many random units")
    sp.add_argument("--seed", type=int, default=0)
    i = sub.add_parser("ingest")
    i.add_argument("results")
    i.add_argument("batch")
    i.add_argument("--sample", type=float, default=0.01)
    i.add_argument("--seed", type=int, default=0)
    i.add_argument("--where", choices=["desktop", "local"], default="desktop")
    i.add_argument("--jobs", type=int, default=6)
    i.add_argument("--max-specs", type=int, default=10, help="probe hits written as specs and run on SimRig; the rest on probe --eval only")
    a = ap.parse_args(argv)
    return {"kit": cmd_kit, "split": cmd_split, "sweep": cmd_sweep, "probe": cmd_probe, "refill": cmd_refill, "ingest": cmd_ingest}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
