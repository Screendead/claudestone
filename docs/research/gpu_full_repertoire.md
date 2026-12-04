# GPUs on the whole repertoire: G3, the searches on it, and a volunteer kit (plan, 2026-12-04)

Goal (Jack, 2026-12-04): put the GPUs (the desktop's RTX 3090, and volunteer machines that their owners run when
they choose, with no access for us) to productive work over the full repertoire of redstone components, at full
priority unless told otherwise.

Labels: **MEASURED** (run for this plan, command given), **SOURCED** (file named), **INFERRED** (reasoning; each
has a gate that measures it before anything rests on it).

## 1. Where the speed comes from, measured

`python gpu/bench_vs_redsim.py` (laptop, one thread, MEASURED): redsim through `g2ref --bench` (place, inputs,
ticks; nothing read back, only placing and ticking timed) against the G1 and G2 CPU twins' own `bench N 1`.

| Load | redsim | C twin | Twin / redsim |
|---|---|---|---|
| G1 door load: grid, pistons, slime, honey, exact push order; 40 ticks | 8,120/s | 72,650/s | **8.9x** |
| G2 base load: wiring as a netlist; 60 ticks | 8,000/s | 49,730/s | **6.2x** |

A first run of this plan timed redsim through g2ref's normal mode, which formats every cell of the box as a string
on every tick, and gave 35x and 75x. That was the runner, not redsim: placing and ticking alone are the figures
above.

| GPU factor | Figure | Label |
|---|---|---|
| G1 on the 3090 against its 12-thread twin | ~20x (4.2e6 against 2.0e5/s) | SOURCED `gpu/RESULTS.md` |
| G2 on the 3090 against 12 x its 1-thread twin | 5.5x, a bound (the 12 threads were busy), divergence-limited; `--same` ceiling ~5x more | SOURCED `gpu/RESULTS.md` |

So one card running a G1- or G2-style engine is worth 12 x (6 to 9) x (5 to 20) = **360 to 2,200 threads of
redsim** (COMPUTED from the rows above; laptop threads). The old stage-2 estimate ("a GPU port of the simulator
gains 1 to 5x over 12 cores") is right for what it described, a *literal* port: the same serial updater, queues and
hash maps, run one thread per candidate. Nothing measured says a literal port would be much faster than redsim on a
CPU. The gain comes from engines built the way G1 and G2 are built: dense fixed arrays, behaviour by table, exact by
test against redsim and the server, and a flag wherever the order is not followed.

## 2. G3: one engine for the whole repertoire, built like G1 and G2

**What.** `gpu/g3.h`: one C header, compiled unchanged by NVRTC for the GPU and by cc/zig cc for the CPU twin. A 3D
dense grid of cells with the game's tick, as G1 does it for pistons, widened to every block redsim ports. It is
not a line-by-line port of redsim: each block family is written for speed from redsim's behaviour, and redsim is the
judge, cell by cell and tick by tick. A case that reaches something G3 does not follow (a block not ported yet, an
order it does not encode, a queue past its capacity) sets a flag, and that candidate is re-run on redsim on the CPU.
No candidate is dropped or guessed, so coverage is total from the first day and the GPU's share grows stage by stage.

**Why one engine and not G1 + G2.** G2's speed comes from a netlist compiled once. Pistons change the netlist, and a
door's wiring is moved and re-read every cycle. G1 is a plane with no wiring. A whole wired door needs both in one
grid, which is also what the searches need: one evaluator for any case.

**State per candidate** (per thread, global memory, cached in L1/L2): u16 block states over the box and a ring;
side tables for moving blocks, comparator outputs and container contents; the pending ticks, block events and
neighbour-update stack at fixed capacity; Java hash order where the game uses it (dust, `moveBlocks`), from the
absolute position's hash as redsim computes it. A 3x3 door's box (~10x8x10) is ~2 KB of cells and ~4 to 8 KB of
queues (INFERRED): 1e5 resident candidates take under 1 GB.

**Coverage, in stages** (redsim's `src/blocks/` families):

| Stage | Blocks | Covers |
|---|---|---|
| S0 speed spike | the grid core, plain blocks, redstone block, pistons and sticky pistons whole (slime, honey, spit, 0-tick), observers, repeaters, note blocks, trapdoors | enough of `door_3x3_plane` to time it against redsim |
| S1 | dust (legacy evaluator, hash order), comparators (both modes, analog), torches (burnout), lamps, targets, levers, buttons | every door and logic spec in the library with no container or entity |
| S2 | containers and hoppers, droppers, dispensers' deterministic cases, composters, crafters, every analog source redsim reads | storage, item logic, clocks |
| S3 | sculk sensors and vibrations, tripwire, pressure plates, lightning rods, copper bulbs, leaves and logs, fluids, the plain blocks' shape families | the rest of what redsim ports |

**The search interface.** One evaluator API with backends `redsim | g3-cpu | g3-gpu`: a base case, its tests (inputs
and checks by tick) and a batch of mutations in; per candidate pass or first failing check and tick, score, flags,
and the first tick each free cell was read (redsim's `Level.touch`, which compose uses) out. `scripts.probe`,
`scripts.compose`, `scripts.fill` and the door screen take the backend as an argument. Every hit is re-run on redsim
and proven on a server or the in-memory game before it counts, as now.

**Two speed steps, each measured before it stays:**
- *Sibling warps.* The 32 lanes of a warp run 32 refills of one parent, which branch alike for most of a run. G2's
  `--same` probe puts the ceiling at ~5x (SOURCED).
- *Fork at first touch.* A refill equals its parent until a free cell is first read. Run the parent once, snapshot
  at that tick, start every child there. Exact by construction.

## 3. Gates and kill lines

| Gate | Pass | Kill line |
|---|---|---|
| S0 speed spike, first (1 to 2 days) | on `door_3x3_plane`'s refill case: G3 twin >= 4x redsim per thread; GPU >= 5x the 12-thread twin | below either: stop, report the measured figures to Jack, build nothing further |
| Kernel = twin | 10^6 results byte-identical (`cmp`) on every GPU model used | any difference: fix before anything runs |
| Twin = redsim | 10^4 random cases per family profile, every cell every tick, 3 origins, mirrored in x: 0 differ unflagged | the stage does not ship |
| Twin = redsim, library | every library spec the stage covers, all tests, traces equal | same |
| Server sample | 10^3 of each stage's cases on a dsat through the differential harness: 0 differ | redsim is wrong too; fix redsim first |

## 4. What it buys

The compaction loop is stage 3's main loop (Jack, 2026-12-01): remove k blocks from a working design and refill
with fewer. Candidates per working refill grow by roughly an order of magnitude per removed block, and only a small
share of working refills use fewer blocks; the share of holes that allow any saving grows with k (measured locally
on a record door; the figures stay out of this repo under the public-repo rule). So each step up in k costs about
10x the compute and buys rewrites that merge sub-mechanisms, the multi-duty moves Jack asked for. At a planning rate
of 5e5 candidates/s per card (INFERRED, the low end of §1's range for a bigger, more general engine; the S0 gate
measures it), three cards reach about two blocks further per move in the same time than the desktop's 12 CPUs on
redsim today (COMPUTED: ~60x the candidates, ~10x per block).

## 5. Work on the GPUs, in order

1. **Day 1, existing kernels, on the 3090** (the desktop must be on; it did not answer SSH on 2026-12-04): the
   planar door screen with the three changes its own results name (slime and honey door blocks, phases of 24 and 32
   ticks, two-stage puller seeds from `library/door/`). It can yield a planar 3x3 or a measured "none in 1e10".
2. **S0 speed spike**, then S1, then the searches on G3: compaction at k well above 6 on our own doors
   (`door_3x3_plane`, the routed 2x2, design B's 3x3, the 16x16), the compose sweep (`scripts.compose sweep`), and a
   whole-door annealer in 3D with the pattern book's idioms (`docs/PATTERNS.md`) as moves.
3. **S2 and S3**, then the storage and logic records on them.

Priority: GPU searches run at full priority and hold the card for as long as they run (Jack, 2026-12-04); this
replaces chunks of 30 minutes or less. `scripts.remote_run` gets one lock per GPU (device index) instead of one per
machine, so a multi-GPU host runs one job per card.

## 6. The volunteer kit: their hardware, run by them, no access for us

Decided (Jack, 2026-12-04): the volunteer starts at once on CPU work, and their GPUs join once G3 passes its gates.
They work from a clone of this repo, never a zip from us (Jack, 2026-12-04: "they should just be able to clone the
repo"). The CPU work is what needs no new engine: the compose sweep, compaction refills on redsim, and SAT instances
too large for the desktop's memory.

**Built so far (2026-12-04), CPU only.** The volunteer installs Git, Python 3.11+ and Rust (rustup; on Windows the
MSVC toolchain, whose installer offers the Visual Studio Build Tools), clones the repo and runs
`python tools/volunteer/worker.py setup`. That builds `compose` and `probe` from `redsim/` with
`cargo build --release --locked`; `redsim/build.rs` gives Windows builds the 8 MB main-thread stack macOS and Linux
have, so a plain `cargo build` gets it too, and setup reads the stack size back from the exe's header on Windows.
Then the selftest: four known searches (both binaries, a found door, a cap, shards) whose every line (less
`seconds`) and checksum must equal `tools/volunteer/selftest/expected.json`, recorded here. Both binaries print an
order-free checksum of every run's candidate and outcome, and `compose --plan --max-sims` replaces the sweep's
wall-clock `timeout`, so a unit is a pure function of (search revision, case, arguments).

`redsim/SEARCH_REVISION` is raised whenever compose or probe could print something else; `scripts.volunteer
selftest-record` then records the selftest again (a test holds the two in step). A batch names the revision it needs:
a build older than that refuses it, and a build made before a `git pull` that changed `redsim/` refuses to run until
setup rebuilds. Results record the commit and tree of `redsim/` they were built from, the Rust version and the
platform.

Public batches live in `tools/volunteer/batches/<name>/`: parameters in `batch.json` and every case in one
`cases.json.xz` (the sweep's cases come from `scripts.compose`, which needs pyyaml, so they are committed, not
generated on the volunteer's side). `scripts.volunteer publish` makes one from a batch built as files and refuses any
unit that is not a from-scratch box. The first is `sweep-001`: 4,198 units of the compose sweep over 2x2-door boxes
of area 12 to 32, `--nodes 60 --fan 10 --max-sims 2e6`, 54 kB of cases. `run sweep-001 --part I/N` takes the units
whose name hashes to part I of N, so parts never move when units are added. Checkpoints, resume, `--gentle`, one
process per hardware thread and keep-awake are as before; `--limit N` runs a few units as a trial.

Checked: the Mac build with `build.rs` prints the selftest lines the cross-built Windows exe printed natively on the
desktop (i9-9900K, 16 processes) before this change, byte for byte. A fresh clone from GitHub on the Mac ran setup,
the selftest, units of part 1/2, a batch given as files, and both ways of returning results, and setup passed again
on a checkout with `core.autocrlf=true`. On the desktop's Windows (Python 3.11.0, Git for Windows' defaults) the
repo clones (it did not before: 14 archived trace files had colons in their names, now renamed, and a test keeps
every tracked path valid on Windows); `.gitattributes` keeps the selftest and batch files LF there, so their hashes
hold; the worker reads the batches, and with the earlier cross-built exes ran the selftest units at `--gentle` to the
recorded lines. Not yet checked: a native MSVC build. The desktop has no Rust, and nothing was installed there; the
selftest is what will prove that build when a volunteer first runs setup. Earlier measurement, on the desktop: a random 32 of sweep-001's units took 1,242 s each on
average (max 2,929 s), at 714 runs a second per process, about 1,450 process-hours for the batch on that CPU
(MEASURED on 32 units; the batch total is extrapolated). Results: 12 exhausted, 12 out of nodes, 7 out of runs, 1
found.

**Results back.** `worker.py paste BATCH` writes one text file (xz, base64) for a secret gist, the recommended path;
`worker.py pack BATCH` writes a zip to send any other way. Not an issue or a pull request: those are public and would
put a volunteer's timings and platform, and unproven hits, on the repo. `python -m scripts.volunteer ingest` reads
either.

**GPU work, later.** The same clone gains the `gpu/` headers and a `requirements.txt` (CuPy for CUDA 12 with an
NVRTC of 12.8 or newer, which Blackwell cards need; a current NVIDIA driver). The selftest then also runs the
sched, G1, G2 and G3 verify runs on each GPU, whose checksums must equal the ones recorded in `gpu/RESULTS.md` bit
for bit; one process per GPU, full priority unless `--gentle` (a duty cycle; CUDA has no priority between
processes); their CPU cores run the G3 twin on the same units.

Units on record doors (refills and probes of our record candidates) never go in the public repo. They stay batches
as files outside git (`worker.py run --units DIR`), moved by a private channel when the time comes.

**Why we need not trust the results.** Volunteers build their own binaries, so their hashes differ from ours by
design; trust rests on the selftest lines, on a 1% sample of each machine's units re-run here at the same search revision
and compared line for line (a unit that differs puts that machine's results on hold), and on every hit re-run on
redsim and proven on a server before it counts.

**Privacy.** Nothing about a volunteer, their machine or their name goes into this repo.

## 7. Cost

INFERRED; a competent engineer without agents: S0 spike 2 days, S1 2 to 3 weeks with its kernel and gates, S2 and
S3 2 weeks each, the evaluator interface and searches 1 week, the kit 3 days. With agents, the core first and then
one owner per block family in parallel; G1 and G2 each went from header to server-checked in about a day (SOURCED
`gpu/RESULTS.md`, both 2026-12-01), but S1 is several times their size.
