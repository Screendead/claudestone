"""Start the filming profile without the launcher, signed out (offline name), for bridge work that
needs no online-mode server: singleplayer, replays, renders. Joining main needs the launcher.

    python -m tools.client_bridge.launch [--name ClaudeCam] [--width 1280 --height 720] [--dry-run]

Reads the launcher's version JSONs and libraries under ~/Library/Application Support/minecraft;
the game directory is the filming profile's. Runs under the load level's priority (gentle:
nice 10 + utility QoS); the game's log is <game dir>/logs/latest.log.
"""

import argparse
import json
import platform
import subprocess
import uuid
from pathlib import Path

MC = Path.home() / "Library/Application Support/minecraft"
GAME_DIR = Path.home() / "Library/Application Support/minecraft-claudestone"
VERSION = "fabric-loader-0.20.1-26.3"
LEVEL = Path.home() / "Library/Application Support/ClaudeThrottle/level"


def allowed(rules) -> bool:
    if not rules:
        return True
    ok = False
    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    for r in rules:
        os_ = r.get("os", {})
        if "features" in r:
            match = False
        else:
            match = os_.get("name", "osx") == "osx" and os_.get("arch", arch) in (arch, "aarch64" if arch == "arm64" else arch)
        if match:
            ok = r["action"] == "allow"
    return ok


def lib_path(name: str) -> Path:
    parts = name.split(":")
    group, art, ver = parts[0], parts[1], parts[2]
    cls = f"-{parts[3]}" if len(parts) > 3 else ""
    return MC / "libraries" / group.replace(".", "/") / art / ver / f"{art}-{ver}{cls}.jar"


def load(version: str) -> list[dict]:
    """The version's JSON and every JSON it inherits from, child first."""
    out = []
    while version:
        v = json.loads((MC / "versions" / version / f"{version}.json").read_text())
        out.append(v)
        version = v.get("inheritsFrom")
    return out


def command(name: str, width: int, height: int) -> list[str]:
    chain = load(VERSION)
    base = chain[-1]
    seen, cp = set(), []
    for v in chain:
        for lib in v["libraries"]:
            if not allowed(lib.get("rules")):
                continue
            # A loader library overrides the game's copy of the same artifact.
            parts = lib["name"].split(":")
            art = ":".join(parts[:2] + parts[3:])
            if art in seen:
                continue
            seen.add(art)
            p = lib_path(lib["name"])
            if p.exists():
                cp.append(str(p))
    cp.append(str(MC / "versions" / base["id"] / f"{base['id']}.jar"))
    java = next(
        (MC / "runtime" / base["javaVersion"]["component"]).glob("mac-os*/*/jre.bundle/Contents/Home/bin/java")
    )
    jvm = ["-XstartOnFirstThread", "-Xms2G", "-Xmx4G", f"-Djava.library.path={GAME_DIR / 'natives'}"]
    for v in chain:
        jvm += [a for a in v.get("arguments", {}).get("jvm", []) if isinstance(a, str) and "${" not in a and a != "-cp"]
    game = [
        "--username", name, "--version", VERSION, "--gameDir", str(GAME_DIR),
        "--assetsDir", str(MC / "assets"), "--assetIndex", base["assetIndex"]["id"],
        "--uuid", uuid.uuid3(uuid.NAMESPACE_OID, "OfflinePlayer:" + name).hex, "--accessToken", "0",
        "--versionType", "release", "--width", str(width), "--height", str(height),
    ]
    return [str(java), *jvm, "-cp", ":".join(cp), chain[0]["mainClass"], *game]


def priority() -> list[str]:
    level = LEVEL.read_text().strip() if LEVEL.exists() else "full"
    if level == "paused":
        raise SystemExit("load level is paused: not starting the client")
    if level == "background":
        return ["taskpolicy", "-b"]
    return ["nice", "-n", "10", "taskpolicy", "-c", "utility"] if level == "gentle" else []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default="ClaudeCam")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    cmd = priority() + command(a.name, a.width, a.height)
    if a.dry_run:
        print(" ".join(cmd))
        return 0
    log = open(GAME_DIR / "launch.log", "w")
    p = subprocess.Popen(cmd, cwd=GAME_DIR, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    print(f"started pid {p.pid}; output in {GAME_DIR / 'launch.log'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
