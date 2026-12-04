# Door search by composition on the simulator itself

A second attempt at the whole-door problem of `door_synthesis.md`, from the other end. That page encodes the
game's tick as CNF and found the exact encoding too large to solve on. This one encodes nothing: a candidate is
a set of blocks, the simulator (`redsim`, exact by test against the server) runs it, and the search is built
round two facts the run itself gives. Code: `redsim/src/bin/compose.rs` (the searcher), a touch log in
`redsim/src/level.rs`, `python -m scripts.compose` (cases, boxes, specs from answers).

Status in one line: the search admits the three known doors; it placed a working 2x2 in an empty 8x3 box
(volume 24, the routed door has 32; passes on the in-memory game and on a Docker satellite); it refills 8
emptied cells of `door_3x3_plane` in about a second on three of five draws and does not refill 16 or 32. There
is no bound. Numbers and what blocks each are below.

## What is solved on

A case is the probe's (`scripts/probe/case.py`): a build, an input, a schedule, the doorway cells, and some
cells that are free. A candidate assigns a state of the alphabet to each free cell. There is no model of the
game between the candidate and the simulator, so nothing the game does is outside the class searched: 0-tick
pulls, same-tick cancels, quasi-connectivity and any block redsim has ported behave as they do in the game
because the game's own logic runs them.

**Touch log.** `Level.touch` (opt-in) logs every read and write of a block state in a box, with the tick and
the order of each cell's first touch. A cell the run never touched cannot have changed it, whatever stood there.
So the cells worth deciding are the ones the run has reached, in the order it reached them, and quasi-connectivity,
push lines and updates sent to air need no hand-written neighbourhood: the simulator names the cells.

**Two goals.** `goal reference` is the probe's test: the doorway's blocks equal the original door's on every
tick. `goal door OPEN CLOSE` is for a door that does not exist yet: every doorway cell air from tick OPEN to the
end of each on-half and back from tick CLOSE to the end of each off-half, each half ending at rest, each cycle
ending as the first did, nothing outside the box ever changed. Both run two cycles; a design must be at rest
when placed.

## Search 1: single-cell moves in causal order (`--refill`, `--free`, `--replay`)

A node is a partial design; undecided free cells stand as air. The node's run is exact up to its first failing
tick. A state in a touched free cell is an *option* when placing it changes the run (anywhere, the cell itself
included) no later than that failure: a block that has not acted by then cannot repair it. A conductor in a
cell that is strongly powered is an option too, since it changes nothing until something reads it. States that
change nothing stay in the cell's set and are tried again when the cell's reads, or the traces or blocks within
two cells of it, change. A child takes one option and may never take the options listed before it, so each
design is reached once.

**Admission (gate 1).** `--replay` frees every mechanism cell of a known door and follows the door's own blocks
through this search: at each node the door's block must be among the options wherever the door has one that
acts, none may be rejected, and the final test must accept.

| Door | Free cells | Placed one at a time | Result |
|---|---|---|---|
| routed 2x2 (`door_2x2_plane_routed`, 8x4, volume 32) | 18 | 18 | admitted, 0.4 s |
| `door_3x3_plane` (9x9, volume 81) | 49 | 49 | admitted, 5.6 s |
| 72-volume 3x3 (`door_3x3_v2_g72`, branch `door-3x3-v2`) | 50 | 48 | admitted, 6.3 s; two in-plane frame blocks never act |

Alphabet: the probe's 57 states plus the door's own (58 or 59). The goal was the reference goal. With every cell
pinned the door goal accepts all three as well (routed 2x2 at 20/20, `door_3x3_plane` at 36/34, the 72-volume
door at 50/48). This admission is for search 1 only. Search 2 below does not reach the routed 2x2: with its 18
mechanism cells free it has no move at the root (176,656 runs), so a door it fails to find may still exist in
its box.

**As a search it is too wide.** A node has 60 to 240 options. Best-first on (first failing tick, cells changed)
found one of four k=8 refills in 20,000 nodes (300,000 to 500,000 runs each), and 18,000 of those nodes were
leaves: sub-chains that fail independently multiply, and the doorway gives no gradient until a whole chain is
back.

## Search 2: plan first, then build (`--plan`)

The search works backwards from what the door needs, still only by running candidates.

**Poked observers.** A *poke* is wiring still owed: a real observer stands in a free cell and turns on in tick
`j` of every half by a scheduled tick of its own, as if the cell it watches had changed. On and off halves get
the same poke, because a network of observers answers both edges of the input with the same pulses. A plan is
real blocks plus pokes.

**Moves**, each found by running every candidate of its kind and keeping those that do better (later first
failure for the reference goal, more checks passed for the door goal):

1. a real block alone; a poked observer in a free cell whose watched cell is free or holds a block;
2. if neither helps: a real block with a poked observer within two steps (a piston and what powers it);
3. if still nothing: two real blocks within two steps (a conductor and the piston under it); or a poked
   observer swapped for any other block with a poked observer near it on the same schedule;
4. when the door works on pokes: the earliest poke is made unnecessary. A real block near the watched cell,
   alone (the cell then changes by itself, and the poke is dropped when the run passes without it) or itself a
   poked observer with the whole schedule moved earlier; or the watched block swapped for one that changes
   (stone for a note block); or the poked observer replaced by another block fed by a poked observer nearby.

Pokes a run no longer needs are dropped after every move. The answer is a node that passes with no poke left.
Every candidate of every move is judged by the simulator, so a block that does two jobs is found when one
placement satisfies two needs (one conductor firing a piston directly and the one under it through
quasi-connectivity; one observer line feeding both sides).

**Refill (gate 2).** `door_3x3_plane`, k of its 49 in-plane mechanism cells emptied, chosen by the probe's
generator (seed 1) over that pool (the probe's own pool is 82 slots: it also empties hallway walls and door
blocks), alphabet 58, 6 threads on the laptop, stopped at 420 s. Every answer was run on the in-memory game
with the probe's own test (`game/run.sh probe ... --eval`, the doorway equal to the door's on every tick of two
cycles): all three work, and the same eight cells left empty differ at tick 9.

| k | Draw | Result | Nodes | Runs | Seconds |
|---|---|---|---|---|---|
| 8 | 0 | no move left | 3 | 77,649 | 8.7 |
| 8 | 1 | found | 8 | 6,203 | 0.8 |
| 8 | 2 | found (stone where the door has a note block) | 8 | 10,017 | 0.8 |
| 8 | 3 | found | 7 | 13,829 | 1.7 |
| 8 | 4 | no move left (an earlier build, which let a sideways swap add a block, found it in 21 nodes, 17.7 s) | 5 | 89,723 | 12.0 |
| 16 | 0, 1, 2 | no move left | 17, 17, 23 | 0.46 M to 0.97 M | 59 to 116 |
| 32 | 0 | stopped at 420 s | | | |
| 32 | 1 | no move left | 5 | 816,542 | 73 |

A wider fan (40 children a node instead of 6) changes none of the failures. Peak memory: 0.73 GB for k=32
draw 1 (a move's candidates are all kept until the batch has run), 90 MB for the 8x3 box below. For
comparison, `door_synthesis.md` refilled one k=8 draw in 196 s on a 13.6 M variable instance at 17 to 19 GB and
failed at 16.

**A 2x2 from an empty box (gate 3, in part).** `python -m scripts.compose box 8 3 --door 4,0,2,2 --reader 0,2`
places the four door blocks, the hallway's walls and the input observer in an otherwise empty 8x3 plane (19 free
cells, alphabet 18: air, stone, obsidian, note block, iron trapdoor, redstone block, observers, pistons and
sticky pistons in the four in-plane directions; open and closed within 20 gt). `compose --free --plan` returned
a door in 8 nodes and 157,340 runs (62 s on 6 threads; 24 s after ticks that write no block stopped being
hashed), then dropped one block the finished door did not need:

    I...v<<K
    ^<E.QQ.X
    ..E.QQ.X

`library/door/door_2x2_plane_composed.redstone.yaml` (moved from `sketches/door/`): 10 blocks, mechanism box 8x3x1 = 24. `toggles` and
`door_cycle` (3 cycles) pass on the in-memory game (`scripts.try --game`) and on a Docker satellite (dsat2):
open 18, close 14. The left pistons are fired by one observer, the lower through quasi-connectivity. The right
pistons are fired from an observer that watches the left door block leave its cell, so the door block carries
the signal across the doorway and no wire crosses the left half of the top row. `scripts.duty`: 15 blocks, 25
jobs; the door block at 4,2 is moved and triggers an observer; the stone conducts to one piston and feeds the
other by quasi-connectivity; two observers each observe and power two pistons.

What "from an empty box" does not cover: the box size, the doorway's place and the input's place were given,
and they were chosen after a hand design in that same box (`I<N<<<<K` over `..E.QQ.X` twice, also 24, also
passing on the game), which the search did not reproduce. No other box, doorway place or input place has a
result yet (`python -m scripts.compose sweep` stages them all for the desktop).

**The sweep, smaller boxes.** `scripts.compose sweep` at areas 21, 22 and 24 (354 cases, `--nodes 60 --fan 10`,
400 s a case, single-threaded on the desktop) found the 8x3 door again (once, in 364 s) and nothing else; 297 cases
timed out. At areas 12 to 20 (546 cases; 17, 19 and 23 have no box with a 2x2 in it) no case found a door: all 109 at
areas 12 to 15 ended exhausted or out of nodes on the laptop; of the 437 at 16 to 20, 238 ended exhausted, 17 out of
nodes and 182 timed out at 400 s on the desktop. 56 of the a16 and a18 ones that did not end were run again with
`--nodes 300` and 2400 s on the laptop: 51 exhausted, 5 out of nodes. Exhausted says only that the move set
found nothing there (no bound, above).

**Cuts of the 8x3 door.** With `--cut` on the one-thick door only the plane's cells are free (the hallway's walls
stay, and the cells beside the plane are forbidden). x-, x+ and y+ at near 1 to 4, `--plan` with and without
`--guide`: all 24 exhausted within 25 s each. y- is refused: the doorway stands on that face.

## Whole doors and cut doors (`--3d`, `--cut`, `--guide`)

**3D.** `scripts.compose case SPEC OUT --3d` frees every mechanism cell of the spec, not only the doorway's
plane, and adds the spec's own states to the alphabet (the alphabet is a 128-bit set now, so up to 128 states).
`door_3x3_plane --3d` has 73 free cells (the 49 of the plane and 24 hallway walls on either side of it) and is
admitted by `--replay`: 50 nodes, 39,977 runs, 105 s on the laptop at utility priority; the 24 walls never act.
Nothing in the searcher was planar: cells, reach and watched cells were already three-dimensional.

**Cut.** `--cut x-` (or `x+`, `y-`, `y+`, `z-`, `z+`) removes the design's outermost layer on that side for
good and frees every cell, air included, in the `--near N` layers next to it; door blocks, doorway, input and
fixtures stay. The question it asks: does a door one layer smaller exist that differs from this one only near the
cut? The case carries the whole door as `refcmd` lines, so the reference goal still compares the doorway with
the uncut door's on every tick (without them it compared with the cut door, and a search "found" a door that
matched a broken one). It also carries `forbid` cells, the removed face and the shell one cell round the door's
box less the input and fixtures: a run that puts anything there on any tick is rejected, since `door_volume`
counts piston lines and heads as well as blocks at rest. The whole removed layer is forbidden, not only its blocks. A face that holds door blocks or doorway cells is refused.
`scripts.compose apply SPEC ANSWER NAME --cut C` writes an answer (the `eval` field) into the spec.

**Mechanism progress (`--guide`).** The plan search keeps a move only if the doorway's first wrong tick comes
later; a piston that needs two pulses shows nothing in the doorway after the first, so no single move helps and the
search stops at the root. With `--guide` a run is also scored, after the doorway, by how long the rest of the
door (every cell that is neither free nor placed differently from the reference, the doorway excluded) follows
the reference state for state: the first tick any of it differs, then how many cells differ then. The goal is
unchanged; only the order of moves and which moves count as progress change. Measured on the two k=8 dead ends
of `door_3x3_plane` above (draws 0 and 4, `--plan --guide`, 3 threads on the laptop): neither ended in 400 s; the
search was still at the same failing doorway ticks (19 and 21) with 2 pokes owed, where without `--guide` it had
no move left after 8.7 s and 12 s. So `--guide` keeps the search going past those dead ends but has not yet
carried it through one.

## What does not work yet

- **k=16 and k=32, and two of five draws at k=8.** The move set is the limit, not the search size: a node with
  no move is a need that no single move meets, and the runs end after 3 to 23 nodes. Both failing k=8 draws
  emptied the lower piston of the two-piston stack under the centre column (4,2) together with observers of
  the line that feeds it, and both stop at the first doorway tick that depends on the stack (19 and 21). A move
  is kept only if the doorway gets further, one poke at a time; that piston's first pulse shows nothing in the
  doorway until a later one lands (journal 10: the lower piston takes two pulses or one long one). This reading
  fits both dead ends and was not confirmed by a move that fixes them. The k=16 and k=32 dead ends were not read.
- **No bound.** Search 2 is not complete (moves are bounded in reach and in how many blocks they place at once),
  so running out of moves says nothing about the game. Search 1 is complete for designs that can be built one
  acting block at a time, short of two blocks that only act together and are not a conductor and its feed; no
  box was exhausted with it, and it does not run the door goal as scored now.
- **The 3x3 (gate 4)** was not attempted.
- The runs above were on the laptop at utility priority, not on the desktop, because one search parallelises
  by threads and the desktop's musl build serialises them; the sweep runs there as one process a case.

## Running it

    python -m scripts.compose case door_3x3_plane d3.case
    redsim/target/release/compose d3.case --replay                       # admission
    redsim/target/release/compose d3.case --refill 8 --draw 1 --plan --threads 6
    python -m scripts.compose box 8 3 --door 4,0,2,2 --reader 0,2 b83.case
    redsim/target/release/compose b83.case --free --plan --threads 6
    python -m scripts.compose spec b83.case "<solution>" NAME > NAME.redstone.yaml
