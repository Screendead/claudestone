# redsim

A Rust port of the 26.3 server's redstone and piston logic, read from a Vineflower 1.12.0
decompile of server.jar (SHA-256 d052f14d...be64). The decompile itself is never committed;
the port is ours and is checked only against the real server (traces, and `jvm/Oracle.java`
run against the real classes).

## Layout
- `src/javahash.rs`: java.util.HashMap/HashSet (put, remove, resize, treeify trigger) for
  bit-exact iteration order. Refuses (panics) where Java would make a tree bin.
- `src/core.rs`: BlockPos (Vec3i hash), Direction and the game's direction orders.
- `src/state/`: dense u16 states with the game's ids; `generated.rs` from `tools/gen_states.py`;
  `classes.rs` from `tools/gen_classes.py`: each block's class and the behaviour methods its
  classes override (read by reflection from the real classes), the block tags the ported code
  reads (from the jar's tag files: a bare Bootstrap binds none), and per-state isSolid,
  canBeReplaced, liquid, dynamic shape and WallBlock's cover tests;
  `fluid_generated.rs` from `tools/gen_fluids.py` (each state's fluid state, isSolid, replaceable,
  LiquidBlockContainer/canPlaceLiquid, collision boxes and the face slices canPassThroughWall
  compares, the jar's fluid tags, and which states' updateShape schedules a water tick first).
- `src/fluid.rs`: FlowingFluid, WaterFluid and LavaFluid (overworld, default game rules): fluid
  ticks in their own LevelTicks after block ticks, getNewLiquid, spread, getSpread with the slope
  search, canPassThroughWall (a moving piston's shape from its block entity), source formation.
- `src/level.rs`: Level.setBlock, LevelChunk.setBlockState side effects, block entities and
  ticker wrappers, block events, the tick loop in ServerLevel.tick's order, SignalGetter.
- `src/updater.rs`: CollectingNeighborUpdater. `src/ticks.rs`: LevelTicks (equivalent order).
- `src/blocks/`: per-block behaviour. Plain blocks come from the classes (`plain.rs`): a
  block is plain when every behaviour method its classes override is one read in the
  decompile and listed there as doing nothing here (waterlog-only shape updates, drops of
  blocks nothing can break, block entities with no server ticker or an inert one), so every
  wool, terracotta, ore, plank, brick, glass, slab, pillar and the like is plain, and a new
  override in a later version leaves its block unported. Blocks of the classes `plain.rs` lists
  follow a rule there: stairs, fences, panes and bars, walls (tall and low from the block
  above's collision shape; refused under a block with a dynamic shape), snowy dirt and
  mushroom blocks update their shapes; carpets, torches, wall torches, lanterns, ladders,
  flowers, signs and banners break when their support goes; sand, gravel, concrete powder,
  anvils and the dragon egg schedule their tick and stay where supported (a fall, which
  makes an entity, is refused); scaffolding counts its distance and breaks at 7 (a fall is
  refused); a dirt path under a solid block turns to dirt. Ported: redstone wire (legacy evaluator, shapes),
  redstone block, slime and honey; pistons whole (checkIfExtend, the extend,
  retract and drop events, moveBlocks with its HashMap-ordered vacated cells, the structure
  resolver, the moving block's tick, finalTick and landing, the head); repeater and comparator;
  observer; leaves (distance), logs, trapdoors;
  `container.rs`: dispensers (buckets by liquid.rs; shulker boxes placed into air; glowstone
  into a respawn anchor), composters, waxed copper bulbs;
  `inventory.rs`: every block entity with an inventory (chests single and double, trapped
  chests, barrels, all shulker boxes, dispensers, droppers, hoppers, furnaces, blast furnaces,
  smokers, brewing stands, crafters, decorated pots, chiseled bookshelves, jukeboxes, lecterns)
  with any contents, loaded from and saved to the NBT `setblock`, `clone`, `data` and
  `item replace` use; AbstractContainerMenu's fullness in float32 with each type's slot count
  and stack limit, item stack sizes, compostables, disc outputs, cooking ingredients and item
  tags generated from the server's reports and data (`tools/gen_items.py`, `src/items.rs`);
  getAnalogOutputSignal of every block a comparator reads (cakes, candle cakes, beehives, bee
  nests, respawn anchors, end portal frames, copper golem statues besides the containers),
  a chest's read blocked by a conductor above either half; HopperBlockEntity whole (ticker,
  cooldowns and the skip tick, pull from above, push into the facing container, WorldlyContainer
  faces, locking by power), droppers moving one item into a container, a crafter's trigger and
  its smart slot filling, composters fed and emptied by hoppers, bookshelves filled and drained
  by hoppers, setChanged's comparator update on every change, tickers of furnaces, brewing
  stands, crafters and jukeboxes where they need no recipe. Refused (`unimplemented!`): a
  dispenser or dropper choosing among two or more filled slots (the level's random), a
  dispense that spits an item entity, smelting, brewing, crafting a non-empty grid, a furnace's
  fuel slot filled from the side (fuel values), a composter layer above level 0 that has a
  chance, a hopper that could pick up a dropped item, items moved into or out of a jukebox or
  brewing stand, stacks with components or over their stack size. Shelves are not ported.
  `inputs.rs`, block side with no entities: levers and every button
  (signals, support pop, the attached block's update), every pressure plate (powered or
  weighted power), targets (power, placement reset), waxed and oxidized lightning rods (the
  8-tick pulse), tripwire hooks and string (attach and arm, the 41-cell scan, breaking by
  command or piston). SimRig uses levers and buttons as Rig.use does. Ported but never reached
  without entities or players, so not proven: the button's, plate's, target's and string's
  release ticks. `vibration.rs`: game events (pistons, popped and piston-destroyed blocks,
  note blocks, trapdoors, dispensers, tripwire hooks) dispatched to sculk sensors of
  both kinds through each chunk section's listener list, VibrationSystem's selector,
  travel and occlusion by wool, the sensors' phases and power by distance, the tuned
  sensor's frequency filter, amethyst resonance; a clone copies block-entity data. SimRig
  refuses a sensor beside a block whose game events are not ported (`events_modelled`).
  The shrieker is inert (its listener answers only players); amethyst buds and clusters pop
  off a support that goes. Refused: daylight detectors (sky
  light, the day clock and the game time's phase, none of which a trace carries), unwaxed rods
  that age, carpets (with the plain blocks' family).
  `actuator.rs`: doors (wood, iron, waxed copper: halves, power from either half, popping,
  flag-2 copies), fence gates (in_wall by shape update), bells (rings as a block event; floor,
  ceiling, single and double wall support, moving-block faces included), heads and skulls
  (powered), big dripleaf and its stem (power resets tilt, survival, leaf to stem, the stem's
  1 gt break), TNT (refused at the moment it would be primed), command blocks with no command
  or `Searge` (powered edge, conditional chains, success count to comparators, their block
  entity through the clone pass), dry potent sulfur and uprooted creaking hearts (refused where
  they would wake), and unlit redstone ore as plain. Ported but never reached without
  entities, so not proven: the dripleaf's tilt ticks.
  `rail.rs`: rails, block side (BaseRailBlock, RailState's shape logic
  with corners and slopes, the plain rail's turn at a T junction, popping, the old state's
  removal updates on every rail change; powered and activator rails' power search, 8 rails
  each way, along slopes and to a flat rail one block lower; the detector rail as a block: signal 15 all round and
  hard power down while powered, comparator reading 0, and its check, which with no minecart
  only ever switches it off). Minecarts are entities and are not modelled.
  `liquid.rs`: water and lava blocks (LiquidBlock: spread scheduling, obsidian/cobblestone/
  basalt, the bubble-column check), waterlogging (SimpleWaterloggedBlock.placeLiquid and
  pickupBlock), cauldron comparator outputs, bucket dispensing (water, lava, powder snow, empty
  bucket; a stack of more than one refused), bubble columns, sponges (concrete powder is
  plain.rs's, hardening on real water now). Soul sand, magma,
  wet sponges, powder snow, chains and copper grates are plain. Lava is admitted although it ticks
  at random: its random tick lights fires only near a player, and satellites have none.
  A waterlogged state is admitted when its block is ported and its updateShape schedules the
  water tick first thing (`fluid::water_tick_first`, read from the declaring class): blocks::
  update_shape schedules it, so a block's own port must not.
  Removal (removeBlock, destroyBlock) leaves the block's fluid, as the game does.
  Anything else is `Unported`: SimRig refuses it, as it refuses randomly ticking states, but
  below SimRig (Fixture::load, Level) an unported block silently behaves as a plain block, so
  don't trust a raw Level run with one. Not ported in this family: kelp and seagrass (a broken
  kelp top gets a random age), waterlogged ladders, hanging roots, coral, dripleaves and sea
  pickles (their water tick comes after a survival check), candles and campfires taking water,
  rain and dripstone filling cauldrons (random). Water washing a block counts as dropping items
  (Level::items_dropped), so a hopper that could take them is refused.
- `src/commands.rs`: setblock (BlockInput.place) and clone, as the harness sends them;
  `setblock_nbt` loads block-entity NBT as BlockInput.place does (setChanged when the saved
  data changed), and `clone` copies it as CloneCommands does. `src/nbt.rs`: the SNBT they use.
- `src/cause.rs`: the opt-in causal log (`Level::cause`, None by default): each change with
  the update, scheduled tick, block event or piston move it came from, refused piston moves
  with the block in the way, glue carriers, and what powers each changed block. Read by
  `redstone/causes.py` (`scripts.why`, `scripts.duty`); `full` also keeps every neighbour and
  shape update in the microscope's line kinds (`scripts.why_check`).
- `src/bin/probe.rs`: the search-size probe's searcher (`scripts/probe`, CLAUDE.md).
- `src/bin/fill.rs`: scripts.fill's screen: every fill of a sketch's holes on its tests' fixed
  schedules (`scripts/fill_screen.py` writes the case; docs/AUTHORING.md).
- `src/python.rs` + `py/simrig.py`: `import redsim`, and SimRig, the Rig surface that
  `redstone.spec.run` drives.
- `py/nbtpath.py`: the `data` command's paths and `data get`'s text for SimRig.
- `py/oracle_subject.py` + `py/oracle_fuzz.py`: redsim as a subject of the differential harness,
  judged here against a satellite's traces; a container's block entity is part of its view
  (profile `containers` in `redstone/oracle/generate.py`).
- `tools/gen_signal_specs.py`: writes the `container_signal_*` mechanics specs;
  `tools/server_traces.sh`: runs specs on a satellite, one test per process, with dense traces.
- `jvm/Oracle.java`: ground truth from the real classes (hash orders; per-state properties;
  `fluids`: per-state fluid tables).
- `py/oracle_specs.py`: library spec tests as differential-harness cases (every cell of the box on
  every tick), judged with `py/oracle_subject.py`, which lays the world's floor under a box on
  the surface. The `fluids` profile of
  redstone/oracle/generate.py walls each case in obsidian so its water stays in its box.
- `tools/expand_checks.py`: turns a spec test's waits into a check of every cell that changes,
  in the tick before and the tick it changes, from redsim's prediction, for the server to judge.

## Search revision

`SEARCH_REVISION` is a whole number raised whenever a change can alter what `compose` or `probe` prints for the same
case and arguments (less `seconds`). Volunteer batches name the revision they need, and the volunteer selftest's
expected lines are recorded for one (`python -m scripts.volunteer selftest-record`, which `tests/test_volunteer.py`
holds in step). `build.rs` gives Windows builds an 8 MB main-thread stack, as macOS and Linux have.

## Regenerate and check (all seconds; run from redsim/, the repo's server/ beside it)
    ./check.sh                       # cargo test at low priority; the pre-commit hook runs it
    jvm/run.sh hash 100000 20261201 target/oracle/hash.txt
    jvm/run.sh states target/oracle/states.tsv
    jvm/run.sh fluids target/oracle/fluids.tsv && python3 tools/gen_fluids.py
    (cd target/reports && java -DbundlerMainClass=net.minecraft.data.Main -jar ../../../server/server.jar --reports --output .)
    python3 tools/gen_states.py
    python3 tools/gen_items.py      # src/items.rs, from the reports and the server jar's data
    jvm/run.sh classes target/oracle/classes.tsv && python3 tools/gen_classes.py
    taskpolicy -c utility cargo test --release
    PYO3_PYTHON=../.venv/bin/python cargo build --release --features python && cp target/release/libredsim.dylib py/redsim.so
    (cd py && ../../.venv/bin/python run_specs.py --all-supported)   # REDSIM_SERVER_TRACES=<dir> for another checkout's traces
    (cd py && ../../.venv/bin/python run_specs.py --piston-tier)     # mechanics specs with pistons, slime, honey, observers
    (cd py && ../../.venv/bin/python m0_locational.py)
    (cd py && REDSIM_PLOT=mechanics_6 ../../.venv/bin/python run_specs.py <spec>...)   # traces taken with REDSTONE_PLOT=mechanics_6
    (cd py && ../../.venv/bin/python oracle_fuzz.py --seed 1 --count 500 --profile fluids --sats dsat2)
    (cd py && ../../.venv/bin/python oracle_specs.py --sats dsat2 <spec>...)
    REDSTONE_PLOT=mechanics_3 py/run_specs.py <spec>...   # a mechanics spec whose traces were taken in that plot
    python -m scripts.oracle fuzz --profile rails --seed N --count N --sats dsatN --judge-here redsim/py/subject.py
                                     # random planar cases on a satellite, every cell of every tick judged here
    (cd py && ../../.venv/bin/python oracle_fuzz.py --seed 1 --count 500 --sats dsat4)   # inputs profile against a dsat
    (cd py && ../../.venv/bin/python oracle_fuzz.py --seed 1 --count 1000 --profile actuators --sats dsat5)

## Status (2026-12-02)
- Plain blocks, shapes and support (2026-12-02): eight mechanics specs
  (`plain_blocks_move_with_pistons`, `piston_push_reactions_by_block`,
  `blocks_break_when_support_goes`, `shapes_follow_pushed_neighbours`,
  `scaffolding_distance_collapse`, `dirt_path_under_solid_turns_dirt`, `heads_take_power`,
  `dust_steps_over_leaves_and_observers`): all 59 tests pass on dsat6 with dense traces; the
  simulator matches every frame of the 35 it takes and refuses the 24 that need a container
  or another comparator-readable block not ported yet (the push-reaction spec tries each).
  Differential harness, `py/oracle_fuzz.py --profile plain` (seeds 110-118, 2,250 random planar
  cases on an obsidian floor; oracle/results/redsim_plain_*.json): 2,215 same in every cell of
  every frame, 35 refused (falls, walls under a moving block, moving blocks whose shape is not
  modelled), none differ. In each of the
  11 cases refused for a fall, the simulator matches every frame up to the refusal and on the
  server a gravity block leaves its cell in the next frame (`tools/fall_refusals.py`), so the
  falling blocks' tick delays hold.
- JVM order test: 99,986 of 10^5 random add/remove sequences identical; 14 refused at a treeify.
- M0 locational gate: Python model and the Rust port (through setblock, the clone pass and the
  drive) both predict all 15 observed outcomes at three origins: main (sat3, 2026-11-21, from
  events.jsonl), the old mux plot (240,56,-96; 2026-09-30, inferred from showroom.log and
  plots.py), and mechanics_4 (370,56,-270), predicted blind and then run on dsat2 (5 of 5).
- Piston tier (`run_specs.py --piston-tier`, every mechanics spec with a piston, slime, honey or
  observer): 197 tests agree with the server's verdict and match every frame of its trace
  (traces taken on a Docker satellite on 2026-12-01 where the old ones predated their spec);
  44 needed blocks or steps not ported then (containers, shelves, copper, pressure plates, rails,
  and one check for a dropped item entity). The nine resolver checks pass as cargo tests.
- Dispensers, roots, composters and copper bulbs: a private piston door built with them, run
  on the probe's schedule, matched dsat6 on every cell of its box on all 160 ticks (2026-12-01).
- Rails (2026-12-02, dsat3, traces with every signal cell on every tick): the four new
  mechanics specs (`rail_shape_by_neighbours`, `powered_rail_slopes_and_steps`,
  `detector_rail_without_cart`, `rails_moved_by_pistons`, run in mechanics_3) and the seven
  library specs with rails and no entities: 41 tests agree and match every frame. Oracle
  fuzz, profile rails, seeds 1-3, 2,500 cases (2,495 with a rail): every cell of every tick the
  same as the server in all 2,500, none refused; a rail changed after frame 0 in 1,060 of
  them (rails popped in 569, powered rails switched in 473 and activator rails in 228, moved by
  pistons in 177). Moving honey's collision shape was added for rails that stand on it.
  Profile rail_floor (rails of every kind and shape on a 7x7 floor with raised stones, inputs
  placing rails, redstone blocks and air and removing floor blocks), seed 11, 1,000 cases: all
  the same as the server. A placed rail's shape changed at placement in 486 (plain), 487
  (powered), 428 (activator) and 443 (detector) of them, and after frame 0 in 270, 289, 142
  and 162; a plain rail turned into a curve during the run in 115 and rails popped in 700.
- Power sources and inputs (2026-12-02): six mechanics specs (lever, button, pressure plate,
  target, lightning rod, tripwire), run on dsat4 in mechanics_8 (`REDSIM_PLOT=mechanics_8`),
  match every frame. Oracle `inputs` profile (`py/oracle_fuzz.py`): see oracle/results/redsim_inputs_*.json.
- Actuators (2026-12-02): nine mechanics specs (door, fence gate, bell, heads and note
  instruments, big dripleaf, command blocks, waxed bulbs, TNT, inert block-entity blocks), 25
  tests, run on dsat5 in mechanics_5: 24 match every frame, 1 refused by design (TNT priming).
  Oracle `actuators` profile (`py/oracle_fuzz.py`, seeds 1 and 2, 1,000 cases each): 1,999
  match every captured cell of every frame (122,000 frames), 1 skipped (a block left its box),
  no mismatch, no refusal (oracle/results/redsim_actuators_*.json). Before the merge with the
  inputs family, 6,000 more cases of the same profile matched; the one mismatch found on the
  way (a wall bell beside a moving piston base) was fixed first.
- Fluids (2026-12-02, after merging containers, rails, sculk and plain shapes): ten mechanics
  specs (water spread and sources, washing redstone away, waterlogged slabs and trapdoors, lava
  and water, cauldron levels, bucket dispensers, pistons and water, bubble columns, sponges,
  concrete powder), 32 tests, run on dsat2 in mechanics_6 (`REDSIM_PLOT=mechanics_6`): each
  test checks every cell that changes in the tick before and the tick it changes, run_specs
  matches every frame, and `py/oracle_specs.py` finds every cell of each build's box (grown by 2)
  the same on every tick in all 32 (the trapdoor test first leaked water past its build, and
  out of its showroom slot on main; its pocket is now closed). Two more specs prove on the
  server what redsim refuses: lava lights no fire with no player near (and does with the radius
  rule off), and a dispenser's empty bucket leaves a full cauldron full and drops as an item.
  Oracle `fluids` profile, seeds 1-5, 2,500 cases on dsat2: 2,387 match every captured cell of
  every frame (152,500 frames), 113 refused (a bucket dispensed as an item 97, a falling
  powder or scaffolding 16), no mismatch (oracle/results/redsim_fluids_*.json); a cell turns
  to water or lava in 1,470 of them, obsidian, cobblestone or stone appears in 183, a bubble
  column in 17. On the same build, one seed of the neighbouring profiles: containers 250 the
  same, inputs 500, actuators 499 and 1 refused, no mismatch.
- Whole library with fluids (`--all-supported`, traces of this checkout, then the containers,
  plain shapes, inputs and actuators checkouts', then main's): 2301 tests agree, none disagree,
  none differ in frames; 933 match every frame, 1368 compare their verdict only. Every test that
  agreed on 2026-12-01 still agrees.
- Sculk (2026-12-02): the five sculk mechanics specs that need no entity (strength by
  distance, the tuned sensor's filter, amethyst relay, note block and trapdoor frequencies,
  wool occlusion) plus two new ones (block events heard, the inert shrieker), and the amethyst
  bud spec, run on dsat4: 26 tests match every frame; 4 more of the wool spec are refused
  (carpets, item entities). Oracle `sculk` profile, 21 seeds of 96 cases (2,016): 2,014 match
  every captured cell of every frame, 2 refused (moving trapdoor and honey shapes), no
  mismatch; 2,184 sensor activations in 1,167 cases (oracle/results/redsim_sculk_*.json).
  With it, `--all-supported` against the main checkout's traces: 1,717 agree, none disagree,
  654 match every frame, no test that agreed before changed.
- Whole library (`--all-supported`, 2026-12-02, with plain blocks, shapes and support, inputs,
  actuators, sculk and rails; this checkout's traces, then the inputs family's, then the main
  checkout's): 1949 tests agree, none disagree; 758 of them match every frame and 1191 have a
  server trace older than their spec, so only their verdict is compared. No test that agreed
  or matched every frame before (979 and 614 on 2026-12-01) changed. A trace now
  names the plot it ran in, and run_specs replays it there.
- Containers and comparator reads (2026-12-02): the 17 `container_*` mechanics specs (40 tests:
  every strength 0..15 reachable with 64-, 16- and 1-stackables in each container kind, double
  chests, the constant blocks, hopper and composter, droppers, dispensed shulker boxes and
  glowstone, pistons against containers) pass on dsat1 and match every frame of their dense
  traces. The family's earlier mechanics specs that run here match every frame too.
- Differential harness, profile `containers` (`py/oracle_fuzz.py --profile containers`, seeds
  21-28): 2,000 cases on dsat1, 1,986 the same in every cell and container block entity on every
  tick (122,000 frames), 14 refused (a dispenser or dropper with two filled slots 7, items a
  furnace cooks 3, items a hopper could pick up 2, items dispensed as entities 2), none differing.
- Whole library with containers (merged with plain shapes, inputs, actuators, sculk and rails):
  2205 tests agree, none disagree, none differ in frames; 847 match every frame, 1358 compare
  their verdict only. The containers fuzz above was rerun on this build: the same 1,986, 14
  refused, none differing.
- Integration check after all six families merged (2026-12-02, master at fdeb409): check.sh
  passes. `--all-supported` used to skip every spec whose palette carries block-entity NBT
  (comparators with OutputSignal, filled containers: 138 specs, 640 tests, the `container_*`
  specs among them), because it asked `Sim.supported` with the NBT still on the state; it now
  strips it as SimRig does. Against the main checkout's traces: 2216 tests agree without them and
  458 more with them (173 of those refused), so 2674 agree, none disagree, none differ in frames
  (1013 match every frame). Piston tier: 281 agree, 277 match every frame, none differ; 30 refused.
- Fresh seeds on the merged build, every profile with the new blocks, on dsat1-6
  (oracle/results/redsim_*_30x.json, _31x, _32x): 5,538 cases. containers 1,000 (994 the same, 6
  refused: two filled dispenser slots, cookable furnace items, items dispensed as entities),
  fluids 1,000 (955, 45 refused: buckets dispensed as items 35, falling blocks 10), plain 750
  (743, 7 refused: walls under moving blocks, a dragon egg falling, a moving iron trapdoor's
  shape), actuators 750, inputs 750, rails 500, rail_floor 500, sculk 288 all the same. No
  mismatch.
