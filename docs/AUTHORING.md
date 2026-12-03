# Designing a library variant

Everything you need to add a design to `library/<family>/`. Don't read the harness source
unless a tool here misbehaves. `docs/MECHANICS.md` lists verified niche mechanics worth
exploiting, each with the spec that proves it.

## Loop

```sh
source .venv/bin/activate
python -m scripts.lint [<spec>]        # offline (no args: whole library): unknown block states or
                                       # entities, unsupported dust/torches, bad cells, over-long
                                       # run/log/check commands, bad wave strings. Instant.
python -m scripts.try <spec>           # lint, then every test on a free server: one line each
                                       # (log replies under it), traits check and size. Exit 0 = done.
python -m scripts.try <spec> --test "<test>"   # only that test (repeatable)
python -m scripts.retest <plot> [--failed] [-k word]   # every spec of a plot (main: those with
                                       # no plot), or --spec <name>...; --failed: only tests
                                       # whose last result failed. One line per test.
python -m scripts.try <spec> --trace   # every cell on every tick; on failure prints the table
python -m scripts.look trace <spec> "<test>" [--cells a,out] [--from T --to T] [--levels]
python -m scripts.look world <plot> [--y N]   # the live blocks as layers, after a run
python -m scripts.render <spec> [--layers] [--iso] [--y A-B]   # PNGs to Read: a top-down grid per layer
                                       # (axes in the spec's x/z, arrows = signal flow or facing, legend)
                                       # and an isometric view; renders/<spec>/, offline, under a second
python -m scripts.render <spec> --frames "<test>" [--sim] [--iso] [--ticks A:B]   # GIF + contact sheet of key
                                       # ticks: dust strength, lit parts, changed cells in orange; --sim runs
                                       # redsim (moving pistons; the only source for door_cycle), else a trace
python -m scripts.render <spec> --front [--z A-B] [--frames ...]   # a vertical build (a door): one picture per z slice, up at the top
python -m scripts.render <spec> --colour duty --duty jobs.json   # blocks coloured by jobs ({"x,y,z": n})
python -m scripts.render --side-by-side <specA> <specB>   # two builds at one scale
```

`try` builds in your family's plot (it prints `plot: <name>`; folders such as nand or
full_adder share a plot, see `redstone/plots.py`; a `ref_*` rebuild of a community design
builds in `references`; mechanics, builds and input use main). Every
run writes a trace: without `--trace` it holds only the named cells at the ticks the test
read them, which is enough for `look trace` on a truth table. Tests run on satellite servers and
the passing build is copied into your plot in the main world, where the user watches; the
plot's billboard shows what is running. You never need RCON yourself.

Run a spec with `try` (or `retest`), never `pytest -k`: `-k` matches substrings, so `-k xor_`
also runs other families' specs whose names contain it. Specs in `mechanics/`, `builds/` and
`input/` have no plot of their own, so they run in `$REDSTONE_PLOT`, or in main on the main
server when it is unset; set `REDSTONE_PLOT=<plot>` (one the build fits) to run them on a
satellite instead. Set `REDSTONE_OWNER=<your id>` and the plot's status sign, its record and
the showroom entry name you as the one testing.

Run a CPU-heavy offline search (pysat, brute force) on the desktop, not the laptop:
`python -m scripts.remote_run <dir> --jobs N -- python3 script.py`. Its container has python3,
pyyaml and python-sat; anything else goes in a `requirements.txt` in `<dir>`.

## Why, and who does what

Two offline tools run a test on the simulator (`redsim/`, the same 26.3 rules; seconds, no
server) with its causal log on: for every state change, the change, update, scheduled tick,
block event or piston move it came from, back to the harness command that started it.

```sh
python -m scripts.why <spec> [<test>] "why is out on at t32"     # a cell name or x,y,z, and tN
python -m scripts.why <spec> <test> --cell out --tick 32        # the same, structured
python -m scripts.why <spec> <test> --cell piston --why-not     # why it did not change
python -m scripts.why <spec> <test> --first-diff <other spec>   # where two builds first act differently
python -m scripts.duty <spec> [--test T] [--json FILE|-] [--all]   # each block's jobs over the tests the simulator runs (fixtures and a door's hallway walls left out)
```

`why` prints a cause chain like a call stack, the asked change first, with what powers the cell
(direct, `strong` or `weak` through a block, `qc`, dust) and each link (neighbour update, update
through a block, scheduled tick with its delay and when it was queued, a piston's block event,
a moving block landing, carried by glue from a slime or honey block). Runs of dust are one line;
`--depth N` or `--full` shows more than 8 changes, `--list` every change of the cell. Ticks are
the trace's: steps start after the settle (20 ticks unless the test sets one).

```
$ python -m scripts.why tests/why/why_dust_repeater.redstone.yaml lights "why is out lit at t22"
why_dust_repeater::lights (passed), redstone_lamp @5,1,0 at t22: redstone_lamp[lit=true]
  redstone_lamp @5,1,0 (out) lit=true at t22
         powered by repeater @4,1,0 (direct, 15)
         via neighbour update
    <- repeater @4,1,0 powered=true at t22
         via scheduled tick (queued t20, delay 2) <- neighbour update
    <- dust x3 @3,1,0 .. @1,1,0 power 13..15 at t20
         via neighbour update
    <- redstone_block @0,1,0 (input a) air -> redstone_block at t20
    <- harness: drive 0 1 0 on (input a) at t20
```

`--why-not` says whether the cell was ever powered and by what, whether an update reached it
after (a block powered only by quasi-connectivity that hears no update is a BUD), and every
refused piston move with the block in the way (`blocked: immovable`, `blocked: push limit 12`).
`--first-diff` runs both specs on the same test name and shows, for the first tick where a cell
changes differently, the chain on each side.

`duty` counts each design block's jobs (fixtures left out): powers X, conducts (dust, or a solid
block signal goes through), qc, supports X, moved, carried by glue, carries, triggers observer,
observes, stops a piston, delays, inverts, moves (a piston), output. The table lists the fewest
jobs first: a block with one job is a merge candidate (could a neighbour do it as well as its
own?), one with none did nothing the tests saw. `--json` gives the same per block, in spec
coordinates, for a render to colour by.

Both refuse a spec the simulator does not model (levers, buttons, entities, `door_cycle` tests,
`wave` steps, a few blocks) and say why; a door spec's steps tests can be asked, its
`door_cycle` test not yet. A chain through a clock or observer pulse shows its ticks as
"scheduled tick <- scheduled tick" links without the block's own on/off changes in between. The chain is what made the cell re-check, which is not always everything
holding it; the power line shows what holds it.

## The pattern book: one block, several jobs

`docs/PATTERNS.md` lists the merges that make a build compact, each proven by a minimal
`library/mechanics/idiom_*` spec: a shoved line of unlike blocks that re-programs every reader
beside it, a travelling row of observers as a wireless pulse, a powered piston locked by the
blocks another piston moves, a pushed block as a switch contact, one fed block firing three
pistons, a piston that times the next stage itself, a pusher shoved between its own strokes, a
dispenser as wire and delay, a rail line over a piston. Read it before choosing an
architecture, and again when `scripts.duty` shows one-job blocks.

```sh
python -m scripts.patterns                      # every idiom: principle, what it merges, its spec
python -m scripts.patterns <name>               # one entry: example, cause chain, needs, failure modes
python -m scripts.patterns --for <spec>         # the spec's one-job blocks and the idioms that give each a second job
python -m scripts.patterns --score <spec>...    # jobs per block, job kinds per block, share with 2+, idle share, fill
python -m scripts.patterns --check              # each entry's key block still does what the book says (redsim)
```

```
$ python -m scripts.patterns --for door16_shuttle_band
door16_shuttle_band: 22 blocks, 1.41 job kinds per block, 41% with 2 or more, 23% idle, fill 10%

4 block(s) that only 'moved': quartz_block @5,1,3, quartz_block @5,2,3, quartz_block @6,1,3, quartz_block @6,2,3
  stroke_column: payload of the stroke + power source for two pistons (one direct, one by quasi-connectivity) + position signal for a comparator.
  travelling_observer_row: payload of the stroke + pulse source for two consumers + (for the row) the bus that would have joined them.
  blocked_piston_interlock: door block (payload of another piston) + lock of this piston; the constant power needs no switching.
  pushed_block_closes_wire: payload of a piston + conductor + AND gate.

2 block(s) that only 'moves': sticky_piston @3,1,5, sticky_piston @3,2,5
  piston_reports_itself: mover + timing element + start signal of the next stage (and its stop signal).
  piston_serves_two_rows: mover + payload.
...
5 idle block(s) (no job in these tests): remove them, or give them one
```

"Job kinds" are `scripts.duty`'s jobs with targets ignored, so fan-out does not count as
merging. A new idiom is an entry in `docs/PATTERNS.md` in the same shape (the `**Spec:**` line
names the spec, the key block and the job kinds `--check` must find on it; `**Second job
for:**` lists the one-job kinds it absorbs) plus its `idiom_<name>` spec, proven with
`REDSTONE_SERVER=<satellite> REDSTONE_PLOT=mechanics_N python -m scripts.try idiom_<name>`.

## File

`library/<family>/<name>.redstone.yaml`; `name` is unique across the library.

```yaml
name: not_gate
description: An input inverted by a torch on a block.   # one line: what's special about it
traits: [compact, torch_based]         # from redstone/traits.py VOCABULARY
palette:                               # one character -> one cell
  .: air
  '=': smooth_stone
  a: {input: a}                        # air; the harness places/removes a redstone block here
  '>': repeater[facing=west]
  '#': white_concrete
  ): redstone_wall_torch[facing=east]
  o: {output: out, block: redstone_wire}
  L: {name: lamp, block: redstone_lamp}   # named cell: readable by expect, usable by use
  F: {block: redstone_torch, fixture: true}   # test fixture, see below
  _: {reserve: true}                   # air the design needs, see below
layers:                                # keyed by y; rows = z north->south, columns = x west->east
  0: |
    .====
  1: |
    a>#)o
tests:
- name: logic
  truth_table: |                       # inputs | outputs, 1/0; x = don't care (outputs only)
    a | out
    0 | 1
    1 | 0
  delay: 4                             # exact worst-case ticks; or max_delay: N as a bound
  delays: {out: {rise: 4, fall: 2}}    # optional, per output and edge; max_delays: bounds
```

- Every layer has the same width and height; top-left character is the origin.
- Several glyphs with the same `input:` name are one input, driven at every cell in the
  order the layers list them (y, then rows, then columns): a mux select row, a long
  column fed at both ends. In the palette that is one glyph used at each cell.
- `fixture: true` on a block (named or not) marks it as test scaffolding, not design: a
  decay chain, a threshold reader, an analog source. It is placed and tested, but left out
  of the size (`try`, `library/INDEX.md`) and of the checked traits, so a fixture torch
  doesn't break `lightless`.
- `{reserve: true}` is air that belongs to the design (a piston's travel, a frame's
  cell): it counts in the size, and lint fails if a block fills it.
- `initial: {a: 1}` on a test places that input's redstone block with the build, before
  the harness's update pass, so the build starts with the input already on; later
  `drive` steps move it as usual.
- Sequential tests use `steps:` instead: `drive: {a: 1}`, `use: lever` (click a named lever
  or button; buttons release by themselves), `wait: N` ticks, `expect: {q: 1}`,
  `level: {q: 7}` (below). `settle: N` sets ticks after loading (default 20 or delay+4).
- `wave: {out: '0011110000', q: 'xx11'}` checks each cell once per tick: character i
  (`1` on, `0` off, `x` don't care) at i ticks after the step starts, and the step advances
  as many ticks as the longest string. It fails at the first mismatch, naming the tick and
  cell. Use it for hold-for-N-ticks, clock periods, pulse widths and hazard windows; with
  `settle: 0` a wave straight after loading checks that the build stays quiet while it
  settles. Quote the strings (`0011` unquoted is a number).
- `repeat: {times: N, steps: [...]}` runs the steps N times (it nests); the trace marks
  each iteration (`repeat 2/3`) and failures inside name it.
- Containers (`cell` is a named cell or `[x, y, z]` from the origin; item ids may drop
  `minecraft:`):
  - `insert: {cell: feed, item: cobblestone, count: 10}`, or
    `items: [{id: cobblestone, count: 64}, {id: dirt}]`: stack i goes in slot `slot` + i
    (`slot` defaults to 0), replacing what was there; other slots keep their items.
    `clear: true` empties the container first (alone, it only empties it). It writes with
    `data modify block`, which updates comparators.
  - `expect_items: {cell: out, item: cobblestone, count: 30}`: the total count over the
    container's slots, of `item` (default: any) in `slot` (default: all), must equal
    `count`, or lie within `min`/`max`; `empty: true` is `count: 0` of anything. A failure
    lists what the container held, and the trace frame keeps it under `items`.
  - `throughput: {from: feed, to: out, item: cobblestone, ticks: 800, min: 90}`: counts
    `item` (default: any) in `to` and/or `from`, waits `ticks`, counts again. What arrived
    in `to` (else what left `from`) must be within `min`/`max`; the measurement
    (`arrived`, `left`, `per_hour` at 20 ticks a second) goes in the trace frame and the
    test result, and `try` prints it: `PASS flow (throughput out 100 in 800 ticks (9000/h))`.
    Start it once the flow is steady: items already in transit count when they arrive.
- `light_checks: {max: 0, steps: [...]}` runs the steps under `perf` and counts the light
  checks the server's ticks queued meanwhile (every `queueCheckLight` under the profile's
  `tick` root); the count must equal `count` or lie within `min`/`max`, and goes in the
  trace frame. Checks queued inside the harness's own commands are left out, since a lever
  click's `clone` alone queues 4: so is a change the design makes on the spot inside a
  click or `drive` (a lamp lights at once; a copper bulb flips both ways). Put a repeater
  between the input and such a block, so its change happens in a tick. perf profiles the whole server, so it runs only on a satellite, never on
  main (a library spec in a folder without a plot builds in main unless
  `REDSTONE_PLOT=mechanics_1` or `REDSTONE_SERVER=sat1` sends it to one), and within its
  10 s of wall time, which the steps must fit. It can't nest. `light_checks_torch_not_dust` is the worked example.
- A failing `expect`, `level`, `wave`, `check`, `run`, `insert`, `expect_items`,
  `throughput` or `light_checks` doesn't stop the test: the steps run to the end, so the trace is complete,
  and the test fails with the first failure and `(and N more)`.
- Anything else: `run: <command>` runs any command and `check: <if/unless chain>` fails the
  test unless `execute <chain>` passes; `~` is the build origin. A `run` fails when its
  command fails, quoting the server's reply, except when it only did nothing: a reply that
  is empty or starts `Test failed` (a conditional `execute if ... run` whose condition
  failed), `No entity was found`, `Nothing changed`, `Could not set the block` (setblock to
  the state already there), `An objective already exists by that name`, or says a clock
  `is already at time marker` or a game rule `is already set to` the value. An objective outlives the test with its scores, so pair
  `scoreboard objectives add X dummy` with `finally: [scoreboard objectives remove X]`.
  `log: <command>` runs a command the same way and records its reply in the trace; `try`
  prints each one under the test's result line (use it to read contents, NBT or strengths).
  A test's `finally: [<command>, ...]` runs after its steps even when they fail, e.g. to
  restore a gamerule or the time. A test whose `run`/`log` steps set a gamerule must restore
  it in `finally` (lint enforces it): a failed step or killed server otherwise leaves it set,
  and the world saves it. E.g.
  `run: 'data merge block ~2 ~1 ~0 {Items:[{Slot:0b,id:"minecraft:stick",count:1}]}'`,
  `check: if block ~3 ~1 ~0 comparator[powered=true]`,
  `check: positioned ~2 ~1.5 ~0 if entity @e[type=item_frame,distance=..1,nbt={ItemRotation:3b}]`.
  `library/builds/steps_probe` and `probe_cells` are working examples.
- In `run`/`check`, `~` on x and z is the centre of the origin block (Minecraft centres the
  integer origin), so `~2 ~1 ~0` is the middle of cell (2,1,0) and `~2.5` is its edge. A
  minecart summoned on an edge is off its rail. Selectors can't take `x=~`; use
  `positioned ... dx=`/`distance=`. The clear kills entities in the plot box, 2 blocks
  around it and up to the build height; kill anything that flies further yourself.
- Set container contents with `insert` or `data merge block` (or put them in the state):
  `item replace` into a hopper or decorated pot doesn't update a comparator reading it.
- Keep each `run`/`log` under ~1 KB (RCON drops a command over 1400 bytes; lint checks this); summon empty and fill with
  `item replace entity`.
- Inputs in one `drive` apply in the order listed, which decides same-tick scheduling races,
  so a race between two inputs is tested one order at a time (one test per order). Two
  `drive` steps with no `wait` between them happen in the same tick: a 0-tick pulse.
- Drivers are always strength-15 redstone blocks. For another strength, build the source
  as a fixture (a hopper or composter read by a comparator, marked `fixture: true`) and set
  it with `run: data merge block ...` or `run: setblock ...`. A redstone block also powers
  comparator sides and lamps beside it, which a hard-powered block in the same place would
  not; where the interface matters, put the real feed block between the driver and the
  design.
- Entities summoned by `run` don't count for the `uses_entities` trait; list them in
  `entities:` to claim it.
- What a named cell reads (`expect`, truth tables, traces): 1 when the property below is
  true, and analog blocks their 0-15 `power` (any value above 0 counts as 1 in `expect`).
  Waxed and oxidised copper variants and every wood of door/trapdoor/gate are included.

  | Blocks | Reads |
  |---|---|
  | redstone_wire, daylight_detector, target, sculk_sensor, calibrated_sculk_sensor, light/heavy weighted pressure plates | `power` 0-15 |
  | redstone_torch, redstone_wall_torch, redstone_lamp, copper_bulb | `lit` |
  | repeater, comparator, observer, lever, buttons, other pressure plates, powered_rail, activator_rail, detector_rail, note_block, lectern, lightning_rod, tripwire, tripwire_hook | `powered` |
  | piston, sticky_piston | `extended` (a retracting base is a moving_piston and reads 0) |
  | trapdoors, doors, fence gates | `open` |
  | dispenser, dropper, crafter | `triggered` |
  | hopper | 1 when locked: reads `enabled=false` |

  Anything else (and a cell that starts as air) needs a `check:` step.
- `level: {cmp: 7}` fails unless each cell's exact strength (0-15) matches, and reports the
  measured values. It reads a comparator's output (its `OutputSignal`, not just `powered`),
  or the `power` of dust and the analog blocks above; lint rejects it on any other cell.
  `try --trace` also records comparator outputs, and `look trace <spec> "<test>" --levels`
  shows them.
- Entities: `entities: [{type: minecart, pos: [2.0, 1.0, 0.0], nbt: '{...}'}]`. `pos` is
  relative to the centre of the origin cell, because the build runs under
  `execute positioned <int>`, which centres x and z: `[2.0, 1.0, 0.0]` is the middle of
  cell (2,1,0). Hanging entities (item frames) need integer x and z; `.5` lands in the next
  cell. Block-entity NBT goes in the state:
  `'hopper[facing=down]{Items:[{id:"minecraft:redstone",count:1}]}'`.

## Sketches: holes the search fills

When you know the architecture but not every block, write the spec as usual and leave the
cells you are unsure of as holes. `scripts.fill` tries every fill of them against the spec's
own tests and tells you which ones work, which states each hole ever takes in a working fill,
and where the rest fail. Keep sketches in `sketches/<family>/` (laid out like `library/`, so
the plot is the same); `try` refuses a spec that still has holes.

```yaml
palette:
  t: {hole: torch}             # every t cell belongs to hole `torch`
  s: {hole: block}
holes:
  torch: {states: [air, '@torch', '@dust']}          # states, groups, [prop=*] wildcards
  block: {states: [air, '@solid', glass], same: true} # same: one state for all its cells
  feed:  {states: ['repeater[facing=*,delay=1]', '@dust'], cost: {'@dust': 0.5}}
```

Without `same`, each cell of a hole is its own unknown over the hole's states. A `grow` hole adds region cells
(below). `cost` weighs
states for `--minimise blocks` (default: air 0, anything else 1; `default:` changes the rest).
Groups (`redstone/holes.py` GROUPS): `@air @solid @glass @dust @air_or_dust @air_or_solid
@repeater @repeater1 @comparator @diode @torch @observer @piston @sticky_piston
@redstone_block @sticky @wiring @any`, and one per pattern-book idiom that is a single-cell
choice: `@stroke_column` (solid, redstone block, composter), `@pulse_row` (solid or observer),
`@reporter` (air or observer), `@line_stop` (air, solid, obsidian);
`sketches/mechanics/idiom_stroke_column_sketch` uses the first. `@solid` is stone, standing for any full conductive
block; name a block outright when it must be that block (slime, obsidian). A hole can't be a
named cell, an input or in a door's doorway. States redsim does not simulate are left out,
and the run says so.

```sh
python -m scripts.fill <sketch> [--max N] [--minimise blocks|volume] [--budget B] [--near N] [--grow-all] [--write [PATH]]
python -m scripts.fill <spec> --score     # how far a concrete spec gets through the same checks
```

It prints the space (the product of the alphabets), the best `--max` fills as your layers with
the holes filled in, per hole the states seen in passing fills, and the commonest first
failures of the rest. For example, `sketches/and/and_torch_flat_sketch` (and_torch_flat with
both torches, the blocks they hang on and the block under the middle dust blanked):

```
and_torch_flat_sketch: 5 unknowns, 2,352 fills (7 x 7 x 4 x 4 x 3), simulated at the and plot's origin
tried 2,352 of 2,352 fills in 0.6 s (redsim screen, then spec.run on SimRig, 6 processes): 1 pass every simulated test
#1  blocks 5  volume 24
  y=0     y=1
  .=...   a-S).
  ...So   ...m.
  .=...   b-S).
  torch (3,1,0) = ) redstone_wall_torch[facing=east]
  ...
first failures of the other 2,351:
     1,737  logic: row 1 (a=0 b=0) wants out=0
       588  logic: row 3 (a=1 b=1) wants out=1
```

When nothing passes it prints the 3 fills that held the most of the screen's checks (`--near N`
for more, or for some beside passing fills; `--near 0` for none), each with its score and the
first check it failed:

```
score 0.889: 128 of 144 checks hold; first failure: toggles: check if block ~3 ~6 ~1 air (tick 120)
```

The score is the share of the screen's checks (truth-table outputs, expect, level, wave and
block checks, a door's doorway cells) that hold with every test run to its end, so a fill that
fails early but recovers scores above one that breaks for good. It is a partial credit to anneal
on: `python -m scripts.fill <spec> --score` prints it for a concrete spec (exit 0 only at 1.000),
and `scripts.fill_screen.score(spec, vs, plot, fills)` gives it to a tool for a batch of fills
(about 4,000 a second). Chart a near miss with `scripts.timing` and ask `scripts.why` about the
piston that misbehaves: a fill that passes one cycle and fails the next shows what the
architecture is missing.

### Growing holes: cells the search may add

When the architecture needs a block you can't place yet (a relay cell that changes once per
stroke, say), give a hole `grow: N` and a `region`. The search may then turn up to N air cells
of the region into the hole's non-air states, besides the hole's own cells (a growing hole
needs none):

```yaml
holes:
  relay: {states: [air, '@observer', note_block, stone], grow: 2,
          region: {box: [[1, 1, 1], [8, 9, 1]]}}     # or region: [[x, y, z], ...]
```

Region cells already taken (blocks, other holes, reserved cells, inputs, the doorway) are left
out. Fills come by the number of added cells: every fill with none, then one, then two; the
first count with a passing fill ends the search (`--grow-all` goes on), and within a count the
cheapest come first, so the ranking is by total cost, added cells included. The header gives
the space (it grows as C(cells, k) x states^k, so keep N and the region small: 19 cells, 6
states and N = 4 is 5.2 million fills) and a line per count:

```
  0 added cells: 1 fills, 0 pass
  1 added cell: 114 fills, 0 pass
```

Keep the region inside the box you want: the screen does not check `max_volume`.

Read it like this. "Proved empty" means every fill was run and none passes, so the holes
can't be filled from those alphabets: widen an alphabet, add a hole or change the
architecture. "Searched N, found none" means `--budget` stopped it first (fills are tried
cheapest first, so a cheap answer turns up early). A hole whose passing fills all agree is
settled. If one row dominates the failures, that is the row your architecture fails.

How it decides. Every fill runs on redsim (exact for the ported blocks: dust, torches, diodes,
observers, pistons, slime, honey, solids) at your plot's origin. Small spaces run each fill
through `spec.run` on SimRig, as a server test would. From 20,000 fills on (or `--engine
screen`), the Rust screen (`redsim/src/bin/fill.rs`, about 100,000 fills a second on six
threads) first runs every fill on each test's fixed schedule and drops it at the first check
it fails: a truth-table row's outputs once settled, an expect, level or wave step, or a
`check: if block ~x ~y ~z <block>` step. Only the
fills it passes go through `spec.run`. Tests SimRig can't run (`door_cycle`, levers, entities)
are named in the output. A door's `door_cycle` is screened only. The doorway must be all air
once the input rises and shut again once it falls, both within a loose bound on `max_open` and
`max_close` (reading R: 2 ticks for the repeater plus 2 spare), and still so 40 or more ticks
later. A door's fills stay candidates until `try` passes them, and a door sketch with no
survivors is never reported as proved empty. If the screen would take more than a minute,
the space goes to the desktop through `remote_run` (one process per CPU), but only when the
desktop answers and has search CPUs free. Otherwise it runs here and says so. `--remote`
waits for CPUs and `--local` never asks.

`--write` saves the best fill as a concrete spec beside the sketch (`<name>_filled`, or the path
you give), with your palette, layers and tests, and prints the `try` command that proves it
on a satellite. A sketch outside `library/` needs `REDSTONE_SPEC_PATH`, and `--write` prints
that too. Move the result into `library/` once it passes.

## Doors

Piston doors live in `library/door/`, which builds in the `bigdoor` plot (112x64x112, room
for a 16x16 door and its mechanism). `library/door/door_2x2_flush_harness_check` is a
working example. A door spec has a `door:` section and a `door_cycle` test:

```yaml
door:
  doorway: {origin: [5, 1, 1], width: 2, height: 2, facing: north}  # min corner; facing = front
  depth: 1                    # hallway cells checked on each side of the doorway
  blocks: closed              # door material read from the doorway as placed, or [ids]
  surface: [white_concrete]   # hallway walls/floor/ceiling material (default: the door blocks)
  input: door_in              # an input (drive cell) ...
  repeater: rep               # ... behind this named fixture repeater[delay=1]
  tier: FULL                  # SUPER, FULL, SEMI or QUART
tests:
- name: cycle
  door_cycle: {cycles: 2, max_open: 6, max_close: 6, tier: FULL, max_volume: 108}
```

- A door aimed at a record is judged by the rules in `docs/rules/` (`door-rules.md` in full,
  `door-rules-for-dummies.md` in brief): read them first and cite their sections.
- The build is placed with the input off, in `initial` (default `closed`); each change of
  the input toggles the door. The input is Squid's repeater input: the harness places the
  redstone block behind the fixture repeater, and **tick 0 is the first tick at whose end
  that repeater's output has changed**. The door's own lever or button, if it has one, can
  be named as `device:` so the volume leaves it out. A rebuilt door whose lever can't take a
  fixture repeater can instead give `lever: <named lever cell>` (no `input`/`repeater`): the
  harness flips it as a player's click does, and tick 0 is the first tick after the click.
  That is player-phase input, so anything the lever schedules fires a tick earlier than
  under repeater input (MC-172213); counted from the flip as "+1", a time reads one more.
- Build the hallway's walls, floor and ceiling (`surface` material) around the doorway for
  `depth` cells each side, so the doorway starts at y >= 1. The hallway's two ends stay
  open; anything else in view that is air, a piston head, a moving piston or another block
  is circuitry and costs the seamless tier. Lint checks the geometry, the fixture and that
  the hallway is clear, on through the whole build: the hallway the door is installed in runs
  past `depth`, so nothing may stand in the doorway's prism. A prototype that breaks this
  says so with `walk_through: false` (lint then requires something to stand there).
- Every tick of an operation the harness reads the hallway and the cells beside it (960
  cells for a 16x16 at depth 1), never the whole build, until the hallway has been static
  for 40 ticks. Times are reported under three readings of the rules, since Squid's is
  not settled (HANDOFF open question): `R`, the rule as written (a movement ends when it
  lands, start + 2); `H1`, the tick the hallway holds its final pattern of real blocks (a
  pulled block counts as gone once its origin is air); `R1`, as R but a 0-tick pull counts
  as instant. `max_open`/`max_close` bound the `reading` (default R). Visible times, the
  seamless grade of each column (L = nothing visible, D = no circuitry but entities,
  - = circuitry) and the tier reached go in the result; `try` prints one line.
- Volume: the box of everything the wiring ever occupies (Squid 4.2), blocks and
  entities, leaving out the doorway, the input fixture, the hallway except when open, and
  surface material on the hallway's walls or `outer_surface` boxes. At rest the region
  (build bounds and hallway, 2 cells around) is narrowed from each face, comparing slabs with
  the air above them and testing cells only in the outermost slab that isn't air; during
  motion only the cells along each piston's line are read, and each fired piston's head cell
  counts. A block moved by a piston that was itself moved is seen only at rest. Signs and
  other decoration inside the box count. `max_volume` bounds the circuitry volume.
- Placing a door: the harness's update pass (cloning every block onto itself) pulses every
  observer, which can set a door's mechanism off before the test. `update_pass: unobserved`
  sets observers last and skips cloning what they face; `update_pass: none` skips the pass;
  `update_pass: strict` sets every block with `setblock ... strict` (no neighbour or shape
  updates at all) and runs no pass. Observer-heavy builds need `strict`: LegDen's 10x10
  (1,843 observers) fires itself apart under the other three and stands still under
  `strict`. A strict build gets no updates, so dust, torches and comparators must be saved
  in their settled states (as a build read from a world is). `door_cycle` fails first if the
  door does not stand in its `initial` state after settling. The packaged `place` function
  and the showroom use the same pass.
- A door in one plane can be drawn as text: `python -m tools.plane_door PICTURE.txt` writes the spec
  (hallway walls, fixture repeater behind the input observer, a steps test the simulator can run
  and the `door_cycle`), and a `holes:` header line makes it a sketch. `library/door/door_3x3_plane`
  is drawn from `sketches/door/door_3x3_plane.txt`. Give every door spec such a steps test (input
  on, wait, `check` the doorway cells are air; off, wait, check the door blocks): `why`, `duty` and
  `patterns` run it, and they cannot run `door_cycle`.
- Settle the motion before the wiring. `sketches/door/door_3x3_motion` is a layout with no wiring,
  driven by `scripts.timing --schedule`; `python -m scripts.pulses` finds its pulse order and gaps
  (below; `door_3x3_words.py` and `door_3x3_gaps.py` beside it are the hand-written first version).
- Scale: the per-tick hallway probe and the piston-line pass for LegDen's 10x10 (8,616
  blocks, 1,684 pistons) are 35,000 commands and take about 20 ms a tick; each rest scan
  takes about 0.2 s. Data packs share a satellite's 1 GB heap: a 44 MB pack (an older
  whole-region pass) ran it out of memory at `reload`.

## Timing charts and firing schedules

`python -m scripts.timing <spec> [--test T]` runs the spec in redsim (the exact 26.3 port, no
server) and prints, one column per tick, every piston that fires, each named cell's signal
and, for a spec with a `door:` section, the doorway. A door spec's `door_cycle` is driven by the
tool itself (input on, wait until still, input off); any other test runs through `spec.run`.
Ticks count from the end of the load, and the schedule uses the same ticks. A row is a cell
where a piston fired, so a piston that another piston moves shows up on each cell it fires
from (`~` while it is pushed). Long runs print their first four bursts of motion and list the
rest; `--from/--to` picks a window, `--all` adds pistons that never fire, `--png FILE` draws it.

- `--extract FILE.json`: the run's firing schedule, `{"events": [{"tick", "piston": [x, y, z],
  "fire": "extend"|"retract"}]}` in the order the server ran them. Only events that moved
  their piston are listed (an event the server cancels is not).
- `--edit "x,y,z: 26->28; x,y,z: 40->none; x,y,z: +extend 50"` or `--schedule FILE.json`:
  replays the build with every piston scripted. Pistons ignore power and fire only at the
  schedule's ticks, in its order; everything else (wiring, moving blocks) runs as before. An
  event at a piston still moving waits for it to land during that tick and is queued then, as
  power queues a landing piston's event from its placement check: a piston that a short
  retraction lands mid-tick fires in that same tick; one that lands at the end of the tick
  fires the next tick (the chart shows the tick it really fired). A
  moved event goes last in its new tick, or k-th with `28#k`. Whether a retraction is short (spits
  its block) is decided as checkIfExtend decides it, when the event is queued. The
  replay prints the new chart, when the doorway is clear and closed (and any cell never
  cleared), events that could not fire, and the first tick and cells where the world
  differs from the original run. An unedited schedule replays to the same world on every
  tick. Use it to settle a firing order before designing the wiring that produces it.
- `--trace`: the last server trace's door moves (`door_cycle` tests only), each moved
  hallway block's start and landing, ticks from the repeater's flip.

Limits: the specs redsim can load (no droppers, hoppers, levers, buttons or entities; the tool
then says why and falls back to the trace); a door with a lever input. "Clear" means every
doorway cell is air, so it reads like H1, not R.

```
$ python -m scripts.timing door_2x2_flush_harness_check --edit "3,1,1: 26->28" --from 20 --to 30
door_2x2_flush_harness_check / cycle: replay of 8 scripted events
== ticks 20..30
         2    |    3
         01234567890
  3,1,1  ########R<.
  3,2,1  ######R<...
  8,1,1  ######R<...
  8,2,1  ######R<...
    rep  __111111111
doorway  ######11...
doorway: clear from tick 28, not closed at the end
events: 26:R@8,2,1  26:R@8,1,1  26:R@3,2,1  28:R@3,1,1
first difference from the original run: tick 26, 3 cells; 3,1,1 moving_piston[facing=east,type=sticky] -> sticky_piston[extended=true,facing=east]; 4,1,1 moving_piston[facing=east,type=normal] -> piston_head[facing=east,short=false,type=sticky]; 5,1,1 air -> smooth_quartz
```

## Firing orders

`python -m scripts.pulses <spec> [--toggle]` finds which pistons of a door to fire, in what
order and how far apart, so the doorway goes from closed to open and back to exactly the start.
The spec is a motion layout with a `door:` section and a `door_cycle` test (pistons and door
blocks; wiring may stay, since scripted pistons ignore power). It is the step before the wiring:
settle the order here, then design the wiring that produces it.

- An op fires the piston standing at a cell: `P2@x,y,z` is a 2 gt pulse (extend, retract 2 gt
  later: a sticky piston leaves a pushed block out, or fetches the block two in front), `E@`
  extends and holds, `R@` retracts. A piston another one moved is named by the cell it fires
  from. `--width 1,2,3` tries other pulse lengths; `--no-holds` / `--no-pulses` narrow the ops.
- The order search runs on rest-to-rest moves: each op is run on redsim from a world at rest
  until it is at rest again and memoised, so the model is the game's own pistons, not a hand
  model. Pistons whose moves within `--group-depth` (2) ops of the start share no cell are
  searched apart and fired in parallel; the groups' plans are then run together once more, and
  if they interfere, or a group has no plan, every piston is searched as one group.
- Without `--toggle` it finds the shortest opening train and the shortest train back; with
  `--toggle` one train that does both, the same pulses opening and closing (an op that finds no
  piston, or a blocked one, does nothing that time). The search is breadth-first and exhaustive
  up to `--max-ops` (10) ops a group, so "no train of up to N ops exists" is a fact about
  one-op-at-a-time trains of those op kinds; a group that hits `--max-states` says it stopped.
- Gaps: each op waits g ticks after the last earlier op of its train it shares cells with
  (ops that share none fire together). All g start equal (the smallest of 3, 4, 6, 8, 12 that
  works) and are lowered one at a time while redsim still opens, clears and closes the door and
  brings the moved cells back: best found, not exhaustive. `--top K` fits K orders a group.
- Prints each group's shortest train, the best schedule, its chart (as `scripts.timing`) and
  when the doorway is clear and closed, counted from each train's first event. `--json FILE`
  writes the schedule (`scripts.timing <spec> --schedule FILE` replays it to the same ticks);
  `--png FILE` draws the chart.

Limits: each op of the order search starts from rest, so overlapping moves (a piston fired
before the last move has landed) appear only as the gap fitting finds them; a pulse on an
extended piston (off, then on) is not an op; specs redsim cannot load; comparators lose their
stored output between moves. Large doors (door16) blow up the state count: use `--max-states`
and expect "not exhaustive".

```
$ python -m scripts.pulses sketches/door/door_3x3_motion.redstone.yaml --toggle --no-holds
door_3x3_motion: toggle (one train opens and closes); ops: 2 gt pulses; up to 10 ops a group, one op at a time, each run to rest
10 pistons in 7 groups that move apart (within 2 ops of the start); 1181 moves run on redsim, 1.4 s
  [0,3,1]: 2 states; shortest one train that opens and closes: 1 ops
  [0,4,1]: 2 states; shortest one train that opens and closes: 1 ops
  [0,5,1]: 2 states; shortest one train that opens and closes: 1 ops
  [1,2,1 3,0,1 3,1,1 3,7,1]: 142 states; shortest one train that opens and closes: 7 ops
  [6,3,1]: 2 states; shortest one train that opens and closes: 1 ops
  [6,4,1]: 2 states; shortest one train that opens and closes: 1 ops
  [6,5,1]: 2 states; shortest one train that opens and closes: 1 ops
  best [0,3,1]: P2@0,3,1
  best [0,4,1]: P2@0,4,1
  best [0,5,1]: P2@0,5,1
  best [1,2,1 3,0,1 3,1,1 3,7,1]: P2@3,1,1 P2@1,2,1 P2@3,0,1 P2@3,2,1 P2@3,0,1 P2@3,1,1 P2@3,7,1
  best [6,3,1]: P2@6,3,1
  best [6,4,1]: P2@6,4,1
  best [6,5,1]: P2@6,5,1
gaps fitted on redsim for 1 order in 0.4 s (descent: best found, not exhaustive)
opening train from tick 24: +0 P2@0,3,1 | +0 P2@0,4,1 | +0 P2@0,5,1 | +0 P2@3,1,1  +3 P2@1,2,1  +6 P2@3,0,1  +9 P2@3,2,1  +12 P2@3,0,1  +16 P2@3,1,1  +16 P2@3,7,1 | +0 P2@6,3,1 | +0 P2@6,4,1 | +0 P2@6,5,1
closing train: the same, from tick 62
doorway: clear from tick 42 (18 gt after the opening train starts), closed from tick 80 (18 gt after the closing train starts)
== ticks 23..82
           |    3    |    4    |    5    |    6    |    7    |    8  
         345678901234567890123456789012345678901234567890123456789012
  0,3,1  .E>R<..................................E>r<.................
  0,4,1  .E>R<..................................E>r<.................
  0,5,1  .E>R<..................................E>r<.................
  1,2,1  ....E>R<..................................E>r<..............
  3,0,1  .......E>r<..E>R<............................E>r<..E>R<.....
  3,1,1  .E>R<..~~    ~~~~.ER<..................E>r<..~~    ~~~~.ER<.
  3,2,1            E>R<.   ~~~                  ~~ ~~ ~~.E>r<.   ~   
  3,7,1  .................E>R<..................................E>r<.
  6,3,1  .E>R<..................................E>r<.................
  6,4,1  .E>R<..................................E>r<.................
  6,5,1  .E>R<..................................E>r<.................
    rep  111111111111111111111111111111111111111111111111111111111111
doorway  ###2222222332222222....................777777888998888899###
doorway: clear at ticks 42..61, closed at ticks 23..25 80..82
E extend fires  R retract fires  r short retract (spits)  > extending  < retracting  # extended  . retracted  ~ pushed by another piston  (blank) no piston here  doorway: . clear, # closed, n cells occupied  signals: _ off, 1-9 a-f level
```

## Wiring a schedule

`python -m scripts.route <spec> --schedule F.json` wires a door's pistons to a firing schedule:
the step after `scripts.pulses`. The spec holds the fixed parts only (pistons, door blocks,
hallway, input fixture); `--strip <wired spec>` writes one from a finished door, and
`--seeded` keeps whatever wiring the spec already has and routes the rest, so you can draw the
hard part by hand and leave the long lines to it.

```sh
python -m scripts.route <spec> --schedule F.json [--grow N | --region x,y,z:x,y,z] [--seconds S] [--jobs N] [--write [PATH]]
python -m scripts.route --strip <wired spec> [--write PATH]     # pistons, door, hallway and fixture only
python -m scripts.route --check <wired spec> --schedule F.json  # does its wiring keep the schedule?
```

- The schedule: `scripts.timing --extract`'s events (door_cycle ticks), `scripts.pulses --json`
  (its trains start `--lead` ticks after each input edge, default 4), or pulses relative to
  each input edge, `{"pulses": [{"piston": [x, y, z], "at": [6, 18], "length": 2}]}`. Observer
  wiring fires the same train on both edges, so it serves toggle schedules; a target in one
  operation only is named and left, and so is an extend on an odd tick that no landing explains
  (everything it places delays by an even number of ticks). `scripts.pulses` fits gaps without
  the wiring's delays: for the 3x3 it gives odd gaps and fires all six rim pistons at the
  train's start, which no wiring reaches that soon, so `door_3x3_plane.schedule.json` (even gaps,
  rims staggered along their lines) is the one that routes.
- The region: the doorway's plane, the fixed parts' box grown by `--grow` (1), minus every cell
  the schedule's replay ever fills, the hallway and the cell two in front of each sticky face.
- How: the schedule is replayed with the pistons scripted, which gives the targets (each
  extend and retract, in ticks from its input edge) and the motion. An abstract tick model of
  observers (2 gt, one pulse per change), note blocks (powered at once, strongly powered by an
  observer, so they power the pistons beside them), iron trapdoors (watchable, conduct
  nothing), repeaters and quasi-connectivity on the cell above a piston, with pushes blocked by
  extended pistons, predicts every piston event the wiring causes. Each target is routed by an
  A* over (cell, tick) from the input or any element already placed, or merged into a note block,
  trapdoor or dangling observer whose downstream reaches it at the right tick; a piston that
  fires again later is routed through such a merge point, with its later pulses at once. Each
  whole routing is run on redsim unscripted; restarts put failed targets first until
  `--seconds`, one seed a job, and the fewest cells that redsim passes wins.
- Prints each target's tick against the target in both operations, the wiring's cells by kind
  and the mechanism's box (pistons, wiring and every cell the motion passes; the door rules'
  volume for a door in one plane), the plane as a picture, and for a target it could not serve
  a lower bound on when anything it places could reach it and `scripts.why --why-not` on the
  routing. `--write` saves the spec (`max_volume` set to its box) and prints the `try` command.

```
$ python -m scripts.route sketches/door/door_2x2_plane.redstone.yaml --schedule sketches/door/door_2x2_plane.pulses.json --jobs 1
door_2x2_plane: 8 targets (4 extends) over 2 operations, 36 free cells in x 0..7, y 1..6, z 1..1
routed in 0.6 s; redsim, unscripted, ticks from each input edge:
  target            want  got (open, close)
  extend 1,3,1        +8  +8 +8
  ...
  retract 6,4,1      +10  +10 +10
wiring: 14 cells (7 obs, 4 note, 3 trap); mechanism box 8x4x1 = 32 (x 0..7, y 1..4, z 1..1)
  y4  NE.QQ.XN
  y3  vE.QQ.Xv
  y2  v......D
  y1  D>I<ND<N
8 of 8 targets on time
```

`sketches/door/door_3x3_plane_stripped` is `door_3x3_plane` with its 39 cells of wiring taken
out; routed from scratch against `door_3x3_plane.schedule.json` (4 jobs, `--seconds 150`; the
default is 60) it came back as
`door_3x3_plane_routed`: 39 cells (30 observers, 7 note blocks, 2 trapdoors), box 9x9x1 = 81,
every target on its tick, and on a server it opens in 34 and closes in 32 with volume 81, as the
hand-wired door does. Of four seeds all four passed, with 39 or 40 cells.

Limits: wiring in one plane is what it has been tried on (`--region` allows more); no dust, so
nothing carries a change faster than an observer, note block and trapdoor (three cells per
2 gt); no torches, so no inverted holds, and one train for both edges; the model knows
pushes, landings and blocked pushes from the replay, not new motion the wiring would cause;
a strict-placed note block's instrument is left at its default.

## How a truth table is measured

Rows run in order and end by repeating the first (so the design must reset); `reset: false`
skips that replay, e.g. for a toggle sequence of odd length. For each row the inputs change
together, and the delay is the ticks until every output matches; the test's `delay` is the
worst row. Then it holds for the settle time and checks the outputs again. A redstone tick
is 2 game ticks; delays here are game ticks.

- Each output's edge in a row is `rise` or `fall` from the value it ended the previous row
  on (for the first row, its value after loading); an output that doesn't change has no
  edge. Its delay is the tick it first matches. `delays: {cout: 2, sum: {rise: 4, fall: 2}}`
  asserts the exact worst case per edge (a plain number: over both edges), `max_delays`
  bounds them, and either fails if the table never makes that edge. `try` prints the
  measured worst cases on PASS: `PASS logic (delay 4; sum rise 4 fall 2, cout rise 2 fall 2)`.
- `x` in an output column: that output isn't checked in that row. It has no edge there, and
  the next row's edge is from whatever it held.
- `glitch_free: true` reads every tick of the settle and hold: an output that leaves its
  expected value after first matching fails, and so does one the row doesn't change that
  moves at all. Without it only the end of the hold is checked.
- The `instant` trait needs a test with `delay: 0`; zeros in `delays` don't count.
- `tile: [dx, dy, dz]` on a truth-table test builds a second copy at that offset (lint
  fails if the copies put different blocks in one cell or a copy's input cell is not air)
  and drives it one row ahead: copy A gets row i while copy B gets row i+1 (wrapping), and
  both copies' outputs are checked on every row. B's cells appear as `B.<name>` in traces
  and failures; delays are the worst over both copies. Add it as a separate test so the
  single-copy delay stays measured on its own. `library/and/and_torch_1wide` has one.

## Traits

Checked ones must be true of the blocks or `try` fails: silent, lightless, pistonless,
entityless, uses_entities, flat, one_wide, instant, tileable (a `tile` test with dy 0) and
stackable (a `tile` test with dy not 0). Variants that claimed tiling before tile tests
existed are listed in `redstone/traits.UNTILED` until they gain one; add no new names
there. The rest are your claim; only claim
ultracompact/ultrafast if nothing in the family beats it (`library/INDEX.md`).

`lightless` means the design queues no light checks: no block in it changes light emission
or dampening, or is shape-occluding (daylight detectors, lecterns, sculk, pistons), when it
changes state. Dust, repeaters and comparators are fine; see `redstone/traits.LIGHT`. To
show it in the game, wrap a test's steps in `light_checks: {max: 0}`.
`silent` is about normal operation; the fizz of a torch burning out doesn't count. Sizes
and `one_wide` leave out driver cells, so they assume inputs arrive from outside the
footprint; when an input cell sits inside it, say so in the description.

## Journal

Before starting a design, run `python -m scripts.journal search "<target or idea>"` so a failed idea is not retried blind. After every attempt, pass or fail, add an entry: `python -m scripts.journal add --target T --idea "..." --result pass|fail|partial --why "..." [--spec path] [--tags a,b]`. `list --target T` and `show ID` read it back. The journal database, set by `$REDSTONE_JOURNAL`, stays out of the repo.

## Principles

Design rules, each backed by a passing spec (most are rebuilt `ref_*` designs; see
`docs/research/videos.md`). [M] measured, [I] inferred.

- Compactness: treat signal strength as data. Dust decay, container constants and subtract
  comparators replace whole gates: an 8-bit adder in 11x17x5 (`ref_sloimay_cca_8bit_5hz`), a
  16-way strength decoder in 18x3x4 (`ref_unknown_redcoder_3wide`). [M]
- Compactness: stack one 2-layer cell per bit in y and run carries and buses up the stack
  (`ref_mattbatwings_counter_8bit_3x3`, 3x18x4 for 8 bits; `ref_llucas_inc8_2t`). [M]
- Compactness: one comparator loop holds a whole 0-15 value with no decay
  (`ref_unknown_lra_hex_rs_horizontal`, 3x3x5). [M]
- Speed: derive every stage from one shared signal in the same tick rather than rippling bit
  to bit; latency is then independent of width (12 gt for 1- and 7-bit carries in
  `ref_sloimay_cca_8bit_5hz`; every bit at +8 gt in `ref_mattbatwings_counter_8bit_3x3`;
  4 gt at any strength in `ref_mattbatwings_hex_line_flat`). [M]
- Speed: dust, glass and wool add no ticks; only diodes do, 2 gt per repeater or comparator and
  4 gt per torch pair (`ref_mattbatwings_diag_up_repeater`, `ref_mattbatwings_diag_up_torch_pair`,
  `ref_mattbatwings_comparator_fanout4`). [M]
- Speed: a rear-minus-delayed-side pulse shaper gives 2d gt for repeater delay d >= 2 and
  nothing at d = 1 (`ref_unknown_config_clock`). [M]
- Simplicity: give each timing its own knob; one repeater sets a clock's period and another its
  pulse width, and changing one leaves the other alone (`ref_unknown_config_clock`). [M]
- Simplicity: one-hot outputs built from parallel analog paths hand over with a 2-4 gt gap or
  overlap, so a consumer samples after the settle time (`ref_llucas_dec005`,
  `ref_unknown_redcoder_3wide`, `ref_antekcookie_cmp8`). [M]
- Debuggability: read timing from the diode, not the lamp; a lamp adds 4 gt to every fall
  (`ref_unknown_lra_tff_repeater_lock`: repeater off at 88, lamp at 92). [M]
- Debuggability: name every stage's output, so one truth table tests every prefix and shows
  what the design really computes (`ref_mattbatwings_cmp8_eq`). [M]
- Debuggability: container contents are logic. A rebuild must take them from the .schem block
  entities, and a test should sweep every strength with `level` checks
  (`ref_llucas_torchless_a`, `ref_aminotreal_hex_halfer`, `ref_mattbatwings_hex_line_flat`). [M]
- Compactness: a one-way dust staircase (dust over a transparent step) is a free OR or carry
  bus; every stage reads the lower ones in the same tick (`ref_aminotreal_incrementor_4bit`,
  rise 6 on every bit; `ref_librok_vertical_priority_15`, 4 gt for 15 levels). [M]
- Compactness: give a second read port by storing each bit twice, not by a mux
  (`ref_librok_register8_dual_read`). [M]
- Compactness: a decaying dust chain is a budget; put a regenerating repeater before it reaches
  0, or the far end silently drops out (`ref_mixel_priority_8bit` misses by one dust,
  `ref_tlamp_updown_load_counter` loses bit 6, `ref_mattbatwings_call_stack_16x10` needed one
  added repeater). [M]
- Speed: dust-only logic adds no delay of its own; a dust OR and fan-out signum is 0 gt to the
  dust (`ref_walvischris_signum_5bit`, `ref_mattbatwings_signum_8bit`). [M]
- Simplicity: make a program a block swap per bit, a repeater or wool, a target or wool, so it
  is changed by setblock with no rewiring (`ref_mattbatwings_encode_h2v`, `ref_rt_rom_display`). [M]
- Simplicity: a compare-mode clear passes ties, so a side of 15 cannot clear a stored 15
  (`ref_samosthesage_hex_fifo_vertical`); keep data below the clear level or use subtract. [M]
- Debuggability: rebuild a stateful design from its saved states (power, lit, comparator
  output, container items) and place it with `update_pass: strict`; a stripped skeleton can
  settle differently or not at all (`ref_mattbatwings_sqrt8_sequential`,
  `ref_sloimay_swapper_8bit`, `ref_maizumagames_stackable_7seg_counter`). [M]
- Debuggability: run a new build on more than one server before trusting a pass or a fail
  (`ref_mattbatwings_hex_to_bin` and `ref_aminotreal_hlp_ubcd_display` fail only on some
  satellites). [M]
- Debuggability: test a shipped template as shipped, then a programmed copy, and say which code
  the tests use (`ref_mattbatwings_decode_h2v`, `ref_mattbatwings_encode_v2v`: every output
  identical as shipped). [M]
- Debuggability: test hold and setup windows at both edges (`ref_mattbatwings_register_file_8x8`:
  data changed at +24 is stored, at +26 not; `ref_qmb_official_bcd_shift_tile`: 3 gt leaks, 4 holds). [M]
- Debuggability: an exhaustive table and the schematic's own saved state find what a README
  misses (`ref_mixel_priority_8bit`: 1 of 256 patterns; `ref_louparmi_hex_cca_5t`: its saved
  state already gives 0+0 = 1 in the upper nibbles). [M]
- Debuggability: a mutant with one block removed proves that block carries the function
  (`ref_q2ck_ica_8bit`, `ref_fearless_z_cca_8bit_3t`, `ref_mattbatwings_bidir_shift_pistons`). [M]

## Traps

- Repeater/comparator/observer `facing=F`: input from side F, output on the opposite side.
  Wall torch `facing=F`: hangs on the block on the opposite side of F.
- Input cells must stay air, with their neighbours what the redstone block should power.
- A redstone-block driver beside a lamp or other block lights a lamp but does not hard-power the
  block, so a torch hanging on it stays lit. Where the original has a lever on that block, use a
  fixture repeater facing into it, driven from an input cell behind (`ref_llucas_abs8_3t`,
  `ref_mixel_cle_adder_8bit_3t`).
- `use` only clicks a lever or button on a plain support (stone, cobblestone, smooth_stone,
  stone_bricks, white_concrete, white_wool); swap the support, or click it with
  `run: setblock` of the new state and `run: clone <block> <block> <block> replace force` of the
  block it hangs on (`ref_xoliks_fractional_bin_to_dec8`).
- The rig clears only the build box. Leftover blocks at x = -1 of a shared plot have powered edge
  dust and lamps on some satellites; leave a one-block air margin (a `reserve`d column) on any
  face whose cells react to neighbours (`ref_maizumagames_stackable_7seg_counter`,
  `ref_mattbatwings_basic_pixel_display_8x8`).
- A `wave` step with many cells or long strings makes an RCON command too long and the server
  closes the connection; lint does not catch it. Split it into several waves over a few cells.
- A `wave` failure message counts characters from 1: "character 3" is index 2.
- A note block's observer fires only when `setblock` actually changes the note; alternate two
  notes to push repeatedly (`ref_samosthesage_hex_fifo`).
- Torches burn out after 8 toggles in 60 ticks; long truth tables on one torch can hit it.
- A block powered only by dust (weakly) turns off torches and drives repeaters and lamps
  beside it, but not dust. Hard power (a repeater into it, a torch under it) drives dust too.
- The harness gives every block an update after placing, so a design can't rely on being
  placed in a stale state.
- Placement order is visible to some blocks: the build `setblock`s every block in (y, x, z)
  order, then clones each onto itself. An observer fires once on placement (place it as
  `observer[powered=true]` if that pulse matters); copper bulbs and hoppers react to the
  order (give a bulb its settled `lit` state; give a hopper that must not move items while
  loading `{TransferCooldown:20}`). A player building by hand may need another order; say
  so in the description.
- A bare `redstone_wire` placed by setblock is the dot state and powers no neighbour. Give
  isolated dust its connections: `redstone_wire[north=side,south=side,east=side,west=side]`.
- Changing an item frame's rotation with `data merge entity` doesn't update a comparator
  reading it; follow it with a `run: setblock` of a block beside that comparator.
- `composter[level=7]` ripens to 8 on its own; use level 6 or lower for a constant strength.
- Not possible with commands: player vibrations (use entities), a player's click on a
  repeater, comparator, door and the like (use `run: setblock` with the full new state;
  `use` covers levers and buttons), and container contents as a named cell in `expect` or a
  truth table (read them with `expect_items`, `log` or `check`).
- Gamerules in 26.3 are snake_case (`advance_time`).
- Inline predicates in 26.3 dispatch on `type:`, not `condition:`:
  `check: positioned ~2 ~1 ~1 unless predicate {type:"location_check",predicate:{light:{light:{min:1}}}}`.
  `condition:` fails to parse ("No key type").
- To assert that a command is refused (a `run` fails on the error reply), fork it and store
  its success: `run: execute as @e[type=X,distance=..1,limit=1] store success score r obj run damage @s ...`
  then `check: if score r obj matches 0`. A forked command's error is silent and stores 0; if
  nothing matched, the score stays unset and the check fails. `library/mechanics/sulfur_cube_tnt_priming`.
- YAML: quote anything starting with `#` (block tags, `#fake` score holders) or it becomes a
  comment, and don't name cells `on`/`off`/`yes`/`no` (they load as booleans).
- A bad block id in the palette fails as `Unknown function redstone_ai:build`; check ids
  (e.g. `waxed_copper_block`).
- A named cell reads only the blocks in the table above; anything else, and cells that
  start as air, need `check: if block ... [prop=value]`.
