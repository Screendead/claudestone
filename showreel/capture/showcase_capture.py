#!/usr/bin/env python3
"""Record the showcase shots on this Mac: the client here, spectating capture.py's camera entity,
and ffmpeg (avfoundation) grabbing the screen.

    .venv/bin/python showreel/capture/showcase_capture.py [--dry-run] shoot [ID...] | trim | test-grab

Needs: the Mac's Minecraft client joined to main as the only player, fullscreen, HUD hidden (F1),
and Screen Recording allowed for the process that runs this. Raw clips go to
showreel/out/capture/raw/<ID>.mp4 (+ .json sidecar, as capture.py writes), trimmed ones to
showreel/out/footage/showcase/<ID>.mp4 at 60 fps, real speed. Then the cut (from showreel/):

    node scripts/showcase-prep.mjs && npx remotion render src/showcase/index.ts Showcase out/showcase.mp4 \
      --concurrency=2 --crf=18 --browser-executable="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
"""

import argparse
import json
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import capture as cap  # noqa: E402
import showcase  # noqa: E402

FFMPEG = cap.LOCAL_FFMPEG
OUT = cap.FOOTAGE / "showcase"
SCREEN = "Capture screen 0"
FPS = 60


def screen_size() -> tuple[int, int]:
    out = subprocess.run(["system_profiler", "SPDisplaysDataType"], capture_output=True, text=True).stdout
    m = re.search(r"Resolution: (\d+) x (\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m else (3456, 2234)


def crop_filter() -> str:
    """The largest centred 16:9 part of the screen, scaled to 1080p. A notched display shows a
    fullscreen game below the notch, so the top band is dropped before centring."""
    w, h = screen_size()
    notch = 74 if (w, h) in ((3456, 2234), (3024, 1964)) else 0
    h_use = h - notch
    ch = min(h_use, w * 9 // 16) // 2 * 2
    cw = min(w, ch * 16 // 9) // 2 * 2
    return f"crop={cw}:{ch}:{(w - cw) // 2}:{notch + (h_use - ch) // 2},scale=1920:1080:flags=lanczos"


class LocalRec:
    """The parts of capture.Desktop that record_shot uses, for a recorder on this Mac."""

    def __init__(self):
        self.proc = None

    def start_recording(self, shot_id: str, mode: str, seconds: int) -> str:
        path = cap.RAW / f"{shot_id}.mp4"
        cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "avfoundation", "-capture_cursor", "0",
               "-framerate", str(FPS), "-i", f"{SCREEN}:none", "-vf", crop_filter(), "-r", str(FPS),
               "-c:v", "h264_videotoolbox", "-b:v", "40M", "-pix_fmt", "yuv420p", "-g", str(FPS),
               "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-t", str(seconds), str(path)]
        if cap.DRY:
            cap.say("  [local] " + " ".join(cmd))
            return str(path)
        path.unlink(missing_ok=True)
        self.log = open(cap.RAW / f"{shot_id}.ffmpeg.log", "w")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=self.log, stderr=self.log)
        return str(path)

    def size(self, path: str) -> int:
        p = Path(path)
        return p.stat().st_size if p.exists() else 0

    def kill_ffmpeg(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def ffmpeg_running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def delete_task(self, task: str) -> None:
        pass

    def toggle_f1(self) -> None:
        pass  # the HUD is hidden by hand (or computer-use) before the run


def all_shots() -> dict:
    return {s.id: s for s in showcase.shots()}


def cmd_shoot(args) -> int:
    shots = all_shots()
    ids = [i.upper() for i in args.ids] or list(shots)
    if unknown := [i for i in ids if i not in shots]:
        cap.say(f"unknown {unknown}; known {list(shots)}")
        return 1
    world = cap.World()
    players = world.players()
    if cap.DRY and len(players) != 1:
        players = ["Camera"]
    if len(players) != 1:
        cap.say(f"need exactly one player online (the Mac's client), found {players}")
        return 1
    player = players[0]
    rec = LocalRec()
    cap.RAW.mkdir(parents=True, exist_ok=True)
    failed = []
    with cap.hold_locks([]):
        was_running = cap.watch.running()
        t = re.search(r"is at (\d+)", world.ro("time query day"))
        saved_time = int(t.group(1)) if t else showcase.DAY
        me = cap.player_state(world, player)
        state = {"rate": 20.0, "player": player}
        camera_up = False
        try:
            if was_running:
                cap.run_watch("stop")
            world.cmd(f"gamemode spectator {player}")
            world.cmd(f"kill @e[tag={cap.CAMERA_TAG}]")
            world.cmd(f"execute at {player} run summon item_display ~ ~ ~ {{Tags:[\"{cap.CAMERA_TAG}\"],teleport_duration:0}}")
            cap.sleep(0.6)
            world.cmd(f"spectate {cap.CAMERA} {player}")
            camera_up = True
            for i in ids:
                s = shots[i]
                cap.say(f"== {s.id} {s.title} ({s.keyframes[-1][0]:.0f} s)")
                try:
                    reset(world)
                    cap.shoot_one(rec, world, s, state)
                except Exception as e:  # noqa: BLE001
                    failed.append(i)
                    cap.say(f"  {i} FAILED: {e}")
                    rec.kill_ffmpeg()
        finally:
            reset(world)
            cap.restore(rec, world, player, me, saved_time, False, camera_up, was_running)
    cap.say("failed: " + ", ".join(failed) if failed else "all recorded; next: trim")
    return 1 if failed else 0


def reset(world) -> None:
    """Every input off, so each shot starts from the closed (retracted) build."""
    for _, spec, off in showcase.layout():
        world.cmd(showcase.drive_cmd(spec, off, False))


def cmd_trim(args) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    status = 0
    for sid in all_shots():
        raw, side = cap.RAW / f"{sid}.mp4", cap.RAW / f"{sid}.json"
        if not raw.exists() or not side.exists():
            continue
        m = json.loads(side.read_text())["marks"]
        a, b = m["run_start"], m["run_end"]
        cmd = [FFMPEG, "-y", "-loglevel", "error", "-ss", f"{a:.3f}", "-i", str(raw), "-t", f"{b - a:.3f}",
               "-an", "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p",
               "-r", str(FPS), str(OUT / f"{sid}.mp4")]
        if cap.DRY:
            cap.say("  [local] " + " ".join(cmd))
            continue
        p = subprocess.run(["nice", "-n", "10", *cmd], capture_output=True, text=True)
        cap.say(f"{sid}: {b - a:.1f} s" + (f" FAILED {p.stderr[-300:]}" if p.returncode else ""))
        status |= p.returncode
    return status


def cmd_test_grab(args) -> int:
    """2 s of screen into out/capture/raw/_test.mp4 and a still, to check permission and crop."""
    cap.RAW.mkdir(parents=True, exist_ok=True)
    rec = LocalRec()
    path = rec.start_recording("_test", "", 2)
    if cap.DRY:
        return 0
    rec.proc.wait(30)
    still = cap.RAW / "_test.png"
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-ss", "1", "-i", path, "-frames:v", "1", str(still)])
    cap.say(f"{path}: {rec.size(path)} bytes; still {still}")
    return 0 if rec.size(path) > 0 else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("shoot")
    s.add_argument("ids", nargs="*")
    sub.add_parser("trim")
    sub.add_parser("test-grab")
    args = ap.parse_args(argv)
    cap.DRY = args.dry_run
    return {"shoot": cmd_shoot, "trim": cmd_trim, "test-grab": cmd_test_grab}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
