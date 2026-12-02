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
GAP = 2.0  # seconds between shots in the recording
LEAD = 4.0  # the replay's first seconds, before the world has reached it
PLAYER = "Screendead"
VANTAGE = "180 30 1680 0 0"  # under the site's ground: every build's chunks reach the client, and the recorded player stays out of shot


def wait_for(b: Bridge, pred, limit: float, what: str) -> dict:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        s = b("status")
        if pred(s):
            return s
        time.sleep(1)
    raise SystemExit(f"timed out waiting for {what}: {s}")


def record() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    r = Rcon()
    with Bridge() as b:
        if not b("status").get("in_world"):
            b("connect", address="localhost")
            wait_for(b, lambda s: s.get("in_world"), 90, "the world")
        b("hud", hidden=True)
        mode = r.cmd(f"data get entity {PLAYER} playerGameType")
        r.cmd(f"gamemode spectator {PLAYER}")
        r.cmd(f"tp {PLAYER} {VANTAGE}")
        r.cmd("tick rate 20")
        time.sleep(8)  # chunks arrive
        b("record_start")
        t0 = time.monotonic()
        time.sleep(LEAD)
        windows = {}
        try:
            for shot in showcase.shots():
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
            b("record_stop")
            time.sleep(3)
            replay = max(r for r in b("replay_list")["replays"] if r.endswith(".mcpr"))
            SESSION.write_text(json.dumps({"_meta": {"replay": replay}, **windows}, indent=1))
            game = mode.rsplit(" ", 1)[-1]
            # spectator at the start means an earlier run was cut short before it could restore the player;
            # restored before leaving, since an offline player's game mode can't be set
            r.cmd(f"gamemode {['survival', 'creative', 'adventure', 'creative'][int(game)] if game.isdigit() else 'creative'} {PLAYER}")
            b("disconnect")
    return 0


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
        out.append({"t": int(t * 1000), "x": x, "y": y, "z": z, "yaw": yaw, "pitch": pitch})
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
    sys.exit(record() if cmd == "record" else render(rest))
