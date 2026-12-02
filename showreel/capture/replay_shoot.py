#!/usr/bin/env python3
"""The showcase shots through Replay Mod: one recorded session on main, then one smooth render per shot.

    .venv/bin/python showreel/capture/replay_shoot.py record     # joins main, records every shot's door cycles
    .venv/bin/python showreel/capture/replay_shoot.py render [ID...]   # renders shots from the newest replay

The client is the "Claudestone filming" profile with the client bridge (tools/client_bridge). Recording writes
out/replay/session.json: each shot's start in replay time (ms). Rendering lays each shot's camera path (the
showcase's own path, sampled every SAMPLE s) and a time path over its window, then waits for the mp4.
"""
import json
import math
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import showcase  # noqa: E402
from redstone.rcon import Rcon  # noqa: E402
from tools.client_bridge.client import Bridge  # noqa: E402

OUT = ROOT / "showreel" / "out" / "replay"
SESSION = OUT / "session.json"
SAMPLE = 0.5
EYE = 1.62  # Replay Mod's camera sees from this far above the position it is given
GAP = 2.0  # seconds between shots in the recording
LEAD = 4.0  # the replay's first seconds, before the world has reached it
PLAYER = "Screendead"
SURFACE = "180 57 1640 0 0"
VANTAGE = "180 30 1680 0 0"  # under the site's ground: every build's chunks reach the client, and the recorded player stays out of shot


def wait_for(b: Bridge, pred, limit: float, what: str) -> dict:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        s = b("status")
        if pred(s):
            return s
        time.sleep(1)
    raise SystemExit(f"timed out waiting for {what}: {s}")


def record(only: list[str]) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    r = Rcon()
    with Bridge() as b:
        if b("status").get("in_world"):
            leave(b)
        # A replay that began with the player joining in spectator mode inside the ground played back with
        # undecodable packets, so a throwaway join first puts the player in creative on the surface.
        stray = set(b("replay_list")["replays"])
        join(b)
        r.cmd(f"gamemode creative {PLAYER}")
        r.cmd(f"tp {PLAYER} {SURFACE}")
        time.sleep(2)
        leave(b)
        # Replay Mod records from the moment of joining, so replay time is counted from this join
        before = set(b("replay_list")["replays"])
        for f in before - stray:
            subprocess.run(["trash", f], check=False)
        t0 = join(b)
        b("hud", hidden=True)
        r.cmd(f"gamemode spectator {PLAYER}")
        r.cmd("tick rate 20")
        time.sleep(LEAD)
        windows = {}
        try:
            centres = {e.key: showcase.watch.centre(showcase.world_box(spec, off)) for e, spec, off in showcase.layout()}
            for shot in [s for s in showcase.shots() if not only or s.id in only]:
                # park the player under this build: the client only receives changes in chunks it can see
                cx, _, cz = centres[shot.id[:-1]]
                r.cmd(f"tp {PLAYER} {cx:.1f} 30 {cz:.1f}")
                time.sleep(3)
                start = time.monotonic() - t0
                acts = sorted((a for a in shot.actions if a[1] == "rcon"), key=lambda a: a[0])
                for t, _, cmd in acts:
                    time.sleep(max(0.0, start + t - (time.monotonic() - t0)))
                    r.cmd(cmd)
                dur = shot.keyframes[-1][0]
                time.sleep(max(0.0, start + dur - (time.monotonic() - t0)))
                windows[shot.id] = {"start_ms": int(start * 1000), "duration_ms": int(dur * 1000)}
                print(f"{shot.id}: {start:.1f}-{start + dur:.1f} s", flush=True)
                time.sleep(GAP)
        finally:
            # back to creative on the surface before leaving: an offline player can't be changed
            r.cmd(f"gamemode creative {PLAYER}")
            r.cmd(f"tp {PLAYER} {SURFACE}")
            time.sleep(1)
            leave(b)
            # the .mcpr is written once the connection has closed and Replay Mod has finished saving
            end, fresh = time.monotonic() + 120, []
            while time.monotonic() < end and not fresh:
                time.sleep(2)
                fresh = [f for f in b("replay_list")["replays"] if f.endswith(".mcpr") and f not in before]
            SESSION.write_text(json.dumps({"_meta": {"replay": max(fresh) if fresh else None}, **windows}, indent=1))
    return 0


def join(b: Bridge) -> float:
    b("connect", address="localhost")
    t = time.monotonic()
    wait_for(b, lambda s: s.get("in_world"), 90, "the world")
    return t


def leave(b: Bridge) -> None:
    b("disconnect")
    wait_for(b, lambda s: not s.get("in_world"), 60, "leaving")
    time.sleep(3)


def targets() -> dict:
    """Each shot's aim point: the centre of the box its path was fitted to."""
    out = {}
    for e, spec, off in showcase.layout():
        for sfx, _, frame, *_ in showcase.ANGLES:
            box = showcase.frame_box(spec, off) if frame == "whole" else showcase.focus_box(spec, off)
            out[f"{e.key}{sfx}"] = showcase.watch.centre(box)
    return out


def camera(shot, aim) -> list[dict]:
    keys, dur = shot.keyframes, shot.keyframes[-1][0]
    n = max(2, int(dur / SAMPLE))
    out = []
    for i in range(n + 1):
        t = dur * i / n
        x, y, z, _, _ = showcase_pose(keys, t)
        dx, dy, dz = aim[0] - x, aim[1] - y, aim[2] - z
        yaw = math.degrees(math.atan2(-dx, dz))
        pitch = -math.degrees(math.atan2(dy, math.hypot(dx, dz)))
        out.append({"t": int(t * 1000), "x": x, "y": y - EYE, "z": z, "yaw": yaw, "pitch": pitch})
    return out


def showcase_pose(keys, t):
    import shots as shotlib
    return shotlib.pose_at(keys, t)


def render(ids: list[str]) -> int:
    windows = json.loads(SESSION.read_text())
    meta = windows.pop("_meta")
    aims = targets()
    todo = [s for s in showcase.shots() if s.id in windows and (not ids or s.id in ids)]
    with Bridge(timeout=120) as b:
        # the session's own replay: Replay Mod also records every other join, and rewrites a replay when edited
        b("replay_open", path=meta["replay"])
        wait_for(b, lambda s: s.get("replay_open"), 120, "the replay")
        b("hud", hidden=True)
        for shot in todo:
            w = windows[shot.id]
            cam = camera(shot, aims[shot.id])
            b("keyframes", camera=cam, time=[{"t": 0, "replay": w["start_ms"]},
                                              {"t": cam[-1]["t"], "replay": w["start_ms"] + w["duration_ms"]}])
            path = OUT / f"{shot.id}.mp4"
            b("render", output=str(path), width=1920, height=1080, fps=60)
            wait_for(b, lambda s: s.get("render", {}).get("state") == "rendering", 60, f"{shot.id} to start")
            s = wait_for(b, lambda s: s.get("render", {}).get("state") in ("done", "failed"), 1800, f"{shot.id}")
            print(f"{shot.id}: {s['render'].get('state')} {path}", flush=True)
            if s["render"].get("state") != "done":
                return 1
            wait_for(b, lambda s: s.get("replay_open"), 120, "the replay after rendering")
        b("replay_close")
    return 0


if __name__ == "__main__":
    cmd, rest = sys.argv[1], sys.argv[2:]
    sys.exit(record(rest) if cmd == "record" else render(rest))
