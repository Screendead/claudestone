# Client bridge

A client-side Fabric mod for Minecraft Java 26.3 that lets a script drive the game. The script
can join a server, hide the HUD, record with Replay Mod, set a camera path and render it to mp4,
all without the GUI. It is for filming builds. It listens on `127.0.0.1:25599`, and only there.

## The filming profile

The profile is a launcher installation called "Claudestone filming". It uses Fabric loader 0.20.1
and has its own game directory, `~/Library/Application Support/minecraft-claudestone`. Its mods are:

- Fabric API
- Replay Mod
- Litematica and MaLiLib
- Sodium
- this bridge
- Flashback, which is present but disabled as `.jar.disabled`

Two ways to start it:

- **Launcher:** pick "Claudestone filming" in the Minecraft Launcher and press Play. Use this to
  join main, which is online-mode.
- **Without the launcher:** `python -m tools.client_bridge.launch`. This starts the same profile
  signed out, under an offline name. That is enough for singleplayer, replays and renders, but
  not for main.

## Build

```sh
cd tools/client_bridge
gradle build          # Gradle 9.x on JDK 25+; no wrapper is committed
cp build/libs/claudestone-bridge-*.jar "$HOME/Library/Application Support/minecraft-claudestone/mods/"
```

26.x ships unobfuscated, so Loom (`net.fabricmc.fabric-loom` 1.19) needs no mappings. Replay Mod
is a `compileOnly` dependency fetched from Modrinth's Maven. The bridge calls its classes
directly. The game loads the copy of Replay Mod in `mods/`.

## Protocol

Send one JSON object per line, each carrying `token`. Every line gets one JSON line back with
`"ok": true|false`. On first start the mod writes the token to
`<game dir>/claudestone-bridge/token`, and `client.py` reads it from there.

```sh
python -m tools.client_bridge.client status
python -m tools.client_bridge.client hud hidden=true
python -m tools.client_bridge.client keyframes --json '{"camera": [...], "start": 2000}'
```

| cmd | args | does |
|---|---|---|
| `status` | | Screen, world, server, camera pose, HUD, recording, replay and render state |
| `screenshot` | `path` | Saves the frame as a PNG |
| `key` | `key` (`f1`, `enter`, `tab`, `a`...), `action` press/down/up/hold, `ms` | Sends real key input (SDL scancodes) |
| `type` | `text` | Types characters into the focused field |
| `click` | `x`, `y` (GUI-scaled), `button` | Sends a real mouse click |
| `button` | `label` | Presses the open screen's widget whose label starts with this text |
| `option` | `name`, `value` | Sets any `Options` setting by its getter name (`fov`, `gamma`, `renderDistance`, ...) or public field (`pauseOnLostFocus`), then saves |
| `hud` | `hidden` | Hides or shows the HUD, like F1 |
| `close_screen` | | Closes the open screen |
| `connect` / `disconnect` | `address` (default `localhost`) | Quick-joins a server or leaves it. Leaving saves the recording |
| `command` | `command` | Sends a command as the player (never chat) |
| `pose` | `x y z yaw pitch` | Moves the camera: the replay camera in a replay, otherwise the player |
| `record_start` / `record_stop` | | Replay Mod's in-game start and stop buttons |
| `replay_list` / `replay_open` / `replay_close` | `path` (default: the newest) | Lists, opens or closes `.mcpr` replays |
| `keyframes` | `camera: [{t, x, y, z, yaw, pitch, roll?}]`, `time: [{t, replay}]` or `start` | Replaces the camera path. `t` is video time in ms |
| `render` | `output`, `width` 1920, `height` 1080, `fps` 60, `bitrate`, `ffmpeg` | Renders the path to mp4 in the background |
| `render_status` / `render_cancel` | | Reports frames done and total and the state (rendering, done, failed), or cancels |
| `quit` | | Closes any replay, then quits the game |

## Notes

- Replay Mod attaches a recorder whenever the client joins a world. While connected, the
  recording is on unless `record_stop` paused it. A stop followed by a start splits the file
  into `_0` and `_1` parts. The `.mcpr` files are written when the client disconnects.
- `disconnect` turns off Replay Mod's rename dialog, which otherwise waits for a click.
- A render takes over the client thread, so only `status` and `render_status` answer until it
  ends.
- The first two frames of each render show the sky and Replay Mod's path preview instead of the
  path. Moving the camera to the first keyframe beforehand did not help. Trim them with
  `ffmpeg -i in.mp4 -vf "select='gte(n\,2)',setpts=N/60/TB" -r 60 out.mp4`.
- Pass `ffmpeg=/opt/homebrew/bin/ffmpeg` to `render`, because Replay Mod's own search may not
  find Homebrew's copy.
