"""Claudestone volunteer worker: runs batches of search units on this computer and writes result files.

  python worker.py selftest                      run the known cases; every output must equal the recorded one
  python worker.py run BATCH [--processes N] [--gentle] [--chunk-hours H]
  python worker.py pack BATCH                     zip BATCH's results for sending back

Python 3.11+, standard library only. Nothing here uses the network.
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import platform
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

KIT = Path(__file__).resolve().parent
FORMAT = 1
MASK = (1 << 64) - 1


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def manifest() -> dict:
    return json.loads((KIT / "kit.json").read_text())


def platform_key() -> str:
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(machine, machine)
    return f"{sys.platform.replace('win32', 'windows').replace('darwin', 'macos')}-{arch}"


def binaries() -> dict[str, Path]:
    """The kit's binaries for this computer, each checked against kit.json."""
    m = manifest()
    key = platform_key()
    table = m["binaries"].get(key)
    if not table:
        raise SystemExit(f"This kit has no programs for this computer ({key}); it has: {', '.join(m['binaries'])}.")
    out = {}
    for name, want in table.items():
        path = KIT / "bin" / key / name
        if not path.exists():
            raise SystemExit(f"Missing file {path}. Unzip the whole kit again.")
        if sha256(path) != want:
            raise SystemExit(f"{path} is not the file this kit shipped with (its checksum differs). Unzip the kit again; "
                             "if it still fails, your antivirus may have changed it.")
        out[name.removesuffix(".exe")] = path
    return out


def normalise(line: str) -> tuple[str, float | None]:
    """A search's JSON line without its timing, so equal work prints equal text on any computer."""
    d = json.loads(line)
    seconds = d.pop("seconds", None)
    return json.dumps(d, separators=(",", ":")), seconds


class ChunkFailed(Exception):
    pass


CHILDREN: set = set()
CHILDREN_LOCK = threading.Lock()


def run_chunk(binary: Path, batch: Path, chunk: dict, gentle: bool, limit: float) -> dict:
    case = batch / chunk["case"]
    cmd = [str(binary), str(case), *chunk["args"]]
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.BELOW_NORMAL_PRIORITY_CLASS if gentle else 0
    elif gentle:
        kw["preexec_fn"] = lambda: os.nice(19)
    started = time.time()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kw)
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


def write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    os.replace(tmp, path)


def machine_token() -> str:
    """A random name for this copy of the kit, so results from one computer can be grouped. Nothing about the computer."""
    path = KIT / "machine.txt"
    if not path.exists():
        path.write_text(secrets.token_hex(6) + "\n")
    return path.read_text().strip()


def keep_awake(on: bool) -> None:
    if sys.platform == "win32":
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))


def load_batch(batch: Path) -> tuple[dict, list[dict]]:
    info = json.loads((batch / "batch.json").read_text())
    if info.get("format") != FORMAT:
        raise SystemExit(f"{batch} was made for a different version of the kit. Ask for a new kit or batch.")
    units = [json.loads(p.read_text()) | {"_file": p} for p in sorted((batch / "units").glob("*.json"))]
    return info, units


def run_batch(batch: Path, processes: int, gentle: bool, limit_hours: float, results: Path | None = None,
              quiet: bool = False, bins: dict | None = None) -> dict:
    bins = bins or binaries()
    info, units = load_batch(batch)
    results = results or batch / "results"
    partial = results / "partial"
    failed_dir = results / "failed"
    for d in (results, partial, failed_dir):
        d.mkdir(parents=True, exist_ok=True)
    m = manifest()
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
            "batch": info["batch"],
            "unit_sha256": sha256(u["_file"]),
            "binary": u["binary"],
            "binary_sha256": sha256(bins[u["binary"]]),
            "kit": m["kit"],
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
        for name in (chunk["case"],):
            if sha256(batch / name) != u["cases"][name]:
                raise ChunkFailed(f"{name} is not the file the batch came with")
        return run_chunk(bins[u["binary"]], batch, chunk, gentle, limit_hours * 3600)

    def handle(f, item):
        nonlocal done_now
        u, i, chunk = item
        try:
            r = f.result()
        except ChunkFailed as e:
            failures.append((u["unit"], i, str(e)))
            write_json(failed_dir / f"{u['unit']}.{i}.json",
                       {"unit": u["unit"], "chunk": i, "error": str(e), "kit": m["kit"], "platform": platform_key()})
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
    if finished == len(units):
        say(f"All done. Now run:  python worker.py pack {batch}")
    return {"finished": finished, "units": len(units), "failures": failures}


def cmd_selftest(a) -> int:
    bins = binaries()
    batch = KIT / "selftest"
    expected = json.loads((batch / "expected.json").read_text())
    with tempfile.TemporaryDirectory() as d:
        r = run_batch(batch, a.processes, False, 1.0, results=Path(d), quiet=True, bins=bins)
        bad = [f"{u} piece {i}: {e}" for u, i, e in r["failures"]]
        for unit, want in expected.items():
            p = Path(d) / f"{unit}.json"
            if not p.exists():
                bad.append(f"{unit}: no result")
                continue
            got = json.loads(p.read_text())
            lines = [l for c in got["chunks"] for l in c["lines"]]
            if lines != want["lines"]:
                bad.append(f"{unit}: output differs from the recorded one")
            if got["checksum"] != want["checksum"]:
                bad.append(f"{unit}: checksum {got['checksum']}, recorded {want['checksum']}")
    report = {"kit": manifest()["kit"], "platform": platform_key(), "python": platform.python_version(),
              "machine": machine_token(), "ok": not bad, "problems": bad,
              "binaries": {k: sha256(v) for k, v in bins.items()}}
    write_json(KIT / "selftest-report.json", report)
    if bad:
        print("SELFTEST FAILED. Please do not run any batches; send us the file selftest-report.json.")
        for b in bad:
            print("  " + b)
        return 1
    print(f"Selftest passed ({len(expected)} known searches gave exactly the recorded results).")
    return 0


def selftest_passed() -> bool:
    p = KIT / "selftest-report.json"
    if not p.exists():
        return False
    r = json.loads(p.read_text())
    return r.get("ok") and r.get("kit") == manifest()["kit"] and r.get("platform") == platform_key() and \
        r.get("binaries") == {k: sha256(v) for k, v in binaries().items()}


def cmd_run(a) -> int:
    if not a.skip_selftest and not selftest_passed():
        print("Running the selftest first.")
        if cmd_selftest(argparse.Namespace(processes=a.processes)):
            return 1
    batch = Path(a.batch).resolve()
    if not (batch / "batch.json").exists():
        raise SystemExit(f"{batch} is not a batch folder (it has no batch.json). Unzip the batch you were sent and give its folder.")
    r = run_batch(batch, a.processes, a.gentle, a.chunk_hours)
    return 0 if not r["failures"] else 2


def cmd_pack(a) -> int:
    batch = Path(a.batch).resolve()
    results = batch / "results"
    files = sorted(results.glob("*.json")) + sorted((results / "failed").glob("*.json"))
    if not files:
        raise SystemExit("No results yet.")
    out = batch.parent / f"results-{batch.name}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(results).as_posix())
        if (KIT / "selftest-report.json").exists():
            z.write(KIT / "selftest-report.json", "selftest-report.json")
    print(f"Wrote {out} ({len(files)} files). Send us that one file.")
    return 0


def main(argv=None) -> int:
    if sys.version_info < (3, 11):
        raise SystemExit("This needs Python 3.11 or newer.")
    ap = argparse.ArgumentParser(prog="python worker.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("selftest")
    s.add_argument("--processes", type=int, default=os.cpu_count() or 1)
    r = sub.add_parser("run")
    r.add_argument("batch")
    r.add_argument("--processes", type=int, default=os.cpu_count() or 1,
                   help="searches at once (default: one per hardware thread)")
    r.add_argument("--gentle", action="store_true", help="lower priority, so the computer stays responsive")
    r.add_argument("--chunk-hours", type=float, default=12.0, help="give up on one piece of work after this long")
    r.add_argument("--skip-selftest", action="store_true", help=argparse.SUPPRESS)
    p = sub.add_parser("pack")
    p.add_argument("batch")
    a = ap.parse_args(argv)
    if sys.platform != "win32":
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    return {"selftest": cmd_selftest, "run": cmd_run, "pack": cmd_pack}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
