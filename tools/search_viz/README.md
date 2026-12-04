# search_viz: a live picture of a refill search

A local web page for `gpu/g3_search.py` (G3 on the 3090) and redsim's `probe`. It shows candidates
checked per second, the current unit (one draw), how far through it the search is, ETAs for the unit
and the run, and up to 60 frames a second of the build being tried: an exploded isometric picture of the
door with the emptied cells (holes) lifted out, glowing and filled with the frame's candidate. Each frame
is a real candidate. The page takes the walk position the search has reached at that moment (the last
feed line, advanced at the measured rate) and decodes it, so frames step about rate/60 candidates apart.
The strip at the bottom adds one column per frame, one row per hole, coloured by the block in it.

## Run it on your own PC (from a fresh clone)

You need a PC with an NVIDIA GPU and Docker. On Windows that is Docker Desktop with the WSL 2 backend and a
current NVIDIA driver; on Linux it is Docker and the NVIDIA Container Toolkit. Nothing else is needed: no
Minecraft, Python or Rust on the PC itself.

```sh
git clone https://github.com/Screendead/claudestone.git
cd claudestone/tools/search_viz
docker compose up -d --build
```

Then open http://localhost:8765 and press Start. The first build takes a few minutes: it compiles redsim and
installs CuPy. The service starts with Docker from then on, and comes back running or stopped as you left it.
Its files are in `tools/search_viz/data/`:

- `plan.txt` lists the steps to work through, `CASE K DRAWS BUDGET` per line. The first plan searches the
  library's `door_3x3_plane`, k = 6, 1000 draws of 2e8 candidates.
- Your own cases (`python -m scripts.probe case SPEC OUT.txt --plane`) go next to it as `NAME.txt`, with a
  `NAME K DRAWS BUDGET` line in `plan.txt`. They are compiled for G3 when the service starts, so run
  `docker compose restart` after adding one.
- `log` is the search's output; each result is a `{"k"` line (`hits`, `hit_list`, per draw).

### Several machines on one plan

Every machine with the same plan would run the same draws: a draw's holes and walk come from its seed, k and
number. To share a plan, give each machine the same `plan.txt` and its own lane, typed into the page's Lane
box (or a `lane I/N` line in `plan.txt`), before its first Start; setting it while running restarts the
chunk, so it applies from the next draw. With `lane 2/3` a machine
runs only draws 1, 4, 7, ... of each step (draw % 3 + 1 = 2); three machines with lanes 1/3, 2/3 and 3/3 run
every draw once between them, with no connection to each other. A faster machine can take two lanes:
`lane 2,3/5` beside a slower one's `lane 1/5`. Each machine's results stay in its own `data/log`. The page's
Export results button downloads them as one file (the plan as `#` lines, then each chunk line and its
result lines); to pool them, collect the files and run `python -m scripts.probe fit FILE...`, which merges
draws by (k, seed, draw).

`SEARCH_VIZ_PORT=8766 docker compose up -d` serves on another port. `docker compose down` removes the service
and leaves `data/` alone. After `git pull`, `docker compose up -d --build` rebuilds it.

## Installing from another computer

(How the project's own desktop is set up, from the Mac.)

The search runs as a resident service on the machine with the GPU, like a folding client: a page on that
machine's own `http://localhost:8765` with Start and Stop, and the live view. Nothing runs or relays from
another computer. Install it once from a checkout that can reach the machine's Docker:

```sh
sh gpu/g3_search_make.sh DIR CASE.txt...      # stage the search and its cases
echo "CASE K DRAWS BUDGET" > DIR/plan.txt     # steps, worked in order (gpu/g3_search_resident.py)
python -m tools.search_viz.deploy DIR         # container search-viz, volume search-viz-job
```

The container (image `redstone-satellite:26.3`, the GPU, 2 CPUs, 4 GB) restarts with Docker and serves on
the machine's 127.0.0.1 only. Start runs plan.txt through `g3_search_resident.py` and `g3_search_resident.sh`
(chunks of 600 s, `--feed 1`). Stop kills the running chunk, and its unfinished draw runs again on the next
Start. The log, plan and Start/Stop state live on the volume, so a restart or a redeploy (new cases, a new
plan.txt) keeps them, and the service comes back running or stopped as it was left. Results are the `{"k"`
lines in `/job/log` on the volume. The page also shows the GPU's load, temperature and power, so another job
on the GPU is visible.

The service does not take `scripts.remote_run`'s GPU lock, which lives on the computer that started a run.
While the service runs, a `remote_run --gpus` job started elsewhere shares the GPU with it.

## Elsewhere

```sh
python -m tools.search_viz --log FILE --case CASE.txt   # follow any log
python -m tools.search_viz --job NAME              # a scripts.jobs job's log on this computer
python -m tools.search_viz --replay FILE --case CASE.txt [--speed 4] [--once]
python -m tools.search_viz --demo                  # a recorded G3 run on door_3x3_plane, looped
```

Each serves http://127.0.0.1:8765/ (`--port` to change it), with the standard library only. A log without
feed lines still shows each unit as it finishes, with its rate and hits.

## The feed

Both searchers print it on stdout with `--feed S` (off by default). The lines go on stdout even with
`--out`, so result files stay clean, and through `remote_run` they cannot split a result line the way
stderr can. Consumers of result lines key on `{"k"`, and feed lines start with `{"feed"`.

As each unit starts:

```json
{"feed":"unit","backend":"g3","case":"door_3x3_plane.txt","k":6,"draw":3,"seed":1,"alphabet":70,
 "slots":[[x,y,z],...],"original":[...],"size":30000000,"space":"117649000000","mul":"...","add":"...",
 "first":0,"draws":8,"index":3,"lane":"","t":1796386867.72}
```

At most every S seconds while it runs:

```json
{"feed":"tick","draw":3,"done":12582912,"simulated":12582912,"covered":12582912,"hits":0,"t":1796386868.22}
```

- `slots` are the holes in build order. Digit j of a candidate is hole j's index into the alphabet:
  first the slot states, then the case's `alpha` lines, deduplicated (as `g3_search.py` reads the case).
- The flat walk visits position p as `(mul * p + add) mod space`, written in base `alphabet`, low digit
  first. `space`, `mul` and `add` are strings because they pass 2^53. The page decodes them with BigInt
  and checks the decoder against each unit's first hit (`decoder check`).
- `done` is the walk position reached. `simulated` is candidates actually run, and `covered` is candidates
  accounted for. They are equal for the flat walk. A pruned tree walk covers subtrees it never simulates,
  so there `covered` exceeds `simulated`: progress and ETA follow `covered`, and the headline rate is
  `simulated` with covered/s beside it. A walk that is not affine can leave out `mul`/`add` and add
  `"samples":[[digits]...]` to its tick lines instead; the page would need that path added.
- probe adds `shard` (`[i, n]` on the unit line, `i` on ticks), `chunk` and `threads`. Its `done` is the
  last position claimed. With `--shard` the page counts the shards present in the log and scales the rate.
- `draws` is how many draws this run does and `index` this one's place among them; with `--lane` they count
  only this machine's draws (`first` is still the range's start).
- `t` is Unix time. Replay paces by it, squeezes gaps over 1.5 s (GPU waits) and rewrites it to its own
  clock.

## Cost

With the feed on, a search does one `time.time()` per GPU launch (G3) or one clock read per 64
candidates (probe), and prints one line per S seconds. Measured on door_3x3_plane:

- **probe**, 6 threads, k = 3, 2.4e5 candidates, three alternated runs: 6.25 s without the feed and
  6.15 s with `--feed 0.2`. Result lines are byte-identical apart from `seconds`.
- **G3** on the 3090, k = 6, 9e7 candidates, three alternated runs: 3.731, 3.725 and 3.724e6/s without the
  feed, and 3.725, 3.726 and 3.725e6/s with `--feed 0.2`. No difference.

## demo/

`door_3x3_plane.txt` is `python -m scripts.probe case door_3x3_plane OUT --plane` (a library door, so it
can be public). `door_3x3_plane.log` is `g3_search.py` on it with `--feed 0.5`, k = 6, 8 units of 3e7.
