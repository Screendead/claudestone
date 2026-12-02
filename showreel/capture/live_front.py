#!/usr/bin/env python3
"""Each build's front shot, recorded live: the fullscreen client here holds still at the shot's first pose
while the door cycles, and ffmpeg grabs the screen with no audio. Then one silent clip per build.

    .venv/bin/python showreel/capture/live_front.py shoot [ID...]   # -> out/live/raw/<ID>.mp4
    .venv/bin/python showreel/capture/live_front.py cut             # -> out/live/<name>.mp4

Needs the "Claudestone filming" client joined to main (fullscreen) and Screen Recording for this process.
"""
import json
import signal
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
from replay_shoot import PLAYER, SURFACE, camera, targets  # noqa: E402
from showcase_capture import FFMPEG, SCREEN, crop_filter  # noqa: E402
from tools.client_bridge.client import Bridge  # noqa: E402

OUT = ROOT / "showreel" / "out" / "live"
RAW = OUT / "raw"
SETTLE = 3.0  # after the move, for the chunks around the build to finish drawing
PRE, POST = 1.0, 1.5  # recorded before the first drive and after the shot's end
NAMES = {"P33F": "3x3-piston-door", "X4F": "4-block-extender", "C21F": "2x2-piston-door"}


def shoot(only: list[str]) -> int:
    RAW.mkdir(parents=True, exist_ok=True)
    r, aims = Rcon(), targets()
    todo = [s for s in showcase.shots() if s.id in (only or NAMES)]
    with Bridge() as b:
        if not b("status").get("in_world"):
            raise SystemExit("the client is not in a world")
        b("hud", hidden=True)
        r.cmd(f"gamemode spectator {PLAYER}")
        r.cmd("tick rate 20")
        meta = {}
        try:
            for shot in todo:
                p = camera(shot, aims[shot.id])[0]  # y is the feet: the eye is EYE above it
                r.cmd(f"tp {PLAYER} {p['x']:.3f} {p['y']:.3f} {p['z']:.3f} {p['yaw']:.2f} {p['pitch']:.2f}")
                time.sleep(SETTLE)
                out = RAW / f"{shot.id}.mp4"
                rec = subprocess.Popen(
                    [FFMPEG, "-y", "-loglevel", "error", "-f", "avfoundation", "-capture_cursor", "0",
                     "-framerate", "60", "-i", f"{SCREEN}:none", "-vf", crop_filter(), "-r", "60", "-an",
                     "-c:v", "h264_videotoolbox", "-b:v", "40M", "-pix_fmt", "yuv420p", str(out)],
                    stdin=subprocess.PIPE, stderr=open(RAW / f"{shot.id}.log", "w"))
                t0 = time.monotonic()
                time.sleep(PRE)
                start = time.monotonic() - t0
                for t, _, cmd in sorted((a for a in shot.actions if a[1] == "rcon"), key=lambda a: a[0]):
                    time.sleep(max(0.0, start + t - (time.monotonic() - t0)))
                    r.cmd(cmd)
                dur = shot.keyframes[-1][0]
                time.sleep(max(0.0, start + dur + POST - (time.monotonic() - t0)))
                rec.send_signal(signal.SIGINT)
                rec.wait(20)
                meta[shot.id] = {"start": start, "duration": dur}
                print(f"{shot.id}: {out} ({out.stat().st_size // 1_000_000} MB)", flush=True)
        finally:
            r.cmd(f"gamemode creative {PLAYER}")
            r.cmd(f"tp {PLAYER} {SURFACE}")
            (RAW / "shots.json").write_text(json.dumps(meta, indent=1))
    return 0


def cut() -> int:
    meta = json.loads((RAW / "shots.json").read_text())
    for sid, m in meta.items():
        # Discord's free upload limit is 10 MB: about 7 Mbit/s for these few seconds
        out = OUT / f"{NAMES[sid]}.mp4"
        ss, t = max(0.0, m["start"] - 0.5), m["duration"] + 1.5
        subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-ss", f"{ss:.2f}", "-i", str(RAW / f"{sid}.mp4"),
                        "-t", f"{t:.2f}", "-an", "-c:v", "libx264", "-preset", "slow", "-crf", "20",
                        "-maxrate", "7M", "-bufsize", "14M", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                        str(out)], check=True)
        print(f"{out} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    cmd, rest = sys.argv[1], sys.argv[2:]
    sys.exit(shoot(rest) if cmd == "shoot" else cut())
