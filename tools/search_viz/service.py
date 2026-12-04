"""The search as a resident service on the GPU machine: Start and Stop from the page, nothing else needed.

It works a job dir staged by gpu/g3_search_make.sh plus plan.txt, exactly as the scripts.jobs job did:
g3_search_resident.py reads the log and prints the next chunk's arguments, g3_search_resident.sh runs that
chunk (exit 255: run the next one; DONE: finished). Output is appended to DIR/log, which the page follows.
Stop kills the chunk's process group; its unfinished draw has no result line, so Start runs it again.
Whether it runs is kept in DIR/state.json, so a restarted container comes back as it was left.
The lane (plan.txt's `lane I/N` line, gpu/g3_search_resident.py) is set from the page too.
"""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path


class Controller:
    def __init__(self, job: Path, push):
        self.job, self.push = job, push
        self.log = job / "log"
        self.state_file = job / "state.json"
        self.lock = threading.Lock()
        self.child: subprocess.Popen | None = None
        self.restarting = False
        saved = json.loads(self.state_file.read_text()) if self.state_file.exists() else {}
        self.want = saved.get("want", "stopped")
        self.status = "stopped"
        self.detail = ""
        threading.Thread(target=self._loop, daemon=True).start()
        threading.Thread(target=self._gpu, daemon=True).start()

    def state(self) -> dict:
        return {"want": self.want, "status": self.status, "detail": self.detail, "lane": self.lane()}

    def lane(self) -> str:
        plan = self.job / "plan.txt"
        lines = plan.read_text().splitlines() if plan.exists() else []
        return next((l.split()[1] for l in reversed(lines) if l.split()[:1] == ["lane"] and len(l.split()) > 1), "")

    def set_lane(self, lane: str) -> str | None:
        """Write plan.txt's lane line ('' removes it); a running chunk is restarted so it takes effect now.
        Returns an error for the page, or None."""
        lane = lane.strip().replace(" ", "")
        if lane:
            m = re.fullmatch(r"(\d+(?:,\d+)*)/(\d+)", lane)
            mine = [int(i) for i in m.group(1).split(",")] if m else []
            if not m or not all(1 <= i <= int(m.group(2)) for i in mine) or len(set(mine)) != len(mine):
                return "a lane is I/N with 1 <= I <= N, e.g. 2/3, or several: 2,3/5"
        plan = self.job / "plan.txt"
        with self.lock:
            lines = [l for l in (plan.read_text().splitlines() if plan.exists() else []) if l.split()[:1] != ["lane"]]
            plan.write_text("\n".join(lines + ([f"lane {lane}"] if lane else [])) + "\n")
            self._say(f"lane {lane or 'none (every draw)'}")
            child = self.child
            if child:
                self.restarting = True
            self._announce()
        if child:
            self._kill(child)
        return None

    def _announce(self):
        self.state_file.write_text(json.dumps({"want": self.want}))
        self.push(json.dumps({"state": self.state()}))

    def _say(self, text: str):
        with open(self.log, "a") as f:
            f.write(f"search_viz {time.strftime('%H:%M:%S')}: {text}\n")

    def start(self):
        with self.lock:
            self.want = "running"
            self._announce()

    def stop(self):
        with self.lock:
            self.want = "stopped"
            child = self.child
            self._announce()
        if child:
            self._kill(child)

    @staticmethod
    def _kill(child: subprocess.Popen):
        """The chunk's process group; its unfinished draw has no result line, so it is run again."""
        for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, None)):
            try:
                os.killpg(child.pid, sig)
            except ProcessLookupError:
                break
            try:
                child.wait(wait)
                break
            except subprocess.TimeoutExpired:
                pass

    def _loop(self):
        env = dict(os.environ, JOB_LOG=str(self.log), JOB_DIR=str(self.job), PYTHONUNBUFFERED="1")
        while True:
            if self.want != "running":
                if self.status == "running":
                    self.status, self.detail = "stopped", ""
                    self._say("stopped")
                    self._announce()
                time.sleep(0.3)
                continue
            resume = subprocess.run([sys.executable, "g3_search_resident.py"], cwd=self.job, env=env,
                                    capture_output=True, text=True)
            words = resume.stdout.split()
            if resume.returncode or not words:
                self.status, self.detail, self.want = "failed", (resume.stderr or "resume printed nothing")[-300:], "stopped"
                self._say(f"resume failed: {self.detail}")
                self._announce()
                continue
            if words == ["DONE"]:
                self.status, self.detail, self.want = "done", "every step of plan.txt is done", "stopped"
                self._say("plan done")
                self._announce()
                continue
            with self.lock:
                if self.want != "running":
                    continue
                self._say(f"start {' '.join(words)}")
                with open(self.log, "ab") as out:
                    self.child = subprocess.Popen(["sh", "g3_search_resident.sh", *words], cwd=self.job, env=env,
                                                  stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
                self.status, self.detail = "running", " ".join(words)
                self._announce()
            code = self.child.wait()
            with self.lock:
                self.child = None
                restarted, self.restarting = self.restarting, False
            if self.want != "running" or restarted:
                continue
            if code not in (0, 255):
                self.status, self.detail, self.want = "failed", f"chunk exited {code} (see the log)", "stopped"
                self._say(self.detail)
                self._announce()

    def _gpu(self):
        """The GPU's load, temperature and power every 2 s, as a status line (nothing if no nvidia-smi)."""
        q = "name,utilization.gpu,temperature.gpu,power.draw,memory.used,memory.total"
        while True:
            try:
                out = subprocess.run(["nvidia-smi", f"--query-gpu={q}", "--format=csv,noheader,nounits"],
                                     capture_output=True, text=True, timeout=5).stdout.strip().splitlines()
            except (OSError, subprocess.TimeoutExpired):
                return
            if out:
                w = [x.strip() for x in out[0].split(",")]
                self.push(json.dumps({"gpu": dict(zip(["name", "util", "temp", "watts", "mem", "memtotal"], w))}))
            time.sleep(2)
