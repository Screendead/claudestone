# The differential harness

`redstone/oracle/` checks a simulator against the real, unmodified 26.3 server: the same blocks at the same
absolute coordinates, the same inputs on the same ticks, every cell of a box compared on every tick. The
server is the only judge. It runs on Docker satellites only.

```sh
python -m scripts.oracle calibrate [C1 ...] [--sats dsat1,dsat2]   # the nine calibration runs, into oracle/results/calibration.json
python -m scripts.oracle seeded [--sats ...] [--budget S]           # the seeded-fault test, into oracle/results/seeded.json
python -m scripts.oracle fuzz --seed N --count N [--profile full|basic] [--subject MODULE] [--shrink N]
python -m scripts.oracle directed                                   # rewrite oracle/directed/ and oracle/controls/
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

An anchored shrink is the fallback when no smaller cut has the signature as its first difference: it keeps a
candidate whose starting cell still differs with the signature at some tick, whatever differs elsewhere before.
It gets through a cut the subject's other faults disturb (it knows no support rule, so a cut without floors
differs at tick 0), at the price that another fault of the same cell and signature can take the first one's place.

The seeded-fault test on 2026-12-01, four Docker satellites, a 420 s budget a shrink:

| Case | Blocks | Ticks | Candidates run | Time | Signature is the first difference | Differs again in a swept world |
|---|---|---|---|---|---|---|
| `comparator_pulse` | 8 to 6 | 16 to 8 | 37 | 12.9 s | yes | yes |
| `dust_fork_pair` | 110 to 34 | 36 to 23 | 1028 | 104.6 s | yes | yes |
| `y12_rearm` | 548 to 97 | 126 to 91 | 1147 | 422.0 s | no, anchored | **no** |

All three were reported and bucketed, and two shrunk to cases that differ the same way in a world swept clean,
on two satellites. `y12_rearm` did not: its 97-block case showed the difference only in the world the shrink
ran in. A case that stands on the ground has no tripwire and a run clears only its box, so a candidate whose
pistons push a block out of the box leaves it for the next candidate. Until ground cases trip a wire above
ground and a run clears as far as a piston can push, a shrink of a ground case with pistons is not to be
trusted without the swept-world run, which `seeded` makes and fails on.

## Measured (2026-12-01, one Docker satellite unless said)

| Run | Rule | Result |
|---|---|---|
| C1 | the tick function makes no call while frozen and exactly one per tick | pass; `tick sprint n` ran n + 1 ticks (11 for 10, 41 for 40) |
| C2 | capture on and off leave the same saved block states, block entities and block ticks | pass, 100 cases, at tick 30 (5 ticks pending) and at the end |
| C3 | inputs over RCON between single steps and inputs from the tick function give the same frames | pass, 50 library specs |
| C4 | the same batch twice gives the same frames | pass, 250 cases |
| C5 | capture under 5 ms per case-tick | pass: 0.4854 ms (3.371 µs a cell, 144 cells a case) |
| C6 | the faster read-out is chosen | a save and the file, 0.375 s against 2.004 s for 6250 frames |
| C7 | one dust fork at several origins fires different pistons first | pass: east first at 2 origins, west first at 6 |
| C8 | 1,000 cases alone against packed, same coordinates, no mismatch | pass: 1000 compared, 0 mismatches, 0 escaped; the tripwire fires on a case built to escape |
| C9 | a repeater's pending tick is read mid-delay with its delay and priority | pass: priority -1, 5 ticks left at game time 5, 2 at 8, lit in frame 10 |

Costs, from C5 (300 cases, 1001 ticks) and C8, while other work ran on the same desktop:

| Cost | Measured |
|---|---|
| capture | 0.4854 ms per case-tick |
| the server's own tick with the cases at rest | 0.57 µs per case-tick |
| read-out | 0.0758 ms per case-tick |
| pack, reload and clear | 0.54 s a job; placing 300 cases 0.059 s |
| region checkpoint | 0.162 s to save, 0.0046 s to read, for one case's chunks |
| throughput, sprint and read-out | 6.4 million case-ticks per satellite-hour |
| 1,000 cases of 61 ticks on two satellites | 18.7 s packed, 93.2 s alone |

C7's other half, a simulator that predicts which piston fires first at each origin, waits for one that models
the hash order; the origins and outcomes are in `oracle/results/calibration.json`.
