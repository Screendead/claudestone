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
  canBeReplaced, liquid, dynamic shape and WallBlock's cover tests.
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
  refused); a dirt path under a solid block turns to dirt; heads take power. Ported: redstone wire (legacy evaluator, shapes),
  redstone block, slime and honey; pistons whole (checkIfExtend, the extend,
  retract and drop events, moveBlocks with its HashMap-ordered vacated cells, the structure
  resolver, the moving block's tick, finalTick and landing, the head); repeater and comparator
  (reading composters and copper bulbs); observer; leaves (distance), logs, trapdoors;
  `container.rs`: dispensers holding one water bucket or empty bucket and facing mangrove
  roots (waterlog and pick up; the roots' fluid ticks are not run, since a full-shape
  waterlogged block never spreads), composters, waxed copper bulbs. `inputs.rs`, block side with no entities: levers and every button
  (signals, support pop, the attached block's update), every pressure plate (powered or
  weighted power), targets (power, placement reset), waxed and oxidized lightning rods (the
  8-tick pulse), tripwire hooks and string (attach and arm, the 41-cell scan, breaking by
  command or piston). SimRig uses levers and buttons as Rig.use does. Ported but never reached
  without entities or players, so not proven: the button's, plate's, target's and string's
  release ticks. Refused: sculk sensors, calibrated sensors, shriekers and amethyst (the
  vibration system), daylight detectors (sky light and the day clock), unwaxed rods that age.
  Anything else is `Unported`: SimRig refuses it, as it refuses randomly ticking and
  waterlogged states (mangrove roots excepted), but below SimRig (Fixture::load, Level) an unported block silently
  behaves as a plain block, so don't trust a raw Level run with one.
- `src/commands.rs`: setblock (BlockInput.place) and clone, as the harness sends them;
  `setblock_with` loads block-entity NBT (a comparator's OutputSignal, a dispenser's item).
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
- `jvm/Oracle.java`: ground truth from the real classes (hash orders; per-state properties).

## Regenerate and check (all seconds; run from redsim/, the repo's server/ beside it)
    ./check.sh                       # cargo test at low priority; the pre-commit hook runs it
    jvm/run.sh hash 100000 20261201 target/oracle/hash.txt
    jvm/run.sh states target/oracle/states.tsv
    (cd target/reports && java -DbundlerMainClass=net.minecraft.data.Main -jar ../../../server/server.jar --reports --output .)
    python3 tools/gen_states.py
    jvm/run.sh classes target/oracle/classes.tsv && python3 tools/gen_classes.py
    taskpolicy -c utility cargo test --release
    PYO3_PYTHON=../.venv/bin/python cargo build --release --features python && cp target/release/libredsim.dylib py/redsim.so
    (cd py && ../../.venv/bin/python run_specs.py --all-supported)   # REDSIM_SERVER_TRACES=<dir> for another checkout's traces
    (cd py && ../../.venv/bin/python run_specs.py --piston-tier)     # mechanics specs with pistons, slime, honey, observers
    (cd py && ../../.venv/bin/python m0_locational.py)
    (cd py && ../../.venv/bin/python oracle_fuzz.py --seed 1 --count 500 --sats dsat4)   # inputs profile against a dsat

## Status (2026-12-01)
- Plain blocks, shapes and support (2026-12-02): eight mechanics specs
  (`plain_blocks_move_with_pistons`, `piston_push_reactions_by_block`,
  `blocks_break_when_support_goes`, `shapes_follow_pushed_neighbours`,
  `scaffolding_distance_collapse`, `dirt_path_under_solid_turns_dirt`, `heads_take_power`,
  `dust_steps_over_leaves_and_observers`): all 59 tests pass on dsat6 with dense traces; the
  simulator matches every frame of the 35 it takes and refuses the 24 that need a container
  or another comparator-readable block not ported yet (the push-reaction spec tries each). Differential harness, `fuzz --profile plain --here
  redstone.oracle.redsim_local` (seeds 110-118, 2,250 random planar cases on an obsidian
  floor, judged here): 2,214 same in every cell of every frame, 36 refused (falls, walls
  under a moving block, moving blocks whose shape is not modelled), none differ. In each of the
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
  44 need blocks or steps not ported (containers, shelves, copper, pressure plates, rails, and
  one check for a dropped item entity). The nine resolver checks pass as cargo tests.
- Dispensers, roots, composters and copper bulbs: a private piston door built with them, run
  on the probe's schedule, matched dsat6 on every cell of its box on all 160 ticks (2026-12-01).
- Power sources and inputs (2026-12-02): six mechanics specs (lever, button, pressure plate,
  target, lightning rod, tripwire), run on dsat4 in mechanics_8 (`REDSIM_PLOT=mechanics_8`),
  match every frame. Oracle `inputs` profile (`py/oracle_fuzz.py`): see oracle/results/redsim_inputs_*.json.
- Whole library (`--all-supported`, 2026-12-02, with plain blocks, shapes and support and the
  power sources and inputs): 1874 tests agree, none disagree; 698 of them match every frame and
  1176 have a server trace older than their spec, so only their verdict is compared (979 and
  614 on 2026-12-01). A trace now
  names the plot it ran in, and run_specs replays it there.
