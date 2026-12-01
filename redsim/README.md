# redsim (local only, never pushed)

A literal Rust port of the 26.3 server's redstone and piston logic, derived from the decompile
in `../mc-src-26.3/` (Vineflower 1.12.0 of server.jar SHA-256 d052f14d...be64). It contains code
derived from Mojang's, so it has no remote and never goes in the public repo.

## Layout
- `src/javahash.rs`: java.util.HashMap/HashSet (put, remove, resize, treeify trigger) for
  bit-exact iteration order. Refuses (panics) where Java would make a tree bin.
- `src/core.rs`: BlockPos (Vec3i hash), Direction and the game's direction orders.
- `src/state/`: dense u16 states with the game's ids; `generated.rs` from `tools/gen_states.py`.
- `src/level.rs`: Level.setBlock, LevelChunk.setBlockState side effects, block entities and
  ticker wrappers, block events, the tick loop in ServerLevel.tick's order, SignalGetter.
- `src/updater.rs`: CollectingNeighborUpdater. `src/ticks.rs`: LevelTicks (equivalent order).
- `src/blocks/`: per-block behaviour. Ported: redstone wire (legacy evaluator, shapes),
  redstone block, plain solids; pistons up to checkIfExtend and the structure resolver.
  Anything else is `Unported` and refused by SimRig.
- `src/commands.rs`: setblock (BlockInput.place) and clone, as the harness sends them.
- `src/python.rs` + `py/simrig.py`: `import redsim`, and SimRig, the Rig surface that
  `redstone.spec.run` drives.
- `jvm/Oracle.java`: ground truth from the real classes (hash orders; per-state properties).

## Regenerate and check (all seconds; gentle priority)
    jvm/run.sh hash 100000 20261201 target/oracle/hash.txt
    jvm/run.sh states target/oracle/states.tsv
    (cd target/reports && java -DbundlerMainClass=net.minecraft.data.Main -jar ~/development/redstone-ai/server/server.jar --reports --output .)
    python3 tools/gen_states.py
    taskpolicy -c utility cargo test --release
    cargo build --release --features python && cp target/release/libredsim.dylib py/redsim.so
    (cd py && ~/development/redstone-ai/.venv/bin/python run_specs.py --all-supported)
    (cd py && ~/development/redstone-ai/.venv/bin/python m0_locational.py)

## Status (2026-12-01)
- JVM order test: 99,986 of 10^5 random add/remove sequences identical; 14 refused at a treeify.
- M0 locational gate: Python model and the Rust port (through setblock, the clone pass and the
  drive) both predict all 10 observed outcomes at the two observed origins.
- SimRig: 51 library tests built from ported blocks run through spec.run and agree with the
  server's observed result; 86 need blocks or steps not ported yet.
