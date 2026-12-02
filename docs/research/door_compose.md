# Door search by composition on the simulator itself

A second attempt at the whole-door problem of `door_synthesis.md`, from the other end. That page encodes the
game's tick as CNF and found the exact encoding too large to solve on. This one encodes nothing: a candidate is
a set of blocks, the simulator (`redsim`, exact by test against the server) runs it, and the search is built
round two facts the run itself gives. Code: `redsim/src/bin/compose.rs` (the searcher), a touch log in
`redsim/src/level.rs`, `python -m scripts.compose` (cases, boxes, specs from answers).

Status in one line: the search admits the three known doors and refills 8 emptied cells of `door_3x3_plane` in
seconds on four of five draws, each answer checked on the in-memory game; it does not yet refill 16 or 32, and
it has not synthesised a 2x2 from scratch. Numbers and what blocks each are below.

## What is solved on

A case is the probe's (`scripts/probe/case.py`): a build, an input, a schedule, the doorway cells, and some
cells that are free. A candidate assigns a state of the alphabet to each free cell. There is no model of the
game between the candidate and the simulator, so nothing the game does is outside the class searched: 0-tick
pulls, same-tick cancels, quasi-connectivity and any block redsim has ported behave as they do in the game
because the game's own logic runs them.

**Touch log.** `Level.touch` (opt-in) records every read and write of a block state in a box, with the tick and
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

Alphabet: the probe's 57 states plus the door's own (58 or 59). The goal was the reference goal; the doors were
not replayed against the door goal.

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

**Refill (gate 2).** `door_3x3_plane`, k of its 49 mechanism cells emptied by the probe's own draw (seed 1),
alphabet 58, 6 threads on the laptop, 120 nodes at most. Every answer was run on the in-memory game with the
probe's own test (`game/run.sh probe ... --eval`): all four work.

| k | Draw | Result | Nodes | Runs | Seconds |
|---|---|---|---|---|---|
| 8 | 0 | no moves left | 15 | 530,510 | 86 |
| 8 | 1 | found | 8 | 6,195 | 1.1 |
| 8 | 2 | found (stone where the door has a note block) | 8 | 10,009 | 1.2 |
| 8 | 3 | found | 7 | 13,821 | 2.4 |
| 8 | 4 | found | 21 | 92,900 | 17.7 |

For comparison, `door_synthesis.md` refilled one k=8 draw in 196 s on a 13.6 M variable instance at 17 to 19 GB;
these runs hold a few megabytes. k=16 and k=32: see the next section.

## What does not work yet

- **k=16 and k=32.** An earlier build ended with no moves left on all ten draws tried (5 to 34 nodes, 5 to 160 s).
  The current build was not run to the end at k=16: one draw was stopped after six minutes. The move set is the
  limit, not the search size: a node with no move is a need that no single move meets. Two were seen. The
  two-piston stack under the 3x3's centre column needs two pulses on one piston before anything shows in the
  doorway, and a poke is one pulse. And a fallback move at k=16 runs every pair of states in every pair of nearby
  cells (57 x 57 a pair), 20 s or more a node.
- **A 2x2 from scratch (gate 3).** Not synthesised. In a 7x3 box the search opens and closes two of the four
  cells on pokes and then has no move: it had put an observer where the second piston of the stack has to stand.
  Whether an 8x3 run with the swap moves finds a door is not known at the time of writing.
- A hand design made while testing the pipeline, not a search result: `I<N<<<<K` over `..E.QQ.X` twice
  (8x3, volume 24, one note block and one stone each firing two stacked pistons, the lower by
  quasi-connectivity) passes `toggles` and `door_cycle` on the in-memory game: open 16, close 14. It shows
  that a door under the routed 32 exists in the box the search was given.
- **No bound.** Search 2 is not complete (moves are bounded in reach and in how many blocks they place at once),
  so running out of moves says nothing about the game. Search 1 is complete for designs that can be built one
  acting block at a time, short of two blocks that only act together and are not a conductor and its feed; no
  box was exhausted with it.

## Running it

    python -m scripts.compose case door_3x3_plane d3.case
    redsim/target/release/compose d3.case --replay                       # admission
    redsim/target/release/compose d3.case --refill 8 --draw 1 --plan --threads 6
    python -m scripts.compose box 8 3 --door 4,0,2,2 --reader 0,2 b83.case
    redsim/target/release/compose b83.case --free --plan --threads 6
    python -m scripts.compose spec b83.case "<solution>" NAME > NAME.redstone.yaml
