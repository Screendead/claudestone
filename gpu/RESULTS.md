# M1 GPU proof: results (2026-12-01)

**Verdict: GO.** Benchmark 3 runs at **~80x** the CPU twin on 12 desktop threads, with
bit-identical outputs on 10^6 schedules. That is well above the plan's 5x bar, so M13 (the schedule
evaluator) may start. The bar it must then clear is its own: 3x its own 12-thread twin.

Everything here was measured on the desktop today (COMPUTED). Each command line is given so the
run can be repeated.

## Machine
- GPU: RTX 3090, 82 SMs, 24576 MiB, driver 621.40, max SM clock 2100 MHz. Software: CuPy 14.2.0,
  NVRTC from the pip wheels, Python 3.14.4.
- CPU: Intel i9-9900K @ 3.60 GHz, which has 8 physical cores and 16 threads. The Docker VM sees
  16 CPUs and 13.6 GB.
  - So "12 desktop cores" means 12 hardware threads on 8 physical cores. A 16-thread run inside
    the 12-CPU container was slower (5.64e7/s).
  - One desktop thread is about 0.55x of a Mac core on the BFS load (3.41e7 against 6.2e7
    successors/s), but about the same on the replay (6.7e6 against 7.1e6 schedules/s).
- During the runs, `docker stats` showed only dsat5 and dsat6 up, each at 0.3-2.3% CPU and about
  1 GB of memory. They were taken before and after every timed run. No other remote_run or job
  was running, so the slot was effectively quiet.

## Benchmark 1: toolchain (pass)
`remote_run <gpu_smoke> --jobs 1 --memory 2g --gpus -- python3 smoke.py`
- NVRTC compiled and launched a kernel: 10^8 mask tests in 1.1 ms.
- This is the first kernel compile and launch seen on the desktop.
- The pathfinder warning "Cannot determine the NVRTC version" is harmless.

## Benchmark 2: existing BFS kernel (pass)
`remote_run gpu_bench --jobs 2 --memory 4g --gpus -- python3 kin_bfs_gpu.py val`, then `scale`.
- **val:** prints `2097152 states, open at depth 9, max depth 21, 65 pistons`, exactly the C
  reference's figures. It took 7.6 s, mostly per-depth overhead on a tiny toy.
- **scale:**
  - Rate: 1.25e9 successors/s, against 3.41e7 for `kin_bfs_scale.c` on one desktop thread
    (37x). This ratio decides nothing.
  - `--cap` is checked only after each depth, so a cap of 2e7 overshoots to 1.22e8 states at
    depth 7.
  - `--cap 5e8` runs out of VRAM at depth 8: it tried to allocate 14.5 GB on top of 19.4 GB
    already held. The driver's `concatenate` + `unique` dedup needs chunking, or hash v2, before
    larger tables will fit.

## Benchmark 3: schedule replay (the deciding one)
**Setup**
- Code: `sched.h`, which holds the whole replay. It is shared verbatim by `sched_gpu.py` (NVRTC)
  and `sched_twin.c` (zig cc `-O3 -march=native`, pthreads).
- Load:
  - one random 20-pulse schedule per thread, drawn in-header by splitmix64 from (seed, id);
  - pulses chosen over the 224 lines of the 8x8 board;
  - `kin_expand.h`'s move: push up to 12, spit, sticky pull;
  - a fixed 14-block start board.
- Output: the final board, plus an order-free checksum over all ids.

**Non-vacuous:** on average 8.11 of the 20 pulses move something, and 99.99% of final boards
differ from the start.

**Bit-identical:**

| Check | Result |
|---|---|
| 10^6 final boards, GPU against twin | sha256 `0ca777b4…bac7b` on both files; `cmp` reports identical |
| Plain-Python replay of the first 5,000 schedules (`sched_ref.py`) | agrees with both files |
| Checksums at 1e6, 2e8 and 2e9 schedules | GPU and twin agree: `9c16c7d70828897c`, `98d5a382630d5cdd`, `9bc4446e8c810a1a` |

**Rates (schedules/s):**

| Run | Rate |
|---|---|
| GPU, shared-memory line table, 1e10 schedules, 3 reps | 5.19e9, 5.18e9, 5.26e9 wall (kernel-only 5.26-5.33e9). Longest launch 9.7 ms |
| GPU, global line table, 1e10 | 4.83e9 |
| GPU, 2e9 | 5.36e9 |
| Twin, 12 threads, `remote_run --jobs 12 --memory 4g`, 2e9 schedules, 3 reps | **6.45e7**, 6.08e7, 6.08e7 |
| Twin, 1 thread | 6.71e6 |

**Ratio:**
- GPU median wall rate against the twin's best run: 5.19e9 / 6.45e7 = **80x**.
- Against the twin's median it is 85x.
- gpu_plan estimated 10-30x for this class.

**Reading the result:**
- This is the GPU's best case: a register-only, low-branch replay with no slime or honey.
- A good result here is permission to continue, not a forecast for the branchy evaluator.
- What it does show:
  - Launch overhead is negligible (wall time is within 2% of kernel time).
  - Short launches (under 10 ms) cost nothing.
  - The twin method works: the same header runs under NVRTC and zig cc, the outputs are compared
    by `cmp`, and a Python reference cross-checks both.

## How to rerun
```
# from the repo root, with the desktop's Docker reachable
python -m scripts.remote_run <gpu_bench> --jobs 2 --memory 4g --gpus -- sh -c 'python3 sched_gpu.py verify && python3 sched_ref.py gpu_1e6.bin 5000 && python3 sched_gpu.py bench 1e10'
<gpu_bench>/make_twin.sh
python -m scripts.remote_run <gpu_bench>/twin --jobs 12 --memory 4g -- sh run.sh sh -c './sched_twin verify 1e6 12 twin_1e6.bin && python3 sched_ref.py twin_1e6.bin 5000 && ./sched_twin bench 2e9 12'
cmp <gpu_bench>/gpu_1e6.bin <gpu_bench>/twin/twin_1e6.bin
```
- `twin/` is generated and untracked. Per-launch times are now taken on the host after a device sync (they were CUDA events when the figures above were measured). Its `requirements.txt` (ziglang, numpy) is the image's
  only C compiler.
- The .bin files are ignored.

## Next
1. Before running BFS beyond about 1.5e8 states: hash-table dedup (v2), or chunked
   concatenate + unique.

# M13, G1 the schedule evaluator: results (2026-12-01)

**Code:** `g1.h` holds the whole model and the random layouts. `g1_gpu.py` (NVRTC), `g1_twin.c`
(zig cc on the desktop, cc on the laptop) and `g1lib.c` (the twin for Python, `g1.py`) compile
that text unchanged.

**Model:** pistons and sticky pistons, slime, honey, stone and obsidian on a horizontal plane, tick by
tick, from the 26.3 source: `checkIfExtend` at the command (the resolver must pass for the event to be
queued), block events in queue order, `moveBlocks` with the structure resolver's exact list order
(12-limit, sticky lines, branching, the reorder at a collision), retraction with the arm's final tick,
spit and pull, and landing in the tick two after a move starts. Power comes only from a redstone block
set under a piston's cell by command, and set back to air. Anything outside that sets a flag and ends
the run (see `g1.h`'s head comment); a flagged case is compared only up to the tick its flag was
raised in.

**Load ("door"):** a 12 x 11 interior ringed with obsidian; cells air 40%, stone 16%, slime 12%,
honey 12%, piston 10%, sticky piston 10%, random facings; 40 ticks; each tick until the last 8,
with chance 1/2, one idle piston that can extend now goes on for 1 to 6 ticks. Drawn by splitmix64
from (seed, id) inside the header, as the run goes. Per schedule: 13.6 commands, 98.3% move a block,
79% fire a slime or honey branch that adds blocks, 1.0% flagged.

## Kernel against twin (pass)
- 10^6 schedules, the 32-byte result of each (final-board hash, flags and flag tick, commands,
  blocks moved, branches, events): GPU `g1_gpu.bin`, the desktop twin on 12 threads and the laptop
  twin on 8 are the same bytes (`cmp`; sha256 `79d35359da078ee5...`). Order-free checksum
  `c4db5ec34abfc263` on all three; `a5c1b105b7dfeb0f` on 10^7 for GPU and desktop twin.

## Twin against the server (pass)
- 10^4 random door-load layouts (seed 2, ids 0..9999), run as differential-harness cases on dsat6:
  250 to a world, the commands as the cases' inputs, in their order. Every cell of the plane and of the
  driver layer was compared on every tick, moving pistons included (moved block, facing, extending,
  source, type, saved progress). Result file: `results/authority_door_2_0_10000.json`.
- **10,000 judged, none skipped or escaped. 0 differ.** 407,976 frames compared, 726 s.
- 9,907 unflagged (99.1%); of those, 9,759 moved a block (98.5%) and 7,342 fired a slime or honey branch
  (74%). The 93 flagged cases were compared up to their flag's tick and agreed too.
- The first pilot (200 cases) differed in every case, on one field only: a moving block's saved
  progress. The block entity saves `progressO`, a tick behind `progress`; the view was corrected, and
  then the pilot showed no differences. The model itself did not change.
- Not yet covered: anything flagged. Vertical planes: see G1 on walls below.

## Speed (pass)
| Run | Schedules/s |
|---|---|
| GPU, 10^7, launches of 2^18 ids (64 ms), 3 reps | 3.98e6, 4.21e6, 4.21e6 (2^20-id launches, 245 ms: 4.29e6 to 4.30e6) |
| Twin, 12 threads, `--jobs 12 --memory 4g`, 10^7, 3 reps | 1.97e5, 1.98e5, 1.99e5 |
| Twin, 1 thread, 10^6 | 3.11e4 |
| Rerun with only dsat2 and dsat3 busy (about 4 CPUs): twin 12 threads, 10^7 / 1 thread, 10^6 | 2.31e5 / 3.46e4 |
| Laptop twin, 1 core / 8 threads, 10^6 | 6.6e4 / 5.0e5 |

- **Ratio:** 4.21e6 / 1.99e5 = **21x** its 12-thread twin, as measured; 18x against the quieter rerun (2.31e5). The bar is 3x.
- The desktop was busy (below), so the twin's figures are low by an unknown amount. Bounds that do
  not rest on them: 12 times the one-thread rate (3.73e5) gives 11x; 12 times an uncontended laptop
  core (7.9e5; M1 found a desktop thread about equal to one on the replay), more than 12 threads on
  8 cores can give, still leaves **5.3x**.
- The kernel uses 240 registers and 1088 bytes of local memory a thread (the board and its
  resolver); nothing is tuned yet.
- `docker stats` before the twin runs showed dsat1, 2, 4, 5 and 6 together at about 9.6 CPUs
  (dsat6 was this lane's server run), and after at about 11 CPUs.

## How to rerun G1
```
sh gpu/make_twin.sh
python -m scripts.remote_run gpu/gpurun --jobs 2 --memory 4g --gpus -- sh -c 'python3 g1_gpu.py verify 1e6 && python3 g1_gpu.py bench 1e7'
python -m scripts.remote_run gpu/twin --jobs 12 --memory 4g -- sh run.sh sh -c './g1_twin verify 1e6 12 twin_g1.bin && ./g1_twin bench 1e7 12'
cmp gpu/gpurun/g1_gpu_door.bin gpu/twin/twin_g1.bin
# from a checkout that has redstone/oracle, with a Docker satellite to use
python <this repo>/gpu/g1_authority.py --oracle . --sat dsat6 --seed 2 --count 10000
```

# G1 on walls: vertical planes (2026-12-01)

**Code:** the same `g1.h`. The model's four facings step -row, +row, -col, +col, in the order of
`Direction.values()`, which the resolver's branching follows. With row = y, a wall along x has facings
down, up, west, east, and a wall along z has down, up, north, south. Both use the same steps, opposites
and axes as the flat north, south, west, east, so the resolver and the moves are unchanged. The plane
lives in `g1.py`'s `PLANES`: names, and cell to (x, y, z). The kernel and the twins take a profile:
`door` (flat, as before) or `wall` (`G1_WALL`, the same numbers with `vertical` set).
`g1_twin.c` fixes it at compile time, as the kernel does.

**What a wall adds: quasi-connectivity.**
- A driver is now a redstone block behind its piston. It is also beside the cell above the piston
  under it, so it quasi-powers that piston.
- Such a piston fires on its next neighbour update, and it would not retract when its own driver
  went off.
- The model does not follow neighbour updates. Instead it raises `F_QC` whenever a piston, resting or
  moving, is under a cell whose driver is on. It checks after each tick's inputs and after its
  landings.
- The generator does not turn on a piston that has a piston under it.
- Flat cases never raise `F_QC`. The flat results are unchanged: 10^6 schedules give sha256
  `79d35359...` and checksum `c4db5ec34abfc263` on the GPU and the laptop twin. The new flag sits
  in the result's third byte.
- **Evidence the flag is needed.** 200 wall cases (seed 1, ids 0..199) with the flag and the
  generator's check taken out had 85 that differ from the server, all unflagged. The first
  differences are pistons the server extends and the model does not. With them in, the cases of the
  same seed and ids (different schedules, since the generator's check changes the draws) had 0
  differences.
- **Coverage hole.** A driven piston stacked on another piston is not judged against the server.

**Load ("wall"):** the door load standing up. Even ids are walls along x and odd ids walls along z, so both
neighbour-update orders are run.
- Per schedule: 11.7 commands, 96.8% move a block, 74.6% fire a slime or honey branch, and 1.4% are flagged.

## Kernel against twin (pass)
- 10^6 wall schedules give the same bytes three ways: GPU `g1_gpu_wall.bin`, the desktop twin on 12
  threads, and the laptop twin on 8.
  - `cmp` agrees; sha256 `28505b35c9165e37...`, checksum `6b4a3e2a62ca0825`.
- On 10^7 schedules the GPU and the desktop twin give the same checksum, `29af50ed4bab5c75`.

## Twin against the server (pass)
- 10^4 random wall layouts (seed 2, ids 0..9999, half along x and half along z) ran as
  differential-harness cases on dsat6, 250 to a world.
- Every cell of the plane and of the driver layer was compared on every tick. The result file is
  `results/authority_wall_2_0_10000.json`.
- **10,000 judged, none skipped or escaped. 0 differ.** 407,103 frames were compared in 722 s.
- 9,876 cases were unflagged (98.8%). Of those, 9,570 moved a block and 6,841 fired a slime or honey
  branch.
- 124 cases were flagged and compared up to their flag's tick; they agreed too. By flag: 68
  quasi-powered, 44 a pending piston moved, 12 a blocked event.

## Speed (pass)
| Run | Schedules/s |
|---|---|
| GPU, wall, 10^7, 3 reps | 3.384e6, 3.389e6, 3.388e6 |
| Twin, wall, 12 threads, `--jobs 12 --memory 2g`, 10^7, 3 reps | 2.295e5, 2.185e5, 2.101e5 |
| Twin, wall, 1 thread, 10^6 | 3.48e4 |
| Laptop twin, wall, 8 threads, 10^6 | 3.3e5 |

- **Ratio:** 3.39e6 / 2.295e5 = **14.8x** its best 12-thread run. The bar is 3x.
- dsat1 to dsat4 were busy with other work, using about 8 CPUs.
- A bound that does not rest on the contended run: 12 times the one-thread rate gives 8.1x.
- The wall kernel is about 20% slower than the flat one (4.2e6). That is probably the quasi-power
  scan over the board twice a tick; not measured, and the wall load also runs fewer commands.

## Firing schedules
- `g1_fire_run` replays piston events (tick, cell, extend or retract) in a given order instead of
  drivers, from any start board, extended pistons and heads included. Each tick's events run
  before its landings.
- A retraction is short when its push is still moving, as `checkIfExtend` decides. `g1.fire` calls it
  from Python.
- It is how a built door's motion is checked against the model: the schedule is read off a server
  capture, and the replayed frames are compared with the capture's.

## How to rerun the wall runs
```
sh gpu/make_twin.sh
python -m scripts.remote_run gpu/gpurun --jobs 2 --memory 4g --gpus -- sh -c 'python3 g1_gpu.py verify 1e6 --profile wall && python3 g1_gpu.py bench 1e7 --profile wall'
python -m scripts.remote_run gpu/twin --jobs 12 --memory 2g -- sh run.sh sh -c './g1_twin_wall verify 1e6 12 twin_g1_wall.bin && ./g1_twin_wall bench 1e7 12'
cmp gpu/gpurun/g1_gpu_wall.bin gpu/twin/twin_g1_wall.bin
python gpu/g1_authority.py --oracle . --sat dsat6 --profile wall --seed 2 --count 10000
```

# Door screen: flush doors in one wall plane (2026-12-01)

**Code:** `door.h` holds the whole screen. The kernel (`door_gpu.py`, NVRTC) and the twins
(`door_twin.c` on pthreads, `doorlib.c` through `door.py`) all compile that same file.
`door_authority.py` checks the hits.

**What a candidate is.**
- **Layout:** a W x H doorway in a vertical wall plane with an M-cell margin, inside G1's obsidian ring.
- **Closed board:** the doorway is all stone. Every other region cell is air, stone, slime, honey, a piston or a sticky piston.
  - A piston may rest extended with its head, and then its driver is on.
  - So at rest a piston is extended exactly when it is driven.
- **Schedules:** an open schedule and a close schedule. Each entry toggles the driver behind a cell.
  - Each phase lasts 16 ticks, with toggles allowed in ticks 0–11.
  - The close schedule is either the open one mirrored (reversed, at mirrored ticks) or its own list.
- **Simulation:** one timeline of 32 ticks using G1's own steps, in `g1_run`'s order.

**What counts as a hit.**
- Nothing is flagged.
- After the open phase, nothing is moving and every doorway cell is air.
- After the close phase, every cell and driver equals the closed board.

**Scoring.**
- **Box:** the 2D bounding box of every non-air cell in every frame, plus the doorway. Depth is 2 (the plane plus the driver layer behind it), and wiring is not modelled.
- **Ties:** broken by piston count, then by open time plus close time.
- **Open time:** ticks from the first open toggle until the doorway stays air.
- **Close time:** ticks from the first close toggle until the whole board stays closed.
- **Frontier:** the set of hits that no other hit beats on box, pistons and ticks.

**Search.**
- **Chains:** one annealing chain per thread. Each chain is a pure function of (seed, id), with integer-only acceptance: a worse candidate is taken with chance 2^-(dE/4).
- **Energy:**
  - a miss scores 4096 + 32 per doorway cell left + 8 per cell not restored;
  - a hit scores 8 per box cell + 4 per piston + 2 per block + 1 per tick;
  - a flagged candidate is never taken.
- **Restarts:** a chain restarts after 1000 iterations without improvement while missing, or 8000 after a hit (searches here used 3000 for 3x3 and 4x4).
- **Seeding:** half of all restarts are seeded with an extended sticky piston two cells out from each doorway edge cell, aimed at it.
  - Top and bottom rows pull vertically.
  - Middle rows pull sideways, so side pullers never stack (stacked pullers would be flagged for quasi-connectivity).
- **Trim:** on the CPU, frontier hits are pared down greedily before the server check. Any block or toggle whose loss keeps the candidate a hit, ranked no worse, is dropped.

**Model gap closed on the way.** G1 ran its quasi-connectivity check only after each tick's commands. So a closed board with a driven piston directly above a piston escaped the flag when both drivers were cleared in tick 0, yet the server would keep the lower piston extended. The screen now checks the start board as well, and `door_fix` retracts such pistons.

## Proof chain (COMPUTED)
1. **Kernel equals twin.** 16,384 chains × 256 iterations (with a chain's state crossing kernel launches), at 2x2 and at 3x3. `door_gpu_<W>x<H>.bin` from the GPU and the laptop's `door_twin` output are byte-identical (`cmp`) for both sizes.
2. **Replay.** Each frontier hit is replayed through the twin (`door.score`, same metrics) and through `g1.fire`, as the firing schedule of the same commands. In the replay the doorway is air and nothing is moving at tick 16, and the board equals the closed board at tick 32. Every checked hit passed.
3. **Server.** `door_authority.py` places each hit as a harness case on a Docker satellite, twice: as a wall along x and as a wall along z.
   - The closed board and its redstone blocks are placed strict, then the toggles run as inputs.
   - Every cell of both layers is compared with the twin on all 33 frames.
   - Control set (`results/door_authority_control_2x2.json`): a hand-built 2x2 door and 8 seeded 2x2 hits. 18 of 18 cases identical.
   - The control set also shows that a powered closed state places stably.
   - 2x2 frontier after trim (`results/door_authority_frontier_2x2.json`): 4 of 4 cases identical.

## Screens (COMPUTED, M = 4, seed 0x5EED for annealing and 0x77 for random-only runs)
"Candidate" means one evaluation; annealing steps and restarts are included. A random-only run
restarts every iteration, so each candidate is an independent draw, half of them seeded.

| Doorway | Run | Candidates | GPU rate | Hit evaluations per 1e9 | Chains reaching a hit per 1e9 | Frontier (box, pistons, open+close ticks) |
|---|---|---|---|---|---|---|
| 2x2 | annealing, 168k chains, 150 s | 2.53e8 | 1.68e6/s | 1.65e8 | 2.25e5 | (12, 4, 4) |
| 2x2 | random only, 60 s | 5.92e6 | 9.9e4/s (host-bound) | 1.29e8 | — | (12, 4, 4) |
| 3x3 | annealing, 42k chains, 300 s | 1.22e9 | 4.06e6/s | 0 | 0 | none |
| 3x3 | random only, 60 s | 3.14e8 | 5.22e6/s | 0 | — | none |
| 4x4 | annealing, 42k chains, 300 s | 1.18e9 | 3.93e6/s | 0 | 0 | none |
| 4x4 | random only, 60 s | 3.19e8 | 5.32e6/s | 0 | — | none |

Notes on the table:
- **2x2 rate:** most 2x2 candidates hit, and a hit is evaluated a second time to track its box. The host also handles each frontier record. That is why the 2x2 rate is lower.
- **Random-only 2x2 run:** almost every draw hits and is copied back, so the run is bound by the host's Python record handling.
- **Longest kernel step:** 63–71 ms in the annealing runs, including the copy-back of records. A launch steps a slice of the chains, so the step stays under 100 ms. The random-only 2x2 step peaked at 278 ms, almost all of it the copy-back of 32k hit records.

**Best 2x2 door, server-confirmed.** Found by the GPU on its own, and identical to the hand-built control:
- 4 sticky pistons in a 2 x 6 box (12 cells; 24 with the driver layer).
- Open in 1 tick, close in 3 ticks.
- Closed state: the pistons are extended and driven. Turning their drivers off pulls the door blocks up and down out of the doorway.
```
 Pv+  Pv+      P = sticky piston, + extended and driven; v ^ facing down, up
 Hv   Hv       H = sticky head
[St ][St ]     doorway, stone
[St ][St ]
 H^   H^
 P^+  P^+
```
Before trim, the GPU frontier also held 24- and 63-cell variants: one pulled the top row sideways, the others carried idle blocks. Trim reduces them to the same design or one that ranks lower.

**3x3 and 4x4: no hit in about 1.2e9 annealed candidates each (COMPUTED).**
- On the twin, 3x3 chains get down to one doorway cell left: the center (COMPUTED, 2,048 chains × 5,000 iterations).
- In one plane the center stone has to travel two cells along a row or column whose edge stone has just been pulled into its path. That needs a multi-stage mechanism, such as a double extender, which single-cell mutations do not assemble (INFERRED).
- What might change this (INFERRED, untested):
  - door blocks of slime or honey;
  - a second plane;
  - seeds that place two-stage pullers;
  - phases longer than 16 ticks.

## How to rerun the door screen
```
sh gpu/make_twin.sh
python -m scripts.remote_run gpu/gpurun --jobs 2 --gpus -- sh -c 'python3 door_gpu.py verify 16384 --iters 256 --geo 2 2 4 && python3 door_gpu.py verify 16384 --iters 256 --geo 3 3 4'
cc -O3 -pthread -o gpu/build/door_twin gpu/door_twin.c && gpu/build/door_twin 16384 256 6 gpu/build/twin_2x2.bin 2 2 4
cmp gpu/gpurun/door_gpu_2x2.bin gpu/build/twin_2x2.bin
python -m scripts.remote_run gpu/gpurun --jobs 2 --gpus -- python3 door_gpu.py search --geo 3 3 4 --seconds 300 --chains 41984 --miss 3000
python gpu/door_authority.py gpu/gpurun/door_frontier_2x2_5eed.json --trim --oracle . --sat dsat4 --tag frontier_2x2
```

# Door screen: seeded compaction (2026-12-01)

**What changed.**
- **Phase length** is a parameter (`--phase P --settle S`): each phase lasts P ticks, and toggles or events fall in its first P - S. The default is 16 and 4, as before.
- **Firing candidates.** A candidate may hold piston events (global tick, cell, extend or retract) instead of driver toggles, run as `g1_fire_run` runs them (`g1_fire_one`, factored out of it). Its wiring is not modelled, so it has no drivers, and its closed board is compared cell for cell. Up to 160 events over both phases.
- **Seeds.** `door_gpu.py --from CAND.json --perturb K`: every restart starts from that candidate after K random moves; with K = 0 a chain's first evaluation is the seed itself. Its geo `[w, h, m, phase, cmdt]` replaces `--geo` and `--phase`.
- **Compaction moves** for a firing candidate, meant to make one block do several jobs: delete a block; delete a piston, its events moved to another piston or dropped; move a piston and its head one cell toward the doorway, its events following; swap stone, slime and honey (door blocks included, so one can carry its neighbours); merge two events of a kind into one tick; drop a firing (an event and its cell's next); shift an event by one or two ticks; swap two neighbouring events; put a block back; move one event to another piston.
- **Server check of a firing candidate.** `door.case` places its events as driver commands (extend sets the redstone block, retract clears it). `door.as_drivers` runs those commands on the twin and compares every frame with the firing run; `door_authority.py` places a candidate only on the planes (`--planes`, now also `flat`) where they agree with no flag. On a standing wall a driver quasi-powers the piston under the one it drives, so a mechanism with stacked pistons is placeable only flat. G1's flat and wall models are the same apart from that check (both were checked against the server on 10^4 cases each).
- `door_gpu.py search` reports the lowest energy a chain has reached at a launch's end (`best energy`), which shows progress while nothing hits.

## Proof chain (COMPUTED)
- **Kernel equals twin**, 16,384 chains × 256 iterations each, `cmp` byte-identical, GPU against the laptop's `door_twin`:

| Batch | sha256 (first 16) |
|---|---|
| 2x2, random, phase 16 | `4e87be96dbf96d92` |
| 2x2 firing seed `seeds/door_2x2.json`, perturb 3 | `17e3e44ca3964562` |
| 3x3, random, phase 24 (settle 4) | see below |

  The same check passed on a private 4x4 firing seed (phase 32, 138 events) at perturb 0 and 2.
- **The 2x2 seed** (`seeds/door_2x2.json`: the 2x2 door above as four pulls and four pushes) scores box 12, 4 pistons, 1 + 3 ticks, as the toggle version does. As driver commands it is placeable on all three planes, and on dsat6 the server agreed with the twin on every cell of both layers on every frame, flat and on both walls (`results/door_authority_firing_seed_2x2.json`, 3 of 3).

## How to rerun
```
sh gpu/make_twin.sh
python -m scripts.remote_run gpu/gpurun --gpus -- sh -c 'python3 door_gpu.py verify 16384 --iters 256 --from door_2x2.json --perturb 3 && python3 door_gpu.py verify 16384 --iters 256 --geo 3 3 4 --phase 24 --settle 4'
cc -O3 -pthread -o gpu/build/door_twin gpu/door_twin.c
python3 -c "import sys,json; sys.path.insert(0,'gpu'); import door; open('gpu/build/s22.bin','wb').write(bytes(door.from_json(json.load(open('gpu/seeds/door_2x2.json')))[1]))"
gpu/build/door_twin 16384 256 6 gpu/build/twin_2x2_seeded.bin 2 2 4 1000 8000 16 12 gpu/build/s22.bin 3
gpu/build/door_twin 16384 256 6 gpu/build/twin_3x3.bin 3 3 4 1000 8000 24 20
python gpu/door_authority.py FRONTIER.json --oracle . --sat dsat6 --planes flat wall_x wall_z --tag NAME
```
