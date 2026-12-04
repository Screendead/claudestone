"""Install the search on the GPU machine as a resident service, once; after that it needs nothing from here.

    python -m tools.search_viz.deploy DIR [--name search-viz] [--port 8765] [--host USER@HOST] [--log FILE]

DIR is a job dir staged by gpu/g3_search_make.sh with a plan.txt (g3_search_resident.py's steps). Its files go
into the Docker volume NAME-job, next to the log and state.json a previous install left there, and this package
goes in with them. The container NAME (image redstone-satellite:26.3, the GPU, 2 CPUs, 4 GB, restarted with
Docker) serves the page on the machine's own 127.0.0.1:PORT: open http://localhost:PORT there. It starts
stopped unless a previous install was left running; Start on the page runs plan.txt.
--log seeds the volume's log with FILE (a scripts.jobs job's log, say) when it has none yet, so the plan resumes
where that job stopped. The Docker host is --host, $REDSTONE_DOCKER_HOST or server/docker_host, as for scripts.remote_run.
"""
import argparse
import hashlib
import io
import os
import subprocess
import tarfile
from pathlib import Path

from tools.search_viz.__main__ import HERE, jobs_root

IMAGE = "redstone-satellite:26.3"


def host(given: str | None) -> str:
    if given or os.environ.get("REDSTONE_DOCKER_HOST"):
        return given or os.environ["REDSTONE_DOCKER_HOST"]
    f = jobs_root().parent / "docker_host"
    if not f.exists():
        raise SystemExit("deploy: no Docker host: pass --host or set REDSTONE_DOCKER_HOST")
    return f.read_text().strip()


def bundle(job: Path) -> bytes:
    """The job dir's files, and this package under app/tools/search_viz, as a tar (log and state.json never)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for f in sorted(job.iterdir()):
            if f.is_file() and f.name not in ("log", "state.json"):
                tar.add(f, arcname=f.name)
        for f in sorted(HERE.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                tar.add(f, arcname=f"app/tools/search_viz/{f.relative_to(HERE).as_posix()}")
    return buf.getvalue()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m tools.search_viz.deploy", description=__doc__.split("\n\n")[0])
    ap.add_argument("dir", type=Path)
    ap.add_argument("--name", default="search-viz")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host")
    ap.add_argument("--log", type=Path, help="the log to resume from, if the volume has none")
    a = ap.parse_args(argv)
    for need in ("g3_search.py", "g3_search_resident.py", "g3_search_resident.sh", "requirements.txt", "plan.txt"):
        if not (a.dir / need).exists():
            raise SystemExit(f"deploy: {a.dir} has no {need} (stage it with gpu/g3_search_make.sh, then write plan.txt)")
    docker = ["docker", "-H", f"ssh://{host(a.host)}"]
    volume = f"{a.name}-job"
    # remote_run's pip volume for the same requirements.txt, so cupy is usually installed already
    pip = f"rr-pip-{hashlib.sha256((a.dir / 'requirements.txt').read_text().encode()).hexdigest()[:20]}"

    def run(*args, **kw):
        return subprocess.run([*docker, *args], check=True, **kw)

    run("volume", "create", volume, stdout=subprocess.DEVNULL)
    run("volume", "create", pip, stdout=subprocess.DEVNULL)
    run("run", "-i", "--rm", "-v", f"{volume}:/job", IMAGE, "tar", "x", "-C", "/job", input=bundle(a.dir))
    if a.log:
        run("run", "-i", "--rm", "-v", f"{volume}:/job", IMAGE, "sh", "-c", "[ -s /job/log ] || cat > /job/log",
            input=a.log.read_bytes())
    subprocess.run([*docker, "rm", "-f", a.name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    boot = ("[ -d /pip/site ] || python3 -m pip install --quiet --disable-pip-version-check --root-user-action=ignore "
            "--break-system-packages --target /pip/site -r /job/requirements.txt; "
            "exec python3 -m tools.search_viz --serve /job --bind 0.0.0.0 --port 8765")
    run("run", "-d", "--name", a.name, "--restart", "unless-stopped", "--init", "--gpus", "all", "--cpus", "2", "--memory", "4g",
        "-p", f"127.0.0.1:{a.port}:8765", "-v", f"{volume}:/job", "-v", f"{pip}:/pip",
        "-e", "PYTHONPATH=/pip/site:/job/app", "-e", "PYTHONUNBUFFERED=1", "-w", "/job/app", IMAGE, "sh", "-c", boot,
        stdout=subprocess.DEVNULL)
    print(f"deploy: {a.name} is up on the GPU machine: open http://localhost:{a.port} there")


if __name__ == "__main__":
    main()
