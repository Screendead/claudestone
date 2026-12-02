#!/usr/bin/env python3
"""Cut the Replay Mod showcase renders (out/replay/<shot>.mp4) into one video: a title, each build's four
angles with its name on the first, an end card. Text is drawn by Pillow; ffmpeg overlays and joins.

    .venv/bin/python showreel/capture/replay_cut.py   # -> showreel/out/replay/showcase.mp4
"""
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "showreel" / "out" / "replay"
WORK = SRC / "cut"
FFMPEG = "/opt/homebrew/bin/ffmpeg"
FONT = "/System/Library/Fonts/Avenir Next.ttc"
W, H, FPS = 1920, 1080, 60

BUILDS = [
    ("C21", "2x2 piston door", "designed by Claude's solver from the doorway alone", 1.0),
    ("C24", "2x2 piston door", "found by Claude's search, run on its own simulator", 1.0),
    ("P33", "3x3 piston door", "one block thick", 1.0),
    ("X4", "4-block upward extender", "every piston and wire below the floor", 2.0),
]
ANGLES = ["F", "O", "C", "B"]
SKIP = {"C21F": 1.8}  # seconds before the world had reached the client at the recording's start


def font(size, bold=False):
    return ImageFont.truetype(FONT, size, index=0 if bold else 2)  # Avenir Next: 0 bold, 2 regular (measured)


def card(path: Path, lines: list[tuple[str, int, bool]]) -> None:
    im = Image.new("RGB", (W, H), (12, 12, 14))
    d = ImageDraw.Draw(im)
    heights = [font(s, b).getbbox(t)[3] for t, s, b in lines]
    y = (H - sum(heights) - 40 * (len(lines) - 1)) // 2
    for (t, s, b), h in zip(lines, heights):
        f = font(s, b)
        d.text(((W - d.textlength(t, font=f)) // 2, y), t, font=f, fill=(236, 236, 236))
        y += h + 40
    im.save(path)


def label(path: Path, title: str, sub: str) -> None:
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    x, y = 90, H - 190
    d.rectangle((x - 30, y - 24, x + 30 + max(d.textlength(title, font=font(54, True)),
                                               d.textlength(sub, font=font(34))), y + 120), fill=(0, 0, 0, 110))
    d.text((x, y), title, font=font(54, True), fill=(255, 255, 255, 255))
    d.text((x, y + 66), sub, font=font(34), fill=(225, 225, 225, 255))
    im.save(path)


def run(args: list[str]) -> None:
    subprocess.run([FFMPEG, "-loglevel", "error", "-y", *args], check=True)


def main() -> int:
    WORK.mkdir(exist_ok=True)
    parts = []
    card(WORK / "title.png", [("CLAUDESTONE", 120, True), ("Redstone designed, simulated and tested by Claude", 44, False)])
    card(WORK / "end.png", [("Everything here was made this week", 52, True),
                            ("by Claude, on its own simulator, checked against the real game", 40, False)])
    for name, secs in (("title", 3.5), ("end", 4.0)):
        run(["-loop", "1", "-t", str(secs), "-i", str(WORK / f"{name}.png"), "-vf",
             f"fps={FPS},format=yuv420p,fade=in:0:{FPS // 2},fade=out:st={secs - 0.5}:d=0.5",
             "-c:v", "libx264", "-crf", "18", str(WORK / f"{name}.mp4")])
    parts.append(WORK / "title.mp4")
    for key, title, sub, speed in BUILDS:
        label(WORK / f"{key}_label.png", title, sub)
        for i, a in enumerate(ANGLES):
            src, out = SRC / f"{key}{a}.mp4", WORK / f"{key}{a}.mp4"
            v = f"setpts=PTS/{speed},fps={FPS}"
            ss = ["-ss", str(SKIP[key + a])] if key + a in SKIP else []
            if i == 0:
                run([*ss, "-i", str(src), "-loop", "1", "-i", str(WORK / f"{key}_label.png"), "-filter_complex",
                     f"[0:v]{v}[b];[1:v]format=rgba,fade=in:st=0.6:d=0.5:alpha=1,fade=out:st=4.5:d=0.6:alpha=1[l];"
                     f"[b][l]overlay=shortest=1,format=yuv420p", "-an", "-c:v", "libx264", "-crf", "18", str(out)])
            else:
                run([*ss, "-i", str(src), "-vf", f"{v},format=yuv420p", "-an", "-c:v", "libx264", "-crf", "18", str(out)])
            parts.append(out)
    parts.append(WORK / "end.mp4")
    (WORK / "list.txt").write_text("".join(f"file '{p}'\n" for p in parts))
    final = SRC / "showcase.mp4"
    run(["-f", "concat", "-safe", "0", "-i", str(WORK / "list.txt"), "-c:v", "libx264", "-crf", "18",
         "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(final)])
    print(final)
    return 0


if __name__ == "__main__":
    sys.exit(main())
