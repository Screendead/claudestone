"""Claudestone volunteer worker: builds redsim's searches from this clone, runs batches of them, writes results.

  python tools/volunteer/worker.py setup [--gentle]        build compose and probe (cargo), then the selftest
  python tools/volunteer/worker.py selftest                 the known searches; every line must equal the recorded one
  python tools/volunteer/worker.py run BATCH [--part I/N] [--processes N] [--gentle] [--limit N]
  python tools/volunteer/worker.py run --units DIR ...      a batch given as files (batch.json, units/, cases/)
  python tools/volunteer/worker.py paste BATCH              BATCH's results as one text file, for a secret gist
  python tools/volunteer/worker.py pack BATCH               BATCH's results as one zip
  python tools/volunteer/worker.py list                     the batches in this clone

Python 3.11+, standard library only. Everything it writes goes under tools/volunteer/work/ (ignored by git).
"""
import argparse
import base64
import concurrent.futures as cf
import hashlib
import json
import lzma
import os
import platform
import re
import secrets
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

KIT = Path(__file__).resolve().parent
REPO = KIT.parent.parent
REDSIM = REPO / "redsim"
BATCHES = KIT / "batches"
WORK = KIT / "work"
FORMAT = 2
MASK = (1 << 64) - 1
BINS = ("compose", "probe")
EXE = ".exe" if sys.platform == "win32" else ""
STACK = 8 << 20
SETUP = "python tools/volunteer/worker.py setup"
PASTE_HEAD = "claudestone-results 2"
BUILD_KEYS = ("revision", "commit", "tree", "dirty", "rustc")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def unit_hash(unit: dict) -> str:
    """What a unit runs, the same however the batch is stored."""
    core = {k: unit[k] for k in ("unit", "binary", "cases", "chunks")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def part_of(unit: str, parts: int) -> int:
    """1..parts, fixed by the unit's name alone, so adding or dropping units never moves the others."""
    return int(hashlib.sha256(unit.encode()).hexdigest()[:16], 16) % parts + 1


def platform_key() -> str:
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(machine, machine)
    return f"{sys.platform.replace('win32', 'windows').replace('darwin', 'macos')}-{arch}"


def git(*args: str) -> str:
    try:
        return subprocess.check_output(["git", *args], cwd=REPO, text=True, stderr=subprocess.DEVNULL).strip()
    except FileNotFoundError:
        raise SystemExit("git is not installed or not on PATH. Install Git (https://git-scm.com/downloads) and try again.")
    except subprocess.CalledProcessError:
        raise SystemExit(f"{REPO} is not a git clone of the Claudestone repository. Clone it with git and run this from there.")


def revision() -> int:
    return int((REDSIM / "SEARCH_REVISION").read_text())


def checkout() -> dict:
    """The redsim this clone holds now."""
    return {"revision": revision(), "commit": git("rev-parse", "HEAD"), "tree": git("rev-parse", "HEAD:redsim"),
            "dirty": bool(git("status", "--porcelain", "--", "redsim/src", "redsim/Cargo.toml", "redsim/Cargo.lock",
                              "redsim/build.rs", "redsim/SEARCH_REVISION"))}


def write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    os.replace(tmp, path)


def _nice() -> None:
    try:
        os.nice(19)
    except OSError:
        pass


def low_priority(gentle: bool) -> dict:
    if sys.platform == "win32":
        return {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS if gentle else 0}
    return {"preexec_fn": _nice} if gentle else {}


def pe_stack_reserve(path: Path) -> int:
    """A Windows program's main-thread stack size, from its PE header."""
    data = path.read_bytes()[:4096]
    opt = struct.unpack_from("<I", data, 0x3C)[0] + 24
    wide = struct.unpack_from("<H", data, opt)[0] == 0x20B
    return struct.unpack_from("<Q" if wide else "<I", data, opt + 72)[0]


def cargo_build(target_dir: Path | None = None, gentle: bool = False, quiet: bool = False) -> dict[str, Path]:
    """compose and probe from this clone's redsim, release mode. redsim/build.rs gives Windows builds an 8 MB stack."""
    if not shutil.which("cargo"):
        raise SystemExit("cargo is not on PATH. Install Rust from https://rustup.rs (on Windows it also asks for the "
                         "Visual Studio Build Tools), open a new command window, and run setup again.")
    cmd = ["cargo", "build", "--release", "--locked"] + [x for b in BINS for x in ("--bin", b)]
    if target_dir:
        cmd += ["--target-dir", str(target_dir)]
    pipe = subprocess.DEVNULL if quiet else None
    if subprocess.run(cmd, cwd=REDSIM, stdout=pipe, stderr=pipe, **low_priority(gentle)).returncode:
        raise SystemExit("The build failed (see cargo's messages above). On Windows, check that the Visual Studio Build "
                         "Tools with 'Desktop development with C++' are installed, then run setup again.")
    out = (target_dir or REDSIM / "target") / "release"
    return {b: out / (b + EXE) for b in BINS}


# ---- this computer's build -------------------------------------------------------------------------------------

def stamp() -> dict:
    p = WORK / "build.json"
    if not p.exists():
        raise SystemExit(f"No build yet. Run:  {SETUP}")
    return json.loads(p.read_text())


def stamped_binaries(st: dict) -> dict[str, Path]:
    out = {}
    for b, want in st["binaries"].items():
        path = WORK / "bin" / (b + EXE)
        if not path.exists() or sha256(path) != want:
            raise SystemExit(f"{path} is missing or changed since setup. Run:  {SETUP}")
        out[b] = path
    return out


def cmd_setup(a) -> int:
    now = checkout()
    print(f"Building compose and probe from redsim at {now['commit'][:12]} (a few minutes the first time).", flush=True)
    built = cargo_build(gentle=a.gentle)
    (WORK / "bin").mkdir(parents=True, exist_ok=True)
    st = now | {"platform": platform_key(), "binaries": {}}
    try:
        st["rustc"] = subprocess.check_output(["rustc", "-V"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        st["rustc"] = "unknown"
    for b, path in built.items():
        dest = WORK / "bin" / (b + EXE)
        shutil.copy(path, dest)
        if sys.platform == "win32" and pe_stack_reserve(dest) < STACK:
            raise SystemExit(f"{dest} was built with a stack under 8 MB, so deep searches would crash. Tell us; do not run work.")
        st["binaries"][b] = sha256(dest)
    write_json(WORK / "build.json", st)
    (WORK / "selftest-report.json").unlink(missing_ok=True)
    if now["dirty"]:
        print("Note: redsim/ has local changes; results from this build cannot be checked against ours.")
    return cmd_selftest(argparse.Namespace(processes=a.processes))


# ---- batches ---------------------------------------------------------------------------------------------------

class Batch:
    """Units to run. `root` holds the case files the units name (cases/...)."""

    def __init__(self, name: str, info: dict, units: list[dict], root: Path):
        self.name, self.info, self.units, self.root = name, info, units, root

    @property
    def needs(self) -> int:
        return self.info.get("needs_revision", 0)


def load_folder(path: Path) -> Batch:
    """A batch as files: batch.json, units/*.json, cases/."""
    info = json.loads((path / "batch.json").read_text())
    if info.get("format") not in (1, FORMAT):
        raise SystemExit(f"{path} was made for a different version of the worker. git pull, then run setup again.")
    units = [json.loads(p.read_text()) for p in sorted((path / "units").glob("*.json"))]
    return Batch(info["batch"], info, units, path)


def public_units(info: dict, cases: list[tuple[str, str]]) -> list[dict]:
    """A public batch's units: one a case, every one with the batch's arguments."""
    return [{"unit": n, "binary": info["binary"], "cases": {f"cases/{n}.case": h},
             "chunks": [{"case": f"cases/{n}.case", "args": info["args"]}], "source": info["source"] | {"case": n}}
            for n, h in cases]


def read_cases(folder: Path, info: dict) -> dict[str, str]:
    path = folder / info["cases"]
    if sha256(path) != info["cases_sha256"]:
        raise SystemExit(f"{path} is not the file batch.json names. Run  git pull  (or  git checkout -- {path}).")
    return json.loads(lzma.decompress(path.read_bytes()))


def load_public(name: str, root: Path | None = None) -> Batch:
    """A batch committed in this repo: parameters and one compressed file of cases, written out under `root` to run."""
    folder = BATCHES / name
    if not (folder / "batch.json").exists():
        known = ", ".join(sorted(p.parent.name for p in BATCHES.glob("*/batch.json")))
        raise SystemExit(f"No batch {name!r} in this clone (it has: {known or 'none'}). Try  git pull.")
    info = json.loads((folder / "batch.json").read_text())
    if info.get("format") != FORMAT:
        raise SystemExit(f"Batch {name} was made for a different version of the worker. git pull, then run setup again.")
    cases = read_cases(folder, info)
    root = root or WORK / name
    marker = root / "cases" / ".sha256"
    if not marker.exists() or marker.read_text() != info["cases_sha256"]:
        (root / "cases").mkdir(parents=True, exist_ok=True)
        for n, text in cases.items():
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", n):
                raise SystemExit(f"bad case name {n!r} in {name}")
            (root / "cases" / f"{n}.case").write_bytes(text.encode())
        marker.write_text(info["cases_sha256"])
    hashed = [(n, hashlib.sha256(t.encode()).hexdigest()) for n, t in sorted(cases.items())]
    return Batch(name, info, public_units(info, hashed), root)


# ---- running ---------------------------------------------------------------------------------------------------

def normalise(line: str) -> tuple[str, float | None]:
    """A search's JSON line without its timing, so equal work prints equal text on any computer."""
    d = json.loads(line)
    seconds = d.pop("seconds", None)
    return json.dumps(d, separators=(",", ":")), seconds


class ChunkFailed(Exception):
    pass


CHILDREN: set = set()
CHILDREN_LOCK = threading.Lock()


def run_chunk(binary: Path, root: Path, chunk: dict, gentle: bool, limit: float) -> dict:
    cmd = [str(binary), str(root / chunk["case"]), *chunk["args"]]
    started = time.time()
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **low_priority(gentle))
    except (OSError, subprocess.SubprocessError) as e:
        raise ChunkFailed(f"could not start {binary.name}: {e}")
    with CHILDREN_LOCK:
        CHILDREN.add(p)
    try:
        out, err = p.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise ChunkFailed(f"stopped after {limit / 3600:.1f} hours without finishing")
    finally:
        with CHILDREN_LOCK:
            CHILDREN.discard(p)
    if p.returncode != 0:
        raise ChunkFailed(f"exit code {p.returncode}: {err.strip()[-500:]}")
    lines, seconds = [], []
    for raw in out.splitlines():
        if raw.strip():
            text, s = normalise(raw)
            lines.append(text)
            seconds.append(s)
    if not lines:
        raise ChunkFailed("printed nothing")
    return {"lines": lines, "seconds": seconds, "wall": round(time.time() - started, 3)}


def hits_and_counters(unit: dict, chunks: list[dict]) -> tuple[list, dict, int]:
    hits, counters, checksum = [], {}, 0
    for spec, done in zip(unit["chunks"], chunks):
        for text in done["lines"]:
            d = json.loads(text)
            checksum = (checksum + int(d["checksum"], 16)) & MASK
            if unit["binary"] == "compose":
                r = d["result"]
                counters[f"result:{r}"] = counters.get(f"result:{r}", 0) + 1
                for k in ("nodes", "sims"):
                    counters[k] = counters.get(k, 0) + d[k]
                if r == "found":
                    hits.append({"case": spec["case"], "solution": d["solution"], "eval": d["eval"]})
            else:
                for k in ("evaluated", "hits", "refused"):
                    counters[k] = counters.get(k, 0) + d[k]
                for h in d["hit_list"]:
                    hits.append({"case": spec["case"], "draw": d["draw"], "slots": d["slots"], "states": h})
    return hits, counters, checksum


def machine_token() -> str:
    """A random name for this clone's work, so results from one computer can be grouped. Nothing about the computer."""
    path = WORK / "machine.txt"
    if not path.exists():
        WORK.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(6) + "\n")
    return path.read_text().strip()


def keep_awake(on: bool) -> None:
    if sys.platform == "win32":
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))


def run_batch(batch: Batch, bins: dict[str, Path], build: dict, processes: int, gentle: bool, limit_hours: float,
              results: Path, units: list[dict] | None = None, quiet: bool = False) -> dict:
    units = batch.units if units is None else units
    partial, failed_dir = results / "partial", results / "failed"
    for d in (results, partial, failed_dir):
        d.mkdir(parents=True, exist_ok=True)
    todo = []
    for u in units:
        if (results / f"{u['unit']}.json").exists():
            continue
        for i, chunk in enumerate(u["chunks"]):
            if not (partial / u["unit"] / f"{i}.json").exists():
                todo.append((u, i, chunk))
    total_chunks = sum(len(u["chunks"]) for u in units)
    left = len(todo)
    say = (lambda *a: None) if quiet else print
    say(f"{batch.name}: {len(units)} units, {total_chunks} pieces of work, {left} still to do, "
        f"{processes} at a time{' (gentle)' if gentle else ''}.")
    failures = []
    done_now = 0
    started = time.time()
    redsim = {k: build.get(k) for k in BUILD_KEYS}

    def finish_unit(u):
        chunks = []
        for i in range(len(u["chunks"])):
            p = partial / u["unit"] / f"{i}.json"
            if not p.exists():
                return
            chunks.append(json.loads(p.read_text()))
        hits, counters, checksum = hits_and_counters(u, chunks)
        out = {
            "format": FORMAT,
            "unit": u["unit"],
            "batch": batch.name,
            "unit_sha256": unit_hash(u),
            "binary": u["binary"],
            "binary_sha256": sha256(bins[u["binary"]]),
            "redsim": redsim,
            "machine": machine_token(),
            "platform": platform_key(),
            "checksum": f"{checksum:016x}",
            "counters": counters,
            "hits": hits,
            "chunks": [{"lines": c["lines"], "seconds": c["seconds"], "wall": c["wall"]} for c in chunks],
            "cpu_seconds": round(sum(c["wall"] for c in chunks), 1),
        }
        write_json(results / f"{u['unit']}.json", out)
        shutil.rmtree(partial / u["unit"], ignore_errors=True)
        if hits:
            say(f"  {u['unit']}: {len(hits)} hit(s) found")

    def work(item):
        u, i, chunk = item
        if sha256(batch.root / chunk["case"]) != u["cases"][chunk["case"]]:
            raise ChunkFailed(f"{chunk['case']} is not the file the batch came with")
        return run_chunk(bins[u["binary"]], batch.root, chunk, gentle, limit_hours * 3600)

    def handle(f, item):
        nonlocal done_now
        u, i, chunk = item
        try:
            r = f.result()
        except ChunkFailed as e:
            failures.append((u["unit"], i, str(e)))
            write_json(failed_dir / f"{u['unit']}.{i}.json",
                       {"unit": u["unit"], "chunk": i, "error": str(e), "platform": platform_key(), "redsim": redsim})
            say(f"  {u['unit']} piece {i}: FAILED ({e})")
            return
        d = partial / u["unit"]
        d.mkdir(exist_ok=True)
        write_json(d / f"{i}.json", r)
        (failed_dir / f"{u['unit']}.{i}.json").unlink(missing_ok=True)
        done_now += 1
        finish_unit(u)
        rate = (time.time() - started) / done_now
        say(f"  {total_chunks - left + done_now}/{total_chunks} done; about "
            f"{(left - done_now) * rate / 3600:.1f} hours left at this pace")

    keep_awake(True)
    pool = cf.ThreadPoolExecutor(max_workers=processes)
    try:
        futures = {pool.submit(work, item): item for item in todo}
        pending = set(futures)
        while pending:
            # A timeout keeps the main thread able to take Ctrl-C on Windows.
            ready, pending = cf.wait(pending, timeout=1.0, return_when=cf.FIRST_COMPLETED)
            for f in ready:
                handle(f, futures[f])
    except KeyboardInterrupt:
        say("\nStopping. Finished work is saved; run the same command again to carry on.")
        pool.shutdown(wait=False, cancel_futures=True)
        with CHILDREN_LOCK:
            for p in list(CHILDREN):
                p.kill()
        keep_awake(False)
        raise SystemExit(130)
    pool.shutdown()
    keep_awake(False)
    finished = sum(1 for u in units if (results / f"{u['unit']}.json").exists())
    say(f"{finished} of {len(units)} units finished, {len(failures)} pieces failed.")
    return {"finished": finished, "units": len(units), "failures": failures}


# ---- selftest ----------------------------------------------------------------------------------------------------

def run_selftest(bins: dict[str, Path], build: dict, processes: int) -> tuple[dict, list[str]]:
    """The selftest batch's results by unit, and how they differ from the recorded lines."""
    expected = json.loads((KIT / "selftest" / "expected.json").read_text())
    bad = []
    if expected["revision"] != build.get("revision"):
        bad.append(f"the recorded lines are for search revision {expected['revision']}, this build is "
                   f"{build.get('revision')}: git pull, then run setup again")
    got = {}
    with tempfile.TemporaryDirectory() as d:
        r = run_batch(load_folder(KIT / "selftest"), bins, build, processes, False, 1.0, Path(d), quiet=True)
        bad += [f"{u} piece {i}: {e}" for u, i, e in r["failures"]]
        for p in Path(d).glob("*.json"):
            res = json.loads(p.read_text())
            got[res["unit"]] = {"checksum": res["checksum"], "lines": [l for c in res["chunks"] for l in c["lines"]],
                                "hits": len(res["hits"])}
    for unit, want in expected["units"].items():
        if unit not in got:
            bad.append(f"{unit}: no result")
            continue
        if got[unit]["lines"] != want["lines"]:
            bad.append(f"{unit}: output differs from the recorded one")
        if got[unit]["checksum"] != want["checksum"]:
            bad.append(f"{unit}: checksum {got[unit]['checksum']}, recorded {want['checksum']}")
    return got, bad


def cmd_selftest(a) -> int:
    st = stamp()
    _, bad = run_selftest(stamped_binaries(st), st, a.processes)
    report = {"platform": platform_key(), "python": platform.python_version(), "machine": machine_token(),
              "ok": not bad, "problems": bad, "redsim": {k: st.get(k) for k in BUILD_KEYS}, "binaries": st["binaries"]}
    write_json(WORK / "selftest-report.json", report)
    if bad:
        print("SELFTEST FAILED. Please do not run any batches; send us tools/volunteer/work/selftest-report.json.")
        for b in bad:
            print("  " + b)
        return 1
    print("Selftest passed: the known searches gave exactly the recorded results.")
    return 0


def selftest_passed(st: dict) -> bool:
    p = WORK / "selftest-report.json"
    if not p.exists():
        return False
    r = json.loads(p.read_text())
    return bool(r.get("ok")) and r.get("binaries") == st["binaries"] and r.get("platform") == platform_key()


# ---- commands ----------------------------------------------------------------------------------------------------

def check_build(st: dict, batch: Batch) -> None:
    now = checkout()
    if now["tree"] != st["tree"] or now["revision"] != st["revision"]:
        raise SystemExit(f"redsim in this clone changed since setup (after a git pull, say). Run:  {SETUP}")
    if batch.needs > st["revision"]:
        raise SystemExit(f"Batch {batch.name} needs search revision {batch.needs}; this build is {st['revision']}. "
                         f"Run  git pull  and then  {SETUP}")


def cmd_run(a) -> int:
    if a.units:
        batch = load_folder(Path(a.units).resolve())
    elif a.batch:
        batch = load_public(a.batch)
    else:
        raise SystemExit("Name a batch (python tools/volunteer/worker.py list) or give --units DIR.")
    if a.bins:
        # Our own re-runs (scripts.volunteer ingest): given binaries, no setup on that machine.
        bins = {b: Path(a.bins) / (b + EXE) for b in BINS}
        st = {"revision": batch.needs}
    else:
        st = stamp()
        check_build(st, batch)
        bins = stamped_binaries(st)
        if not selftest_passed(st):
            print("Running the selftest first.")
            if cmd_selftest(argparse.Namespace(processes=a.processes)):
                return 1
    units = batch.units
    if a.part:
        i, n = map(int, a.part.split("/"))
        if not 1 <= i <= n:
            raise SystemExit("--part takes I/N with 1 <= I <= N, for example --part 1/2")
        units = [u for u in units if part_of(u["unit"], n) == i]
    results = Path(a.results) if a.results else WORK / batch.name / "results"
    if a.limit:
        units = [u for u in units if not (results / f"{u['unit']}.json").exists()][:a.limit]
    r = run_batch(batch, bins, st, a.processes, a.gentle, a.chunk_hours, results, units)
    if r["finished"] == r["units"] and not a.limit:
        print(f"All done. Now run:  python tools/volunteer/worker.py paste {batch.name}")
    return 0 if not r["failures"] else 2


def result_files(name: str) -> tuple[Path, list[Path]]:
    results = WORK / name / "results"
    files = sorted(results.glob("*.json")) + sorted((results / "failed").glob("*.json"))
    if not files:
        raise SystemExit(f"No results for {name} yet.")
    return results, files


def cmd_pack(a) -> int:
    results, files = result_files(a.batch)
    out = WORK / f"results-{a.batch}-{machine_token()}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(results).as_posix())
        if (WORK / "selftest-report.json").exists():
            z.write(WORK / "selftest-report.json", "selftest-report.json")
    print(f"Wrote {out} ({len(files)} files). Send us that one file.")
    return 0


def cmd_paste(a) -> int:
    results, files = result_files(a.batch)
    report = WORK / "selftest-report.json"
    data = {"batch": a.batch, "results": [json.loads(f.read_text()) for f in files if f.parent == results],
            "failed": [json.loads(f.read_text()) for f in files if f.parent != results],
            "selftest": json.loads(report.read_text()) if report.exists() else None}
    blob = base64.b64encode(lzma.compress(json.dumps(data, separators=(",", ":")).encode(), preset=9)).decode()
    out = WORK / f"results-{a.batch}-{machine_token()}.txt"
    out.write_text(PASTE_HEAD + "\n" + "\n".join(blob[i:i + 100] for i in range(0, len(blob), 100)) + "\n")
    print(f"Wrote {out} ({out.stat().st_size / 1e3:.0f} kB, {len(data['results'])} units).\n"
          "Open https://gist.github.com, drag that file onto the page, click 'Create secret gist', and send us the "
          "page's address.")
    return 0


def read_paste(text: str) -> dict:
    head, _, body = text.partition("\n")
    if head.strip() != PASTE_HEAD:
        raise ValueError("not a Claudestone results paste")
    return json.loads(lzma.decompress(base64.b64decode("".join(body.split()))))


def cmd_list(a) -> int:
    for p in sorted(BATCHES.glob("*/batch.json")):
        info = json.loads(p.read_text())
        print(f"{p.parent.name}: {info['description']} (needs search revision {info.get('needs_revision', 0)})")
    return 0


def main(argv=None) -> int:
    if sys.version_info < (3, 11):
        raise SystemExit("This needs Python 3.11 or newer.")
    ap = argparse.ArgumentParser(prog="python tools/volunteer/worker.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    threads = os.cpu_count() or 1
    s = sub.add_parser("setup", help="build compose and probe, then run the selftest")
    s.add_argument("--gentle", action="store_true", help="build at lower priority")
    s.add_argument("--processes", type=int, default=threads)
    s = sub.add_parser("selftest")
    s.add_argument("--processes", type=int, default=threads)
    r = sub.add_parser("run")
    r.add_argument("batch", nargs="?")
    r.add_argument("--units", help="a batch given as files instead of one in this clone")
    r.add_argument("--part", help="I/N: only this computer's share when N computers run the batch")
    r.add_argument("--processes", type=int, default=threads, help="searches at once (default: one per hardware thread)")
    r.add_argument("--gentle", action="store_true", help="lower priority, so the computer stays responsive")
    r.add_argument("--chunk-hours", type=float, default=12.0, help="give up on one piece of work after this long")
    r.add_argument("--limit", type=int, help="only this many units not yet done (a trial run)")
    r.add_argument("--bins", help=argparse.SUPPRESS)
    r.add_argument("--results", help=argparse.SUPPRESS)
    for name in ("pack", "paste"):
        sub.add_parser(name).add_argument("batch")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    if sys.platform != "win32":
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    return {"setup": cmd_setup, "selftest": cmd_selftest, "run": cmd_run, "pack": cmd_pack, "paste": cmd_paste,
            "list": cmd_list}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
