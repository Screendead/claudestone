# Pattern book: one block, several jobs

A compact build is not small parts packed tightly. It is a build where most blocks do two or
more jobs at once: the block a piston moves is also the wire, the piston is also the timer, the
power source is also the payload. Each entry here is one such merge, proven by a minimal spec
in `library/mechanics/idiom_*.redstone.yaml` that passes on a 26.3 server. The mechanics the
merges rest on are in `docs/MECHANICS.md`; this book is about combining them.

```sh
python -m scripts.patterns                      # every idiom, one line each
python -m scripts.patterns <name>               # one entry
python -m scripts.patterns --for <spec>         # a spec's one-job blocks, with the idioms that give each a second job
python -m scripts.patterns --score <spec>...    # jobs per block, job kinds per block, idle share, fill
python -m scripts.patterns --check              # every entry's key block still has the jobs it claims (redsim)
```

How to use it when designing: run `python -m scripts.duty <spec>` on the candidate, take its
one-job blocks, and for each ask which entry would let a neighbour do that job as well (`--for`
does the lookup). A block with one job is a block that could be gone.

Each entry gives the principle, the jobs it merges, the proving spec with its key block, a
picture (`python -m scripts.render <spec> --layers`), a cause chain from `python -m scripts.why`,
what it needs, and how it fails. Coordinates are the spec's own x,y,z; ticks are the trace's
(inputs change at t20).

What is proven is what the entry's spec tests: the merge itself, on a 26.3 server. A statement
marked *(redsim)* was seen on the simulator but is not pinned by the spec. **Fails when** lists
are reasoned from the cited mechanics and are leads, not results, unless marked *(redsim)*.

## Reading a build for merges

Three figures from `--score`, on the tests a spec carries:

- **job kinds per block**: distinct kinds of job (moved, moves, powers, conducts, qc, supports,
  observes, triggers observer, stops, delays, inverts, carries, carried, output) averaged over
  the design blocks. `scripts.duty`'s own "jobs per block" counts one per target, so a block
  wired to five consumers scores five; kinds do not reward fan-out.
- **idle share**: blocks with no job the tests saw (casing, floor, spare support).
- **fill**: design blocks over the cells of their bounding box.

Our library doors on 2026-12-01 (those the simulator can run):

| spec | blocks | jobs/block | kinds/block | 2+ kinds | idle | fill |
|---|---|---|---|---|---|---|
| door_2x2_flush_harness_check, without its hallway surface (a steps copy of its cycle; `--score` cannot run the `door_cycle` test) | 36 | 1.19 | 1.11 | 22% | 11% | 33% |
| door_3x3_plane (its steps test) | 58 | 1.90 | 1.71 | 66% | 0% | 72% |
| door16_band_open | 266 | 2.67 | 1.28 | 44% | 37% | 5% |
| door16_band_pairs | 215 | 3.83 | 1.55 | 54% | 23% | 3% |
| door16_quart_pairs | 182 | 4.81 | 2.01 | 68% | 8% | 3% |
| door16_carrier_segment | 33 | 0.97 | 0.88 | 24% | 36% | 59% |
| door16_shuttle_band | 22 | 1.91 | 1.41 | 41% | 23% | 10% |
| door16_engine_b | 7 | 6.14 | 2.43 | 86% | 0% | 13% |
| extender_up4_compact_burst_drivers | 17 | 2.06 | 1.88 | 65% | 6% | 94% |
| extender_up4_compact_wild_drivers | 17 | 1.88 | 1.76 | 65% | 6% | 94% |
| extender_up4_compact_split_drivers | 36 | 1.61 | 1.50 | 44% | 8% | 80% |
| extender_up4_plain_drivers | 32 | 1.47 | 1.44 | 38% | 3% | 44% |
| extender_up4_rod_drivers | 36 | 1.64 | 1.61 | 47% | 3% | 40% |

The three have to be read together. Our compact extenders show what a dense build scores (1.9
kinds per block, 6% idle, 94% fill). The door16 rows are parts tested one operation at a time
on a rig, so their idle share includes door blocks that test never moves and their fill
includes the rig's spacing: read their kinds per block, and note that jobs per block is high
there only because the wiring fans out. The one whole door, the plain 2x2, has 1.1 kinds per
block in a box two thirds empty.

## The idioms

### stroke_column
**Principle:** Put unlike blocks in one line and shove the line one cell. Every reader beside
the line changes what it sees in the same stroke, so one piston re-programs several consumers.
**Merges:** payload of the stroke + power source for two pistons (one direct, one by
quasi-connectivity) + position signal for a comparator.
**Second job for:** moved, powers
**Spec:** `idiom_stroke_column`, key block `3,1,0` (redstone_block): moved, powers
**Sketch group:** `@stroke_column` (a cell of the line: solid, redstone block or composter)

![stroke_column](media/patterns/stroke_column.png)

The line composter, redstone block, composter sits between two plain pistons. Shoved east,
the redstone block lands beside the upper sticky piston, which fires; its move updates the
piston under it, which is powered only by quasi-connectivity. The leading composter lands
behind the comparator, which now reads 4: "the column is away". The stroke back undoes all
three. *(redsim, in a larger build, not in this spec)* A comparator that sees a container both
before and after the stroke reads 0 only while the line is moving, which gives an off-pulse
with no extra part.

```
$ python -m scripts.why idiom_stroke_column --cell 4,0,1 --tick 24
  sticky_piston @4,0,1 extended=true at t24
         powered by redstone_block @4,1,0 (qc, 15)
         via extend of sticky_piston @4,0,1 (block event queued t24) <- neighbour update
    <- sticky_piston @4,1,1 extended=true at t24
         via extend of sticky_piston @4,1,1 (block event queued t23) <- neighbour update
    <- redstone_block @4,1,0 moving_piston -> redstone_block at t23
         via moving block landed, from @3,1,0
    <- redstone_block @3,1,0 starts moving to @4,1,0 (pushed) at t21
         via extend of piston @1,1,0 (block event queued t20) <- neighbour update
    <- redstone_block @0,1,0 (input a) air -> redstone_block at t20
```

**Needs:** plain pistons at both ends (*(redsim)* a 2 gt observer pulse is enough for each: the
line stays where it is shoved); every block in the line movable; the line and what it pushes within 12 blocks.
**Fails when:** a reader that must not fire is quasi-connected to the redstone block at either
end of the stroke; the redstone block rests against the face of an end piston and you expect it
to power that piston (`piston_ignores_power_from_face`); the quasi-connected piston has no
update of its own (here the directly powered piston's move provides it).
**Rests on:** `moving_piston_dark_nonconductor`, `piston_qc_shared_side_input`,
`comparator_block_state_constants`, `piston_ignores_power_from_face`.

### travelling_observer_row
**Principle:** An observer pulses when it lands after being moved. A row of observers shoved one
cell is a pulse to everything behind the row, in one tick, with no dust, and each observer
serves a different consumer at each end of the stroke.
**Merges:** payload of the stroke + pulse source for two consumers + (for the row) the bus that
would have joined them.
**Second job for:** moved, powers, conducts
**Spec:** `idiom_travelling_observer_row`, key block `3,0,1` (observer): moved, powers
**Sketch group:** `@pulse_row` (a cell of the row: observer or solid)

![travelling_observer_row](media/patterns/travelling_observer_row.png)

Three observers between two plain pistons, four pistons behind them. The shove east fires
pistons 2, 3 and 4 in the same tick; the shove back fires 1, 2 and 3.

```
$ python -m scripts.why idiom_travelling_observer_row --cell 4,0,2 --tick 25
  piston @4,0,2 extended=true at t25
         powered by observer @4,0,1 (direct, 15)
         via extend of piston @4,0,2 (block event queued t25) <- neighbour update
    <- observer @4,0,1 powered=true at t25
         via scheduled tick (queued t23, delay 2) <- moving block landed, from @3,0,1
    <- observer @3,0,1 starts moving to @4,0,1 (pushed) at t21
         via extend of piston @1,0,1 (block event queued t20) <- neighbour update
    <- redstone_block @0,0,1 (input a) air -> redstone_block at t20
```

**Needs:** the pulse is 2 gt long, 2 gt after landing (4 gt after the shove starts), so the
consumers must be content with a 2 gt pulse: a plain piston shoves and returns, a sticky one
spits its block (`observer_pulse_spits_sticky_piston`). Place the build with
`update_pass: strict`, or the observers pulse at placement.
**Fails when:** the row is moved again before its pulse (the pulse is lost) or while lit
(`moved_observer_pulses`); an observer's watched face sees a change during the stroke and adds
a second pulse; a consumer at the end of the row must not fire on the stroke back.
**Rests on:** `moved_observer_pulses`.

### blocked_piston_interlock
**Principle:** A piston left powered against a line it cannot move does nothing, and costs
nothing. Take one block out of the line and it is armed; the next update fires it. The blocks
being moved are the sequencing logic: "after that block has gone" needs no signal.
**Merges:** door block (payload of another piston) + lock of this piston; the constant power
needs no switching.
**Second job for:** moved, stops
**Spec:** `idiom_blocked_piston_interlock`, key block `3,0,1` (stone): moved

![blocked_piston_interlock](media/patterns/blocked_piston_interlock.png)

The ram is powered from the start and faces stone, stone, obsidian. With the key stone in
place an update does nothing. A sticky piston pulls the key out sideways: the ram, two cells
away, hears no update and still waits. One update and it fires.

```
$ python -m scripts.why idiom_blocked_piston_interlock "with the key block in the line an update does nothing" --cell ram --why-not
  t20: piston refused, extend blocked: immovable at obsidian @4,0,1
           via neighbour update
      <- redstone_block @1,0,0 (input u) air -> redstone_block at t20
  powered at t1..t28
    at t1: redstone_block @0,0,1 (direct, 15)
$ python -m scripts.why idiom_blocked_piston_interlock "key pulled out, the ram waits for an update and then fires" --cell ram --why-not --tick 25
  powered at t1..t25
    at t1: redstone_block @0,0,1 (direct, 15)
  no update reached it after the power came at t1
```

**Needs:** a line that ends in something immovable (obsidian, an extended piston, a block
entity) or is 13 long; an update source timed for when the ram should go (a dust level change
beside it, a neighbour piston moving). The key must be pulled out, not pushed through (a
pusher's head would take its place). A pulled block's cell is empty from the tick it starts
to move, so the ram may be updated at once; if the key is the block touching the ram, its
leaving is the update and the ram fires in that same tick, by itself (both checked on redsim).
**Fails when:** an update arrives while the line is half clear (the ram pushes what is left);
the line is cleared but nothing ever updates the ram; the ram's own stroke is wanted later
than the key's leaving and the key touches it.
**Rests on:** `piston_quasi_connectivity_bud`, `piston_block_entity_stoppers`,
`piston_push_limit_breakable_tail`.

### pushed_block_closes_wire
**Principle:** A solid block pushed into a one-cell gap after a repeater (or comparator, or
observer) is strongly powered and lights dust on any side of it, the cell below included.
The moved block is a switch contact, so "signal AND piston out" costs no gate.
**Merges:** payload of a piston + conductor + AND gate.
**Second job for:** moved, conducts
**Spec:** `idiom_pushed_block_closes_wire`, key block `2,1,2` (stone): moved, conducts

![pushed_block_closes_wire](media/patterns/pushed_block_closes_wire.png)

```
$ python -m scripts.why idiom_pushed_block_closes_wire --cell out --tick 83
  redstone_wire @3,1,3 (out) power=15 at t83
         powered by repeater @1,1,3 (strong through @2,1,3, 15)
         via neighbour update
    <- stone @2,1,3 moving_piston -> stone at t83
         via moving block landed, from @2,1,2
    <- stone @2,1,2 starts moving to @2,1,3 (pushed) at t81
         via extend of sticky_piston @2,1,1 (block event queued t80) <- neighbour update
    <- redstone_block @2,1,0 (input g) air -> redstone_block at t80
```

**Needs:** a strong source into the gap: dust into the block only weak-powers it and the far
dust stays dark (`weak_powered_block_skips_dust`). Out rises as the block lands (3 gt after
the piston's input) and falls as it starts back (2 gt).
**Fails when:** the block is glass or another non-conductor; the dust beyond the gap also
touches the source by another path; the block is a door block that a second piston takes away
while the signal is still wanted.
**Rests on:** `dust_powered_by_strong_block_above`, `moving_piston_dark_nonconductor`.

### one_block_fires_piston_cluster
**Principle:** One block powered from above fires the piston under it directly, and by
quasi-connectivity the piston under that and the piston beside the first. The first piston's
own move is the update the other two need. Three pistons, one powered block, no wire between.
**Merges:** dust support + direct feed + two quasi-connected feeds.
**Second job for:** conducts, supports
**Spec:** `idiom_one_block_fires_piston_cluster`, key block `1,2,1` (stone): conducts, qc, supports

![one_block_fires_piston_cluster](media/patterns/one_block_fires_piston_cluster.png)

Layers y=0 to y=3, left to right: two pistons, two pistons, the fed block, the dust dot and
its input.

```
$ python -m scripts.why idiom_one_block_fires_piston_cluster --cell 2,1,1 --tick 21
  sticky_piston @2,1,1 extended=true at t21
         powered by redstone_wire @1,3,1 (qc through @1,2,1, 15)
         via extend of sticky_piston @2,1,1 (block event queued t21) <- neighbour update
    <- sticky_piston @1,1,1 extended=true at t21
         via extend of sticky_piston @1,1,1 (block event queued t20) <- update through stone @1,2,1 <- neighbour update
    <- redstone_block @0,3,1 (input a) air -> redstone_block at t20
```

**Needs:** the three pistons in an L under and beside the fed block; all three fire in the
same tick. The fourth corner of the 2x2 (under the side piston) gets nothing: feed it from a
moving redstone block (`stroke_column`) if it must fire too.
**Fails when:** the first piston cannot move: the other two are updated only by its move (see
the chain), so they would stay as BUDs; a fourth piston above or beside the
fed block is quasi-connected without being wanted.
**Rests on:** `piston_qc_shared_side_input`, `dust_powers_block_below`.

### piston_reports_itself
**Principle:** An observer on a piston's body pulses 2 gt after the piston starts, which is the
tick its block lands. The piston is its own timer: the next stage needs no repeater. The pulse
is 2 gt, so a plain piston on it shoves once and comes back with no return signal.
**Merges:** mover + timing element + start signal of the next stage (and its stop signal).
**Second job for:** moves, delays
**Spec:** `idiom_piston_reports_itself`, key block `1,0,0` (sticky_piston): moves, triggers observer
**Sketch group:** `@reporter` (air or an observer, for a cell beside a piston)

![piston_reports_itself](media/patterns/piston_reports_itself.png)

```
$ python -m scripts.why idiom_piston_reports_itself --cell second --tick 23
  piston @1,0,2 (second) extended=true at t23
         powered by observer @1,0,1 (direct, 15)
         via extend of piston @1,0,2 (block event queued t23) <- neighbour update
    <- observer @1,0,1 powered=true at t23
         via scheduled tick (queued t21, delay 2) <- shape update from @1,0,0
    <- sticky_piston @1,0,0 (first) extended=true at t21
         via extend of sticky_piston @1,0,0 (block event queued t20) <- neighbour update
    <- redstone_block @0,0,0 (input a) air -> redstone_block at t20
```

**Needs:** the observer watches the piston's body, not its head cell; `update_pass: strict`.
**Fails when:** the first piston is refused (no state change, no pulse, the chain stops
silently); you forget it reports the retraction too (the second stage shoves again when the
first goes home: use it, as the return stroke, or block it).
**Rests on:** `observer_sees_piston_start_and_land`, `observer_pulse_spits_sticky_piston`.

### piston_serves_two_rows
**Principle:** A retracted piston is a movable block. Shove a pusher sideways between its own
strokes and it does the work of two pistons; stack two and the back one is an extender.
**Merges:** mover + payload.
**Second job for:** moves
**Spec:** `idiom_piston_serves_two_rows`, key block `2,0,1` (piston): moved, moves

![piston_serves_two_rows](media/patterns/piston_serves_two_rows.png)

```
$ python -m scripts.why idiom_piston_serves_two_rows --cell 3,0,3 --tick 47
  stone @3,0,3 moving_piston -> stone at t39
         via moving block landed, from @3,0,2
    <- stone @3,0,2 starts moving to @3,0,3 (pushed) at t37
         via extend of piston @3,0,1 (block event queued t36) <- neighbour update
    <- redstone_block @3,0,0 air -> redstone_block at t36
```

**Needs:** power for the pusher at both places (a source at each, or one that travels with it
in the same shoved line); the pusher retracted for the whole sideways move.
**Fails when:** the pusher is shoved while extended (an extended piston is immovable: the
shove is refused); it arrives powered and fires a tick later than planned
(`piston_landed_powered_extends_next_tick`); it is quasi-connected at the new place.
**Rests on:** `piston_block_entity_stoppers` (a retracted piston is pushed),
`double_extender_stage_gap_and_fetch`, `slime_carries_retracted_piston_only`.

### dispenser_in_the_wire
**Principle:** Any full solid block conducts, so let the conductor be a block that also does
something. A dispenser passes strong power to the piston beside it at once, and its own action
4 gt later (a water bucket into mangrove roots, taken back by the next pulse) changes a block an
observer can watch: an immediate output and one 6 gt later, once per rising edge.
**Merges:** conductor + rising-edge detector + 6 gt delay (+ immovable stop).
**Second job for:** conducts, delays
**Spec:** `idiom_dispenser_in_the_wire`, key block `2,1,1` (dispenser): conducts

![dispenser_in_the_wire](media/patterns/dispenser_in_the_wire.png)

```
$ python -m scripts.why idiom_dispenser_in_the_wire --cell late --tick 28
  piston @5,1,1 (late) extended=true at t28
         powered by observer @4,1,1 (direct, 15)
         via extend of piston @5,1,1 (block event queued t28) <- neighbour update
    <- observer @4,1,1 powered=true at t28
         via scheduled tick (queued t26, delay 2) <- shape update from @3,1,1
    <- mangrove_roots @3,1,1 (roots) waterlogged=true at t26
         via scheduled tick (queued t22, delay 4) <- neighbour update
    <- repeater @1,1,1 powered=true at t22
         via scheduled tick (queued t20, delay 2) <- neighbour update
    <- redstone_block @0,1,1 (input a) air -> redstone_block at t20
```

**Needs:** a waterloggable full block in front of the dispenser (mangrove roots also conduct
and carry dust); one bucket in the dispenser. *(redsim, not in this spec)* A dispenser holds a
block entity, so no piston moves it: it can be the immovable end of a piston line as well (a
fourth job).
**Fails when:** the dispenser is powered through quasi-connectivity when you did not mean it
(a dropper is, `dropper_qc_crafter_no_qc`; a dispenser is the same kind of block, not tested here); a second rising edge comes before the first
action has run.
**Rests on:** `dropper_qc_crafter_no_qc`, `piston_block_entity_stoppers`.

### rail_wire_spares_its_floor
**Principle:** An activator rail powered by an observer changes state, which the next observer
sees, but puts no power into the block it lies on. A piston can sit directly under the line.
Dust in the same cells would power the floor and fire it.
**Merges:** nothing on its own: it removes the spacing a dust line needs, so the cells under a
signal line can hold pistons.
**Second job for:** conducts
**Spec:** `idiom_rail_wire_spares_its_floor`, key block `2,2,0` (activator_rail): server only

![rail_wire_spares_its_floor](media/patterns/rail_wire_spares_its_floor.png)

The simulator does not model rails, so this entry has no cause chain; the spec's two tests
(rails: the piston under the floor stays; dust in the same cells: it fires) pass on the server.

**Needs:** an observer (or other source) touching the first rail and an observer watching the
last. `powered_rail_chain_limit_isolation` proves the run length and the isolation for powered
rails; this spec proves two activator rails.
**Fails when:** the rail's floor is moved (the rail pops off); something beside the rail reads
it as a powered component.
**Rests on:** `powered_rail_chain_limit_isolation`, `dust_powers_block_below`.
