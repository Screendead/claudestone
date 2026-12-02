# Door synthesis: the whole door as one constraint problem

A one-thick piston door is stated as a bounded model: the unknowns are the block in each cell of a box, the game's
tick fixes every later state, and the door's behaviour is a set of constraints on those states. A solver proposes
designs; redsim, which is exact by test against the server, judges them. Code: `redstone/synth/`
(`machine.py` the tick, `ref.py` the comparison with redsim, `door.py` the door instance and solver loop),
`python -m scripts.synth`.

## The plane machine

One function, `machine.step`, maps the state at the end of a tick to the state at the end of the next. It is written
once against a boolean kernel (`circuit.py`) that folds constants: with a pinned design it is evaluated, with free
cells it emits CNF. So the admission test below runs the very circuit the solver gets.

**Cells.** A vertical wall one block thick (west, east, down, up), or a flat layer (west, east, north, south). Cell
alphabet: air; stone and the door block (movable, conduct); obsidian (immovable, conducts); redstone block; note block
(powered, instrument); iron trapdoor; observer in the four in-plane directions; piston and sticky piston in the four
directions; repeater (facing, delay 1 to 4); comparator in compare mode with every signal 0 or 15; and the input
reader, an observer facing out of the wall at the door spec's fixture repeater. Made by the machine: piston heads and moving blocks (what they carry, direction, extending
or retracting, age). Around the box is a ring of cells that must stay air.

**The tick, at the game's own resolution.** Every action is one slot, taken in the game's order:

1. commands since the last tick (a `setblock` with its updates; used by tests, not by doors);
2. the fixture repeaters, then scheduled ticks one at a time, least key first: observers and repeaters;
3. block events one at a time in queue order: an event queued by an event runs later in the same tick, so 0-tick
   pulls, spits and in-tick piston chains happen as in the game;
4. moving blocks landing one at a time in the order they were made.

Each slot applies its action and the neighbour and shape updates it sends, in the game's depth-first order: note
blocks and trapdoors follow their power when updated, a note block re-reads its instrument on a shape update from
above or below, observers schedule on a change in the watched cell, pistons and repeaters check their power only
when updated (so quasi-connectivity and a piston left powered but not updated are both exact). Whatever is queued
gets a key: for a scheduled tick (priority, how long ago it was scheduled, phase, slot, place in the action's update
sequence), for an event and a moving block the last three. The next action is the pending one with the least key.

Pistons: the power check at the update and again when the event runs; the push line of plain blocks, redstone
blocks, observers and retracted pistons up to an air cell; the three events (extend, retract, retract while the push
is still moving, which sets the block down and does not pull); a base that takes 2 gt to retract; a sticky pull of
the block two cells ahead; a moved observer that is lit updates the cell behind it when taken and when set down,
and an unlit one schedules its tick on landing.

## What the machine refuses

A refusal is a `forbid` literal: true in a run, the run is rejected, and the solver must keep every one false.

Not encoded yet (the game decides these deterministically; each is a gap in the alphabet or in the sequence codes):

- `exotic`: a piston would move a note block, a trapdoor, a repeater, a comparator or the input reader.
- `instrument-deep`: a note block placed with the wrong instrument is corrected by another note block's change.
- `watch-order`, `update-geometry`, `check-order`: two updates reach one cell in the same stage of one action from
  two cells of a pushed line, so their order is the order along the line.
- `E-head`, `B-head`: a piston head whose extended base is not behind it (when it lands, or when a sticky piston
  retracts with a block still moving ahead of a head already landed). Not seen in any run; kept as checks.
- `two-events`: a second, different event queued on a piston that still has one.
- `locked`: a repeater powered from the side (flat layers only; in a wall its sides are outside the plane).
- `support`: a repeater or comparator whose block below is gone.
- `S-slots`, `E-slots`, `B-slots`: more actions in one phase of one tick than the instance has slots.
- `escape`: a block enters the ring.

Not in the alphabet at all: dust, analog comparators, torches, slime and honey, containers, rails, anything two
blocks thick, placement with an update pass (only `strict` placement, as the door specs use). A wall along x only:
along z the game's update order differs (down and up come before north and south), and that order is not encoded.

Order that depends on position or hash order: none reached with this alphabet. The game's hash-ordered step is
the set of cells a move vacates, and a line without slime or honey vacates one.

`S-tie`, `E-tie`, `B-tie` (two pending actions with the same key) cannot fire while the keys are complete; they
stay as checks.

## The door instance

Unknown: one of the alphabet's blocks per cell of a W x H box (and the instrument of each note block); the doorway
is a rectangle of door blocks inside it, the wall's two faces stand outside the plane, the input reader is one cell.

Constraints (`door.encode`): the placed design is at rest (one step changes nothing); the input rises, and by
`T_open` every doorway cell is air and the state is a fixed point; the input falls, and by `T_close` the state
equals the placed state on every bit that means something, so every later cycle repeats the first; no forbid literal
is true in any tick.

Objective: the box's area (volume, at one block thick), least first; a box with no design inside the tick budget is
an UNSAT bound for the encoding's alphabet, forbid rules and budgets, not for the game. Then seamless tier and speed.

The loop (`door.cegis`): solve with CaDiCaL, run the model on redsim for three cycles, block any design redsim
rejects (an encoding fault: the count is reported).

## Two encodings of the same tick

`machine.py` is the definition and the judge. As a CNF it is large and not local: the least-key choice ties every
cell to every pending action, so one free cell soon makes the whole grid symbolic. A free 8x4 box costs about
0.7 M variables and 2.6 M clauses a tick at three slots a phase.

`rounds.py` is the first form of the encoding, kept for wide searches: scheduled ticks run together, block events
run in rounds (an event queued by a round runs in the next), and a forbid literal is raised wherever the order
inside a phase or round could matter and is not one of three known cases. It has no repeaters, comparators,
redstone blocks or moved observers. What it accepts is a run of the game (300 random walls against redsim: 208
admitted, 92 refused, 0 mismatches; `door_3x3_plane` admitted); it refuses designs `machine.py` admits (the routed
2x2 among them), so its UNSAT is for a smaller class. About a fifth of the size per tick.

Both are checked with variables as well as with bools (`python -m scripts.synth symbolic`): cells are freed, the
circuit is evaluated at the true design and every state bit of every tick is compared with the run on bools. This
found a fault the admission test cannot see (a block of code skipped when its guard is the constant False
overwrote a head's kind and a pending tick when the guard was a variable), which made refills falsely UNSAT.

## Admission test

Every cell pinned, the machine against redsim on every cell and every tick (`python -m scripts.synth admit`).
A case is admitted, refused (a forbid literal) or a mismatch; a mismatch is a fault in the machine.

| Cases | Admitted | Refused | Mismatch |
|---|---|---|---|
| 1,200 random 8x8 walls, 60 ticks, four block mixes (one with repeaters, comparators and redstone blocks) | 984 | 216 (`exotic` 202, `instrument-deep` 11, `support` 4) | 0 |
| `door_3x3_plane`, the two routed doors and a 72-volume 3x3 with a plain piston, 330 ticks each | 4 | 0 | 0 |

Mechanics specs, each test run as the harness runs it (`library/mechanics`), 10 of 13 specs whole:

| Spec | Tests admitted | Blocked by |
|---|---|---|
| `piston_zero_tick_chain_same_tick` | 2 of 2 | |
| `spat_piston_fires_same_tick` | 3 of 3 | |
| `piston_moved_source_zero_tick_depower` | 4 of 4 | |
| `observer_pulse_spits_sticky_piston` | 2 of 2 | |
| `piston_retract_cancel_same_tick` | 3 of 3 | |
| `piston_same_tick_pulse_ignored` | 3 of 3 | |
| `head_on_pistons_same_tick` | 5 of 5 | |
| `sticky_piston_one_tick_pulse_fetches_block` | 3 of 3 | |
| `sticky_piston_short_pulse_drops_block` | 5 of 5 | |
| `piston_landed_powered_extends_next_tick` | 3 of 3 | |
| `piston_zero_tick_chain_three_stages` | 0 of 2 | dust |
| `piston_one_tick_instant_transport` | 0 of 4 | dust |
| `diode_side_input_tick_priority` | 0 of 8 | dust, repeater locking |

With variables against bools (`python -m scripts.synth symbolic`): 300 cases, 0 differences.

## Solving: what is measured so far

Refill (`python -m scripts.synth_solve refill`): `door_3x3_plane` with k of its 48 mechanism cells emptied, every
other cell pinned, same door constraints, each model checked on redsim over three cycles. A free cell has 30
choices on the exact machine (28 blocks, three instruments for a note block) and 19 on the rounds machine, so the
rows below are not one experiment: the k=4 rate is measured, and no random rate was measured for k=8.

| k | Encoding | Instance | Result |
|---|---|---|---|
| 4, three draws | exact, all 810,000 refills enumerated bit-parallel | 67 k to 482 k variables, 23 to 148 s to build | 1, 2 and 1 refills pass: about one random draw in 600,000 |
| 8, one draw (19^8 = 1.7e10 refills) | rounds, plain CNF | 13.6 M variables, 46 M clauses, 40 s to build | found in 67,087 conflicts, 196 s; the original refill |
| 16, one draw (19^16 = 2.9e20 refills) | rounds, plain CNF | 15.5 M variables, 53 M clauses, 58 s to build | not found in 240,306 conflicts, 600 s |

The refill instances are nearly as large as a free box: a free cell may be a piston, and what it might push makes
the cells along its row and column symbolic within a few ticks. Peak memory was 17 to 19 GB.

From scratch, the 2x2 (`python -m scripts.synth_solve minimise` and `solve`), on the rounds machine, opening
within 12 and closing within 12, the input cell free:

| Box | Instance | Result |
|---|---|---|
| 3x3, 4x3, 3x4, 4x2, 2x4, 5x2, 2x5 at every doorway position, 6x2 at two | 0.4 M to 1.4 M variables | UNSAT, 0.4 to 115 s, up to 74,000 conflicts |
| 5x3 | 1.6 M to 1.7 M variables | two doorway positions UNSAT (132,000 and 154,000 conflicts, about 160 s); the next out of a 240 s budget |
| 6x4, doorway at the top | 2.6 M variables, 9.3 M clauses, 11 s to build | no answer in 440,029 conflicts, 618 s |
| 8x4 | 3.5 M variables, 12.4 M clauses | not solved: only run under a 5 GB memory cap, where the solver managed about 8 conflicts a second |

These UNSATs are for the rounds machine's class, those tick budgets and an input cell that does not stand at a
face cell or over one; they are not bounds for the game, and nothing checks them independently (they rest on the
driver's table of which state bits count in "equals the placed state"). The routed 2x2 (8x4, volume 32) passes the door
constraints on the exact machine when fully pinned; the rounds machine refuses it, so no door is known inside the
class these searches cover. No 2x2 has been synthesised yet.

A spec written from a solver model runs on a real server: `door_3x3_plane` re-solved (its note blocks placed with
the instrument they settle to) passes `toggles` and `door_cycle` on a Docker satellite, open 34, close 32, volume 81.

## Lazy cells: searching on redsim itself

The encodings above put the tick into the solver. This section does the reverse: the tick stays redsim's own code, and
only the unknown design is symbolic. Code: `redsim/src/lazy.rs` (the cells), `redsim/src/bin/lazy.rs` (the searcher),
`python -m scripts.lazy`.

**The cell.** A free cell holds a set of alphabet states and a marker in the world. Nothing reads it until the game's
code does, and then it is decided only as far as that read can tell:

- a shape update from direction d splits the set into the states that react to it (an observer facing d, a note
  block for an update from above or below, and whatever a trial of the state's own handler on a copy of the level
  shows doing something) and the rest, which stay one undecided class;
- a neighbour update splits it into states that ignore updates, states that react only to power (pistons, note
  blocks, trapdoors as placed: left whole when no signal reaches the cell or the cell above it) and the others;
- a signal query splits it by the signal each state gives, and by "conducts or not" only when a strong signal
  reaches the cell;
- any other read (a piston's push line, a note block's instrument, a wire's neighbours) decides the cell.

A cell no action distinguishes stays undecided to the end, so a path through the search is a product of classes, one
per cell: the set of designs that run identically. A failed path is the explanation a counterexample-guided loop would
learn, and it forbids exactly the designs redsim fails for the same reason. Walking the paths depth first (each tick
replayed from its start with a prefix of choices) enumerates those explanations without a solver; exhausting them
is a bound for redsim on that alphabet, case and schedule.

**What it rests on.** An undecided cell must be in its placed state (so the class tables describe placed states only),
and each class must match the dispatch arms in `redsim/src/blocks/mod.rs`. Two checks, both to be rerun after a change:

| Check | Cases | Result |
|---|---|---|
| The lazy level following one design's own choices against plain redsim, every cell and queue on every tick, every slot lazy (`lazy CASE follow`) | `door_3x3_plane` (82 slots), the routed 2x2 at volume 32 (38), the 72-volume 3x3 `door_3x3_v2_g72` (83; 60 ticks a half cycle, since it opens in 48); 200 random refills of each over the probe's 71 states | same on all, none refused |
| Complete hit sets against the probe's brute force on `door_3x3_plane` (`refill --all` against `hit_list`), with and without the typed reads | k=1, 60 draws (1,487 hits); k=2, 30 draws (22,234 hits) | equal |

Every design the searcher can reach is a redsim run, so the three known doors are inside what it searches by
construction; the first row measures that the laziness changes nothing on them.

**Refill, measured.** `door_3x3_plane` as the probe's case (82 slots: every block of the build but fixtures, so 49
mechanism cells, the 9 doorway cells and 24 wall-face cells), the probe's own draws (seed 1, draws 0 to 2), states tried in a seeded random
order so the original is not favoured, one laptop core, 40 s a draw. "Probe" is the probe's criterion (the doorway
trace equals the original door's on every tick). "Held" is narrower: every block change outside the emptied slots
must also be the original run's, in its order, and a wrong one ends the tick at once; a held refill is a probe hit,
not the other way round.

22 states (the door's own 14, air, glass, obsidian, redstone block, the four plain pistons in the plane;
`python -m scripts.lazy case IN OUT --alpha ...`). A draw of k slots holds fewer mechanism cells: 5, 5 and 6 at k=8;
9, 9 and 8 at k=16; 21, 18 and 18 at k=32 (the rest are doorway cells, which must be the door block, and wall faces,
which nothing reads).

| k | Criterion | Draw 0 | Draw 1 | Draw 2 |
|---|---|---|---|---|
| 8 | probe | 1.6 s, 25,828 leaves | 0.3 s, 5,422 | 5.7 s, 63,851 |
| 8 | held | 0.02 s, 228 | 0.06 s, 748 | 0.04 s, 546 |
| 16 | probe | 20.2 s, 388,343 | none in 40 s | none in 40 s |
| 16 | held | 0.9 s, 14,079 | 9.7 s, 144,124 | 3.7 s, 49,638 |
| 32 | probe | none in 40 s | none in 40 s | none in 40 s |
| 32 | held | none in 40 s | none in 40 s | none in 40 s |

The probe's own 71 states (dust, torches, repeaters, comparators, slime, honey, every facing): k=8 held, draw 2, in
4.1 s (7,631 leaves); nothing else at k=8, 16 or 32 in 40 s, under either criterion.

Eleven of these refills (all six at k=8 and four at k=16 on 22 states, the one on 71) were run on the in-memory
game (`python -m scripts.lazy verify`, which is `game/run.sh probe --eval`): all eleven work. They differ from the
original in up to 8 cells. The rounds encoding above drew its k from 48 mechanism cells only (196 s for k=8 on 19
states, nothing at k=16 in 600 s), so its k=8 is nearest this table's k=16 row and its k=16 nearest the k=32 row,
where this search also finds nothing.

**Where it stops.** In every draw without a refill, all leaves fail inside the same one or two ticks. A piston move
or an observer pulse reaches several undecided cells in one tick; each splits into a few classes that are all silent
for now (ignores updates; a piston with no power; an observer that will pulse into nothing), and whether the tick went
wrong is known only at its end, or at the first wrong block change when held. So the classes multiply inside the tick
before anything can fail, and a depth-first walk repeats that product under every wrong earlier choice. On 71 states
it is worse: a floating repeater, comparator, torch or wire each stays its own class (26 to 33 classes a cell).
Two things tried against it and removed (journal 30 and 31): dropping states whose own subtree fails within a leaf
budget, and going back by distance from the failure (3 blocks loses refills, 5 prunes nothing). A third is kept: a
state whose handler does nothing on a copy of the level joins the silent class, which halves the leaves at k=2 on 71
states (34,179 to 16,015) and does not merge the floating components.

**From scratch, a first look.** The routed 2x2's case with its whole 8x4 plane undecided (32 cells, 27 states;
`scripts.lazy case --free 0,7,1,4,1`, `--pin` for the pinned cells below) and
the routed door's doorway trace as the target: 1,790,220 leaves in 60 s, none passes (130,275 fail at tick 7,
1,659,913 at tick 11, when the doorway should clear). With the four pistons, the door blocks and the input reader
pinned and held to the routed door's firing times (23 cells undecided), and no redstone block in the alphabet:
663,000 and 781,000 leaves in 60 s for two orders, no wiring found. No 2x2 has been synthesised this way, and
nothing here is a bound: none of these searches finished.
