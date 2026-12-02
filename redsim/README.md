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
  override in a later version leaves its block unported. Ported: redstone wire (legacy evaluator, shapes),
  redstone block, slime and honey; pistons whole (checkIfExtend, the extend,
  retract and drop events, moveBlocks with its HashMap-ordered vacated cells, the structure
  resolver, the moving block's tick, finalTick and landing, the head); repeater and comparator;
  observer; leaves (distance), logs, trapdoors;
  `container.rs`: dispensers (water and empty buckets into mangrove roots, whose fluid ticks
  are not run since a full-shape waterlogged block never spreads; shulker boxes placed into
  air; glowstone into a respawn anchor), composters, waxed copper bulbs;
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
  Anything else is `Unported`: SimRig refuses it, as it refuses randomly ticking and
  waterlogged states (mangrove roots excepted), but below SimRig (Fixture::load, Level) an unported block silently
  behaves as a plain block, so don't trust a raw Level run with one.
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
- `py/oracle_subject.py` + `py/fuzz_local.py`: redsim as a subject of the differential harness,
  judged on the laptop against traces a Docker satellite sends back (profile `containers` in
  `redstone/oracle/generate.py`).
- `tools/gen_signal_specs.py`: writes the `container_signal_*` mechanics specs;
  `tools/server_traces.sh`: runs specs on a satellite, one test per process, with dense traces.
- `jvm/Oracle.java`: ground truth from the real classes (hash orders; per-state properties).

## Regenerate and check (all seconds; run from redsim/, the repo's server/ beside it)
    ./check.sh                       # cargo test at low priority; the pre-commit hook runs it
    jvm/run.sh hash 100000 20261201 target/oracle/hash.txt
    jvm/run.sh states target/oracle/states.tsv
    (cd target/reports && java -DbundlerMainClass=net.minecraft.data.Main -jar ../../../server/server.jar --reports --output .)
    python3 tools/gen_states.py
    python3 tools/gen_items.py      # src/items.rs, from the reports and the server jar's data
    jvm/run.sh classes target/oracle/classes.tsv && python3 tools/gen_classes.py
    taskpolicy -c utility cargo test --release
    PYO3_PYTHON=../.venv/bin/python cargo build --release --features python && cp target/release/libredsim.dylib py/redsim.so
    (cd py && ../../.venv/bin/python run_specs.py --all-supported)   # REDSIM_SERVER_TRACES=<dir> for another checkout's traces
    (cd py && ../../.venv/bin/python run_specs.py --piston-tier)     # mechanics specs with pistons, slime, honey, observers
    (cd py && ../../.venv/bin/python m0_locational.py)

## Status (2026-12-02)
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
- Whole library (`--all-supported`): 1036 tests agree, none disagree; 615 of them match every
  frame and 421 have a server trace older than their spec, so only their verdict is compared
  (2026-12-02, with plain blocks read from the classes: 979 and 614 before). A trace now
  names the plot it ran in, and run_specs replays it there.
- Containers and comparator reads (2026-12-02): the 17 `container_*` mechanics specs (40 tests:
  every strength 0..15 reachable with 64-, 16- and 1-stackables in each container kind, double
  chests, the constant blocks, hopper and composter, droppers, dispensed shulker boxes and
  glowstone, pistons against containers) pass on dsat1 and match every frame of their dense
  traces. The family's earlier mechanics specs that run here match every frame too.
- Differential harness, profile `containers` (`py/fuzz_local.py`, seeds 21-28): 2,000 cases on
  dsat1, 1,986 the same in every cell and block entity on every tick, 14 refused (random
  dispenser slots, items a furnace cooks, items a hopper could pick up, items dispensed as
  entities), none differing.
- Whole library with these: 1243 tests agree, none disagree, none differ in frames; 694 match
  every frame, 549 have a server trace older than their spec.
