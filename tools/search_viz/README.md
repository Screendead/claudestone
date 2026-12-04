# search_viz: a live picture of a refill search

A local web page for `gpu/g3_search.py` (G3 on the 3090) and redsim's `probe`. It shows candidates
checked per second, the current unit (one draw), how far through it the search is, ETAs for the unit
and the run, and up to 60 frames a second of the build being tried: an exploded isometric picture of the
door with the emptied cells (holes) lifted out, glowing and filled with the frame's candidate. Each frame
is a real candidate. The page takes the walk position the search has reached at that moment (the last
feed line, advanced at the measured rate) and decodes it, so frames step about rate/60 candidates apart.
The strip at the bottom adds one column per frame, one row per hole, coloured by the block in it.

```sh
python -m tools.search_viz --job g3_compact        # follow a scripts.jobs job (its log; cases from its dir)
python -m tools.search_viz --log FILE --case CASE.txt   # follow any log
python -m tools.search_viz --replay FILE --case CASE.txt [--speed 4] [--once]
python -m tools.search_viz --demo                  # a recorded G3 run on door_3x3_plane, looped
```

Then open http://127.0.0.1:8765/ (`--port` to change it). The server is the standard library only. It
tails the log and passes its lines to the page as server-sent events. A log without feed lines (a search
started without `--feed`) still shows each unit as it finishes: its rate and its hits.

## The feed

Both searchers print it on stdout with `--feed S` (off by default). The lines go on stdout even with
`--out`, so result files stay clean, and through `remote_run` they cannot split a result line the way
stderr can. Consumers of result lines key on `{"k"`, and feed lines start with `{"feed"`.

As each unit starts:

```json
{"feed":"unit","backend":"g3","case":"door_3x3_plane.txt","k":6,"draw":3,"seed":1,"alphabet":70,
 "slots":[[x,y,z],...],"original":[...],"size":30000000,"space":"117649000000","mul":"...","add":"...",
 "first":0,"draws":8,"t":1796386867.72}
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
- `t` is Unix time. Replay paces by it, squeezes gaps over 1.5 s (GPU waits) and rewrites it to its own
  clock.

## Cost

With the feed on, a search does one `time.time()` per GPU launch (G3) or one clock read per 64
candidates (probe), and prints one line per S seconds. Measured on door_3x3_plane:

- **probe**, 6 threads, k = 3, 2.4e5 candidates, three alternated runs: 6.25 s without the feed and
  6.15 s with `--feed 0.2`. Result lines are byte-identical apart from `seconds`.
- **G3**: see the PR (`gpu/RESULTS.md` if it is banked there).

## demo/

`door_3x3_plane.txt` is `python -m scripts.probe case door_3x3_plane OUT --plane` (a library door, so it
can be public). `door_3x3_plane.log` is `g3_search.py` on it with `--feed 0.5`, k = 6, 8 units of 3e7.
