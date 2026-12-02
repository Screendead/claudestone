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
  resolver, the moving block's tick, finalTick and landing, the head); repeater and comparator
  (reading composters and copper bulbs); observer; leaves (distance), logs, trapdoors;
  `container.rs`: dispensers holding one water bucket or empty bucket and facing mangrove
  roots (waterlog and pick up; the roots' fluid ticks are not run, since a full-shape
  waterlogged block never spreads), composters, waxed copper bulbs. `actuator.rs`: doors
  (wood, iron, waxed copper: halves, power from either half, popping, flag-2 copies), fence
  gates (in_wall by shape update), bells (rings as a block event; floor, ceiling, single and
  double wall support, moving-block faces included), heads and skulls (powered), big dripleaf
  and its stem (power resets tilt, survival, leaf to stem, the stem's 1 gt break), TNT (refused
  at the moment it would be primed), command blocks with no command or `Searge` (powered edge,
  conditional chains, success count to comparators, their block entity through the clone
  pass), dry potent sulfur and uprooted creaking hearts (refused where they would wake), and
  unlit redstone ore as plain.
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
    ../.venv/bin/python py/oracle_check.py --sat dsatN --profile actuators --seed 1 --chunks 8   # vs the server, from the repo root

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
- Actuators (2026-12-02): nine mechanics specs (door, fence gate, bell, heads and note
  instruments, big dripleaf, command blocks, waxed bulbs, TNT, inert block-entity blocks), 25
  tests, run on dsat5 at mechanics_5: 24 match every frame, 1 refused by design (TNT priming).
  Differential harness (`py/oracle_check.py`, profile `actuators`): 6,000 random planar cases
  (seeds 1 to 3, 8 x 250 each) matched the server on every captured cell of 366,000 frames,
  none refused (`oracle/results/redsim_actuators_*`). The one mismatch found on the way (a
  wall bell beside a moving piston base) was fixed before these runs.
- Whole library (`--all-supported`): 1059 tests agree, none disagree; 636 of them match every
  frame and 423 have a server trace older than their spec, so only their verdict is compared
  (2026-12-02, with plain blocks read from the classes and the actuators: 979 and 614 before). A trace now
  names the plot it ran in, and run_specs replays it there.
