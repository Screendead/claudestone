"""Live picture of a refill search (gpu/g3_search.py or redsim's probe run with --feed S).

    python -m tools.search_viz --serve DIR [--bind 0.0.0.0]  # the resident service: runs DIR's plan, Start/Stop on the page
    python -m tools.search_viz --job g3_compact            # a scripts.jobs job's log, followed
    python -m tools.search_viz --log FILE [--case CASE.txt]...   # any log, followed
    python -m tools.search_viz --replay FILE [--case CASE.txt]... [--speed X] [--once]   # a saved log
    python -m tools.search_viz --demo                     # the committed door_3x3_plane replay

Serves http://127.0.0.1:PORT (default 8765) and opens nothing itself. The page draws, at up to 60
frames a second, the candidate the search reaches at that moment, decoded from the unit's affine walk
(tools/search_viz/README.md has the feed). A unit's case file is found by the name in its feed line:
--case files, then --cases DIRs, then the job's own dir (job.json).
"""
import argparse
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEMO = HERE / "demo"


def jobs_root() -> Path:
    """server/jobs of the main checkout (server/ is not in a worktree)."""
    git = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=HERE,
                         capture_output=True, text=True).stdout.strip()
    return Path(git).parent / "server" / "jobs"


def parse_case(path: Path) -> dict:
    """The case as g3_search.py reads it: build commands, then the alphabet (slot states, then alpha lines)."""
    def rel(w):
        return [int(x.lstrip("~") or 0) for x in w]
    cmds, alpha = [], []
    for line in path.read_text().splitlines():
        w = line.split()
        if not w:
            continue
        if w[0] == "cmd":
            cmds.append([rel(w[2:5]), w[5]])
        elif w[0] == "slot" and w[4] not in alpha:
            alpha.append(w[4])
        elif w[0] == "alpha" and w[1] not in alpha:
            alpha.append(w[1])
    return {"name": path.name, "cmds": cmds, "alpha": alpha}


class Hub:
    """Lines to every connected page. A page that joins late gets the current case and unit line (the head)
    and the last few hundred lines."""

    def __init__(self, cases: dict[str, Path], case_dirs: list[Path]):
        self.cases, self.case_dirs = cases, case_dirs
        self.lock = threading.Condition()
        self.seq = 0
        self.head: dict[str, tuple[int, str]] = {}  # the latest case, unit, state and gpu lines
        self.lines: list[tuple[int, str]] = []
        self.parsed: dict[str, dict | None] = {}

    def case(self, name: str) -> str:
        if name not in self.parsed:
            path = self.cases.get(name) or next((d / name for d in self.case_dirs if (d / name).exists()), None)
            self.parsed[name] = parse_case(path) if path else None
        return json.dumps({"case": self.parsed[name], "for": name})

    def _add(self, line: str) -> tuple[int, str]:
        self.seq += 1
        self.lines.append((self.seq, line))
        return self.lines[-1]

    def push(self, line: str):
        line = line.strip()
        if not line:
            return
        with self.lock:
            if line.startswith('{"feed":"unit"'):
                self.head["case"] = self._add(self.case(json.loads(line).get("case", "")))
                self.head["unit"] = self._add(line)
            elif line.startswith("chunk "):  # g3_search_resident.sh's "chunk CASE K": the case for feed-less logs
                self.head["case"] = self._add(self.case(line.split()[1] + ".txt"))
                self.head.pop("unit", None)
                self._add(line)
            elif line.startswith(('{"state"', '{"gpu"')):
                self.head[line[2:7]] = self._add(line)
            else:
                self._add(line)
            del self.lines[:-300]
            self.lock.notify_all()

    def since(self, seq: int, timeout: float) -> list[tuple[int, str]]:
        with self.lock:
            if self.seq <= seq:
                self.lock.wait(timeout)
            lines = self.lines if seq else sorted(set(self.head.values()) | set(self.lines))
            return [(s, l) for s, l in lines if s > seq]


def follow(hub: Hub, path: Path, back: int = 1 << 20):
    """Start from the last unit line in the log's last `back` bytes (or its result lines), then tail it."""
    while not path.exists():
        time.sleep(1)
    with open(path, "rb") as f:
        f.seek(0, 2)
        end = f.tell()
        f.seek(max(0, end - back))
        tail = f.read().decode(errors="replace").splitlines()[1 if end > back else 0:]
        last = max((i for i, l in enumerate(tail) if l.startswith('{"feed":"unit"')), default=None)
        if last is None:  # no feed: the last chunk line (it names the case), then the last few results
            chunk = max((i for i, l in enumerate(tail) if l.startswith("chunk ")), default=None)
            last = len(tail) - 20 if chunk is None else max(chunk + 1, len(tail) - 20)
            if chunk is not None:
                hub.push(tail[chunk])
        for l in tail[max(0, last):]:
            hub.push(l)
        buf = b""
        while True:
            chunk = f.read()
            if not chunk:
                if f.tell() > path.stat().st_size:  # truncated
                    f.seek(0)
                time.sleep(0.1)
                continue
            buf += chunk
            *done, buf = buf.split(b"\n")
            for l in done:
                hub.push(l.decode(errors="replace"))


def replay(hub: Hub, path: Path, speed: float, once: bool, gap: float = 1.5):
    """The saved log again, paced by its feed lines' t; t is rewritten to the replay's clock."""
    lines = path.read_text(errors="replace").splitlines()
    while True:
        t_log = None
        offset = 0.0
        for l in lines:
            if l.startswith('{"feed"'):
                r = json.loads(l)
                if t_log is None:
                    t_log, offset = r["t"], time.time() - r["t"]
                wait = min((r["t"] - t_log) / speed, gap)
                time.sleep(max(0.0, wait))
                offset += wait - (r["t"] - t_log)  # gaps squeezed and speed both move the clock
                t_log = r["t"]
                r["t"] = round(r["t"] + offset, 3)
                if r["feed"] == "tick" and speed != 1:
                    r["speed"] = speed
                l = json.dumps(r, separators=(",", ":"))
            hub.push(l)
        if once:
            return
        time.sleep(2)


def results(log: Path, plan: Path | None) -> bytes:
    """The log's results only, to send to whoever pools them (scripts.probe fit reads it, and so does
    g3_search_resident.py as a log): the plan as # lines, then each chunk line and its {"k"/{"fewer" lines."""
    out = [f"# plan.txt: {l}\n" for l in (plan.read_text().splitlines() if plan and plan.exists() else []) if l.strip()]
    with open(log, errors="replace") as f:
        out += [l for l in f if l.startswith(("chunk ", '{"k"', '{"fewer"'))]
    return "".join(out).encode()


def handler(hub: Hub, control=None, log: Path | None = None):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                seq = 0
                try:
                    while True:
                        new = hub.since(seq, 10)
                        out = "".join(f"data: {l}\n\n" for _, l in new) or ": idle\n\n"
                        if new:
                            seq = new[-1][0]
                        self.wfile.write(out.encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return
            elif self.path == "/results" and log:
                lane = control.lane().replace("/", "of").replace(",", "+") if control else ""
                name = f"search-results{'-lane' + lane if lane else ''}-{time.strftime('%Y%m%d-%H%M')}.log"
                body = results(log, control.job / "plan.txt" if control else None)
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/state" and control:
                body = json.dumps(control.state()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write((HERE / "index.html").read_bytes())
            else:
                self.send_error(404)

        def do_POST(self):
            if control is not None and self.path == "/lane":
                err = control.set_lane(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()[:100])
                body = (err or "").encode()
                self.send_response(400 if err else 200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if control is None or self.path not in ("/start", "/stop"):
                self.send_error(404)
                return
            threading.Thread(target=control.start if self.path == "/start" else control.stop, daemon=True).start()
            self.send_response(204)
            self.end_headers()
    return H


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m tools.search_viz", description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--job", help="a scripts.jobs job: its log, followed, and its dir for case files")
    src.add_argument("--log", type=Path, help="a log to follow")
    src.add_argument("--replay", type=Path, help="a saved log to play back")
    src.add_argument("--serve", type=Path, help="a staged job dir to run as a service (start and stop on the page)")
    src.add_argument("--demo", action="store_true", help="the committed door_3x3_plane replay")
    ap.add_argument("--case", type=Path, action="append", default=[], help="a case file (CASE.txt); repeatable")
    ap.add_argument("--cases", type=Path, action="append", default=[], help="a dir of case files; repeatable")
    ap.add_argument("--speed", type=float, default=1.0, help="replay speed")
    ap.add_argument("--once", action="store_true", help="replay once instead of looping")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--bind", default="127.0.0.1", help="0.0.0.0 in a container, published on the host's 127.0.0.1 only")
    a = ap.parse_args(argv)

    cases = {p.name: p for p in a.case}
    dirs = list(a.cases)
    if a.job:
        jd = jobs_root() / a.job
        if not (jd / "job.json").exists():
            raise SystemExit(f"search_viz: no job {a.job} in {jd.parent}")
        dirs.append(Path(json.loads((jd / "job.json").read_text())["dir"]))
        a.log = jd / "log"
    if a.demo:
        a.replay = DEMO / "door_3x3_plane.log"
        dirs.append(DEMO)
    control = None
    if a.serve:
        dirs.append(a.serve)
        a.log = a.serve / "log"
        a.log.touch()
    hub = Hub(cases, dirs)
    if a.serve:
        from tools.search_viz.service import Controller
        control = Controller(a.serve, hub.push)
        hub.push(json.dumps({"state": control.state()}))
    if a.replay:
        target = lambda: replay(hub, a.replay, a.speed, a.once)  # noqa: E731
    else:
        target = lambda: follow(hub, a.log)  # noqa: E731
    threading.Thread(target=target, daemon=True).start()
    srv = ThreadingHTTPServer((a.bind, a.port), handler(hub, control, None if a.replay else a.log))
    srv.daemon_threads = True
    print(f"search_viz: http://127.0.0.1:{a.port}/  ({a.replay or a.log})", file=sys.stderr)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
