# redsim

A Rust port of the 26.3 server's redstone and piston logic, read from a Vineflower 1.12.0
decompile of server.jar (SHA-256 d052f14d...be64). The decompile itself is never committed;
the port is ours and is checked only against the real server (traces, and `jvm/Oracle.java`
run against the real classes).

## Layout
- `src/javahash.rs`: java.util.HashMap/HashSet (put, remove, resize, treeify trigger) for
  bit-exact iteration order. Refuses (panics) where Java would make a tree bin.
- `src/core.rs`: BlockPos (Vec3i hash), Direction and the game's direction orders.
- `src/state/`: dense u16 states with the game's ids; `generated.rs` from `tools/gen_states.py`.
- `src/level.rs`: Level.setBlock, LevelChunk.setBlockState side effects, block entities and
  ticker wrappers, block events, the tick loop in ServerLevel.tick's order, SignalGetter.
- `src/updater.rs`: CollectingNeighborUpdater. `src/ticks.rs`: LevelTicks (equivalent order).
- `src/blocks/`: per-block behaviour. Ported: redstone wire (legacy evaluator, shapes),
  redstone block, plain solids, slime and honey; pistons whole (checkIfExtend, the extend,
  retract and drop events, moveBlocks with its HashMap-ordered vacated cells, the structure
  resolver, the moving block's tick, finalTick and landing, the head); repeater and comparator
  (reading composters and copper bulbs); observer; leaves (distance), logs, trapdoors;
  `container.rs`: dispensers holding one water bucket or empty bucket and facing mangrove
  roots (waterlog and pick up; the roots' fluid ticks are not run, since a full-shape
  waterlogged block never spreads), composters, waxed copper bulbs. Concrete and stained
  glass are plain solids.
  Anything else is `Unported`: SimRig refuses it, as it refuses randomly ticking and
  waterlogged states (mangrove roots excepted), but below SimRig (Fixture::load, Level) an unported block silently
  behaves as a plain block, so don't trust a raw Level run with one.
- `src/commands.rs`: setblock (BlockInput.place) and clone, as the harness sends them;
  `setblock_with` loads block-entity NBT (a comparator's OutputSignal, a dispenser's item).
- `src/bin/probe.rs`: the search-size probe's searcher (`scripts/probe`, CLAUDE.md).
- `src/case.rs` + `src/bin/redsim-case.rs`: a case of the differential harness (`redstone/oracle`), run
  as the server runs it, and its trace in the shape of the server's; a line of JSON in, a line out.
  `redstone/oracle/redsim.py` is the subject that drives it, on a Docker satellite as a static binary.
  `tests/regressions.rs` replays every case in `oracle/regressions/` against the server's trace kept
  with it. `tools/seeded_faults.py` writes one fault at a time into a copy of the source and counts
  the generated cases that show it.
- `src/python.rs` + `py/simrig.py`: `import redsim`, and SimRig, the Rig surface that
  `redstone.spec.run` drives.
- `jvm/Oracle.java`: ground truth from the real classes (hash orders; per-state properties).

## Regenerate and check (all seconds; run from redsim/, the repo's server/ beside it)
    ./check.sh                       # cargo test at low priority; the pre-commit hook runs it
    jvm/run.sh hash 100000 20261201 target/oracle/hash.txt
    jvm/run.sh states target/oracle/states.tsv
    (cd target/reports && java -DbundlerMainClass=net.minecraft.data.Main -jar ../../../server/server.jar --reports --output .)
    python3 tools/gen_states.py
    taskpolicy -c utility cargo test --release
    PYO3_PYTHON=../.venv/bin/python cargo build --release --features python && cp target/release/libredsim.dylib py/redsim.so
    (cd py && ../../.venv/bin/python run_specs.py --all-supported)   # REDSIM_SERVER_TRACES=<dir> for another checkout's traces
    (cd py && ../../.venv/bin/python run_specs.py --piston-tier)     # mechanics specs with pistons, slime, honey, observers
    (cd py && ../../.venv/bin/python m0_locational.py)
    rustup target add x86_64-unknown-linux-musl     # once
    cargo build --release --bin redsim-case && cargo build --release --bin redsim-case --target x86_64-unknown-linux-musl
    ../.venv/bin/python tools/seeded_faults.py     # 3 minutes; no server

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
- Convergence run (`docs/ORACLE.md`, `scripts.converge`): 237,697 random cases in three tiers judged against
  Docker satellites, every cell of every tick, none differing; the update order of 3,000 more equal to the
  microscope's log event for event; 40 tests of `library/door` equal in every cell of every tick. Found on
  the way and fixed: the shapes of a moving honey block and trapdoor, and two faults in the clone command's
  block-entity pass (a comparator's neighbours, a dispenser's item).
