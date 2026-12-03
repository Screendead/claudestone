"""Create, start, stop and list the satellite test servers:

    python -m scripts.servers {start,stop,status,idle} [laptop|docker|all]
    python -m scripts.servers init

`init` sets up the main server in a fresh clone: server/server.properties from the
satellite image's template (flat world, RCON with a new random password, the settings the
harness needs) with main's distances and ports. It never overwrites an existing file. The
server jar and accepting Mojang's EULA stay the user's steps; once both are done, init
starts the server and sets the world's gamerules.

`laptop` is sat1..sat6, `docker` dsat1..dsat6 on the desktop (redstone/docker_sats.py);
start and stop default to laptop, status to all. `start` is idempotent: it creates
missing satellite directories from the main server's files and starts any satellite
whose RCON is down. The main server is never touched. `idle` stops the dsats unused for
docker_sats.IDLE_MINUTES.
"""

import re
import secrets
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from redstone import docker_sats, watch
from redstone.harness import _rcon_up, ensure_server
from redstone.rcon import Rcon
from redstone.servers import MAIN, ROOT, SATELLITES, Server

TEMPLATE = ROOT.parent / "docker" / "satellite" / "server.properties"
SERVER_DOWNLOAD = "https://www.minecraft.net/en-us/download/server"

# The minimum ChunkMap.setServerViewDistance allows.
DISTANCE = 2
GAMERULES = {"advance_time": "false", "advance_weather": "false", "spawn_mobs": "false"}


def _set(text: str, values: dict) -> str:
    for key, value in values.items():
        text, n = re.subn(rf"^{re.escape(key)}=.*$", f"{key}={value}", text, flags=re.M)
        assert n == 1, key
    return text


def properties(sat: Server) -> str:
    return _set((MAIN.dir / "server.properties").read_text(), {
        "server-port": sat.port, "query.port": sat.port, "rcon.port": sat.rcon_port,
        "view-distance": DISTANCE, "simulation-distance": DISTANCE, "max-players": 1})


def create(sat: Server) -> None:
    sat.dir.mkdir(parents=True, exist_ok=True)
    # The bundler jar unpacks libraries/ and versions/ next to itself; sharing main's
    # means it finds them already there.
    for name in ("server.jar", "libraries", "versions"):
        link = sat.dir / name
        if not link.exists():
            link.symlink_to(MAIN.dir / name)
    for name in ("eula.txt", "ops.json", "whitelist.json"):
        if not (sat.dir / name).exists() and (MAIN.dir / name).exists():
            shutil.copy(MAIN.dir / name, sat.dir / name)
    (sat.dir / "server.properties").write_text(properties(sat))


def init() -> None:
    props = MAIN.dir / "server.properties"
    MAIN.dir.mkdir(exist_ok=True)
    if props.exists():
        print(f"{props} exists; left as it is")
    else:
        # Main is the world players join and watch: a player's view reaches far, but every
        # plot is forceloaded, so simulation distance would only add empty chunks per tick.
        props.write_text(_set(TEMPLATE.read_text(), {
            "server-port": MAIN.port, "query.port": MAIN.port, "rcon.port": MAIN.rcon_port,
            "rcon.password": secrets.token_urlsafe(18), "view-distance": 32, "simulation-distance": 8,
            "max-players": 10}))
        print(f"wrote {props} (RCON password generated; whitelist on: `whitelist add <you>` to join)")
    missing = []
    if not (MAIN.dir / "server.jar").exists():
        missing.append(f"put the Minecraft Java 26.3 server jar at {MAIN.dir / 'server.jar'} ({SERVER_DOWNLOAD})")
    eula = MAIN.dir / "eula.txt"
    if not (eula.exists() and re.search(r"^eula=true$", eula.read_text(), re.M)):
        missing.append(f"read https://aka.ms/MinecraftEULA and, if you accept it, write eula=true to {eula}")
    if missing:
        print("then:\n" + "\n".join(f"  - {m}" for m in missing) + "\nand run `python -m scripts.servers init` again")
        return
    was_up = _rcon_up(MAIN.rcon_port)
    if not was_up:
        print("starting the main server (the first start generates the world, up to a minute or two)")
    ensure_server(MAIN)
    r = Rcon(port=MAIN.rcon_port)
    try:
        for rule, value in GAMERULES.items():
            r.cmd(f"gamerule {rule} {value}")
    finally:
        r.close()
    print(f"main server {'was already' if was_up else 'is'} up on RCON port {MAIN.rcon_port}; gamerules set")


def start(sat: Server) -> str:
    create(sat)
    was_up = _rcon_up(sat.rcon_port)
    began = time.time()
    ensure_server(sat)
    r = Rcon(port=sat.rcon_port)
    try:
        for rule, value in GAMERULES.items():
            out = r.cmd(f"gamerule {rule} {value}")
            if "set to" not in out and "already" not in out.lower():
                raise RuntimeError(f"{sat.name} gamerule {rule}: {out}")
    finally:
        r.close()
    return f"{sat.name}: {'already up' if was_up else f'started in {time.time() - began:.0f}s'}"


def stop(sat: Server) -> str:
    if not _rcon_up(sat.rcon_port):
        return f"{sat.name}: down"
    r = Rcon(port=sat.rcon_port)
    try:
        r.cmd("stop")
    except Exception:
        pass  # the server may drop the connection as it shuts down
    deadline = time.time() + 60
    while _rcon_up(sat.rcon_port) and time.time() < deadline:
        time.sleep(0.5)
    return f"{sat.name}: {'stopped' if not _rcon_up(sat.rcon_port) else 'still up'}"


def status(sat: Server) -> str:
    return f"{sat.name}: {'up' if _rcon_up(sat.rcon_port) else 'down'}  rcon {sat.rcon_port}  {sat.dir}"


ACTIONS = {"start": start, "stop": stop, "status": status}
KINDS = ("laptop", "docker", "all")


def main(argv: list[str]) -> None:
    name = argv[0] if argv else "status"
    if name == "init":
        return init()
    which = argv[1] if len(argv) > 1 else "all" if name == "status" else "laptop"
    if name not in (*ACTIONS, "idle") or which not in KINDS:
        raise SystemExit(f"usage: python -m scripts.servers {{{','.join(ACTIONS)},idle}} [{'|'.join(KINDS)}] | init")
    if name == "idle":
        print("\n".join(docker_sats.stop_idle()) or "no idle docker satellites")
        return
    jobs = []
    if which in ("laptop", "all"):
        jobs += [lambda sat=sat: ACTIONS[name](sat) for sat in SATELLITES]
    if which in ("docker", "all"):
        if docker_sats.HOST is None:
            print("docker: no host (REDSTONE_DOCKER_HOST or server/docker_host)")
        elif docker_sats.reachable():
            jobs += [getattr(sat, name) for sat in docker_sats.DOCKER_SATELLITES]
        else:
            print("docker: desktop unreachable")
    with ThreadPoolExecutor(max(1, len(jobs))) as pool:
        for line in pool.map(lambda job: job(), jobs):
            print(line)
    if name == "start" and which != "docker" and _rcon_up(MAIN.rcon_port) and watch.autostart():
        print("watch director started")


if __name__ == "__main__":
    main(sys.argv[1:])
