# The differential harness

`redstone/oracle/` checks a simulator against the real, unmodified 26.3 server: the same blocks at the same
absolute coordinates, the same inputs on the same ticks, every cell of a box compared on every tick. The
server is the only judge. It runs on Docker satellites only.

```sh
python -m scripts.oracle calibrate [C1 ...] [--sats dsat1,dsat2]   # the nine calibration runs, into oracle/results/calibration.json
python -m scripts.oracle seeded [--sats ...] [--budget S]           # the seeded-fault test, into oracle/results/seeded.json
python -m scripts.oracle fuzz --seed N --count N [--profile full|basic] [--subject MODULE] [--shrink N]
python -m scripts.oracle directed                                   # rewrite oracle/directed/ and oracle/controls/
python -m redstone.oracle.microscope build | start dsatN            # the microscope: its jar, a satellite that loads it
python -m scripts.oracle microscope --sats dsatA,dsatB [--count N]  # its gate, into oracle/results/microscope.json
python -m scripts.converge run | status | bank | shrink | directed | doors | events   # the Rust simulator as the subject (below)
```

## A case

JSON, one dict (`redstone/oracle/__init__.py`): `origin`, `blocks`, `place` (`strict`, or a spec's update
pass), `inputs` (a setblock on a tick), `ticks`, `box`. A case is never moved. Dust updates walk a hash set of
positions, so the same blocks elsewhere are another test: C7 shows one dust fork firing its east piston first
at two origins and its west piston first at six others. A box goes down to the world's surface at most: the
ground is not a case's to capture or clear.

## How a run works

- One data pack per job. A function in `#minecraft:tick` runs before each level tick, never while the world
  is frozen, and once per tick under `tick step` and `tick sprint` (C1). It writes each box cell's state code
  and the NBT of moving pistons and comparators into storage, sets the tick's inputs, and marks a case whose
  blocks reach the shell around its box (the tripwire). Five slabs of the shell are compared with the air 128
  above them; under a box that stands on the surface the sixth is ground, compared with the ground 16 down,
  so a sticky piston that pulls a block out of it trips the wire too. Frame k is the world before level tick
  k and that tick's inputs.
- A job starts and ends with a sweep of everything its cases can reach: the box that holds them all grown by
  13 cells (a piston pushes 12 and its head follows), filled with air from the surface up, and the ground
  under it copied back from 16 down. A run in which a case escaped is swept the same way before the next.
  Between runs a case's box and shell are cleared.
- The driver, in the container, sprints 25 ticks at a time and reads the frames out. For a large frame set a
  save and the storage's file is 4 times faster than `data get storage` (C6); the file is written after
  `save-all flush` returns, so a mark set before the save says when it is the new one.
- Pending scheduled ticks come from the region files at checkpoints (C9). A chunk in which only time has
  passed is not saved again, so the driver changes and restores one block high above the cases first.
- Packing: boxes of planar cases stand 3 cells apart beyond a 2-cell margin, 250 to a world. The same 1,000
  cases alone and packed gave the same frames in every cell (C8). Capture on or off leaves the same saved
  world, block ticks included (C2).
- A job ends by disabling and deleting its pack and restoring the gamerules it set and a tick rate of 20.

## Finding and shrinking a difference

A subject is a module with `run(case)`, `view(state, be)` and `AIR` (`redstone/oracle/diff.py`). The first
cell of the first frame that differs gives a signature: the two blocks, or the block and the properties that
differ. Cases with one signature are one bucket. A shrink keeps the signature and the coordinates: the
subject alone makes a first cut (free, and confirmed on a server with the blocks around it), then delta
debugging removes blocks and inputs, swaps blocks for simpler ones and crops the box, each round's candidates
judged on the servers together. The result is run once more alone and must show the signature.

A candidate has to stand. A cut that takes the floor from under a dust or a repeater makes the server drop it
as it is placed, and a subject with no support rule then differs in frame 0 over blocks the case was never
about. A verdict lists such blocks under `fell`; the shrinker judges the candidate again without them and
keeps only a candidate of which nothing fell (`shrink.standing`).

`scripts/door2/subject.py` is the old Python simulator as a subject. The seeded-fault test feeds it two
controls it gets right and three cases it is known to get wrong, and passes only if every one of the three is
reported, bucketed, shrunk and confirmed, with no one in the loop:

| Case | What the simulator gets wrong | Signature |
|---|---|---|
| `y12_rearm` | a lone dust is a cross to it; set by command it is a dot and powers nothing | `repeater.powered` |
| `comparator_pulse` | a comparator facing a diode ticks before a repeater that turns off in the same tick | `comparator.powered` |
| `dust_fork_pair` | dust updates in one fixed order; the server's order depends on position | `piston.extended` |

The seeded-fault test on 2026-12-01, three Docker satellites, a 600 s budget a shrink:

| Case | Blocks | Ticks | First difference, full case to shrunk | Candidates run | Time | Differs again alone in a swept world |
|---|---|---|---|---|---|---|
| `comparator_pulse` | 8 to 6 | 16 to 8 | tick 6 to 6, the same cell | 31 | 11.7 s | yes |
| `dust_fork_pair` | 110 to 34 | 36 to 23 | tick 21 to 21, the same cell | 1402 | 176.8 s | yes |
| `y12_rearm` | 548 to 111 | 126 to 91 | tick 94 to 89, the same cell | 994 | 636.0 s | yes |

All three were reported, bucketed and shrunk, and each shrunk case, read back from its file and run alone on
two satellites, differs with its signature as the first difference. `y12_rearm` ran out of its budget at 111
blocks. Its shrunk case holds the fault it was fed for: on the server the dust at (0, 10, 11) is a dot, at
power 15 from tick 87, and the repeater behind the stone east of it stays off; the simulator, which takes a
lone dust for a cross, turns that repeater on at tick 89.

A shrink without the standing rule does not hold up. An earlier one of `y12_rearm`, which kept any candidate
whose starting cell still differed at some tick, ended at 97 blocks of which the server dropped 14 as it
placed them; with those 14 taken out the simulator and the server agreed in every cell, so the difference it
kept was the missing support rule, not the dot.

## The microscope

Commands show block states. They do not show the queues, so a difference is found as "tick t, cell c" and
its cause is guessed. The microscope (`tools/microscope/`, `redstone/oracle/microscope.py`) is a Java agent
in the same, otherwise unmodified server. It adds calls to its own probe in seven methods, reads the level
and writes only its own two files:

- **Pending ticks.** While `/srv/microscope/on` exists, a line a tick in `/srv/microscope/ticks.jsonl`: the
  game time and every pending block tick in the order it will run (block, position, ticks until due,
  priority, sub-tick order). A run with `microscope: true` arms it and carries its list at each checkpoint as
  `agent_ticks`, beside the region file's `block_ticks`.
- **The order of everything.** While `/srv/microscope/log` exists, a line in `/srv/microscope/events.log` for
  each thing the overworld does, in the order it does it: a scheduled tick run (`S`) or scheduled (`P`, with
  delay, priority and order), a block event queued (`Q`) or run (`E`), a neighbour update delivered (`N`: the
  block told, and the block that changed), a shape update (`U`: the block told, the direction and the
  neighbour's new block), `L` where a level tick begins and `T` with the game time where a server tick ends.
  A run with `microscope: "events"` returns the lines by level tick: under -1 the placement, under k what
  happened between frame k and frame k + 1. `"check"` returns only the check below.

The two lists check each other (`microscope.run_order`): the scheduled ticks a level tick ran, in the order it
ran them, must be those listed as one tick from due when the tick before ended, with any scheduled since
before the level tick began, by priority and then by order of scheduling.

It is never the judge of a frame. A difference found with it is run again on a server without it, and no
test loads it. Where the order of updates differs and no frame does, the lines it logged are kept as what the
simulator's journal must show (`oracle/orders/`, below): there its word is all there is. `start` replaces a satellite's container with one whose server loads the jar (built on the laptop,
since the image has no compiler); the AOT cache is off under an agent, so that server takes about 10 s to
boot. Stop the satellite when done: pytest takes any running one. The transformer's class names no game
class, or the verifier loads `ServerLevel` with it before the transformer is added and the hooks never land;
the server's log says which methods took their hooks, and `start`'s caller can ask with `microscope.loaded`.

Its gate on 2026-12-01 (`oracle/results/microscope.json`), 10,000 generated cases, 250 to a world, on one
satellite with the agent listing and logging every tick and on one without it, 450 s:

| Check | Result |
|---|---|
| frames of the two servers, every cell of every tick | the same in all 10,000 cases (1 escaped on both) |
| saved worlds of the two servers at ticks 5, 12, 20, 33 and 47 | the same at all 200 checkpoints |
| the agent's pending block ticks against the region files', in order | the same at all 200 checkpoints; 194 held ticks, 3,052 in all |
| the scheduled ticks each level tick ran against the agent's list, in order | the same in all 2,440 level ticks; 24,024 ticks run, 5.8 million events logged |

## Convergence: the Rust simulator as the subject

`redstone/oracle/redsim.py` is the Rust simulator (`redsim/`) as a subject. It compares every property of
every cell, a moving piston's moved state, progress, direction and source, and a comparator's output. The
simulator runs in the satellite beside the server, as `redsim-case`, a static Linux binary carried in each
job's bundle: a case as a line of JSON in, its trace out. A block it does not port, a read it refuses and a
hash bin that would become a tree make a case a skip; any other panic, or no answer, is a difference with a
signature of its own (`crash: ...`).

```sh
python -m scripts.converge run [--sats a,b] [--target N]     # never ends; state in server/oracle/convergence.json
python -m scripts.jobs start converge . --local -- .venv/bin/python -m scripts.converge run   # day and night
python -m scripts.converge status [--write]                  # counts and rates; --write: oracle/results/convergence.json
python -m scripts.converge bank | shrink FILE... | directed | doors [SPEC...] | events [FILE...]
python redsim/tools/seeded_faults.py [--count N] [--write]   # no server
```

**Tiers.** Three profiles of the generator, each with the one before it, holding only blocks the simulator
ports; `full` and `basic` stay as the calibration drew them.

| Tier | Blocks | Core |
|---|---|---|
| `logic` | dust, repeaters, comparators, torches, redstone blocks, lamps and note blocks on solids, glass and obsidian | 8 x 8 |
| `piston` | and pistons, sticky pistons, extenders, pistons facing each other or pushing into one cell, a power source that reaches a piston only by quasi-connectivity, a row of 9 to 13 blocks at the push limit | 12 x 12 |
| `door` | and slime, honey, observers, leaves, logs, trapdoors; a sticky piston with a glue sheet, observers that fire pistons, two observers on one cell, a move that leaves two watched cells | 12 x 12 |

Every tier pulses two to four cells, most of them beside a piston, a dust or an observer, half of the pulses
on one of two shared ticks, and one case in ten holds a torch that burns itself out.

**The run.** Each round takes the tier with the shortest clean run and 250 cases a satellite from that
tier's next seed; a seed is never used twice. A case that differs is written whole to
`oracle/found/<signature>/<digest>.raw.json` before anything else, the first two of a signature are shrunk
(300 s) and written beside it with the server's trace, and the tier's count of consecutive agreeing cases
starts again. It also starts again when the simulator's binary or the generator changes. A skipped or
escaped case neither counts nor breaks a run. `scripts.jobs --local` keeps the run going on the laptop,
which only generates cases and reads verdicts; a desktop that stops answering ends it with exit 255, and
the job starts it again when Docker answers.

**From a difference to a fix.** `events` runs a found case on a satellite with the microscope and has the
simulator journal the same lines (`"journal": true` in a case: `S`, `P`, `Q`, `E`, `N`, `U` as the agent
writes them): it prints the first update at which the two orders part. After the fix, `bank` runs the case
on a plain server again and, if the simulator now agrees, moves it to `oracle/regressions/` with that
run's trace. `redsim/tests/regressions.rs` replays every banked case offline, every cell of every tick, so
`redsim/check.sh` and the pre-commit hook guard each fix. `directed` does the same for hand-made sets.

**What a clean run shows.** `redsim/tools/seeded_faults.py` writes one fault at a time into a copy of the
simulator and counts the generated cases whose trace changes. With 3,000 cases a tier (2026-12-01,
`oracle/results/seeded_faults.json`), cases that show the fault, per tier:

| Fault written in | logic | piston | door |
|---|---|---|---|
| a repeater is 2 gt slow | 1001 | 700 | 447 |
| a repeater turning off and one turning on swap tick priorities | 2 | 2 | 0 |
| a comparator facing a diode gets no priority | 2 | 1 | 0 |
| neighbour updates go east before west | 2 | 12 | 9 |
| shape updates go up before down | 0 | 0 | 7 |
| a piston pushes 11 blocks | 0 | 0 | 24 |
| honey sticks to slime, one way round | 0 | 0 | 68 |
| an observer's pulse lasts 4 gt | 0 | 0 | 1694 |
| a torch burns out after 9 toggles | 165 | 136 | 119 |
| scheduled ticks of one priority run in reverse | 49 | 30 | 435 |
| the cells a piston move leaves are updated in reverse hash order | 0 | 0 | 156 |
| a dust's neighbours are updated in reverse hash order | 13 | 49 | 52 |

The first generator found 9 of the 12; the push limit, the order of shape updates and the order of the
cells a move leaves were not shown by any of 9,000 cases, which is why the piston tiers got the wider core
and the pieces listed above. The two priority faults are shown by about one case in 1,500: a run of 10^5 is
what finds a fault that rare, and a run of 10^3 is not.

**Found and fixed on 2026-12-01.** No generated case has differed from the server in a frame. Three faults
were found other ways, and each fix has a test that fails without it:

| Fault | How it showed | Fix | Held by |
|---|---|---|---|
| The simulator refused the support shape of a moving honey block or trapdoor: a skip, not a difference | 8 `door` cases skipped in the run's first hour; the first generator's `door` seeds 0 to 24, replayed on that build, give the 8 refusals among 18,750 cases (7 honey, 1 trapdoor) | `shape.rs`: both shapes, as the game has them | `directed`'s `moving_shapes`: 238 cases, a dust, diode or torch set on or against the block while it moves; the unfixed build refuses 119, and the server agrees with the fixed one on all 238 (`oracle/regressions/moving_shapes/`) |
| A comparator cloned beside a comparator: the clone marks its block entity changed, which tells the comparators beside it before the clone's own neighbour updates | `events` on 750 cases: 6 parted, all in the placement's update pass, none in a frame | `commands.rs`: the clone's block-entity pass | `oracle/orders/`: two cases with the server's order of every update, where the unfixed build parts at event 133. No frame shows this fault, so the agent's log is the only evidence of it; the seven cases' frames agree on a server without the agent before and after (`oracle/regressions/comparator_clone/`) |
| A dispenser placed with the update pass lost its item: the clone made its block entity anew, empty | reading the clone's block-entity pass for the fix above; a dispenser with a water bucket facing mangrove roots, placed with updates, never fired in the simulator | `commands.rs`: the pass keeps the item | `oracle/regressions/dispenser_clone/`: the server waterlogs the roots at tick 6, as the fixed build does; the unfixed build fails the test |

After the second fix `events` compared 3,000 more cases, 1,000 a tier: 5,497,858 of the server's events, and
every case had every scheduled tick, block event, neighbour update and shape update in the server's order.
A comparator that holds an output, and a moving piston, are still refused by the clone: no case can clone
one, so no server run has shown its copy.

**Doors.** `doors` on 2026-12-01, on the simulator of the run below: 40 of the 98 tests of our
own doors in `library/door` make a case, and all 40 are the same as the server in every cell of
every tick (`oracle/results/doors.json`); the longest are the 16x16 door's band slices, 9,780 ticks of 9,920
cells. `events` on the 24 smallest of them: 114,549 of the server's events, every case in the server's
order. The other 58 make no case: 48 hold droppers, 7 use a `fill` step, 2 click a lever, 1 reads a wave. The whole 16x16 doors are among them, so the
door half of the convergence gate waits for droppers, hoppers and levers in the simulator.

**The run.** `oracle/results/convergence.json`, 17:50 on 2026-12-01, three and then four satellites sharing the desktop with other work (about 81,000 cases an hour):

| Tier | Judged, all builds | Differ | Per 10^5 | Skipped | Escaped | Consecutive on the last build |
|---|---|---|---|---|---|---|
| `logic` | 79,250 | 0 | 0 | 0 | 0 | 26,500 of 100,000 |
| `piston` | 79,242 | 0 | 0 | 0 | 8 | 26,498 of 100,000 |
| `door` | 79,205 | 0 | 0 | 8 | 37 | 26,494 of 100,000 |

237,697 cases over seven builds of the simulator and three of the generator, and none differs. With none in n cases the rate is below 3 x 10^5 / n per 10^5 at 95%: about 4 per 10^5 in each tier so far. The 8 skips are the shape refusals above; an escaped case pushed a block out of its box. The gate of 10^5 consecutive cases a tier is not reached: the count began again with each fix, and the job goes on.


## Measured (2026-12-01, one Docker satellite unless said)

| Run | Rule | Result |
|---|---|---|
| C1 | the tick function makes no call while frozen and exactly one per tick | pass; `tick sprint n` ran n + 1 ticks (11 for 10, 41 for 40) |
| C2 | capture on and off leave the same saved block states, block entities and block ticks | pass, 100 cases, at tick 30 (5 ticks pending) and at the end |
| C3 | inputs over RCON between single steps and inputs from the tick function give the same frames | pass, 50 library specs |
| C4 | the same batch twice gives the same frames | pass, 250 cases |
| C5 | capture under 5 ms per case-tick | pass: 0.3523 ms (2.446 µs a cell, 144 cells a case) |
| C6 | the faster read-out is chosen | a save and the file, 0.413 s against 2.022 s for 6250 frames |
| C7 | one dust fork at several origins fires different pistons first | pass: east first at 2 origins, west first at 6 |
| C8 | 1,000 cases alone against packed, same coordinates, no mismatch | pass: 1000 compared, 0 mismatches, 0 escaped; the tripwire fires on a case built to escape, and on the ground on a block pushed out (tick 3) and a ground block pulled up (tick 9), with the ground whole after the sweep |
| C9 | a repeater's pending tick is read mid-delay with its delay and priority | pass: priority -1, 5 ticks left at game time 5, 2 at 8, lit in frame 10 |

Costs, from C5 (300 cases, 1001 ticks) and C8, while other work ran on the same desktop:

| Cost | Measured |
|---|---|
| capture | 0.3523 ms per case-tick |
| the server's own tick with the cases at rest | 0.38 µs per case-tick |
| read-out | 0.0596 ms per case-tick |
| pack, reload and sweep | 0.57 s a job; placing 300 cases 0.047 s |
| region checkpoint | 0.096 s to save, 0.0035 s to read, for one case's chunks |
| throughput, sprint and read-out | 8.7 million case-ticks per satellite-hour |
| 1,000 cases of 61 ticks on two satellites | 18.3 s packed, 88.7 s alone |

C7 also asks a model of the hash order (`redsim/py/m0_locational.py`) which piston fires first at each origin:
it is right at all 8. The origins and outcomes are in `oracle/results/calibration.json`.
