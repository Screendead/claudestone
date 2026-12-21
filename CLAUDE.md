# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Vanilla Minecraft Java (26.3) redstone builds, designed in Python, tested tick by tick
on a real headless server over RCON, and shipped as a data pack that places the exact
tested blocks. It is not a mod. The goal is to turn a sentence like "two numbers on levers,
a button, the sum on a 7-segment display" into a proven, paste-able build.

## How work is done

`CONSTITUTION.md` (Jack, 2026-11-20) governs how work is run: one owner per piece, done means impeccable in the
game, no oversight layers (machine-checkable finish lines and one fresh-context look are the owner's tools), and
the eye over tests; tests guard only what the eye cannot see (ticks, glitches,
traits, mechanics, wins, harness rules) and the suite stays fast. The `constitution-audit` workflow
(`.claude/workflows/constitution-audit.js`) brings the code back into line; its branches go up as PRs for Jack.

## Commands

```sh
source .venv/bin/activate              # pip install -e . (extras: render, search, parallel)
pytest                                   # everything; starts the server if RCON is down
pytest "tests/test_library.py::test_spec[latch::holds a 1 when locked]"   # one spec test
REDSTONE_PLOT=main pytest tests/test_library.py   # every test in main instead of each spec's plot
pytest -n 4 tests/test_library.py -k <spec>       # a spec's tests on up to 4 idle satellites at once (pytest-xdist)
python -m scripts.retest <plot>... [--spec NAME]... [--failed] [-k EXPR] [--trace] [--game]   # a plot's (main: no-plot) or named specs, each in its plot; --failed: last result failed
pytest tests/test_generated.py tests/test_devices.py tests/test_traits.py  # no server needed
python -m scripts.generate               # rewrite generated library files
python -m scripts.package two_digit_adder   # dist/<name>/ + .zip data pack
python -m scripts.plots                  # redraw plot borders and labels in the world
python -m scripts.lint [<spec>]          # offline checks, whole library by default
python -m scripts.try <spec> [--test NAME]... [--trace] [--game]   # lint + run on a satellite; --game: on the in-memory game here (REDSTONE_SERVER=game)
REDSTONE_SPEC_PATH=<dir> python -m scripts.try <spec>   # also find specs in <dir> (laid out like library/, plot from the folder name, not in INDEX.md)
python -m scripts.look {trace <spec> <test> [--cells a,b] [--from T --to T] [--levels],world <plot> [--y N]}   # read a trace or the live blocks
python -m scripts.why <spec> [<test>] {"<question>",--cell x,y,z|name [--tick T] [--why-not],--first-diff <spec>}   # cause chain on redsim
python -m scripts.duty <spec> [--test T] [--json FILE|-]   # each block's jobs (powers, conducts, supports, moved, ...); one-job blocks
python -m tools.plane_door PICTURE.txt > <spec>.redstone.yaml   # a one-plane door spec (or sketch with holes) from a text picture of the plane
python -m scripts.grade <spec> [--test T] [--all] [--json]   # a door's door_cycle trace against docs/rules: categories, ranking figures, implied categories, open points
python -m scripts.patterns [<name> | --for <spec> | --score <spec>... | --check]   # the pattern book (docs/PATTERNS.md): multi-duty idioms, and which fit a spec's one-job blocks
python -m scripts.why_check --sat dsatN <spec>...   # redsim's causal log against the microscope's update order
python -m scripts.timing <spec> [--test T] [--png F] [--extract F.json | --edit "x,y,z: 26->28; ..." | --schedule F.json | --trace]   # tick chart of piston firings; replay an edited firing schedule (redsim)
python -m scripts.pulses <spec> [--toggle] [--max-ops N] [--width 2] [--no-holds] [--json F.json]   # a door's piston firing order (exhaustive to N ops) and shortest gaps (redsim)
python -m scripts.route <spec> --schedule F.json [--grow N] [--seconds S] [--jobs N] [--seeded] [--write [PATH]]   # wire a door's pistons to a firing schedule (observer lines, note blocks, trapdoors, repeaters), proven on redsim; --strip/--check
python -m scripts.render <spec> [--layers] [--iso] [--front] [--frames <test> [--sim]] [--colour duty --duty FILE] [--side-by-side A B]   # PNG/GIF pictures of a build for a vision model (renders/, offline)
python -m scripts.journal {add,search,list,show}   # design notebook: ideas tried and why they failed (database set by $REDSTONE_JOURNAL)
python -m scripts.servers init               # a fresh clone's server/server.properties (never overwrites), then starts main once jar and EULA are in
python -m scripts.servers {start,stop,status} [laptop|docker|all]   # satellites
python -m redstone.docker_sats {start,stop,status} [dsatN]...   # Docker satellites only
python -m scripts.satellite_image        # rebuild the Docker satellite image on the desktop
python -m scripts.remote_run <dir> [--jobs N] [--gpus] -- <cmd> [args]...   # a CPU-heavy search, on the desktop
python -m scripts.remote_keep -- <cmd> [args]...   # rerun a resumable desktop job after each desktop drop
python -m scripts.jobs start <name> <dir> [--jobs N] [--gpus] [--memory SIZE] [--resume CMD] -- <cmd>...   # a detached desktop job
python -m scripts.jobs {status [<name>],stop <name>,log <name> [-n N]}
python -m game.fuzz --profile P --seed N --count N   # oracle cases: server traces from idle dsats (kept in game/target/oracle), judged against the game
python -m game.independence              # one candidate after different predecessors (entities, random ticks, time): same frames?
python -m game.exact [SPEC... | --all] [--traces DIR]   # library tests on GameRig against the server's own traces
python -m game.door_case SPEC... [--cycles N]   # a door spec (repeater input) cycled as one oracle case: every cell, every tick, server vs game
game/run.sh probe <universe> server/server.properties CASE --k K --draws D [--shard I/N] ...   # scripts.probe's searcher on the game: redsim probe's draws and output
game/bench.sh CASE K DRAWS BUDGET N...   # game and redsim probe on the same draws, N processes each on the desktop: candidates/s
python -m scripts.status                 # jobs, search CPUs, servers, plots, RAM and plan usage on one screen
python -m scripts.blockdata              # regenerate redstone/blocks.json after a server upgrade
python -m scripts.oracle calibrate [C1 ...] [--sats dsat1,dsat2]   # the differential harness's calibration runs, into oracle/results/
python -m scripts.oracle seeded [--sats ...] [--budget S]   # seeded-fault test: the old simulator against the server on oracle/directed/
python -m scripts.oracle fuzz --seed N --count N [--profile full|basic|inputs|actuators|sculk|rails|rail_floor|plain] [--subject MODULE] [--shrink N]   # random planar cases (rail_floor: rails on a floor), packed
(cd redsim/py && python oracle_fuzz.py --seed N --count N [--profile inputs|actuators|sculk|plain] --sats dsatN [--rejudge])   # redsim against the server on those cases, every cell every tick
python -m scripts.oracle fuzz ... --judge-here redsim/py/subject.py [--reuse]   # the server's traces judged by redsim on this machine; --reuse: the traces kept in server/oracle/
python -m scripts.oracle directed        # rewrite oracle/directed/ and oracle/controls/ from their sources
python -m redstone.oracle.microscope {build,start dsatN}   # the read-only Java agent: build its jar, start a dsat's server with it
python -m scripts.oracle microscope --sats dsatA,dsatB [--count N]   # the agent's gate: dsatA with it against dsatB without
python -m scripts.fill <sketch> [--max N] [--minimise blocks|volume] [--budget B] [--near N] [--grow-all] [--write [PATH]]   # fill a sketch's holes (grow: N adds up to N cells in a region): every fill against its tests (redsim), best first, else the nearest misses with a score; docs/AUTHORING.md
python -m scripts.fill <spec> --score     # share of the screen's checks a concrete spec holds (partial credit to anneal on)
python -m scripts.synth admit {--random N [--profile P] | --spec PATH... | --mechanics NAME...}   # the plane machine against redsim, every cell pinned: admitted, refused (by rule) or mismatch
python -m scripts.synth symbolic --random N   # the machine with variables against itself with bools (run after any change to it)
python -m scripts.synth size W H TICKS [--slots 3,3,3]   # variables and clauses per tick of a free W x H box
python -m scripts.synth_solve [--machine exact|rounds] [--no-verify] {refill SPEC --k K [--plain] | solve --door 2,2 --box W,H --at X,Y --open T --close T | minimise --door 2,2 --open T --close T}   # a door as a SAT instance; models are checked on redsim
python -m scripts.probe case <spec> <out> [--plane]   # search-size probe: a door spec as the searcher's case (slots, alphabet, doorway); --plane: slots in the doorway's plane only
python -m scripts.compose {case <spec> <out> [--3d] [--cut {x,y,z}{-,+} [--near N]],apply <spec> "<answer>" NAME [--cut C],box W H --door x,y,w,h --reader x,y <out>,spec <case> "<answer>" NAME,sweep DIR --areas LO HI}   # cases for the causal door search (--cut: one layer smaller, that face forbidden); a spec from its answer; every box of an area range for the desktop
redsim/target/release/compose <case> {--replay,--refill K [--draw D],--free} [--plan [--guide]] [--threads T] [--nodes N]   # door search on redsim itself: admission of a known door, refill, a door from an empty box (docs/research/door_compose.md)
redsim/target/release/probe <case> --k K --draws D [--budget B] [--shard I/N]   # refill k emptied slots; one JSON line per draw
sh gpu/g3_search_make.sh <dir> <case.txt>...; python -m scripts.remote_run <dir> --gpus --jobs 2 -- python3 g3_search.py <case.txt> <case.g3> --k K --draws D [--budget B]   # the same draws and JSON lines on the 3090 (G3); what G3 flags runs on redsim (probe --positions); hits with air also as {"fewer": ...} lines
cd tools/search_viz && docker compose up -d --build   # the G3 search as a service on any NVIDIA PC with Docker: Start/Stop, lane, export and a live view at localhost:8765 (tools/search_viz/README.md)
python -m tools.search_viz {--log LOG,--job NAME} [--case CASE.txt]   # the same live view here, from a log with --feed lines
python -m scripts.probe check <spec> <case> <results>... --server dsatN [--misses N]   # its hits, and sampled misses, on a dsat
python -m scripts.probe fit <results or job logs>... [--whole N]   # per k: candidates to the first hit, distinct hits, extrapolation
python -m scripts.watch {start,stop,status}   # the camera director on main (starts by itself)
python -m scripts.watch {off,on} [player]...  # opt players out of / back into being watched (in game: /trigger watch_off, /trigger watch_on)
python -m scripts.watch poses [--seconds N]   # read-only: each watch camera's steps, reversals, jerk
python -m tools.client_bridge.client <cmd> [k=v ...] [--json '{...}']   # drive the filming client (Fabric bridge mod, tools/client_bridge/README.md): status, screenshot, key, hud, connect, command, pose, record_*, replay_*, keyframes, render, render_status
python -m tools.client_bridge.launch      # the filming profile signed out (singleplayer, replays, renders); main needs the launcher's "Claudestone filming"
git config core.hooksPath githooks       # once per clone: pre-commit lints staged library specs and checks library/INDEX.md
```

Test ids for the library are `test_spec[<spec name>::<test name>]`; spec names are unique
across the whole library. Every test run writes `traces/<spec>/<test>.json`: with
`REDSTONE_TRACE=1` (`try --trace`) every signal cell on every tick, otherwise `"sparse": true`
with only the named cells at the snapshots the test took anyway.

VS Code extension (`vscode-redstone/`): `npm run build`, `npm test`, `npm run package`
(produces the `.vsix`). It opens `*.redstone.yaml` as a layer-by-layer visual editor,
plays traces, and runs a single test by the pytest id above.

## Library layout

`library/<building block>/<variant>.redstone.yaml`: one folder per reusable building block
(not, xor, d_latch, clock, ...) holding many designs of it; `library/builds/` holds whole
builds and harness checks. `redstone/library.py` finds a spec by name. A spec's `traits`
come from `redstone/traits.VOCABULARY`; the factual ones (silent, lightless, pistonless,
entityless, flat, one_wide, instant, tileable/stackable from `tile` tests, ...) are checked
against the blocks, fixtures excluded, by `tests/test_traits.py`; the rest are the
designer's claim. `docs/AUTHORING.md` is the
self-contained brief for designing a variant; keep it in step with the format and tools.
`docs/PATTERNS.md` is the pattern book: idioms where one block does several jobs, each proven by a `library/mechanics/idiom_*` spec (`scripts.patterns`).
`docs/MECHANICS.md` catalogues verified 26.3 mechanics, each proven by a spec in
`library/mechanics/`. `docs/rules/` holds the community record ruleset (full rules and the plain summary); every record attempt is designed and judged against it. `docs/WINS.md` banks true wins, where we beat the community best against rebuilt `ref_<author>_<design>` specs.
`githooks/pre-commit` (enabled by `git config core.hooksPath githooks`) runs `scripts.lint` on
staged library specs and fails if regenerating `library/INDEX.md` (`python -m scripts.index --tracked`, committed and staged specs only)
changes it, so stage the regenerated index with the spec.

## Plots

The world is a redstone-preset superflat (surface y=56), daylight, weather and mob spawning
off. `redstone/plots.py` divides it into a 192x24x192 `main` plot and, north of it, a grid
of 72x32x72 plots (five a row, pitch 80, each forceloading exactly 5 x 5 chunks): one per
building block, eight mechanics workbenches, a black-ringed `references` plot,
`survival`, `storage` and one plot per finished gadget (`dice_roller`, `reaction_timer`, `hex_combination_lock`, `doorbell_jingle`, each in the library folder of that name), each with a coloured concrete ring, glass corner posts and a floating name
drawn two blocks outside it. Three plots sit off the grid: `bigdoor` (112x64x112 at 370,56,210,
gray ring, 8x8 chunks), for piston doors up to 16x16 with their mechanism; `library/door/` maps
to it via `FOLDER_PLOT`; `cpu` (120x48x120 at 130,56,370, black ring, 8x8 chunks) and `cpu_parts` (72x32x72
at 258,56,370), south of main, for a computer and its parts. `plot_for(path)` maps a `ref_*` file (a rebuilt
community design, see `docs/WINS.md`) to `references` and any other library file by folder
to its plot (`FOLDER_PLOT` for folders sharing one; mechanics, builds and input have none).
Unset, a library test builds in `plot_for`'s plot, or in main when its folder has none
(mechanics, builds, input); `REDSTONE_PLOT=<name>` makes every test build there, `main`
included. `scripts.try` sets it from `plot_for`. Ticks
are global per server, so each test takes one server's `rig.lock`: the `main` plot runs on
the main server; any other plot runs on the first idle satellite, Docker ones first (main if none is up), so
runs in different plots proceed at once. Each satellite is its own world, so runs of one
plot on different satellites proceed at once too (`pytest -n N`, pytest-xdist, spreads a
spec's tests over idle satellites). The plot lock `server/plots/<plot>.lock` guards main's
copy of the plot: a run on main, or of the `main` plot (which satellites mirror into),
holds it throughout, taken before the rig.lock; a satellite run holds
`<plot>@<server>.lock` instead (so `scripts.status` shows it busy) and takes the plot lock
only after its rig.lock is released, around its showroom slot. No one waits for a plot lock
while holding a rig.lock. Satellites keep plot coordinates; the plot's status sign
on main is updated whichever server runs (two satellites in one plot share it, last
writer wins). `server/plots/<plot>.json` records which server
last ran the plot and, when `REDSTONE_OWNER` is set (a workflow id, say), who; the showroom
entry keeps that owner and the plot's status sign shows it after the test name. After a test the `main` plot keeps its last tested build (mirrored from a
satellite if one ran it). Every other plot on main is a showroom (`redstone/showroom.py`,
called from conftest teardown with plain commands, no main lock): each variant ever tested
there stands in its own slot under a `text_display` label (tags `showroom`, `<plot>`,
`sr_<spec>`; green/red/yellow for passed/failed/not fully run). `ref_*` specs stand only in
`references`, labelled `<folder>: <spec>`, and nothing else does; specs from `$REDSTONE_SPEC_PATH`
(outside `library/`, possibly private) never stand on main; a redraw drops misplaced
entries and those whose file is gone. Slots, sizes and results
are in `server/showroom/<plot>.json`, errors in `server/showroom.log`;
`python -m scripts.showroom rebuild [<plot>]` redraws from those files and the library.

Players on main watch hands-off: a single director process (`redstone/watch.py`,
`python -m scripts.watch run`) puts every online player in spectator (tag `watch`; the old
gamemode is kept in `server/watch/state.json` and restored by `scripts.watch off` or by `/trigger watch_off` in game (`watch_on` opts back in):
the director polls the two trigger objectives over RCON and enables them again after each poll,
with no data-pack tick function; the opt-out list is matched without case and kept in
`state.json`, so it holds across director and server restarts) and cuts
between shots, each held at least `dwell` seconds: a test building on main (the main plot, or
any plot a test runs in on the main server), the main plot's result, a showroom slot placed;
failures first, then new variants, then the newest; when nothing happens it tours recent
builds. Each shot frames the build's box in a 70° field of view from the north, about 35° up,
clear of posts, labels and other slots, and slides slowly sideways (`motion: "dolly"`; an
`orbit` swing turns in visible 1.4° steps, since entity rotation is sent in 1/256 turns). Each
watcher spectates its own invisible `item_display` (tags `watch_cam`, `watch_cam_<name>`),
summoned where the player is and attached once; after that only these entities move, gliding
by `teleport_duration` and snapping (duration 0) on a cut, because a switch between the
player's view and an entity's eases the eye height by 1.62 blocks. While main is frozen or
warping the client can't move them, so the camera holds still; a camera cleared away with a
plot is summoned again; `camera: "tp"` in the config teleports the players instead (steps).
The status line is an actionbar. Events come from
`server/watch/events.jsonl`, `status/<plot>.json` (written by `spec.py`) and the showroom
files. `spec.run` and `scripts.servers start`
start the director if none holds `server/watch/director.lock`; it outlives pytest, and
`scripts.watch stop` keeps it off until `start`; `REDSTONE_WATCH=0` stops one process from
starting it. Settings (`orbit`, `dwell`, `camera`, ...) are in `server/watch/config.json`,
set by `scripts.watch start --no-orbit` etc. and reread live; its log is `director.log`. It
uses plain RCON commands on main, never a rig lock, and nothing goes to chat.
`scripts.watch poses` samples each camera entity's server-side pose (the teleport targets, not
the client's interpolation) and prints per-axis steps, reversals and jerk, flagging a camera
shaking in place.

## Server

`server/` is gitignored and holds `server.jar`, `server.properties` (RCON password read
from here), `harness.log`, and `rig.lock`. `ensure_server()` launches it with Java 25+.
Settings that must stay: `pause-when-empty-seconds=-1` (otherwise the game clock stops
with no players), RCON enabled, and `broadcast-rcon-to-ops=false` and `broadcast-console-to-ops=false` (test commands
stay out of chat). `simulation-distance=8` with `view-distance=32`: every plot is
forceloaded and ticks anyway, so a player's simulation distance only adds empty chunks to
every stepped tick (at 32, about 4000, which with a raised `random_tick_speed` crashed main).
`max-tick-time=300000`: the watchdog measures how far the loop runs behind its schedule, not
one tick, and stepping at `WARP_RATE` makes 60 s of lag easy to reach. Changing properties
needs a restart, which kicks any player watching. After each test the world is unfrozen
for players.

Satellites `sat1..sat6` (`redstone/servers.py`) live in `server/satellites/<name>/` on
ports 25566+/RCON 25576+, `-Xmx1G`, sharing main's jar, `libraries/` and `versions/` by
symlink and its properties (view/simulation distance 2, max-players 1). A satellite
force-loads only the plot under test. `python -m scripts.servers {start,stop,status}`
creates/starts (idempotent) or stops them (`laptop` by default; status shows both kinds);
pytest never starts a laptop satellite. `REDSTONE_SERVER=main` (or `sat3`, `dsat2`, ...)
pins every test to that server, a list (`sat1,sat6`) to the first idle of those; a pinned
dsat that is down fails the test.

Docker satellites `dsat1..dsat6` (`redstone/docker_sats.py`, which adds them to `SERVERS`
when imported) are containers of image `redstone-satellite:26.3` (`docker/satellite/`,
rebuilt by `scripts.satellite_image`) on the desktop, reached as `docker -H ssh://<host>`,
the host from `REDSTONE_DOCKER_HOST` or the gitignored `server/docker_host` (never write it
into a tracked file); the desktop's shell is cmd.exe. RCON is published on the desktop's
loopback at 25676..25681 and forwarded to the same port here through the shared SSH
ControlMaster (`ssh -O forward`), so the per-port RCON lock keeps them apart from laptop
satellites. A forward accepts TCP with the container down, so "up" means an RCON login plus
a command (`is_up()`), never a port check. `rig.lock`, `harness.log` (the container's
`docker logs`) and `crash-reports/`, saved when it is removed, live in
`server/satellites/dsatN/`; the data pack Rig writes there is pushed into the container
(`push_datapack`, ~0.4 s a test). For a non-main plot pytest takes, in order: an idle
running dsat, an idle laptop satellite, a dsat it starts for the test (~6 s; only when
every running satellite is busy), the first busy satellite to come free; main only if no
satellite is up or startable. A dsat is listed from one `docker ps` and asked `is_up()`
only once its lock is won. With no host configured nothing is tried; a desktop that fails
to answer (or no `docker`/`ssh` on PATH) is written to `server/satellites/dsat_unreachable`
and skipped by every process, so tests fall back to the laptop satellites; every 2 minutes
one background thread (one process at a time) probes it again and clears or renews the
mark, so only the first failure costs a test (up to ~10 s). A detached reaper stops dsats
whose `rig.lock` is free and untouched for 8 minutes; winning the lock of a dsat that turns
out to be down does not count as use. After a hung or dropped SSH/docker
call the master is probed and closed (`ssh -O exit`, dropping every forward) only if it
no longer answers; the call is then retried once.

A test on a dsat runs in its container, next to the server (`redstone/remote.py`): over
the forward every RCON command is a ~6 ms round trip, and a test sends hundreds. The rig
fixture yields a `RemoteRig`, and `spec.run` hands it the test: one
`ssh <host> docker exec -i dsatN python3 -c <BOOT>` whose first stdin line carries
`redstone/*.py` and the pickled Spec and test. In the container `serve` runs `spec._run` on
a `Rig` over local RCON and streams back status-sign commands (replayed on main), watch
events (replayed here), a heartbeat, and at the end the result or exception, the loaded
build and the trace text, which is written here; traces and failure messages are the ones
a forwarded run gives. Locks, plot records, showroom and mirroring stay on the laptop. The
container's RCON lock file is its own, so while a test runs there the laptop holds that port's
`rcon.<port>.lock` (`rcon.port_turn`) and laptop clients of the dsat (`scripts.look`, say) wait
instead of mixing their replies into the test's. A dsat
listed by `docker ps` is taken without an RCON check (the container waits for a server still
starting). 45 s without a line probes the desktop: gone, it is marked down and the test
fails; answering, the wait goes on up to 5 minutes. A container of an image without
python3 runs the test through the forward as before; `REDSTONE_REMOTE=0` forces that.
The image carries python3, pyyaml, pip and python-sat.

`scripts.remote_run` runs CPU-heavy offline jobs (pysat searches, brute force; no Minecraft)
in throwaway containers of the same image: the dir is uploaded once per content hash into a
Docker volume (`rr-src-*`, older snapshots of the same dir dropped), a `requirements.txt`
there is pip-installed once per content (`rr-pip-*`), output streams back live, the exit
code is the command's, and new or changed files are copied back into the dir. `--jobs N`
gives the container N CPUs and N GB; all runs together hold at most `REDSTONE_SEARCH_CPUS`
(default 12) of the desktop VM's 14 CPUs, via slot locks in `server/remote_run/`; `--gpus` adds
`docker --gpus all` (the desktop's RTX 3090, 24 GB). A GPU run holds the single GPU lock instead of search
CPU slots, so it never waits behind CPU searches; it takes at most 2 CPUs and 4 GB (default 4g), since the VM has ~12.5 GB. Ctrl-C,
SIGTERM or a killed process stops the container (its stdin closes); an unreachable desktop
is an error, never a local run.
`scripts.remote_keep` runs a local command (usually a script that rebuilds its resume state from
the log it streamed, then calls remote_run) and runs it again whenever it exits 255, remote_run's
code for a lost desktop, once the desktop's Docker answers again. Any other exit ends it (a
`before` hook may add arguments to each start). A long search is started with `scripts.jobs
start`, never by hand-made wrappers: it detaches a runner in its own session (it outlives the
shell and any task time limit) that runs `remote_run <dir> --jobs N -- <cmd>` under remote_keep's
loop. Output goes to `server/jobs/<name>/log`; pid, cmd, dir, started, restarts and exit to
`server/jobs/<name>/job.json`. A dropped container copies nothing back, so the log is the
checkpoint: `--resume CMD` runs through the shell in `<dir>` before every start with `$JOB_NAME`,
`$JOB_DIR`, `$JOB_LOG` and `$JOB_RESTARTS` set; the words it prints are appended to `<cmd>`, the
files it writes into `<dir>` are uploaded, a nonzero exit ends the job, and it must not call
remote_run itself. `jobs status` reports running, stopped, finished, failed, or dead (a stale pid).
`scripts.status` is read-only and takes a few seconds: it probes locks without waiting, asks the
desktop one `docker ps` (none while `dsat_unreachable` is set), and reads plan usage only from
`~/.claude/usage-cache.json`.

## Architecture

Data flows: generator or hand-written YAML → `Spec` → `Rig` on the server → pass/fail and
trace → `package` data pack.

- `redstone/build.py`: `Build` is a dict of positions to block states (which may carry
  block-entity NBT) plus entities to summon. `to_commands()`
  emits two passes: `setblock` everything, then `clone` each block onto itself so every
  block gets a neighbour update (placement alone leaves stale state). The packaged `place`
  function is this exact text.
- `redstone/fileformat.py`: the `.redstone.yaml` format (spec in its docstring): layers
  keyed by y, a glyph palette, inputs (one name may span several cells)/outputs/named
  cells, `fixture` blocks (outside the design's size and traits) and `reserve`d air, and
  tests (`truth_table` with `x` don't-care outputs, `tile` for two copies, `delay`/`max_delay`, per-output-edge `delays`/`max_delays`,
  `glitch_free`, `reset`, `settle`, `initial` drivers, `steps` of drive/use/wait/expect/level/wave/run/log/check/repeat, `light_checks` (the steps inside it under `perf`, counting the light checks its ticks queue; satellites only) and the container steps
  insert/expect_items/throughput (a named cell or [x, y, z]; throughput records items moved and
  a rate per hour in the trace and result), `finally`
  commands), a top-level `update_pass` (all, none, unobserved: observers are set last and the
  blocks they face are not cloned, or strict: every block set with `setblock ... strict` and no
  pass, which observer-heavy builds such as LegDen's 10x10 need; the packaged `place` and the
  showroom use the same pass), a `door:` section (doorway origin/width/height/facing, depth,
  door and surface material, input plus fixture `repeater[delay=1]` or a `lever` flipped like a
  click, tier) and the `door_cycle` test kind. `dump` must round-trip
  what `load` reads; `tests/test_generated.py` fails if a generated file is stale (all but
  `two_digit_adder`, `cpu_alu_compact` and `cpu_fib4`, which take minutes, unless `REDSTONE_GENERATED=all`).
- `redstone/harness.py`: `Rig` owns one plot. It clears with `fill … air strict` (no
  item drops), kills non-player entities in it (but not the watch camera), 2 blocks around
  it and up to the build height, waits `FLUSH_TICKS` so burnt-out torches recover, kills again (entity sections
  load after their chunk), loads a build, and steps with `tick freeze`/`tick step`, polling game time.
  On main each step batch raises the tick rate to `WARP_RATE` and drops it back to
  `IDLE_RATE` (20) right after, even on an error: the login timeout counts 600 ticks at the
  current rate, so a rate left high kicks joining players. The cost is up to one idle tick
  period (~40 ms) per batch, so satellites (no one joins them) stay at `WARP_RATE` for the
  whole test; `Rig.release()` (conftest teardown) sets 20 again before `tick unfreeze`.
  On a satellite a wait of `SPRINT_MIN` (32) ticks or more runs as `tick sprint n-1` (26.3's
  sprint runs n+1 ticks for n >= 2, but n right after `tick freeze` stops a running world,
  when a `tick step 1` adds the last), which ignores the tick rate: 6400 ticks take ~0.1 s
  instead of 0.64 s, landing on the same tick with every block the same. The world is frozen
  again only after the last tick, and a `tick step` before that fails, so the rig polls
  `tick query` for it; a step, sprint or landing tick that is off fails the test. Main never sprints:
  each sprint's end goes to every player as system chat. `REDSTONE_SPRINT=0` steps instead.
  `Rig()` also resets the tick rate and `BASELINE_GAMERULES`. Inputs are
  redstone blocks placed/removed at driver cells; levers and buttons are toggled with
  `setblock` then a `clone` of the block they hang on (setblock alone doesn't update it),
  and the harness schedules button release itself. Reads use a generated probe function
  (≤60,000 commands per chunk, because of the 65,536 command-chain limit) that copies
  block states into storage. `load` runs the build as `build0..N` (≤60,000 commands each, one
  RCON call per part) and takes extra functions and block tags; `call(functions, read)` runs
  functions, then `data get storage`, in one `rcon.sequence()`. Clears fill 32x32x32 pieces.
- `redstone/spec.py`: runs one test of a `Spec` on a `Rig`, reports it to the watch
  director (events and a status line; other plots' status signs as before), and records traces. Step failures (expect, level, wave, check, insert,
  expect_items, throughput, a `run` or `log` whose command fails) are collected and the steps run to the end; the test then
  fails with the first; a failure that stops the test (a truth table, a harness error) is
  written into the trace's `failures` too. `tests/test_spec_offline.py` checks step semantics on a fake Rig.
- `scripts/lint.py`: offline checks, including block states and entity types against
  `redstone/blocks.json` (generated by `scripts/blockdata.py` from the server jar's data
  reports; don't hand-edit it), build bounds against the spec's plot, non-string cell names
  (YAML reads unquoted on/off/yes/no as booleans), wave strings, `repeat` bodies, and `run`/`log`/`check`/`finally` length for RCON, and the container steps' cells, keys and
  generated command length.
- `redstone/door.py`: `plan(spec)` turns a `door:` section into probe and occupancy functions
  and tags; `cycle()` runs `door_cycle`. Tick 0 is the tick the fixture repeater's output changes.
  Each tick it reads only the hallway (doorway ± depth) and the cells beside it (960 for 16x16;
  a pulled block shows as moving in the wall cell beside the doorway) into `door_timing.Run`
  until static for 40 ticks, and reports open/close times under R (landing, start + 2), H1
  (hallway holds its final real blocks) and R1 (0-tick pulls instant), plus visible times,
  seamless grades and the tier. Volume (`door_volume`) comes from the region's outermost occupied
  cells at rest (found over RCON by comparing slabs with the air 128 blocks above, since a
  function over every cell is too big for a 1 GB satellite to parse), occupancy flags on each
  piston's line every tick, fired pistons' head cells, and entities. With a `lever` input tick
  0 is the first tick after the click. A move starting in the tick another lands in the same
  cell shows as progress 0, 0.5, 0, 0.5 and counts as two movements; so does 0, 0, 0.5 of two blocks, a sticky
  piston's half-out head placed early as the block it pulls in from beyond takes the cell (not a 0-tick pull). A moving
  piston's `blockState` is a bare id when the block is in its default state, else
  `{Name, Properties}`. Broken bounds are collected failures; per-tick changes go under `door`
  in the trace.
- `redstone/remote.py`: runs a spec test in a Docker satellite's container (`serve`) and
  drives it from the laptop (`RemoteRig`); see the Docker satellite paragraphs above.
- `redstone/oracle/`: the differential harness, which compares a simulator (a subject) with the real server
  cell by cell, tick by tick, on Docker satellites only (`docs/ORACLE.md`). A case is JSON: blocks at a fixed
  absolute origin (never moved: dust order depends on position), `strict` or update-pass placement, setblock
  inputs by tick, and a box of captured cells, down to the surface at most. `pack.py` writes one data pack per job (namespace `o`, storage
  `o:f`): a `#minecraft:tick` function, gated on game time, appends every box cell's state code (`states.py`,
  from `blocks.json`) and block-entity NBT to storage on every tick of a `tick sprint`, sets the inputs, and
  trips a wire when a block enters the shell around a box (under a box on the surface the shell is ground,
  compared with the ground 16 down); decoders are shared by all cells. `driver.py` runs
  the job in the container (`client.py` sends it as `remote.py` sends a test, holding the dsat's rig.lock),
  reads the frames every 25 ticks (a save and the storage's file for many, `data get` for few), and at
  checkpoints reads pending scheduled ticks from the region files (`region.py`; a chunk is touched first, or
  its file keeps old delays). `generate.py` makes seeded planar cases in both wall orientations and their
  slots; `diff.py` finds the first cell that differs and its signature (the bucket); `shrink.py` is batched
  delta debugging at the case's own coordinates, after a first cut judged by the subject alone; a candidate
  of which the server dropped blocks as it placed them (a dust with no floor) is judged again without them;
  `cases.py` turns a spec test of drive, wait and `run: setblock` steps into a case. A job sweeps everything
  its cases can reach (their boxes grown by 13 cells, air from the surface up, the ground copied back from 16
  down) when it starts, when it ends and after a run that tripped a wire. It disables and deletes its pack
  and restores the gamerules it set (`random_tick_speed 0`, `block_drops false`, a raised
  `max_command_sequence_length`) and the tick rate when it ends. `microscope.py` and `tools/microscope/` are
  the microscope, a Java agent that adds calls to its probe in seven methods (`Agent.HOOKS`) and, while
  `/srv/microscope/on` exists, writes the block ticks pending at the end of every tick to
  `/srv/microscope/ticks.jsonl` (a run with `microscope: true` carries them at each checkpoint) and, while
  `/srv/microscope/log` exists, every scheduled tick, block event, neighbour update and shape update in the
  order the server makes them to `/srv/microscope/events.log` (`microscope: "events"` returns them by level
  tick, `"check"` only the two lists checked against each other). It is built
  on the laptop against `server/versions/` and `server/libraries/` into `server/microscope/`, and `start`
  replaces a dsat's container with one that loads it (no AOT cache then, so about 10 s to boot). It is never
  the judge and no test loads it: stop that dsat when done, since pytest takes any running one. `scripts/door2/subject.py` is the old Python simulator as a
  subject; `oracle/` holds the directed and control cases, shrunk cases and results.
- `redstone/rcon.py`: the server writes every RCON client's output into one shared buffer
  (`DedicatedServer.runCommand`), so two clients' commands at once get each other's replies.
  `Rcon.cmd` takes `server/rcon.<port>.lock` for each command, across processes. Anything
  that sets state with one command and reads it with the next (a probe function, then
  `data get storage`) wraps them in `with rcon.sequence():`, which holds that lock across the
  whole sequence (reentrant); `Rig.snapshot`, `Rig.command` and `Rig.level` do.
- `redstone/docker_sats.py`: `DockerSatellite`, a `Server` whose world is a container on the
  desktop; `servers.take_idle`/`take` choose and lock a server for conftest.
- `redstone/circuits.py`: `trace(blocks, seeds, fixed)` floods each named circuit from its
  seed cells along the signal graph (diodes, observers, torches, dust, strong/weak solid
  blocks, quasi-connectivity, comparator reads, slime/honey glue), stopping at other circuits'
  seeds, and gives every block an owner (seed, glue, nearest signal, else the components it
  supports; ties `shared`, nothing `None`). Generators colour plain stone by it (door16_quart).
- `redstone/pla.py`: generators for sum-of-products logic as two NOR planes of torches
  (`pla`), an OR-only plane (`or_plane`), and a Quine–McCluskey `minimise`. Each emits its
  own truth-table test and a computed `max_delay` bound.
- `redstone/devices.py`: player-facing parts: 7-segment digits (lamps hard-powered from
  behind by repeaters so the power bleeds into neighbouring lamps of the same segment, with
  frame blocks between segments) and lever/button switches.
- `redstone/route.py`: `Circuit` places parts at hand-chosen offsets and routes nets
  between named pins as dust on support blocks, with keep-out spacing, pin/start
  reservation, repeater insertion, and rip-up-and-retry. `build()` returns a `Spec` with
  prefixed named cells and a delay bound.
- `scripts/generate.py`: every generated library entry, including the full
  `two_digit_adder`. Edit generators here, then regenerate; don't hand-edit generated YAML.
  Hand-written specs (e.g. `latch`, basic gates) live only in `library/`.
- `redstone/holes.py`, `scripts/fill.py`, `scripts/fill_screen.py`: sketches. A spec's `holes:`
  cells take every state of their alphabets; `scripts.fill` runs the fills through `spec.run` on
  SimRig, after the Rust screen (`redsim/src/bin/fill.rs`, the probe's machinery on the tests'
  fixed schedules) for large spaces, and ranks the passing ones by cost. Sketches live in
  `sketches/`, laid out like `library/`.
- `redstone/synth/`: a one-plane door as one constraint problem (`docs/research/door_synthesis.md`). `circuit.py` is a
  boolean kernel that folds constants, so one function is both evaluated (bools) and emitted as CNF (variables).
  `machine.py` is the exact tick on a plane of cells: one action per slot in the game's order (scheduled ticks by key,
  block events in queue order, landings), each with its updates in depth-first order, and `forbid` literals for what it
  does not encode. `rounds.py` is a cheaper conservative encoding of the same tick (phases at once, more forbids).
  `ref.py` runs a case, a door spec or a mechanics test on redsim beside the machine and compares every cell of every
  tick; `door.py` states the door (rest, open by T, back to the placed state by T, no forbid), solves with CaDiCaL and
  checks each model on redsim. A change to either machine needs `scripts.synth admit` and `scripts.synth symbolic`.
- `scripts/probe/`: the search-size probe. A case is a door spec with some cells marked as
  slots; the Rust searcher (`redsim/src/bin/probe.rs`) empties k random slots per draw and runs
  every assignment from the alphabet (or a budget of them) in a random order, building as SimRig
  does and failing a candidate at the first tick its doorway's blocks differ from the original
  door's; a panic in the simulator counts as refused, never as a miss. On the desktop it runs as
  one single-threaded process per CPU (`--shard`; musl's allocator serialises threads), cross-built
  with `cargo build --release --bin probe --target x86_64-unknown-linux-musl` (linker `rust-lld`,
  set in `redsim/.cargo/`). `check` reruns hits on a dsat and compares every cell of the build's box on every
  tick with SimRig; `fit` merges shards and fits the curve.
- `game/`: the real 26.3 server in one JVM with no network, RCON or loop of its own (`Game.java`), the
  reference evaluator. A command runs as RCON runs it (same reply text) and a `tick step` or `tick sprint`
  runs to its end before the next command, so `GameRig` (`game/game.py`) is `harness.Rig` itself over a pipe:
  data pack, probes and `door_cycle` work unchanged (`REDSTONE_SERVER=game`, `scripts.try --game`; no
  locks, showroom, status signs or watch events; traces under `traces/.game/`). `Game.reset` leaves nothing of
  a previous candidate: blocks, entities, pending ticks and block events, game time moved to a fixed phase,
  the level random, random-tick positions, loot sequences, entity ids and each entity's own seed (the agent
  in `Seeds.java` replaces the nanoTime seed) restarted. `subject.py` is the differential harness's subject
  (cases run as the oracle pack runs them); `Probe.java` is `redsim/src/bin/probe.rs` on the game, same case
  file, draws and JSON, with direct setblock/fill instead of parsed commands. `run.sh` compiles against
  `server/` (Java 25 bytecode, so `probe.sh` runs it in the satellite image) at the load level.
- `redsim/src/bin/compose.rs`, `scripts/compose.py`: the causal door search (`docs/research/door_compose.md`). No
  model of the tick: candidates run on redsim, whose opt-in touch log (`Level.touch`) names the free cells a run read
  and when. `--replay` follows a known door through the single-cell search (admission); `--plan` first makes the door
  work on real blocks plus pokes (an observer in a free cell whose own tick is injected in both halves), then makes
  each poke unnecessary. The door goal scores every check of two cycles; the reference goal is the probe's.
- `redsim/`: a Rust port of the 26.3 server's tick logic (Java `HashMap` order, the collecting
  neighbour updater, scheduled ticks, block events, setblock/clone, and the blocks ported so
  far), exact by test against the server, never by assumption. `redsim/py/simrig.py` is a `Rig`
  that `spec.run` drives unchanged; it refuses blocks and steps not ported yet. Its README says
  what is ported and how to rebuild; `redsim/check.sh` runs its tests (the pre-commit hook does,
  when redsim code is staged). The decompile it was read from is never committed.
- `gpu/`: GPU kernels for the 3090, each with a CPU twin compiled from the same C header (NVRTC
  through CuPy on the GPU, zig cc on the desktop's CPUs, cc on the laptop); the twin is the
  acceptance test and every result is compared by `cmp`. `g1.h` is G1, the schedule evaluator:
  pistons, slime and honey on a plane, flat or a wall along x or z (`g1.py`'s `PLANES`; the
  kernel and twins take a `door` or `wall` profile), tick by tick, driven by redstone blocks set
  under or behind the pistons, or by a firing schedule of piston events (`g1_fire_run`); anything
  it does not follow sets a flag and ends the run, never a guess (on a wall, a piston under a live
  driver is quasi-powered and flagged).
  `g1.py` runs the twin from Python and is G1 as a differential-harness subject;
  `g1_authority.py` runs its random layouts on a Docker satellite through the harness
  (`redstone/oracle`) and compares every cell of every tick. `make_twin.sh` stages `twin/`
  and `gpurun/` for `scripts.remote_run`; `RESULTS.md` holds the measurements and run lines.

## Orientation traps

- Repeater `facing=F`: input on side F, output on the opposite side.
  Wall torch `facing=F`: attached to the block on the opposite side.
- Player-facing builds face north; the player stands north looking south, so +x is on the
  player's left. `tests/test_devices.py` checks the digit faces as the viewer sees them.
- Soft vs hard power matters for lamps: a repeater or dust pointing into a lamp lights
  its lamp neighbours too; a torch beside it, or a repeater into the block behind it,
  does not.

## Environment

`rm` is blocked by a hook; use `trash <paths>`.

The desktop (Jack, 2026-12-04): it runs only what a volunteer's PC runs, set up the way a volunteer would set
it up (today: `tools/search_viz`'s `docker compose`, by hand at the desktop). Anything that would not work on
all three search machines (the desktop and a volunteer's two PCs) does not run on it either, so the Docker
satellites, `scripts.remote_run`, `scripts.remote_keep` and `scripts.jobs` above are not to be started on the
desktop. SSH may still be used to set up the volunteer-style service there when Jack asks.

Run CPU-heavy offline searches (pysat, long brute-force scripts) on the desktop with
`python -m scripts.remote_run <dir> --jobs N -- python3 script.py ...`, not on the laptop.
