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
directions; repeater (facing, delay 1 to 4); and the input reader, an observer facing out of the wall at the door
spec's fixture repeater. Made by the machine: piston heads and moving blocks (what they carry, direction, extending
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

- `exotic`: a piston would move a note block, a trapdoor, a repeater or the input reader.
- `instrument-deep`: a note block placed with the wrong instrument is corrected by another note block's change.
- `watch-order`, `update-geometry`: two updates reach one cell in the same stage of one action from two cells of a
  pushed line, so their order is the order along the line.
- `two-events`: a second, different event queued on a piston that still has one.
- `locked`: a repeater powered from the side (flat layers only; in a wall its sides are outside the plane).
- `support`: a repeater whose block below is gone.
- `S-slots`, `E-slots`, `B-slots`: more actions in one phase of one tick than the instance has slots.
- `escape`: a block enters the ring.

Not in the alphabet at all: dust, comparators, torches, slime and honey, containers, rails, anything two blocks
thick, placement with an update pass (only `strict` placement, as the door specs use).

Order that depends on position or hash order: none reached with this alphabet. The game's hash-ordered step is
the set of cells a move vacates, and a line without slime or honey vacates one.

`S-tie`, `E-tie`, `B-tie` (two pending actions with the same key) cannot fire while the keys are complete; they
stay as checks.

## The door instance

Unknown: one of the alphabet's blocks per cell of a W x H box; the doorway is a rectangle of door blocks inside it,
the wall's two faces stand outside the plane, the input reader is one cell.

Constraints: the placed design is at rest; after the input rises the doorway is all air by `T_open` and nothing is
pending, moving or lit; after it falls the state equals the placed state bit for bit by `T_close`, so every later
cycle repeats the first; no forbid literal is true in any tick.

Objective: the box's area (volume, at one block thick), least first; a box with no design inside the tick budget is
an UNSAT bound for this alphabet and these budgets, not for the game. Then seamless tier and speed.

The loop: solve, run the design on redsim for three cycles, and block any design redsim rejects (that would be an
encoding fault: the count is reported). A fully free box is large: at three slots a phase a 2x2-sized box costs about
0.7 M variables a tick once every cell is active, so wide searches free a window of cells of a working door instead.

## Admission test

Every cell pinned, the machine against redsim on every cell and every tick (`python -m scripts.synth admit`).
A case is admitted, refused (a forbid literal) or a mismatch; a mismatch is a fault in the machine.

| Cases | Admitted | Refused | Mismatch |
|---|---|---|---|
| 900 random 8x8 walls, 60 ticks, three block mixes | 734 | 166 (`exotic` 157, `instrument-deep` 9) | 0 |
| 200 random walls with repeaters and redstone blocks | 168 | 32 | 0 |
| `door_3x3_plane` and the three other one-plane doors, 330 ticks each | 4 | 0 | 0 |

Mechanics specs, each test run as the harness runs it (`library/mechanics`):

| Spec | Tests admitted | Blocked by |
|---|---|---|
| `piston_same_tick_pulse_ignored` | 3 of 3 | |
| `sticky_piston_one_tick_pulse_fetches_block` | 3 of 3 | |
| `sticky_piston_short_pulse_drops_block` | 5 of 5 | |
| `piston_landed_powered_extends_next_tick` | 3 of 3 | |
| `head_on_pistons_same_tick` | 5 of 5 | |
| `piston_moved_source_zero_tick_depower` | 4 of 4 | |
| `piston_retract_cancel_same_tick` | 3 of 3 | |
| `observer_pulse_spits_sticky_piston` | 2 of 2 | |
| `piston_zero_tick_chain_same_tick` | 0 of 2 | comparator |
| `spat_piston_fires_same_tick` | 0 of 3 | comparator |
| `piston_zero_tick_chain_three_stages` | 0 of 2 | comparator, dust |
| `piston_one_tick_instant_transport` | 0 of 4 | dust |
| `diode_side_input_tick_priority` | 0 of 8 | comparator, dust, repeater locking |
