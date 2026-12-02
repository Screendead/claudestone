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

## A third encoding: events instead of ticks

`redstone/synth/events.py`, `python -m scripts.synth_events` (CP-SAT, from `pip install ortools`). The tick machines
give every cell a state at every slot of every tick. This one gives every cell a short timeline: its entries, in
order, each one change. An entry is a scheduled tick (S), a block event (E), a landing (B), the input's flip (F),
content replaced by another cell's piston (P), or a note block or trapdoor following its power (T). The unknowns are
the design, and for each entry whether it is used, its type, its state after, and one integer: its place in the run's
order of actions, `pos = tick * 4R + phase * R + rank`. The entries one action makes share its pos.

- **Queues.** A queued thing's stamp is (pos of the action that queued it, its place in that action's update
  cascade, with `machine.py`'s stage numbers). Scheduled ticks run in stamp order, block events in stamp order,
  landings in the order (pos of the action that made the moving block, distance along the line). So 0-tick chains,
  spits and same-tick cancels are orders of integers, not extra slots.
- **Reads.** What an action sees in a neighbour is that neighbour's latest entry at or before the action's pos
  (after it) or strictly before it; one comparison literal per pair of entries.
- **Causes, both ways.** An observer's on-tick is caused by the first visible change of the watched cell after its
  last off-tick, and such a change forces the on-tick. A piston's event is caused by the first update that finds it
  wanting one, and such an update forces the event (run as a no-op if its power has changed). A change an action
  makes in another cell forces that cell's next entry at the same pos. An entry with no cause is infeasible.
- **Budgets.** K entries a cell and lines of at most `lmax` blocks: a run that needs more is infeasible, never cut short.

Refused, on top of the machine's list (each makes the model infeasible, so an UNSAT here is for this list, K, `lmax`,
the alphabet and the tick budgets, not for the game): repeaters and comparators (not in the alphabet), a moved
observer, a note block whose instrument would change (it is placed with the instrument of the block under it), an
event pending on a piston that is moved, a retraction queued while a landing runs with a block still moving two
cells ahead, a push that enters the ring.

One rule the tick machines had implicitly and this one needed stated: an observer whose on-tick is due this tick
has no tick pending until it runs, so a change of the watched cell earlier in that tick schedules again; the on-tick
then schedules nothing, and the off-tick runs in that change's queue place. The routed 2x2 depends on it three times
an opening.

### Admission (gate 1)

`python -m scripts.synth_events admit SPEC` pins every cell and compares the model's run with the plane machine's:
each cell's entries (tick, type, state) and the order of all actions. `--other` asks for any run but the machine's.
`--pin` fixes the machine's entry ticks and types as well, and names the rules that refuse them.

| Door | Model | Result |
|---|---|---|
| routed 2x2 (8x4, volume 32), 58 actions, 114 entries; two spare entries in every cell | 73 k booleans, 37 k linear | the machine's run, 3.5 s; no other run (infeasible), 3.1 s |
| the two synthesised 7x3 doors (below), two spare entries in every cell | 70 k and 80 k booleans | the machine's run and no other, 3 to 4 s each |
| `door_3x3_plane` (volume 81), 248 actions, 368 entries, `lmax` 3 | 1.11 M booleans, 0.37 M linear | with the machine's entries pinned: the same run, 22 s. With only the design pinned: no answer in 100 s |
| the 72-volume 3x3 (`sketches/door/v2/door_3x3_v2_g72`), 308 actions, 456 entries, `lmax` 3 | 1.93 M booleans, 0.63 M linear, 5.1 GB | with the machine's entries pinned: the same run, 38 s |

So the encoding refuses none of the five runs (it admits them), and for the three small doors it is shown to allow
nothing else. For the two 3x3 doors only the first half is shown. Note blocks are placed with their settled
instruments in all of them (as placed in the specs, harp, the first cycle re-reads them, which this encoding refuses).

The five runs exercise, by count over the five: extensions pushing 0, 1, 2 and 3 blocks (50, 34, 2, 4), a pushed
and a pulled piston (4, 4), plain pistons (6 extensions), retractions with and without the block still moving (40,
50), the head still moving (48), pulls (42), setting the moving block down (40), an event run as a no-op (4), an
event queued by a landing (14). Never exercised by them: a redstone block (as power, or in a pushed line), obsidian stopping a push,
a piston powered through the input observer above it, a head landing without its base, two updates of one stage
reaching a piston from different cells. The bounds below rest on those rules being right without a door to show it.

The 3x3 rows show the encoding's weak point. A tick machine settles a pinned design by propagation; here a spare
entry is ruled out only by showing it has no cause, and causes chain through other spare entries, so the solver
searches (1,800 conflicts for the pinned 2x2). Counting ranks inside a tick, so that a run has one set of positions,
did not change that. And a cell that blocks pass through (25 entries) is compared with every entry near it.

### Solving on it

Every answer is run on the plane machine and redsim over three cycles, and on the in-memory game where marked
(`scripts.try --game` on the spec `door.write_spec` writes: `toggles` and `door_cycle`).

Refills of the routed 2x2 (`python -m scripts.synth_events refill SPEC --k K`): k of its 17 mechanism cells emptied
over 18 kinds (air, stone, obsidian, redstone block, note block, trapdoor, 4 observers, 8 pistons), air cells kept
air, the same door constraints and the original's times.

| k | Model | Result |
|---|---|---|
| 4 (18^4 = 1.0e5), two draws | 0.28 M booleans | 15 s and 16 s on one worker; one cell differs from the original (stone for a note block); passes the game |
| 8 (18^8 = 1.1e10) | 0.34 M booleans | 19 s on four workers |
| 8, the doorway's cells held to the original's changes tick for tick (`--doorway-trace`, the probe's test) | | 17 s on one worker; three cells differ |
| 17, every mechanism cell (18^17 = 2.2e21) | 0.79 M booleans | 83 s on four workers: a different door, one block fewer, with a plain piston facing up |

What it costs. A free cell carries every role, and every entry is compared with every entry that could touch it:

| Instance | Booleans | Clauses | Linear | Peak memory, one worker |
|---|---|---|---|---|
| routed 2x2, every cell pinned | 0.07 M | 0.24 M | 0.04 M | under 1 GB |
| 7x4 box, every cell free, 6 entries a cell | 1.26 M | 5.0 M | 0.29 M | 4.8 GB |
| 8x4 box, every cell free, 6 entries a cell | 1.52 M | 6.0 M | 0.36 M | 5.5 GB; 4.2 GB with AND gates given to CP-SAT as gates; 6.7 GB with presolve |
| `door_3x3_plane`, every cell pinned | 1.11 M | 4.2 M | 0.37 M | |
| `door_3x3_plane`, 8 cells free | 1.74 M | 6.5 M | 0.49 M | fits a 7 GB container on one worker |

Each extra CP-SAT worker adds about 1.5 GB at the 8x4 size, so the desktop's 7 GB containers hold one or two
workers: two 8x4 runs there with 6 and 2 workers were killed for memory within minutes.

### Refilling `door_3x3_plane` (gate 2)

`python -m scripts.synth_events refill library/door/door_3x3_plane.redstone.yaml --k K --lmax 3 --doorway-trace`:
k of its 48 mechanism cells emptied over the 18 kinds, every other cell pinned, and the doorway's nine cells held to
the original's changes tick for tick (the probe's test; a cell's budget is its count of entries in the original, at
least 6 where emptied).

| k | Model | Result |
|---|---|---|
| 8, one draw (18^8 = 1.1e10 refills) | 1.74 M booleans, 6.3 M clauses, 0.49 M linear | found in 2,526 s on one worker, 5.4 GB peak (desktop): the original refill; passes the game (open 34, close 32, volume 81) |
| 16, one draw | 2.17 M booleans, 7.9 M clauses, 0.62 M linear | no answer in 3,000 s on one worker, 5.8 GB peak (desktop) |
| 32 | 3.78 M booleans, 14.1 M clauses, 1.0 M linear | not run: an estimate from the two peaks above puts it past the 7 GB a desktop container may have |

Keeping pistons out of the emptied cells does not help here (1.48 M, 1.94 M and 3.86 M booleans): the door's own
ten pistons already make most cells movable, and the cells that blocks pass through have up to 25 entries, each
compared with every entry near it.

### A 2x2 from nothing (gate 3)

`python -m scripts.synth_events solve --box WxH --at X,Y`: the doorway's four door blocks are the only cells given.
Every other cell is free over the 18 kinds, the input cell is free; opening and closing within 12 gt each, 6 entries
a cell, lines of one block.

| Box | Doorway at | Model | Result |
|---|---|---|---|
| 7x3 (21) | 3,1 | 0.78 M booleans, 3.6 GB on two workers | a door in 659 s: `sketches/door/synth/door_2x2_plane_7x3`. Passes the machine and redsim over three cycles, the in-memory game and Docker satellite dsat5 (`scripts.try`): open 10, close 8, volume 21 (7x3x1) |
| 7x4 (28) | 3,3 | 1.26 M booleans, 4.8 GB on one worker | no answer in 1,500 s |
| 8x4 (32) | 4,3 | 1.52 M booleans, 4.2 to 5.5 GB on one worker | not solved: two desktop runs with 6 and 2 workers were killed for memory, a local run was stopped |

```
N>.xK>I      N note block, > observer facing east, x piston facing west, K stone, I the input observer
E.QQ.X^      E X sticky pistons, Q the door, ^ observer facing up
E.QQ.XN
```

The routed door it is measured against is 8x4x1 = 32, open 12, close 10.

Below 21, with every cell free: the 6x3 box (18) is infeasible at all ten doorway positions (19 to 603 s each
on two workers, 3.6 to 3.9 GB; one position took 295 s in one run and 603 s in another).
`scripts/synth_events_bounds.sh` runs every position of a box. The boxes of volume 20 (10x2, 5x4, 4x5, 2x10; 42
positions) and the other boxes under 21 were not run, so there is no bound at 20 for the free class.

**With a skeleton** the same question is small and fast. `--skeleton` pins, by rule, a sticky piston two cells out
from each doorway cell on its own side and the parking cell between; `--wiring` keeps pistons out of every other
cell, so only those four can move anything and every piston term of the other cells folds away. The other cells are
free over air, stone, obsidian, redstone block, note block, trapdoor and the four observers; the input cell is free.

| Box | Doorway at | Result |
|---|---|---|
| 8x4 (32) | 4,3 | a door in 79 s on four workers (0.17 M booleans, 2.2 GB); passes the game: open 12, close 10 |
| 7x3 (21) | 3,1 | a door in 6.7 s (`door_2x2_plane_7x3_side`); passes the game and dsat5: open 12, close 10. Infeasible with 8 gt each way |
| 7x3 | 3,2 and 4,2 | infeasible, 2 s each |
| 6x3 (18) | 3,1 and 3,2 | infeasible, 1 to 2 s; also with 24 gt each way and 8 entries a cell, 6 to 16 s |
| 6x2, 7x2, 8x2, 9x2, 10x2 (12 to 20) | every position the skeleton fits | infeasible, 1 to 15 s each |

So no box under volume 21 holds a door of this class. That is a bound for the class only: the side-on skeleton, no
other pistons, this alphabet, the entry and tick budgets, and the refusals above. It rests on the encoding refusing
no run of its class, which is tested on the admitted doors, not proven.
