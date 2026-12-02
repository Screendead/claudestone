"""Talk to the client bridge mod: one JSON command per line on 127.0.0.1:25599, one JSON reply.

    python -m tools.client_bridge.client <cmd> [key=value ...]
    python -m tools.client_bridge.client status
    python -m tools.client_bridge.client hud hidden=true
    python -m tools.client_bridge.client key key=f1 action=press
    python -m tools.client_bridge.client keyframes --json '{"camera": [...], "time": [...]}'

Values are parsed as JSON where they parse (numbers, true/false, lists), else kept as strings.
The token is read from <game dir>/claudestone-bridge/token; the game dir is
$CLIENT_BRIDGE_GAME_DIR, else the filming profile's.
"""

import json
import os
import socket
import sys
from pathlib import Path

PORT = 25599
GAME_DIR = Path(
    os.environ.get("CLIENT_BRIDGE_GAME_DIR", Path.home() / "Library/Application Support/minecraft-claudestone")
)


def token() -> str:
    return (GAME_DIR / "claudestone-bridge" / "token").read_text().strip()


class Bridge:
    def __init__(self, timeout: float = 30.0):
        self.sock = socket.create_connection(("127.0.0.1", PORT), timeout=timeout)
        self.file = self.sock.makefile("rw", encoding="utf-8", newline="\n")
        self.token = token()

    def __call__(self, cmd: str, **args) -> dict:
        self.file.write(json.dumps({"token": self.token, "cmd": cmd, **args}) + "\n")
        self.file.flush()
        line = self.file.readline()
        if not line:
            raise ConnectionError("bridge closed the connection")
        return json.loads(line)

    def close(self) -> None:
        self.file.close()
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def parse_value(v: str):
    try:
        return json.loads(v)
    except ValueError:
        return v


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    args: dict = {}
    i = 0
    while i < len(rest):
        if rest[i] == "--json":
            args.update(json.loads(rest[i + 1]))
            i += 2
            continue
        k, _, v = rest[i].partition("=")
        args[k] = parse_value(v)
        i += 1
    with Bridge() as b:
        reply = b(cmd, **args)
    print(json.dumps(reply, indent=1))
    return 0 if reply.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
