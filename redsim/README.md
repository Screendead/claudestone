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
  `fluid_generated.rs` from `tools/gen_fluids.py` (each state's fluid state, isSolid, replaceable,
  LiquidBlockContainer/canPlaceLiquid, collision boxes and the face slices canPassThroughWall
  compares, the jar's fluid tags, and which states' updateShape schedules a water tick first).
- `src/fluid.rs`: FlowingFluid, WaterFluid and LavaFluid (overworld, default game rules): fluid
  ticks in their own LevelTicks after block ticks, getNewLiquid, spread, getSpread with the slope
  search, canPassThroughWall (a moving piston's shape from its block entity), source formation.
- `src/level.rs`: Level.setBlock, LevelChunk.setBlockState side effects, block entities and
  ticker wrappers, block events, the tick loop in ServerLevel.tick's order, SignalGetter.
- `src/updater.rs`: CollectingNeighborUpdater. `src/ticks.rs`: LevelTicks (equivalent order).
- `src/blocks/`: per-block behaviour. Ported: redstone wire (legacy evaluator, shapes),
  redstone block, plain solids, slime and honey; pistons whole (checkIfExtend, the extend,
  retract and drop events, moveBlocks with its HashMap-ordered vacated cells, the structure
  resolver, the moving block's tick, finalTick and landing, the head); repeater and comparator
  (reading composters and copper bulbs); observer; leaves (distance), logs, trapdoors;
  `container.rs`: dispensers holding one water bucket or empty bucket and facing mangrove
  roots, composters, waxed copper bulbs. Concrete and stained glass are plain solids.
  `liquid.rs`: water and lava blocks (LiquidBlock: spread scheduling, obsidian/cobblestone/
  basalt, the bubble-column check), waterlogging (SimpleWaterloggedBlock.placeLiquid and
  pickupBlock), cauldron comparator outputs, bucket dispensing (water, lava, powder snow, empty
  bucket), bubble columns, sponges, concrete powder (hardening; a fall panics). Soul sand, magma,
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
  falling concrete powder, rain and dripstone filling cauldrons (random).
- `src/commands.rs`: setblock (BlockInput.place) and clone, as the harness sends them;
  `setblock_with` loads block-entity NBT (a comparator's OutputSignal, a dispenser's item);
  clone copies those fields and calls setChanged, as CloneCommands does.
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
- `jvm/Oracle.java`: ground truth from the real classes (hash orders; per-state properties;
  `fluids`: per-state fluid tables).
- `py/oracle_subject.py`, `py/oracle_fuzz.py`: redsim as a subject of the differential harness,
  judged on the laptop against traces fetched from a Docker satellite (the `fluids` profile of
  redstone/oracle/generate.py walls each case in obsidian).
- `tools/expand_checks.py`: turns a spec test's waits into a check of every cell that changes,
  in the tick before and the tick it changes, from redsim's prediction, for the server to judge.

## Regenerate and check (all seconds; run from redsim/, the repo's server/ beside it)
    ./check.sh                       # cargo test at low priority; the pre-commit hook runs it
    jvm/run.sh hash 100000 20261201 target/oracle/hash.txt
    jvm/run.sh states target/oracle/states.tsv
    jvm/run.sh fluids target/oracle/fluids.tsv && python3 tools/gen_fluids.py
    (cd target/reports && java -DbundlerMainClass=net.minecraft.data.Main -jar ../../../server/server.jar --reports --output .)
    python3 tools/gen_states.py
    taskpolicy -c utility cargo test --release
    PYO3_PYTHON=../.venv/bin/python cargo build --release --features python && cp target/release/libredsim.dylib py/redsim.so
    (cd py && ../../.venv/bin/python run_specs.py --all-supported)   # REDSIM_SERVER_TRACES=<dir> for another checkout's traces
    (cd py && ../../.venv/bin/python run_specs.py --piston-tier)     # mechanics specs with pistons, slime, honey, observers
    (cd py && ../../.venv/bin/python m0_locational.py)
    (cd py && REDSIM_PLOT=mechanics_6 ../../.venv/bin/python run_specs.py <spec>...)   # traces taken with REDSTONE_PLOT=mechanics_6
    (cd py && ../../.venv/bin/python oracle_fuzz.py --sats dsat2 --seed N --count N --profile fluids)

## Status (2026-12-01)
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
- Whole library (`--all-supported`): 979 tests agree, none disagree; 614 of them match every
  frame and 365 have a server trace older than their spec, so only their verdict is compared.
