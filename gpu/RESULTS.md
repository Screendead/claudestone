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

# G2, the wiring evaluator: results (2026-12-01)

**Code:** `g2.h` holds the whole model, the netlist compiler and the random layouts. `g2_gpu.py`
(NVRTC), `g2_twin.c` (zig cc on the desktop, cc on the laptop) and `g2lib.c` (the twin for Python,
`g2.py`) compile that text unchanged. `g2_authority.py` judges the twin against redsim (through
`redsim/src/bin/g2ref.rs`, a new runner that places a case strictly, runs its inputs and prints every
cell that changes) or against the server (the differential harness on one Docker satellite).

**Modelled:** dust (power to its fixed point, shapes, the cells it powers by its live connections),
repeaters (delay 1-4, the turn-on that always completes and reschedules its turn-off, locking by side
diodes), comparators (compare and subtract, the side read from diodes, redstone blocks and dust, the
stored output and the update of its front on every compare-mode tick), standing and wall torches,
stone, glass (a support that is not a conductor) and lamps (sinks and conductors, lit at once, off 4
ticks later), with strong and weak power through solid blocks. Pending ticks are kept as the server
keeps them: one per block, a second dropped, `willTickThisTick` for diodes and torches (not lamps),
priorities, and the scheduling order between phases.
- Each case is compiled into a netlist: one node per component and driver; each reader's inputs are
  lists of terms (node, and whether it reads a level or dust power); strong and weak power through
  blocks are expanded into terms at compile time. Who is told about a change is a static mask per
  node (two steps for dust and torches, the front cell and its neighbours for a diode, the six
  neighbours for a driver).
- A tick runs its due ticks by priority and then by the phase that scheduled them (an input, or a
  group of ticks): ticks scheduled earlier run first. Each group runs as a set.

**Why a group may run as a set, and what is flagged.** Every input is a maximum, over sources, of a
non-decreasing function of the source's level (dust is the best source level less its distance).
- Let pre be the state before the group, lo pre with its falling sources applied, and post all of it
  applied. For any reader, the falling sources never matter when lo = pre, and the rising ones never
  when post = lo. So the inputs a member reads, over every subset of the others that could run
  first, lie between pre with the others' falling sources applied and pre with their rising ones.
  - `member`: some pair of inputs in that range makes the member decide differently.
- One change is one update cascade, in which every level moves one way only, and every reader whose
  input moved is told after its last move (checked: `unnotified`, never raised). A told reader
  schedules a tick exactly when its final inputs disagree with its state.
  - `mixed`: a reader is raised by one member and lowered by another in one group.
  - `two_inputs`: both inputs of a diode (rear and side) move in one group.
  - `stale`: a reader that disagrees with its inputs and has no tick queued is told while its input
    moves (never raised: cases start in a rest state).
- `lamp_race`: a lamp has no `willTickThisTick` guard. Lit with no power, it schedules a second tick
  4 later if it is told while still unpowered, by another member before its own tick runs or by a
  rising cascade before the power reaches it. Whether that happens is the order's. The model keeps
  the possible second tick and raises the flag only if it would matter: the lamp tries to schedule
  in those 4 ticks, or is lit and unpowered when the second tick would run.
- `burnout`: a torch turned off for the eighth time in 60 ticks.
- `overflow`, `no_rest`: limits, and a layout with no rest state found (drawn again up to 4 times).
- Out of the generator, so never judged: observers, pistons and anything that moves,
  quasi-connectivity, containers and analog sources, and drivers beside dust (a redstone block next to
  a wire changes the wire's shape).

**Load:** an 8 x 4 x 8 box (x, y, z):
- A floor, with a middle layer of parts and blocks on it, parts on the middle blocks, and the odd
  block and part above those.
- Diodes mostly face to read from something and feed something.
- Wall torches; motifs the plain draw rarely makes (a repeater locked from its side, a torch on a
  block a repeater powers, a comparator with dust at its side); 8 to 32 components.
- One to three drivers, each an air cell behind a diode (or beside a comparator) with no wire beside
  it, set to a redstone block and back by the case's inputs.
- 60 ticks. Each tick until the last 12, with chance 80/256, an idle driver goes on for 1 to 10 ticks.
- The case is placed strictly in a rest state the header computes (each component as its inputs ask,
  one at a time, until none changes).
- Everything is drawn by splitmix64 from (seed, id) inside the header.
- Per case (server run below, unflagged): 32.6 nodes, 16.7 commands. 80% switch a repeater, 49% light or
  darken a lamp, 37% change a comparator, 34% move dust, 16% switch a torch, 11% lock a repeater, 13%
  reach a level strictly between 0 and 15, and 13% run a group of two or more ticks as a set.

Every figure below is for the header as merged, unless a line says otherwise.

## Kernel against twin (pass)
- 10^6 cases, the 48-byte result of each (trace hash, flags and flag tick, commands, and how much
  changed): GPU `g2_gpu.bin` and the laptop twin on 6 threads are the same bytes (`cmp`; sha256
  `5c6de49de26eb331...`). Order-free checksum `2425a664de89b923` on both.
- On 10^7 cases the GPU and the laptop twin give the same checksum, `c0040f434a80bd9c`.
- The desktop twin, the third witness: its 10^6 results (2 threads, in a GPU container) are the GPU's
  bytes (`cmp`), on the header after the speed work (see Speed).
- The trace hash takes every change of a node's state with its tick, so equal hashes mean equal runs.

## Twin against redsim (pass)
- 10,200 cases (seed 7, ids 0..10199), each run in redsim at its harness origin, at two far origins, and
  mirrored in x at all three: 61,200 runs. Every cell of the box on every tick against the twin.
  - Result file: `results/g2_redsim_7_0_10200.json`. It was run on the header three commits before
    the merged one. Those commits change no result: the 10,200 cases give the same commands, frames
    and flags on both headers, and the 10^6 results are the same bytes.
  - **10,123 unflagged, 0 differ; the 77 flagged agree up to their flag's tick.**
  - Every placement is a rest state: after every block is cloned onto itself (a comparator holding an
    output is sent a neighbour update instead), nothing is pending and no cell changed, in all 61,200.
- The dust's hash order depends on position, so an order dependence the flags miss shows up as runs
  of one case that differ from each other. One did, while the flags were being built: a lamp told
  while unpowered (the lamp rule above). Its frames differed at 4 of 6 runs. It is now flagged, and
  10,000 further cases (seed 9, the same six runs each) gave 9,916 unflagged, 0 differ, all at rest, on the merged header: `results/g2_redsim_9_0_10000.json`.
- **The order handling is needed.** On 3,000 cases at three origins (seed 8):
  - Without the phase order, so every due tick of one priority is one group: 94 flagged, 0 differ.
  - Without the phase order and without the `member`, `mixed` and `two_inputs` flags: 4 unflagged
    cases differ from redsim.
- **The judge is live, and the priorities matter.** On 10,000 cases (seed 11, one origin), each
  mutated twin differs from redsim:
  - torches that wait 4 ticks instead of 2: 1,610 cases;
  - every comparator at Normal priority: 7 cases;
  - every repeater at High priority: 60 cases.
  So both keys of the order (priority, then phase) are needed, though a comparator's priority is
  rarely tested by this load.

## Twin against the server (pass)
- 10,000 cases (seed 7, ids 0..9999, the cases of the redsim run), run as differential-harness cases on
  dsat6, 250 to a world. Every cell of the box was compared on every tick, comparators' outputs
  included. Result file: `results/g2_server_7_0_10000.json`.
- **10,000 judged, none skipped or escaped. 0 differ.** 607,953 frames compared, 1,495 s.
- 9,923 unflagged (99.2%). The 77 flagged cases were compared up to their flag's tick and agreed too.
- It ran on the same header as the redsim run of seed 7, and the same cases, so it holds for the
  merged header as above.
- Before it, on an earlier header (before the lamp rule):
  - a 200-case pilot (seed 5) gave 0 differ;
  - with torches waiting 4 ticks instead of 2, the same 200 cases differed in 24, so the server's
    comparison is live too.

## Flag rate
- 0.77% of cases (GPU, 10^7: 0.0077). In the server run's 10,000 cases:
  - `lamp_race` 67
  - `member` 6
  - `two_inputs` 4
  - `mixed`, `stale`, `unnotified`, `burnout`, `overflow`, `no_rest` 0
- Without the phase order, `member` alone flags about 3% of cases.

## Speed (pass, against a bound: 5.5x)
The gate's bound, as in G1: 12 x the desktop twin's 1-thread rate. **It is a bound, not a 12-thread
run.** The desktop's 12 search CPUs were held by the search-size jobs for the whole session, so the
twin ran on one thread inside the GPU run's own container (`remote_run --gpus --jobs 2`), next to those
jobs on a 14-CPU VM. Every rate below is from such a container, the GPU and the twin side by side.

| Header | GPU, 10^7 cases | Twin, 1 thread, 3 x 10^5 | Bound (12 x twin) | GPU / bound |
|---|---|---|---|---|
| As merged (#114) | 5.006e5 | 1.534e4 | 1.84e5 | 2.7x |
| One call site, masks, wire distances | 1.082e6 | 1.674e4 | 2.01e5 | 5.4x |
| One loop over the run (now) | 1.123e6; 1.161e6 with launches of 2^16 ids (now the default; the longest launch was 64 ms in this run, up to 130 ms in later ones) | 1.748e4 | 2.10e5 | **5.5x** |

- **Same results throughout.** After every step the laptop twin's 10^6 results are the same bytes as
  the merged header's (`cmp`), and the frames and commands g2lib gives for 20,000 cases (seed 7) hash
  the same, so the redsim and server runs above hold for this header unchanged. In the container,
  the GPU's 10^6 results and the desktop twin's (2 threads) are the same bytes (`cmp`), the third
  witness; checksum `2425a664de89b923` as before.
- **What limited it: divergence, not memory.** Probes on the merged-plus-one-step header:
  - each warp running one case on all 32 threads (`--same`): 5.76e6/s, 5.3x the real rate;
  - state cut from 48 to 36 nodes (`-D G2_MAXN=36`; same bytes, as no case has more than 35):
    unchanged, 1.07e6;
  - building cases only (`--ticks 0`): 5.48e6/s, so the 60 ticks are still about 80% of the time.
- **The steps** (`g2.h`, each the same bytes):
  - one call of `g2_class` per pass of the tick loop, the member re-evaluation out of line;
  - pending ticks and possible extra lamp ticks kept as masks, and bit walks over members and told
    readers instead of scans of every node;
  - dust power from wire distances computed with the netlist (the least fixed point is the best
    block signal less the distance, exactly), instead of sweeps to the fixed point;
  - one loop over the whole run, a group a pass, so a warp's cases wait for each other only at the
    end of a case, not at each tick (+4%).
  - Tried and dropped: every group through the general path, so the no-level-change branch goes
    (1.085e6, slower).
- What is left is the same divergence: 32 different cases take different branches and loop counts
  in every group. The `--same` rate is the ceiling for one thread a case.

## How to rerun G2
```
sh gpu/g2_make.sh
python -m scripts.remote_run gpu/g2run --gpus --jobs 2 --memory 4g -- sh -c 'python3 g2_gpu.py verify 1e6 && python3 g2_gpu.py bench 1e7'
python -m scripts.remote_run gpu/g2twin --jobs 12 --memory 4g -- sh run.sh sh -c './g2_twin verify 1e6 12 twin_g2.bin && ./g2_twin bench 1e7 12 && ./g2_twin bench 1e6 1'
cmp gpu/g2run/g2_gpu.bin gpu/g2twin/twin_g2.bin
# the speed table: 1-thread twin, GPU against twin (cmp) and GPU option sets, in one GPU container;
# put another header in gpu/g2bench/base/ (with g2_twin.c) to time it there too
python -m scripts.remote_run gpu/g2bench --gpus --jobs 2 --memory 4g -- sh run.sh sh g2_diag.sh "" "--same" "--ticks 0"
(cd redsim && cargo build --release --bin g2ref)
python gpu/g2_authority.py redsim --seed 7 --count 10200 --origins 3 --mirror
python gpu/g2_authority.py server --sat dsat6 --seed 7 --count 10000
```

## Next, by what the data says
- **Comparator priority** and **lamps**: done, in "G2 widened" below.
- **Observers:** done, in "G2 with observers" below. Left: vertical facings, and a load that can
  tell where an observer's tick falls among a phase's others (the server's order follows the kind of
  block that changed, but no case here showed it).
- **Drivers beside dust:** a driver changes a wire's shape, which the netlist fixes at compile time.
  Two shapes per wire (driver on, driver off) would admit it.
- **Pistons:** they hand off to G1. The netlist's notify masks give the update that `checkIfExtend`
  needs, but block events and moving blocks change the netlist itself.
- **Speed:** the 12-thread twin, once the search CPUs are free, for a measured ratio. Beyond that,
  divergence: the `--same` probe puts the ceiling at about 5x the present rate.

# G2 widened: lamps told early, comparator priority (2026-12-01)

**What changed** (`g2.h`; results differ from the header above, so the chain below is new):
- **Lamps.** A lamp lit and unpowered may queue a second tick if it is told before its power arrives.
  - The header above raised `lamp_race` whenever that was possible.
  - Every change tells its readers after it is made. So a change that itself powers the lamp (one of
    the lamp's inputs, giving it power once made) can never tell it early.
  - Only a telling change that does not power the lamp leaves the order open (`g2_early`).
- **Both worlds, where the order is open.** A lamp holds no signal and updates no neighbour, so the
  world with the extra tick differs from the one without only in that lamp.
  - The lamp is followed in both: a shadow node, a copy of the lamp with the tick queued.
  - A frame where the two show the lamp differently is flagged; the shadow is dropped once they agree.
  - On 200,000 cases this frees only 5 of 1,322 `lamp_race` cases: where the order is open, the two
    worlds almost always show a different lamp in a later frame.
- **Due ticks keep their phase.** A tick taken off the pending list for this tick is grouped by the
  phase that queued it, even if the block queues a new tick before it runs (a lamp told while its
  own tick is due).
  - This changes the trace hash of 766 unflagged cases in 10^6 (seed `0x5EED`), and no frame: redsim
    agrees with both orders on the 327 such cases in 400,000 (seed 7, three origins, mirrored).
- **Generator:** a fourth motif, a comparator feeding a repeater (into its rear, or its side, which
  locks it), so the comparator's tick lands among the repeater's ticks.

**Flag rate: 0.77% -> 0.21%** (GPU, 10^7 cases). Per 10^6 cases:
| Flag | Merged header | Widened |
|---|---|---|
| `lamp_race` | 6,442 | 949 |
| `two_inputs` | 780 | 788 |
| `member` | 384 | 348 |
| `mixed`, `burnout`, `no_rest` | 26 | 19 |

## Proof chain (pass)
- **Kernel against twin.** 10^6 cases: the GPU's `g2_gpu.bin` and the desktop twin's (2 threads, in
  the same container) are the same bytes (`cmp`). Checksum `955dd302b5287fec`, the laptop twin's
  too.
- **Twin against redsim.** 10,000 cases (seed 13, ids 0..9999), each at three origins and mirrored
  (60,000 runs): **9,977 unflagged, 0 differ, every placement at rest.** Result file:
  `results/g2_redsim_13_0_10000.json`.
- **The cases the lamp rule frees.** Of seed 7's first 400,000 cases, the merged header flags 2,127
  that the widened one does not (`results/g2_lamp_freed_7.txt`). Each was run in redsim at five
  origins, mirrored at each (21,270 runs): **0 differ** (`results/g2_redsim_7_ids_g2_lamp_freed_7.json`).
- **Twin against the server.** The same 10,000 cases as differential-harness cases on dsat6, 250 to a
  world, every cell of the box on every tick: **10,000 judged, none skipped, 9,977 unflagged, 0
  differ.** 609,087 frames, 1,533 s. Result file: `results/g2_server_13_0_10000.json`.
- **Mutations are caught** (redsim, one origin unless noted):
  - **The lamp rule.** Never seeing an early tell, so never splitting: 53 of the 385 cases that
    still carry `lamp_race` alone (seed 7, five origins, mirrored) differ.
  - **Comparator priority.** Every comparator at Normal priority: 21 of 10,000 cases differ (seed 11).
    The merged header's load showed 7; the motif triples it.

## Speed
In one `--gpus` container: GPU 1.162e6 cases/s, twin 1 thread 1.71e4 to 1.75e4, so **5.6x** the
12 x 1-thread bound. The merged speed header gave 1.151e6 in the same container.

## How to rerun
```
(cd redsim && cargo build --release --bin g2ref)
python gpu/g2_authority.py redsim --seed 13 --count 10000 --origins 3 --mirror
python gpu/g2_authority.py redsim --seed 7 --ids gpu/results/g2_lamp_freed_7.txt --origins 5 --mirror
python gpu/g2_authority.py server --sat dsat6 --seed 13 --count 10000
sh gpu/g2_make.sh
python -m scripts.remote_run gpu/g2bench --gpus --jobs 2 --memory 4g -- sh run.sh sh g2_diag.sh ""
```

# G2 with observers (2026-12-01)

**What changed** (`g2.h`; new results, so a new chain):
- **The observer** (horizontal facings), as redsim's `observer.rs`:
  - It faces a cell as a diode does: it watches the cell on side F and strongly powers the cell
    opposite.
  - Any change of state of the watched cell (dust power, a diode's powered or locked, a torch or
    lamp, a driver, another observer; not a comparator's output alone) is a shape update. If the
    observer is off with nothing queued, it queues a tick 2 later (Normal priority).
  - That tick turns it on and queues the turn-off 2 later; each turn updates its front, as a
    diode's does.
  - Wire connects to its back only. A comparator reads it from the side; a repeater does not.
- **Shape updates in the masks.** A group collects the nodes whose state changed (lamps lit by its
  updates and lock changes included). Each observer facing one of them is told after the group.
  - An observer that turns off in the same group heard the change before or after, as the order has
    it: flagged `observer`.
  - A lamp an observer faces is not split into two worlds (the observer would see them differ): its
    early tell stays `lamp_race`.
  - A wire an observer faces that ends a group where it began, but moves under the group's falling
    sources alone or its rising ones alone, may have dipped and recovered as the order has it:
    flagged `observer` (`g2_dip`; no case of this load).
- **One place in a phase is known.** An observer queues its turn-off before it updates its front
  (`observer.rs`). So when it is alone in its group, the turn-off runs before the ticks its readers
  queue in that phase: a slot ahead of the phase's set.
  - Without it, `member` flags about 0.5% of cases: an observer's turn-off and the torch it powers
    land in one group.
  - Tried and dropped: an observer facing the one member of a group placed before or after that
    phase's other ticks, by the member's kind. It saved 307 flags in 10^6, but swapping its two
    answers changed no frame in 5,000 cases. The judge cannot check it, so those groups stay a set.
- **Generator:** a fifth motif, an observer facing a repeater, with a repeater, lamp or wire at its
  back.
- **redsim's rest check** (`g2ref --rest`) leaves observers' ticks out. Its update pass clones each
  block onto itself, via a barrier, which sends shape updates; a strict placement (the harness's)
  sends none. An observer has no input to disagree with. Every other block is checked as before.

**Flag rate: 0.23%** (10^6, seed `0x5EED`: `member` 573, `two_inputs` 674, `lamp_race` 962,
`mixed` 51, `observer` 3, `burnout` 7, `no_rest` 1). An observer changes in 9% of unflagged cases.

## Proof chain (pass)
- **Kernel against twin.** 10^6 cases: the GPU's results and the desktop twin's (2 threads, same
  container) are the same bytes (`cmp`); checksum `2f7847c4a994bddb`, the laptop twin's too.
- **Twin against redsim.** 10,000 cases (seed 13), three origins, mirrored (60,000 runs): **9,979
  unflagged, 0 differ, every placement at rest**; 924 of the unflagged cases change an observer.
  Result file: `results/g2obs_redsim_13_0_10000.json`.
- **Twin against the server.** The same 10,000 cases on dsat6: **10,000 judged, none skipped, 9,979
  unflagged, 0 differ**; 609,110 frames, 1,944 s. Result file: `results/g2obs_server_13_0_10000.json`.
- The last edit (`g2_dip`) came after these runs. It flags no case of this load: the twin's 10^6
  results are the same bytes before and after it, and seed 13's frames, commands and stats for ids
  0..9999 hash the same, so both runs hold for the header as merged.
- **Mutations are caught** (redsim, seed 13, one origin, 5,000 cases):
  - the turn-off queued 4 ticks after the turn-on instead of 2: 458 differ;
  - the pulse starting 4 ticks after the shape update instead of 2: 458 differ;
  - the turn-off placed after the phase's other ticks instead of before: 23 differ.

## Speed
In one `--gpus` container: GPU 1.111e6 cases/s, twin 1 thread 1.47e4 and 1.79e4 (two runs), so
**5.2x** the 12 x 1-thread bound at the faster twin. The widened header gave 1.162e6 in the same
container. One launch of the 10^6 verify took 3.5 s; the 10^7 bench's longest was 69 ms.

## How to rerun
```
(cd redsim && cargo build --release --bin g2ref)
python gpu/g2_authority.py redsim --seed 13 --count 10000 --origins 3 --mirror
python gpu/g2_authority.py server --sat dsat6 --seed 13 --count 10000
```
(The result files are named `g2_*`; this section's were renamed `g2obs_*`, as the widened header's
chain used the same seed.)

# Door screen: seeded compaction (2026-12-01)

**What changed.**
- **Phase length** is a parameter (`--phase P --settle S`): each phase lasts P ticks, and toggles or events fall in its first P - S. The default is 16 and 4, as before.
- **Firing candidates.** A candidate may hold piston events (global tick, cell, extend or retract) instead of driver toggles, run as `g1_fire_run` runs them (`g1_fire_one`, factored out of it). Its wiring is not modelled, so it has no drivers, and its closed board is compared cell for cell. Up to 160 events over both phases.
- **Seeds.** `door_gpu.py --from CAND.json --perturb K`: every restart starts from that candidate after K random moves; with K = 0 a chain's first evaluation is the seed itself. Its geo `[w, h, m, phase, cmdt]` replaces `--geo` and `--phase`.
- **Compaction moves** for a firing candidate, meant to make one block do several jobs: delete a block; delete a piston, its events moved to another piston or dropped; move a piston and its head one cell toward the doorway, its events following; swap stone, slime and honey (door blocks included, so one can carry its neighbours); merge two events of a kind into one tick; drop a firing (an event and its cell's next); shift an event by one or two ticks; swap two neighbouring events; put a block back; move one event to another piston.
- **Server check of a firing candidate.** `door.case` places its events as driver commands (extend sets the redstone block, retract clears it). `door.as_drivers` runs those commands on the twin and compares every frame with the firing run; `door_authority.py` places a candidate only on the planes (`--planes`, now also `flat`) where they agree with no flag. On a standing wall a driver quasi-powers the piston under the one it drives, so a mechanism with stacked pistons is placeable only flat. G1's flat and wall models are the same apart from that check (both were checked against the server on 10^4 cases each).
- `door_gpu.py search` reports the lowest energy a chain has reached at a launch's end (`best energy`), which shows progress while nothing hits.

- **Drive mode** (`--drive`, geo's sixth number). A firing search can be scored on events that no fixed wiring could give: an event at a cell fires whatever piston stands there, and a piston pushed into a cell whose driver is still on is not fired. A first seeded 4x4 search did this. Its frontier points flagged as driver commands, so none could be placed. With `--drive`, a firing candidate is scored as the driver commands a flat harness case places (`door_eval`'s how 3). The search still mutates events, but every hit can be checked on the server.

## Proof chain (COMPUTED)
- **Kernel equals twin**, 16,384 chains × 256 iterations each, `cmp` byte-identical, GPU against the laptop's `door_twin`:

| Batch | sha256 (first 16) |
|---|---|
| 2x2, random, phase 16 | `4e87be96dbf96d92` |
| 2x2 firing seed `seeds/door_2x2.json`, perturb 3 | `17e3e44ca3964562` |
| 3x3, random, phase 24 (settle 4) | `460c7adce39a4cda` |
| 2x2 firing seed, perturb 3, `--drive` | `3b4bb85d4f5b8a02` |

  The same check passed on a 4x4 firing seed kept out of the repo (phase 32, 138 events) at perturb 0 and 2, and at perturb 2 with `--drive`; at perturb 0 all 16,384 chains hit on their first evaluation, so the seed reproduces.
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

# Door screen widened: door-block material, two-stage pullers, long phases (2026-12-04)

**Question.** The screen found no 3x3 or 4x4 door in about 1.2e9 candidates each. The section above named
four untested things that might change that (INFERRED). Three of them are now options of the screen,
and the 3090 ran each on its own at 3x3.

**Options** (`door.h`'s `door_geo` gains `mat` and `deep`; `door_gpu.py --mat K --deep 1 --phase P`):
- **Door blocks** (`--mat`): 0 stone (as before), 1 slime, 2 honey, 3 one of the three per candidate, 4 one per
  cell. Modes 3 and 4 add a move that redraws the doorway's material (one move in 16). Nothing else in the
  model changed: G1 already moved slime and honey, and `door_fix` already kept them in a doorway.
- **Two-stage pullers** (`--deep 1`): in a seeded restart, each doorway edge cell that is not a corner gets a
  line of two sticky pistons straight out from it, both extended and driven: I two cells out, O four out.
  I off pulls the edge block out one cell. O off then pulls I back one cell, and I on, I off fetches the block
  one cell further. One side line gets that whole sequence, 3 ticks apart: a command in the tick a move
  lands runs before the landing, so 2 apart flags. Only a side line can run it. On a line above or below the
  doorway, once O has pulled I against itself, the upper piston's driver quasi-powers the lower one, so no
  close can restore it (G1 flags it; checked on the twin). Corners keep the old single pullers.
- **Long phases** (`--phase 24` or `32`): already an option. `--settle` now defaults to a quarter of the
  phase, so toggles fall in ticks 0-11, 0-17 or 0-23.
- **Defaults draw nothing new.** The twin's output at 2x2 and 3x3 (16,384 chains × 256) and at the 2x2
  firing seed is `cmp`-identical before and after the change. The default 2x2 batch still hashes
  `4e87be96dbf96d92`, as in the table above.
- **Seeds:** among fresh 3x3 candidates, two-stage seeds are flagged as often as the old seeds (0.56 against 0.57).

## Proof chain (COMPUTED)
- **Kernel equals twin.** 16,384 chains × 256 iterations each, `cmp` byte-identical between the 3090 and the
  laptop's `door_twin`. 8 of 8:

| Batch | 2x2 sha256 (first 16) | 3x3 sha256 (first 16) |
|---|---|---|
| phase 32, `--mat 3 --deep 1` | `beb0093eb1ed4ba0` | `c7da6ba833442a40` |
| phase 24, `--mat 4 --deep 1` | `7d621e9385164f5f` | `19decd7d735d31fe` |
| phase 16, `--mat 1` | `8c5e3f63fa4512c4` | `acba6f0714ee4b95` |
| phase 16, `--mat 2 --deep 1` | `61e76304d3f0bc63` | `31ed5ddb4d1975e0` |

- **Replay and server.** Every frontier hit below was trimmed on the twin, then replayed through the twin and
  `g1.fire`, then run by `door_authority.py` on dsat6 as walls along x and z. Every cell of both layers was
  compared on every frame. **32 of 32 entries replayed and matched the server on both walls**
  (`results/door_authority_frontier_3x3.json`, 64 cases), and so did the hand-built control
  (`results/door_authority_control_3x3.json`).

## A hand-built control: the stone 3x3 exists in one plane (COMPUTED)
A stone 3x3 one-plane door, built on the twin before any search (`seeds/door_3x3_hand.json`):
- **Size and timing:** box 8 x 7 = 56, 10 sticky pistons. At phase 32 it opens in 22 ticks and closes in 16.
- **Server:** it matched on both walls.
- **Open:** the top and bottom rows are pulled out vertically and the right-middle sideways. On the left, a
  two-stage line pulls the left-middle block out one cell. A sticky piston above parks that block in the row
  above. The line then pushes its inner piston forward and fetches the centre twice: centre to the
  left-middle cell, then out.
- **Close:** the line pushes the centre back in and spits it with a 1-tick pulse (G1's short retraction), the
  parked block comes down, and the inner piston pushes it home.
```
 ..   ..   ..   Pv+  Pv+  Pv+  ..   ..
 ..   ..   Pv+  Hv   Hv   Hv   ..   ..
 ..   ..   Hv  [St ][St ][St ] ..   ..
 P>   P>+  H>  [St ][St ][St ] H<   P<+
 ..   ..   ..  [St ][St ][St ] ..   ..
 ..   ..   ..   H^   H^   H^   ..   ..
 ..   ..   ..   P^+  P^+  P^+  ..   ..
```
- **Phase:** it needs eight steps 3 ticks apart on one line, so it does not fit a 16- or 24-tick phase.
- **Search seeded from it:** a 300 s search (`--from door_3x3_hand.json --perturb 4`) improved it to 16 + 18
  ticks, still box 56 with 10 pistons. No search found it, or any stone 3x3, unaided.

## Screens at 3x3 (COMPUTED, M = 4, 41,984 chains, `--miss 3000`, seed 0x5EED, 300 s each)
| Options | Candidates | GPU rate | Chains reaching a hit per 1e9 | Frontier before trim (box, pistons, open+close ticks) |
|---|---|---|---|---|
| `--deep 1` | 3.77e8 | 1.26e6/s | 0 | none |
| `--phase 32` | 1.96e8 | 6.5e5/s | 0 | none |
| `--phase 32 --deep 1` | 1.92e8 | 6.4e5/s | 0 | none |
| `--mat 1` (slime) | 3.36e8 | 1.12e6/s | 48 | (88, 6, 18), (99, 13, 17), (100, 10, 16) |
| `--mat 2` (honey) | 3.32e8 | 1.11e6/s | 57 | 8 points from (48, 5, 22) to (100, 6, 16) |
| `--mat 3` (one per candidate) | 3.38e8 | 1.13e6/s | 30 | (100, 9, 22) … (121, 10, 16) |
| `--mat 4` (one per cell) | 3.37e8 | 1.12e6/s | 1,702 | (32, 3, 10) |
| `--phase 24 --mat 4 --deep 1` | 2.02e8 | 6.7e5/s | 17,340 | 6 points from (27, 3, 28) to (110, 5, 16) |
| `--phase 32 --mat 4 --deep 1` | 1.58e8 | 5.3e5/s | 19,130 | 9 points from (36, 3, 24) to (90, 5, 10) |
| `--from door_3x3_hand.json --perturb 4` (phase 32) | 1.66e8 | 5.5e5/s | 87,780 | (56, 10, 34) |

- **What changes it:** sticky door blocks. Every unaided hit has slime or honey in its doorway. Two-stage
  seeds and long phases alone gave nothing for stone (INFERRED from 0 hits in 7.6e8 candidates; the hand door
  shows the stone space is not empty).
- **The best door,** after trim: box 3 x 8 = 24, 3 sticky pistons, open in 4 ticks, close in 6. It appeared at
  phases 16, 24 and 32. In the doorway, the top row is slime and the two rows below are honey with one stone.
  Slime and honey do not stick to each other, so one piston above lifts the slime row and two pistons below,
  fired 1 tick apart, drop the rest. The stone rides with the honey.
```
 ..   Pv+  ..
 ..   Hv   ..
[Sl ][Sl ][Sl ]
[St ][Ho ][Ho ]
[Ho ][Ho ][Ho ]
 ..   ..   H^
 H^   ..   P^+
 P^+  ..   ..
```
  As `library/door/door_3x3_plane_screen`: its three drivers are named inputs stepped through the screen's
  schedule (`gpu/door_spec.py`), and `scripts.try` passes two cycles on a satellite (size 3x8x1, volume 24).
  The wiring is not designed.
- **Not a record category:** slime and honey door blocks are not the plain categories' default door blocks
  (`docs/rules/`), so this door counts for knowledge, not for a record. A stone door under box 48 is what
  would be worth wiring.
- **Rates:** about 1.1-1.3e6/s at phase 16, against 4.06e6/s in the first screen's table. This change is not
  the cause: 60 s of the default 3x3 search (41,984 chains, `--miss 3000`) on the 3090 gives 1.255e6/s with
  `door.h` as it was before this change and 1.301e6/s with it.
  - **Where it came in (COMPUTED):** the code from before firing candidates (commit 465f4a2) gives 4.113e6/s on
    the same run, so the drop came with commit 7ad9fed (phase length, firing candidates, seeds).
  - **Not the candidate's size (COMPUTED):** 7ad9fed grew `door_cand` from 324 to 808 bytes with event
    arrays. A build with them cut to 4 events (340 bytes; kernel equals twin, and every chain's state matches
    the full build) still gave only 1.348e6/s, so it was not kept.
  - **Not the phase's being a runtime value (COMPUTED):** 465f4a2 had the phase as a compile-time constant;
    the current code with it fixed at 16 gave 1.239e6/s.
  - Phases of 24 and 32 ticks cost a further 1.7-2.1x, since each candidate runs 48 or 64 ticks.

## Rate drop found and fixed (2026-12-04)
- **Cause (COMPUTED):** since 7ad9fed, `door_eval` reads three switches at run time: whether the candidate fires
  events, whether its pistons start driven, and whether the plane stands. A toggle candidate on a standing
  plane, which is every candidate of a search but a firing one, has them fixed (no, yes, yes). Making them
  constants gives the old rate back; nothing else had to change. Measured by 15 s screens of the default 3x3
  search on the 3090, each change on its own:

| Build | Rate |
|---|---|
| 465f4a2 | 4.18-4.20e6/s |
| before the fix | 1.30-1.46e6/s |
| the event arrays added to 465f4a2 (808-byte candidate) | 3.97e6/s |
| `g1_event`, `g1_command`, `door_mutate`, `door_eval` kept out of line, alone or together | 1.32-1.50e6/s |
| one call site each for `g1_event` and `g1_command` | 1.39e6/s |
| no firing mutation, no firing path in `door_eval`, no seeded restarts | 1.34e6/s |
| the line above, with the three switches as constants | 4.01e6/s |

  - Register spills do not explain it. ptxas reports 952 bytes of spill stores at 465f4a2 and 4,880 before the
    fix. A build with the switches constant still spills 4,820 bytes and runs at 3.98e6/s.
  - The twin on the laptop's CPU runs the 3x3 search at the same rate before and after (3.8e5 against 3.9e5
    per second on 8 threads), so this is the GPU's code, not the work.
- **Fix:** `door_eval` runs its body (`door_run`, always inlined) with the three switches as constants for that
  case, and computes them as before for everything else (firing candidates, drive mode, flat planes).
- **Rate after (COMPUTED):** 60 s of the default 3x3 search (41,984 chains, `--miss 3000`, seed 0x5EED) on the
  3090, the same run before and after: 1.300e6/s before, 3.946e6/s after (3.0x). The resident search's first
  phase-24 chunk after the fix ran at 2.9e6/s; phase-24 chunks ran at 0.67-0.88e6/s before.
- **Results unchanged (COMPUTED):** the 12 kernel-twin batches of the two tables above (2x2 random, 2x2 firing
  seed with and without `--drive`, 3x3 phase 24, and the eight option batches) give the same sha256 as listed
  there, on the 3090 and on the laptop's twin. GPU and twin files are `cmp`-identical, 12 of 12.

## The resident search (from 2026-12-04, running until stopped)
- **What it is:** `door_resident`, started with `scripts.jobs` (`gpu/door_resident.py` picks each chunk;
  `gpu/door_resident.sh` runs it). A chain of 600 s chunks, each one `remote_run`, so the GPU lock is free
  between chunks. A chunk that ends well exits 255, which `remote_keep` takes as "start again"; a failure ends
  the job.
- **What it rotates through:** ten entries, eight with stone doorways, since only stone fits the rules'
  default door blocks:
  - 3x3 at phases 32 and 24 with two-stage seeds;
  - 3x3 at M = 3, phase 32, with two-stage seeds;
  - 3x3 at phases 32 and 24 with plain seeds;
  - three chunks started from the best stone hit so far, after 4, 8 and 16 random moves.
  - The other two entries are 4x4 with one material per cell, at phase 16 and at phase 24 with two-stage seeds.
- **Seeds and output:** chunk k uses seed 0x5EED + k, and each chunk writes its own frontier file into
  `gpu/gpurun/`. k is kept in `gpu/gpurun/resident_next`, so a restarted job continues the rotation with new
  seeds.
- **Stone hits go to the server:** before each chunk, every stone hit in the folder's frontier files not yet
  queued is appended to `gpu/gpurun/stone_queue.json`. `python gpu/door_resident.py check gpu/gpurun --sat dsatN`
  runs `door_authority.py --trim` on the hits not yet checked, starting the dsat if it is down and stopping it
  after, and records each verdict in `gpu/gpurun/stone_checked.json`. The first two checks covered all four
  stone hits found so far, each the hand-built door rescheduled (box 56, 10 pistons, 16 + 18 or 15 + 17
  ticks). All four matched the server on both walls
  (`results/door_authority_resident_stone_20261204_*.json`).
- **Restarted on the fixed kernel (2026-12-04)** at chunk 9.
- **Stop:** `python -m scripts.jobs stop door_resident`. Log: `server/jobs/door_resident/log`.
- **First chunks (COMPUTED):**

| Chunk | Candidates | Chains reaching a hit per 1e9 | Frontier before trim |
|---|---|---|---|
| 3x3 stone, phase 32, `--deep 1` | 3.84e8 | 0 | none |
| 3x3 stone from the best stone hit, perturb 4 | 3.21e8 | 42,760 | (56, 10, 32) |
| 4x4 `--mat 4` | 6.83e8 | 29 | (70, 8, 17), (90, 7, 16), (99, 4, 13), (108, 11, 10) |

- **A stone 3x3 from it, server-confirmed (COMPUTED):** the hand-built door rescheduled to open in 15 ticks
  and close in 17, still box 56 with 10 pistons. It matched the server on both walls
  (`results/door_authority_resident_stone_3x3_5eee.json`). It is in the library as
  `door_3x3_plane_stone`: drivers as named inputs, and `scripts.try` passes two cycles on a satellite
  (8x7x1, volume 56).
- **4x4, server-confirmed (COMPUTED):** all four frontier entries, trimmed, matched the server on both walls
  (`results/door_authority_frontier_4x4_mat4.json`). The smallest is box 4 x 10 = 40 with 4 pistons, open in
  6 ticks and close in 8. In the doorway, honey glues an upper half (a honey row carrying a stone row) and a
  lower half; two pistons above lift one and two below drop the other. Box 44 with 4 pistons opens in 4 and
  closes in 6.
```
 ..   ..   Pv+  ..
 Pv+  ..   Hv   ..
 Hv   ..   ..   ..
[Ho ][Ho ][Ho ][Ho ]
[St ][St ][St ][St ]
[Ho ][Ho ][Ho ][St ]
[St ][St ][Ho ][Ho ]
 ..   ..   H^   ..
 ..   ..   P^+  H^
 ..   ..   ..   P^+
```
  It is in the library as `door_4x4_plane_screen` (`scripts.try` passes two cycles, 4x10x1, volume 40).
  Like the 3x3 sticky door, it is knowledge, not a record entry.
- **Still open:** a stone 3x3 under box 48. No unaided search has found any stone 3x3, and the seeded chains
  improved only the hand door's ticks, not its box (INFERRED from the chunks above).

## How to rerun
```
sh gpu/make_twin.sh
python -m scripts.remote_run gpu/gpurun --jobs 2 --gpus -- sh -c 'mkdir -p v && for g in "2 2 4" "3 3 4"; do python3 door_gpu.py verify 16384 --iters 256 --geo $g --phase 32 --mat 3 --deep 1 --out v && python3 door_gpu.py verify 16384 --iters 256 --geo $g --phase 24 --mat 4 --deep 1 --out v && python3 door_gpu.py verify 16384 --iters 256 --geo $g --mat 1 --out v && python3 door_gpu.py verify 16384 --iters 256 --geo $g --mat 2 --deep 1 --out v || exit 1; done'
cc -O3 -pthread -o gpu/build/door_twin gpu/door_twin.c
sh -c 'for g in "2 2 4" "3 3 4"; do set -- $g; n=${1}x${2}; gpu/build/door_twin 16384 256 8 gpu/build/${n}_p32_mat3_deep.bin $g 1000 8000 32 24 mat=3 deep=1; gpu/build/door_twin 16384 256 8 gpu/build/${n}_p24_mat4_deep.bin $g 1000 8000 24 18 mat=4 deep=1; gpu/build/door_twin 16384 256 8 gpu/build/${n}_mat1.bin $g mat=1; gpu/build/door_twin 16384 256 8 gpu/build/${n}_mat2_deep.bin $g mat=2 deep=1; done'
cmp gpu/gpurun/v/door_gpu_3x3_p24_mat4_deep.bin gpu/build/3x3_p24_mat4_deep.bin   # and the other seven
python -m scripts.jobs start door3x3 gpu/gpurun --jobs 2 --gpus -- sh door_matrix.sh 3 3 300 3000 "--deep 1" "--phase 32" "--phase 32 --deep 1" "--mat 1" "--mat 2" "--mat 3" "--mat 4" "--phase 24 --mat 4 --deep 1" "--phase 32 --mat 4 --deep 1" "--from door_3x3_hand.json --perturb 4"
python gpu/door_authority.py gpu/results/door_frontiers/door_frontier_3x3_*_5eed.json --trim --oracle . --sat dsat6 --tag frontier_3x3
python gpu/door_authority.py gpu/results/door_control_3x3.json --oracle . --sat dsat6 --tag control_3x3
python gpu/door_spec.py gpu/results/door_best_3x3.json door_3x3_plane_screen --description "..." > library/door/door_3x3_plane_screen.redstone.yaml
python -m scripts.jobs start door_resident gpu/gpurun --jobs 2 --gpus --resume 'python3 door_resident.py' -- sh door_resident.sh
python gpu/door_authority.py gpu/gpurun/door_frontier_<chunk>.json --trim --oracle . --sat dsat6 --tag <name>
python gpu/door_resident.py check gpu/gpurun --sat dsat6   # every queued stone hit not yet checked
```

# G3 S0 speed spike: the 3x3 door's refill, before building G3 (2026-12-04)

The gate in `docs/research/gpu_full_repertoire.md`: on `door_3x3_plane`'s refill case, a G1-style engine
covering what the door uses must run the probe's candidates at **4x redsim per thread** on the CPU twin,
and at **5x the 12-thread twin** on the 3090. Either one missed and nothing more is built.

**What G3 is now.**
- `g3.h`: redsim's tick as dense arrays over a fixed box, one header for the twin (`g3_twin.c`) and the
  kernel (`g3_gpu.py`, NVRTC). A cell is a 16-bit code (kind, facing, a few state bits).
- Blocks: stone, sandstone, white concrete, smooth quartz, glass, obsidian, slime, honey, redstone
  block, note block (instrument from the block below), observer, piston, sticky piston, piston head,
  moving piston (with its block entity), repeater, iron trapdoor.
- Machinery, each as redsim does it: setblock flags, the collecting neighbour updater, shape updates in
  their order, scheduled ticks by (priority, sub-tick) with redsim's dedupe, block events in queue
  order, block-entity tickers in list order, the piston structure resolver, `moveBlocks` with the
  vacated cells in Java `HashMap` order (bucket of the `Vec3i` hash; a bucket that would treeify or
  resize flags), landing two ticks after the move, short retraction.
- The harness side: placement as `setblock ... strict` in the case's order, the input as a non-strict
  setblock, the probe's schedule (60 settle ticks, 2 cycles of 40 ticks a half), the probe's early
  exit at the first doorway row that differs from the original door's.
- **Flags, never a guess:** a state outside the list above (dust, torches, comparators, anything with
  block-entity data); a write outside the box; a queue overflow; a repeater whose support is a moving
  piston (redsim drops it by a rule G3 does not follow); a hash bucket of 9 or more; an overdue tick.
- `g3ref` (redsim, `redsim/src/bin/g3ref.rs`): compiles a probe case for G3, `trim`s its alphabet to
  what G3 encodes, draws exactly the candidates `probe` runs for the same arguments, and judges: per
  frame, a hash of every cell G3 may write, in G3's codes. `gpu/g3_judge.py` compares two judge files.

**The case.** `python -m scripts.probe case door_3x3_plane` gives 82 slots and a 71-state alphabet.
15 of the 71 are dust, torches and comparators, which the door does not use and G3 flags, so the
speed gate runs on the case `g3ref trim` leaves: the same slots, 56 states, used by `probe` and by G3
alike. Box: 23 x 24 x 17 cells (the build's bounds grown by 3 for moves, then 4 for reads).

## Twin against redsim (pass)
- Every cell code's properties (push reaction, solidity, conductivity, signal source, ...): the twin's
  and redsim's lists are identical (`g3_twin props` against `g3ref props`, 232 codes).
- The original door: all 225 frames equal.
- Refill candidates as `probe` draws them (seed 1), every cell G3 may write, every frame of the whole
  schedule (no early exit), each with the original door first:

| Candidates | Runs | Flagged | Unflagged that differ |
|---|---|---|---|
| k = 2, 10 draws x 300 | 3,001 | 6 | **0** |
| k = 2, 40 draws x 1,000 (6,937 of them probe hits) | 40,001 | 84 | **0** |
| k = 3, 20 draws x 250 | 5,001 | 89 | **0** |

  The flagged runs agree up to their flag's frame. Every flag in these judged runs is a repeater on a
  moving piston (the flags of the 500,000 and 2,000,000 sets below were counted, not broken down).
- **The probe's own figures match.** On the first two sets, the twin in probe mode gives `probe`'s
  hits, first hit and fail-tick histogram per draw, the flagged candidates excepted.
- **The judge is live.** Mutated twins on the 3,001: shape updates in `Direction` value order instead
  of update order, 91 differ; observers waiting 3 ticks instead of 2, all 3,001 differ.
- **Followed but not exercised by this case (INFERRED from 0 differences):** three mutants also gave 0
  differences: vacated cells in insertion order instead of hash order (also 0 on the 40,001 and the
  5,001), repeaters at another tick priority, and no short retraction. The code follows redsim for all
  three, but nothing in this door's refills tells them apart, so they are unproven here. The hash
  order is what a door with slime or honey blocks beside observed cells would test.

## Kernel against twin (pass)
- 500,000 candidates (k = 2, 500 draws x 1,000, seed 1): the GPU's 16-byte result per candidate
  (outcome, flags and flag frame, frames run, a hash of the last frame) is the same bytes as the
  twin's (`cmp`), under each schedule and level: static and refill, local and global. Order-free
  checksum `0fe4258782f2a502` (67,740 hits, 220 flagged) from the GPU, the desktop twin on 12 threads and
  1 thread, and the laptop twin on 2 threads.
- 2,000,000 candidates (k = 2, 2,000 draws x 1,000): `cmp` identical at static, local, 256 x 8;
  checksum `b5c9b8be0b93aa17` (203,698 hits, 932 flagged) in every GPU configuration benched.

## Speed
Both gates count candidates per second with the probe's early exit: a candidate stops at the first
doorway row that differs from the original door's, or at the end of the schedule.

**Gate 1, the twin against redsim on one thread (pass, 10.6x against 4x).** On the laptop, load level
gentle, both under `taskpolicy -c utility`, the same 40,000 candidates (k = 2, 40 draws x 1,000, seed
1), three runs each, interleaved:

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| redsim `probe` | 3,936/s | 3,967/s | 3,923/s |
| G3 twin, 1 thread | 41,520/s | 41,600/s | 41,780/s |

- **10.6x** (41,633 against 3,942, means). The twin's figure is its own timer over the candidates,
  `probe`'s the wall time of the process (case loading included, well under 1% of 10 s).
- On the untrimmed case, with all 71 states, 37.7% of k = 2 candidates hold a dust, torch or
  comparator. G3 flags them and they would go to redsim. Measured on 40,000 such candidates (laptop,
  as above): redsim 4,278/s, the twin 65,250/s with 15,072 flagged. **INFERRED** blend, if each
  flagged candidate costs redsim its average: 40,000 / (40,000 / 65,250 + 15,072 / 4,278) = 9,670/s,
  **2.3x redsim**, under 4x. The gate as written (an engine for what the door uses) passes; a search
  over the probe's full alphabet does not gain 4x until G3 covers dust, torches and comparators (S1).

**Gate 2, the 3090 against the 12-thread twin.** The twin on the desktop (i9-9900K, 8 cores, 16
threads; `remote_run --jobs 12`, a 12-CPU container), on the 500,000 candidates: 1.997e5, 1.996e5,
1.998e5/s on 12 threads; 2.517e4/s on 1 thread (7.9x for 12 threads). Beside it ran another agent's
2-CPU GPU job and dsat6 (up, its use not measured); no other search held CPUs. The GPU (`remote_run --gpus --jobs 2`) on the same
candidates, the GPU otherwise idle (1.2 GB of 24 GB used by others, 0% at the start):

| Schedule, level | Block x blocks per SM (grid) | Candidates/s | / 12-thread twin |
|---|---|---|---|
| refill, local | 128 x 8 (656) | 4.57e5 - 4.60e5 | 2.3x |
| refill, global | 256 x 8 (656) | 2.46e5 | 1.2x |
| static, global | 256 x 8 (656) | 2.79e5 | 1.4x |
| static, local | 128 x 8 (656) | 5.85e5 - 5.91e5 | 3.0x |
| static, local | 256 x 8 (656) | 1.11e6 - 1.13e6 | 5.6x |
| static, local | 256 x 16 (1,312) | 1.45e6 - 1.48e6 | 7.3x |
| static, local | 512 x 16 (1,312), now the default | 1.51e6 (also in the verify run) | **7.5x** |
| static, local | 256 x 24 (1,968) | 1.54e6 - 1.57e6 | **7.8x** |

- **The rate depends on candidates per thread in one launch.** Every figure in the table is one
  launch of all 500,000 candidates; at 512 x 16 that is 671,744 threads, at most one candidate each.
  The same settings on 2,000,000 candidates (k = 2, 2,000 draws, one launch), three reps where shown:

  | Static, local | 500,000 | 2,000,000 |
  |---|---|---|
  | 128 x 8 (656) | 5.9e5 | 3.65e5 |
  | 256 x 8 (656) | 1.12e6 | 6.65e5 |
  | 256 x 16 (1,312) | 1.47e6 | 1.05e6 |
  | 512 x 16 (1,312) | 1.51e6 | 1.33e6 |

  The twin runs the 2,000,000 faster, not slower (laptop, 1 thread: 3.89e4/s against 3.23e4 and
  3.47e4/s for the 500,000; fewer hits, so earlier exits), so the drop is not the candidates' mix: a
  launch slows as each thread takes more candidates in turn. **The 7.5x holds for launches of at most
  about one candidate per thread**; the three back-to-back 500,000 reps at 1.51e6 show launches of that
  size keep the rate. A long search would feed the GPU in such launches. INFERRED, not measured: a
  2,000,000 stream in four 500,000 launches at about 1.5e6/s. As one launch of 2,000,000 at 512 x 16
  it is 1.33e6/s against the twin's rate there (not timed on the desktop, its CPUs held by then;
  scaled by the laptop's 1.16x, about 2.32e5/s, INFERRED): about 5.7x.
- The level in global memory, one per lane, is 1.6 to 4x slower than in local memory (INFERRED: local
  memory interleaves a warp's words, a per-lane level does not). Refill, which balances a lane at a
  time, is slower than static with a large grid at every size tried.
- `sizeof(g3_level)` is 27,948 bytes; the stack limit is set to the kernel frame plus 16 KB (44,544)
  for the updater's recursion and read back. 112 registers.
- Compile: NVRTC inlining every function into each kernel was killed at 4 GB; with the large
  functions out of line (`G3_BIG`) it compiles in 3.4 s in 150 MB.

## Verdict
- **Gate 1, twin against redsim per thread: 10.6x, bar 4x. Pass.**
- **Gate 2, 3090 against the 12-thread twin: 7.5x on the same 500,000 candidates in one launch
  (measured; 7.8x at 256 x 24), bar 5x. Pass.** It needs launches of at most about one candidate per
  thread: 2,000,000 in one launch gives about 5.7x (the twin's rate there INFERRED).
- **Exactness: 0 unflagged differences** in 48,003 whole-schedule runs (the original door and three
  candidate sets, k = 2 and 3), every cell G3 may write on every frame; kernel = twin byte for byte on
  500,000 and 2,000,000 candidates.
- Not in the gate's numbers: the probe's full alphabet. With dust, torches and comparators in the
  draws, a G3 + redsim fallback is about 2.3x redsim per thread (INFERRED above). S1 removes that.

## How to rerun G3
```
(cd redsim && cargo build --release --bin g3ref)
python -m scripts.probe case door_3x3_plane case.txt
redsim/target/release/g3ref trim case.txt case_s0.txt
redsim/target/release/g3ref compile case_s0.txt case_s0.g3      # prints the box, the -D sizes below
redsim/target/release/g3ref draw case_s0.txt --k 2 --draws 40 --budget 1000 c2b.txt
redsim/target/release/g3ref draw case_s0.txt --k 3 --draws 20 --budget 250 c3.txt
redsim/target/release/g3ref draw case_s0.txt --k 2 --draws 10 --budget 300 c2.txt
redsim/target/release/g3ref draw case_s0.txt --k 2 --draws 500 --budget 1000 c2_500k.txt
redsim/target/release/g3ref draw case_s0.txt --k 2 --draws 2000 --budget 1000 c2_2m.txt
cc -O3 -march=native -pthread -DG3_DX=23 -DG3_DY=24 -DG3_DZ=17 -o g3_twin gpu/g3_twin.c
# twin against redsim: every frame of the whole schedule
redsim/target/release/g3ref props > props_redsim.txt; ./g3_twin props | diff - props_redsim.txt
redsim/target/release/g3ref judge case_s0.txt c2b.txt jr.bin
./g3_twin judge case_s0.g3 c2b.txt jt.bin
python3 gpu/g3_judge.py jr.bin jt.bin 225
# gate 1, one thread each, interleaved
redsim/target/release/probe case_s0.txt --k 2 --draws 40 --budget 1000 > probe.jsonl
./g3_twin probe case_s0.g3 c2b.txt > twin.jsonl     # the same per-draw lines, and the rate
./g3_twin bench case_s0.g3 c2b.txt 1 3
# gate 2: the 12-thread twin, then the GPU (kernel = twin, every schedule, the bench matrix)
sh gpu/g3_make.sh case_s0.g3 c2_500k.txt
python -m scripts.remote_run gpu/g3twin --jobs 12 --memory 4g -- sh run.sh sh -c './g3_twin bench case.g3 cands.txt 12 3 && ./g3_twin bench case.g3 cands.txt 1 1'
python -m scripts.remote_run gpu/g3run --gpus --jobs 2 --memory 4g -- sh run.sh sh g3_gpu_all.sh
# the 2,000,000 rows: sh gpu/g3_make.sh case_s0.g3 c2_2m.txt, then the same remote_run
# the untrimmed case: redsim against the twin, whose flagged candidates would go to redsim
redsim/target/release/g3ref compile case.txt case_full.g3
redsim/target/release/g3ref draw case.txt --k 2 --draws 40 --budget 1000 cf2.txt
redsim/target/release/probe case.txt --k 2 --draws 40 --budget 1000 > probe_full.jsonl
./g3_twin probe case_full.g3 cf2.txt > twin_full.jsonl     # the rate, and "flagged" per draw
```
The mutants of "Twin against redsim" are small edits to `g3.h`, judged with the commands above:
neighbour updates in `Direction` value order, the observer's delay, the vacated cells in insertion
order, the repeater's tick priority, short retraction off.

## Next: S1
- Dust, torches and comparators in G3, judged as above, so the probe's full alphabet runs on the GPU.
  G2 already has them exact on a netlist; G3 needs them on the dense grid, where a piston moves them.
- A load that exercises the hash order of vacated cells (slime or honey beside observed cells), so the
  three mutants above are told apart.
- The repeater on a moving piston (every flag in the judged runs above) followed instead of flagged.
- Launches sized to about one candidate per thread (a `--chunk` in `g3_gpu.py`), and the 12-thread twin
  timed on a 2,000,000 stream, to replace the inferred figures above.

# G3 S1: twin = redsim (2026-12-04)

S1 adds these to `g3.h`, each ported from redsim with redsim as the judge: redstone dust (the legacy evaluator, its
seven-cell update in Java HashSet order), torches (burnout), comparators (both modes, analog reads through a
block), lamps, targets, levers and stone and oak buttons. It also covers plain full blocks, which carry the note
block instrument they give, and a moving piston's face support (taken from its block entity's boxes, not
flagged). A twin run that leaves what G3 follows sets a flag and stops. It never guesses. The flag bits are
unsupported, outside the box, overflow, moved shape, hash bin and overdue.

**Props (MEASURED).** `g3_twin props` and `g3ref props` print the same table for all 1,658 codes: conductor,
push reaction, block entity, the full, center and rigid face masks, instrument, sticky, signal source, analog
and full box.

**Door gate, the full alphabet (MEASURED).** `door_3x3_plane`'s probe case, untrimmed: alphabet 71, of which 0
are not in G3. Every frame of the whole schedule (225 frames) is compared with `g3_judge.py`, the original
door included:

| Candidates | Runs | Differ | Flagged | Header |
|---|---|---|---|---|
| k = 2, 10 draws x 300 | 3,001 | 0 | 0 | final (the mutant run's unmutated row) |
| k = 2, 40 draws x 1,000 | 40,001 | 0 | 42, all outside the box | `a1206bf` |
| k = 3, 20 draws x 250 | 5,001 | 0 | 3, all outside the box | `a1206bf` |

The final header differs from `a1206bf` only by the `#ifndef` around its capacities.

A run flagged "outside" pushes a block past the box's 3-cell margin. The twin stops it there and redsim runs
on, so it goes to redsim in a search. On the k = 2 set, 37.6% of the candidates that S0 flagged now run to the
end in G3. On k = 3 the figure is 49.7%.

**Random cases per family (MEASURED, the final header; `1b8239e` gave the same counts).** `gpu/g3_fuzz.py`: 50 bases per profile, each a 6 x 3 x 7
region above a sandstone floor filled from the profile's palette, with every cell a slot. Each base is drawn
at k = 3 (50 candidates) and run in four variants: at origins (370, 56, 210), (-1234, 56, -777) and
(53, 56, -4001), and mirrored in x at the second. That gives 10,200 runs per profile, every frame compared.

| Profile | Runs | Differ | Flagged | Refused by redsim |
|---|---|---|---|---|
| dust | 10,200 | 0 | 30 overflow | 0 |
| torch | 10,200 | 0 | 1 overflow | 0 |
| comparator | 10,200 | 0 | 0 | 0 |
| lamp_target | 10,200 | 0 | 0 | 0 |
| lever_button | 10,200 | 0 | 0 | 0 |
| moving_support | 10,200 | 0 | 4 outside the box | 0 |
| mixed | 10,200 | 0 | 4 moved shape (redsim refused the same 4) | 4 |

The fuzzer found one real bug before these runs. When a push destroys dust, the dust beside it diagonally was
not updated (redsim's `updateIndirectNeighbourShapes`, missing from the destroy loop of `g3_move_blocks`). It
gave 24 differing runs and was fixed in `1b8239e`. Three targeted cases in `gpu/g3_cases/` keep it, the
torch burnout window and a pushed powered target covered.

**Overflow.** The 31 overflow flags mean a fixed capacity ran out: the update stack (`G3_MAXU`, 256), the
scheduled ticks, block events or the torch burnout list (32). All 31 come from the dust and torch profiles.
The library gate below shows which capacities run out in larger builds. These runs go to redsim. A larger capacity costs memory in
every GPU thread, so the capacities stay until a search shows that the flagged share matters (INFERRED).

**Library gate (MEASURED).** `gpu/g3_specs.py` covers every library spec built only from blocks G3 has codes for
and without entities: 368 of the 758 specs, 1,101 tests. Each test runs once through `spec._run` on SimRig,
with redsim's `Sim` replaced by a recorder. The recorder keeps every command that changes the level as a
script: the floor and its flush, the build's setblocks and self-clones, the drivers, lever and button use,
`run` steps, and the ticks. The script is then replayed twice:
- on redsim (`g3ref script-judge`);
- on the twin (`g3_twin script`, through `g3_cmd_setblock` and `g3_cmd_clone_self`, the commands as the
  harness runs them).

After each command and each tick, the two sides hash every cell G3 may write. The box is the cells the
commands touch, grown by 6 (by 3 when 6 would pass G3's 65,535 cells), plus 4 cells it only reads. That
compares more than a trace: every cell of the box on every tick, not only the named cells.

| Tests | Count |
|---|---|
| equal on every frame | 964 |
| differ | 0 |
| flagged (overflow), equal up to the flag | 15 |
| skipped: a block G3 has no code for, set by a test step | 66 |
| skipped: a command SimRig or the recorder does not model (`fill`, `summon`, a non-self `clone`, `gamerule`, `execute if blocks`) | 28 |
| skipped: box over 65,535 cells | 22 |
| skipped: door_cycle (the door gate covers doors) | 3 |
| skipped: SimRig's light-check steps (`light_checks_torch_not_dust`) | 3 |

By spec:
- 322 specs are equal on every test.
- 22 are equal on every test that ran, with the rest skipped.
- 4 have a flagged test: `cpu_out_display`, `cpu_out_display_compact`, `seg_dec_bcd` and
  `ref_mattbatwings_basic_pixel_display_8x8`.
- 20 are skipped whole.

The 3-cell margin first used for scripts flagged the four `extender_up4_*` specs, which push blocks past
it. At 6 cells they are equal.

**Overflow: which capacity, and that more is still exact (MEASURED).** Rebuilding the twin with one capacity
raised at a time shows which one ran out:
- `seg_dec_bcd` runs out of the torch burnout list (`G3_MAXTOG`, 32 entries).
- The 8x8 pixel display and both CPU output displays run out of scheduled ticks (`G3_MAXST`, 96), then of a
  second capacity.

The capacities are now `#ifndef` defaults, so a build can raise them. With `--cflags "-DG3_MAXST=1024
-DG3_MAXTK=1024 -DG3_MAXU=2048 -DG3_MAXTOG=256"` the gate gives 975 equal, 4 flagged and 0 differ. The 4
flagged are tests of the 8x8 pixel display.

The defaults stay as they are: they are sized for the GPU's memory per thread, and a flagged run goes to
redsim.

**Hash order of vacated cells (MEASURED).** `gpu/g3_cases/vacated_observer_order.txt` pushes two powered
observers in one move. Each observer is the only power for a sticky piston, and both pistons can pull the
same stone. The observer removed first wins the stone, so the outcome follows the Java HashMap bin order of
the vacated cells. At origin (370, 56, 210) redsim's order removes the second observer first. In
`vacated_observer_order_flipped.txt`, at (374, 56, 210), the order and the outcome reverse. The twin matches
redsim at both origins, and so does the case at (-1234, 56, -777).

**Mutants (MEASURED, the final header).** `gpu/g3_mutants.py` makes 24 mutants. Each changes one rule of `g3.h`
by one exact text replacement, and the twin built from the copy is judged against redsim on every set:
- door: 3,001 runs.
- the seven fuzz profiles: 10,200 runs each.
- the hand-made cases: 5 probe cases and 1 command script.
- the 964 equal library tests, as scripts.

A mutant counts as caught when a run differs before any flag. The unmutated header differs nowhere. 23 of the
24 are caught. The one that is not cannot be reached by anything G3 runs. Run time: 12 min 52 s on the laptop,
6 jobs.

| Mutant | Caught by |
|---|---|
| `dust_set_insertion_order` | door, dust, torch, comparator, lamp_target, moving_support, mixed, specs |
| `dust_incoming_no_diagonals` | dust, torch, comparator, lamp_target, lever_button, moving_support, mixed, cases, specs |
| `dust_no_line_fixup` | door, dust, torch, comparator, lamp_target, lever_button, moving_support, mixed, cases, specs |
| `dust_no_indirect` | dust, torch, comparator, lamp_target, lever_button, moving_support, mixed, cases, specs |
| `dust_sees_own_power` | door, dust, torch, comparator, lamp_target, lever_button, moving_support, mixed, cases, specs |
| `dust_no_neighbouring_wires` | dust, torch, comparator, lamp_target, lever_button, moving_support, mixed |
| `torch_burnout_9` | torch, comparator, lamp_target, mixed, cases, specs |
| `torch_delay_3` | torch, comparator, lamp_target, lever_button, moving_support, mixed, cases, specs |
| `torch_prune_59` | torch, cases |
| `comparator_subtract_as_compare` | comparator, mixed, specs |
| `comparator_side_diodes_only` | comparator, moving_support, mixed, specs |
| `comparator_priority_swapped` | door, comparator, moving_support, mixed, specs |
| `comparator_output_kept_across_block_change` | cases (`comparator_over_repeater.script`, run separately with `--sets cases`) |
| `comparator_output_reset_on_same_block` | comparator, moving_support, mixed, specs |
| `lamp_off_delay_2` | torch, comparator, lamp_target, lever_button, moving_support, mixed, specs |
| `repeater_locked_by_repeaters_only` | comparator, moving_support, specs |
| `wall_torch_powers_support` | door, torch, comparator, lamp_target, lever_button, moving_support, mixed, specs |
| `moving_face_always_sturdy` | door, lamp_target, lever_button, moving_support, mixed |
| `moving_face_never_sturdy` | door, lever_button, moving_support, mixed, specs |
| `lever_button_direct_all_sides` | lamp_target, lever_button, moving_support, mixed, specs |
| `button_tick_no_support_update` | not caught (below) |
| `target_no_on_place_reset` | lamp_target, lever_button, moving_support, mixed, cases, specs |
| `vacated_insertion_order` | cases |
| `observer_delay_3` | door, dust, torch, lamp_target, moving_support, mixed, specs |

`comparator_output_kept_across_block_change` shows only when a comparator is set over a block whose code uses
bits 10 to 13. No probe case, fuzz run or library test does that. `gpu/g3_cases/comparator_over_repeater.script`
sets one over a repeater of delay 4. The twin matches redsim there, and the mutant differs at that frame.
`button_tick_no_support_update` breaks the button's own release
tick, which G3 keeps for completeness: the harness, on the server and on SimRig, releases a pressed button
with a setblock, and the probe's alphabet places buttons raw.

**How to rerun the S1 gates.** These need the redsim Python extension built for the venv's Python (redsim's README).
```
redsim/target/release/g3ref props | diff - <(./g3_twin props)          # a twin built for any box
python -m scripts.probe case door_3x3_plane case.txt
redsim/target/release/g3ref compile case.txt case.g3                     # box 23 x 24 x 17
redsim/target/release/g3ref draw case.txt --k 2 --draws 40 --budget 1000 cf2.txt
redsim/target/release/g3ref judge case.txt cf2.txt ref.bin --threads 6
./g3_twin judge case.g3 cf2.txt twin.bin && python3 gpu/g3_judge.py ref.bin twin.bin 225
python3 gpu/g3_fuzz.py --jobs 6                     # 7 profiles x 10,200 runs
python3 gpu/g3_specs.py --jobs 4                    # the library gate; --cflags to raise capacities
python3 gpu/g3_mutants.py --jobs 6                  # every mutant on door, fuzz, cases and specs sets
```

# G3 S1: the full alphabet on the GPU (2026-12-04)

S1 puts dust, torches, comparators, lamps, targets, levers and buttons in `g3.h`, so the probe's
untrimmed `door_3x3_plane` case runs in G3 with nothing flagged. Twin = redsim on it is shown elsewhere
(0 differences on 45,000 whole-schedule runs). This section covers the kernel against the twin, and speed.
The header and twin measured are those at commit `1b8239e`. Kernel = twin was rerun on `a1206bf`'s header, which adds plain blocks and the commands and differs
from the final one only in `#ifndef` lines. Three runs on the 1,000,000 candidates: one launch, launches of
671,744, and refill in launches of 671,744. All three gave `cmp` identical, checksum `8ba11c58d6f5b81c`, 110,439
hits and 0 flagged (MEASURED, the c1m steps of `g3_s1.sh`).

**The case.** `python -m scripts.probe case door_3x3_plane case.txt`, then `g3ref compile`: box 23 x 24 x 17,
alphabet 71, "0 not in G3". Candidates come from `g3ref draw case.txt --k 2 --budget 1000` with seed 1:
`c1m.txt` (1,000 draws, 1,000,000 candidates) and `c2m.txt` (2,000 draws, 2,000,000 candidates). The first
1,000,000 lines of `c2m.txt` are `c1m.txt`. None of the 3,040,000 candidates timed here is flagged, by
the twin or the kernel.

## Kernel against twin (pass, MEASURED)
- 1,000,000 candidates (`c1m.txt`): the GPU's 16-byte result per candidate is byte-identical (`cmp`) to
  the twin's `verify`, built in the same container. Four configurations:
  - static, 512 x 16, one launch;
  - static, 512 x 16, in launches of 671,744;
  - static, 512 x 16, in launches of 250,000;
  - refill, 128 x 8, in launches of 671,744.

  Checksum `8ba11c58d6f5b81c`, 110,439 hits, 0 flagged.
- 2,000,000 candidates (`c2m.txt`), static, 512 x 16, in launches of 671,744: `cmp` identical to the twin.
  Checksum `7f8b6dea3a0f2b6f`, 194,809 hits, 0 flagged. The same checksum and counts come from every bench
  run below, one launch included, and from the desktop twin on 1 and 2 threads.
- **The probe's own figures match (MEASURED, laptop).** On 40,000 candidates (k = 2, 40 draws x 1,000),
  the twin in probe mode gives `probe`'s figures on every draw: hits, first hit, candidates evaluated
  and the fail-tick histogram. 6,513 hits, 0 flagged, 0 refused.
- **NVRTC still compiles the header** with the large functions out of line (`G3_BIG`). The header grew,
  and these figures grew with it:

  | | S1 | S0 |
  |---|---|---|
  | `sizeof(g3_level)` | 33,524 bytes | 27,948 |
  | Stack limit (kernel frame plus 16 KB, read back) | 50,128 | 44,544 |
  | Registers, `run_static` | 120 | 112 |
  | Registers, `run_refill` | 106 | |
  | Local bytes | 33,744 | |
  | Compile, first process in a fresh container | 11.7 s | 3.4 s |

  Later processes in the same container compile in 0.2 s, because CuPy caches the kernel.
  CuPy warns that it cannot read the NVRTC version; the warning is harmless.

## Speed
All rates count candidates per second with the probe's early exit.

**GPU, streamed launches (MEASURED).** `g3_gpu.py --chunk N` runs the list as successive launches of N
candidates. The timing covers every launch:
- The candidates are uploaded once, before timing starts.
- The launches are queued back to back on one stream, with one synchronise at the end.
- Bench downloads no results.

So "per-launch host work" here means launch overhead only, not a per-launch upload or download. The GPU
was otherwise idle at the start: 1.2 GB of 24 GB used by others, 0%. The table is the 2,000,000 stream,
static, local, 3 reps each:

| Block x blocks per SM (threads) | Launch size | Launches | Candidates/s |
|---|---|---|---|
| 512 x 16 (671,744) | 2,000,000 | 1 | 9.20e5 - 9.22e5 |
| 512 x 16 | 1,343,488 | 2 | 1.08e6 - 1.09e6 |
| 512 x 16 | 1,000,000 | 2 | 1.10e6 |
| 512 x 16 | **671,744** (one per thread) | 3 | **1.16e6** |
| 512 x 16 | 500,000 | 4 | 1.14e6 - 1.16e6 |
| 512 x 16 | 335,872 | 6 | 1.12e6 - 1.13e6 |
| 512 x 16 | 250,000 | 8 | 1.11e6 |
| 256 x 24 (503,808) | 2,000,000 | 1 | 8.68e5 - 8.74e5 |
| 256 x 24 | **503,808** (one per thread) | 4 | **1.18e6 - 1.19e6** |
| 256 x 24 | 251,904 | 8 | 1.13e6 - 1.14e6 |

- **Chunking at about one candidate per thread is 26% faster than one launch at 512 x 16** (1.16e6
  against 9.2e5), and 36% faster at 256 x 24 (1.18e6 against 8.7e5). Smaller launches lose a little,
  probably to the tail of each launch (INFERRED).
- On `c1m.txt` at 512 x 16: one launch gives 1.07e6/s, and launches of 671,744 give 1.10e6 - 1.11e6/s.
- Under S0 on the trimmed alphabet, one launch of 500,000 ran at 1.51e6/s. The full alphabet is about
  30% slower per candidate on the GPU. The twin also slows on it (below), so INFERRED: the cost is in
  the work per candidate, not in the kernel's shape.
- **INFERRED, not measured:** a real search would upload candidates and read results each launch. That
  costs 12 + 16 bytes per candidate over PCIe, so it should keep close to this rate if it overlaps
  the launches. The bench does not include it.

**Twin on the desktop (MEASURED while busy).** The 12-thread run could not be taken. Other jobs held the
desktop's search CPUs the whole time:
- the cpu-fleet job held 10 of the 12 search slots;
- a 2-CPU bench job ran beside it;
- the resident GPU job's 2 CPUs ran beside it too.

The twin ran with `remote_run --jobs 2` (a 2-CPU container; VM load average 11.6 to 12.3 over 14 CPUs).
On the 2,000,000 stream:

| Threads | Run 1 | Run 2 | Run 3 | Mean |
|---|---|---|---|---|
| 2 | 2.949e4 | 2.937e4 | 2.990e4 | 2.959e4 |
| 1 | 1.561e4 | 1.565e4 | 1.596e4 | **1.574e4** |

- The 1-thread rate is about what a quiet desktop would give, so the load probably did not depress it
  much (INFERRED). On the trimmed case S0 measured 2.517e4/s on the quiet desktop and 4.16e4/s on the
  laptop, a ratio of 0.605. The laptop's full-alphabet rate below (2.66e4/s) times 0.605 gives 1.61e4/s.
- **12-thread twin: about 1.24e5/s (INFERRED).** That is 1.574e4 times S0's measured 12-thread/1-thread
  scaling of 7.9x, on the same desktop and binary family.

**The 3090 against the twin:**

| Comparison | Factor | Label |
|---|---|---|
| GPU, 512 x 16, launches of 671,744 (1.16e6) against the 1-thread desktop twin (1.574e4) | **74x** | MEASURED, the twin while busy |
| The same GPU figure against the 12-thread twin | **9.3x** | INFERRED, since the 12-thread rate is inferred |
| GPU at 256 x 24 in launches of 503,808 (1.18e6) against the 12-thread twin | 9.5x | INFERRED |
| GPU in one launch of 2,000,000 (9.2e5) against the 12-thread twin | 7.4x | INFERRED |

S0's gate was 5x on the trimmed alphabet. The inferred figures clear that bar on the full alphabet, but
the 12-thread twin still needs a quiet desktop to be MEASURED.

**Twin against redsim per thread on the laptop (MEASURED).**
- Setup: 40,000 candidates (`cf2.txt`, k = 2, 40 draws x 1,000), 1 thread each. Load level full, so
  there was no `taskpolicy`.
- Order: interleaved, in two sets of three.
- Measures: `probe` is timed by wall time, the twin by its own timer. `probe`'s own `seconds` field
  agrees with its wall time to within 0.2 s.
- Load: the laptop was heavily loaded by other work throughout, with a load average between 62 and 118.

| | 1 | 2 | 3 | 4 | 5 | 6 | Mean |
|---|---|---|---|---|---|---|---|
| redsim `probe` | 3,279 | 3,311 | 3,460 | 3,328 | 3,281 | 3,298 | 3,326/s |
| G3 twin, 1 thread | 26,280 | 27,620 | 26,900 | 26,410 | 26,360 | 25,960 | 26,590/s |

- **8.0x per thread on the full alphabet** (COMPUTED from the means). Interleaving exposes both programs
  to the same load, so the ratio is the figure to keep. The absolute rates are depressed:
  - S0 measured redsim at 4,278/s on the same kind of 40,000 candidates, under `taskpolicy -c utility`
    on a quieter laptop.
  - S0's 10.6x was on the trimmed alphabet, under gentle and utility.
- Against S0's INFERRED 2.3x blend for the untrimmed case (G3 plus redsim for what it flagged), S1
  removes the fallback. The whole alphabet now runs at 8.0x redsim per thread, past the 4x bar.

## How to rerun G3 S1
```
python -m scripts.probe case door_3x3_plane case.txt
redsim/target/release/g3ref compile case.txt case.g3
redsim/target/release/g3ref draw case.txt --k 2 --draws 1000 --budget 1000 c1m.txt
redsim/target/release/g3ref draw case.txt --k 2 --draws 2000 --budget 1000 c2m.txt
redsim/target/release/g3ref draw case.txt --k 2 --draws 40 --budget 1000 cf2.txt
# the GPU: kernel = twin (c1m whole and chunked, refill chunked, c2m chunked), then the stream bench
sh gpu/g3_make.sh case.g3 c1m.txt c1m.txt c2m.txt
python -m scripts.remote_run gpu/g3run --gpus --jobs 2 --memory 4g -- sh run.sh sh g3_s1.sh
# the desktop twin on the 2,000,000 (with 12 search CPUs free: --jobs 12 and "bench case.g3 c2m.txt 12 3")
python -m scripts.remote_run gpu/g3twin --jobs 2 --memory 4g -- sh run.sh sh -c './g3_twin bench case.g3 c2m.txt 2 3 && ./g3_twin bench case.g3 c2m.txt 1 3'
# the laptop, one thread each, interleaved
cc -O3 -march=native -pthread -DG3_DX=23 -DG3_DY=24 -DG3_DZ=17 -o g3_twin gpu/g3_twin.c
for r in 1 2 3; do
  /usr/bin/time -p redsim/target/release/probe case.txt --k 2 --draws 40 --budget 1000 > probe_full_$r.jsonl
  ./g3_twin bench case.g3 cf2.txt 1 1
done
./g3_twin probe case.g3 cf2.txt > twin_full.jsonl   # compare hits, first_hit, evaluated, fail_tick per draw with probe_full_1.jsonl
```

## Next
- The 12-thread twin on the 2,000,000 stream with 12 search CPUs free, to replace the inferred 12-thread
  figure and the GPU / 12-thread ratios above.
- A search driver that streams draws to the GPU in launches of about one candidate per thread, with
  per-launch upload and readback overlapped. That would measure the INFERRED claim that I/O keeps the rate.

# G3 search: `scripts.probe`'s searcher on the 3090 (2026-12-04)

`gpu/g3_search.py` runs a probe case (`scripts.probe case`) with the same draws as redsim's `probe` and
prints the same per-draw JSON line. Each candidate runs in G3 on the GPU; one that G3 flags is run by
redsim (`probe --positions`, fed "DRAW POS" lines) on the CPU and counted as `probe` counts it. A draw's
line is printed only after redsim has answered all of its flagged candidates, so none is dropped.

- **Candidates are made on the GPU.** Probe walks position `pos` of a draw as `(mul * pos + add) mod a^k`.
  The driver computes the walk's index `s0` at each launch's first position with Python ints. Thread `i`
  adds `i * mul` to `s0` digit by digit in base `a`, so no 128-bit arithmetic and no per-launch upload.
  The draw's RNG, slot choice and `mul`/`add` are ported to Python; they give `g3ref draw`'s candidates
  line for line at k = 2, 3 and 7.
- **Per launch the GPU returns** the fail-tick histogram, the hit positions (with a mask of the slots set
  to air) and the flagged positions. Redsim answers a launch's flagged candidates while the next launch
  runs.
- **Extra output.** The line adds `backend` and `to_redsim` (candidates G3 flagged). Every hit that puts air
  in a slot, a refill with fewer blocks, gets its own `{"fewer": ...}` line with the cells it changes.
- `G3_MAXK` is now an `#ifndef` default (4); the search builds with 16.
- `scripts.probe case --plane` keeps only the slots in the doorway's plane. On a one-plane door the other
  slots are hallway walls, and removing those leaves the doorway trace unchanged: 900 of the 16,243 k = 6
  hits on the whole `door_3x3_plane` case below are such removals.

## Equality with redsim's probe (pass, MEASURED)
`door_3x3_plane`'s case, every draw's line compared field by field with `probe`'s, `seconds` excepted
(`gpu/probe_same.py`): slots, original, space, evaluated, complete, first_hit, hits, refused, the first 200
hits and the fail-tick histogram. Redsim ran on the laptop, G3 on the 3090.

| Set | Draws | Candidates | Hits | G3 sent to redsim | Draws that differ |
|---|---|---|---|---|---|
| k = 2, budget 1,000 | 40 | 40,000 | 6,513 | 0 | 0 |
| the same, G3 built with `G3_MAXST=8` to force flags | 40 | 40,000 | 6,513 | 805 | 0 |
| k = 1, `--every`, whole space | 82 | 5,822 | 1,811 | 0 | 0 |
| k = 6, budget 100,000 | 100 | 10,000,000 | 658 | 0 | 0 |
| k = 8, budget 100,000 | 50 | 5,000,000 | 0 | 0 | 0 |
| k = 6, `G3_MAXST=8` | 20 | 2,000,000 | 8 | 68,092 | 0 |

The forced sets check the fallback: with the scheduled-tick list cut to 8 entries, G3 flags 2% (k = 2)
and 3.4% (k = 6) of the candidates for overflow, redsim runs them, and the merged lines equal `probe`'s.
At the default capacities no candidate of these sets is flagged.

## Speed (MEASURED, desktop)
The same case, in one 2-CPU GPU container; redsim's `probe` (musl build) in the same container:

| | k = 6 | k = 2 |
|---|---|---|
| G3 search on the 3090 | **2.96e6/s** (200,000,000 candidates, 10 draws of 2e7, 67.5 s, 0 to redsim) | 2.0e5/s (50,410 candidates, too few to fill the GPU) |
| redsim `probe`, 1 thread | 1.38e4/s (400,000) | 7.3e3/s (40,000) |
| redsim `probe`, 2 threads | 3.16e4/s (400,000) | |

- **215x one redsim thread at k = 6**, as the search runs it: draw setup, launches of 671,744 (512 x 16 per SM),
  per-launch readback and the hit bookkeeping all inside the time.
- At k = 6 most candidates differ in the first doorway row, so a candidate is mostly the 60 settle ticks.
  S1's 1.16e6/s at k = 2 is the rate when more candidates run the whole schedule.

## How to rerun
```
python -m scripts.probe case door_3x3_plane case.txt
sh gpu/g3_search_make.sh DIR case.txt          # g3.h, the driver, probe for linux-musl, case.g3
P=redsim/target/release/probe
$P case.txt --k 2 --draws 40 --budget 1000 --threads 8 > A.jsonl
$P case.txt --k 1 --every --draws 82 --threads 8 > E.jsonl
$P case.txt --k 6 --draws 100 --budget 100000 --threads 8 > C.jsonl
$P case.txt --k 8 --draws 50 --budget 100000 --threads 8 > D.jsonl
$P case.txt --k 6 --draws 20 --budget 100000 --threads 8 > F.jsonl
# in DIR/proof.sh, run by: python -m scripts.remote_run DIR --gpus --jobs 2 -- sh proof.sh
#   python3 g3_search.py case.txt case.g3 --k 2 --draws 40 --budget 1000 --out A.jsonl
#   ... the same for E, C, D, F; B and F again with --cflags=-DG3_MAXST=8
python3 gpu/probe_same.py A.jsonl DIR/A.jsonl  # and each other set
```
A resident search: a `plan.txt` of `CASE K DRAWS BUDGET` lines in DIR, then
`python -m scripts.jobs start NAME DIR --jobs 2 --gpus --resume 'python3 g3_search_resident.py' -- sh g3_search_resident.sh`.
Chunks of about 600 s, so the GPU lock passes to other GPU jobs between them; the resume step reads the
log for the draws done.

# G3 tree walk: redsim's exact pruned refill walk on the 3090 (2026-12-04)

`g3_search.py --walk tree` decides a draw's |A|^k candidates as redsim's `probe --walk tree` does
(`docs/research/door_compose.md`, "The refill tree walk"): every hole starts pending, a run branches on the
first pending hole it touches, and a verdict reached with holes still pending stands for all their legal
completions. It runs on the GPU (`g3_tree_gpu.py`) or on the CPU twin (`g3_twin tree`), and prints redsim's
line. The affine walk stays the default and is unchanged.

- **One accessor.** Every game-logic read or write of a cell in `g3.h` goes through `AT`, which under
  `G3_TREE` flags the first touch of a pending cell (code 30) and halts the step; block entities are reached
  through `AT` too. `RAW` (no hook) is left only for placement, reset, snapshots, the frame hash and the
  doorway check, which redsim also makes as a harness read: a watched cell that is not pending and differs
  fails the row whatever the pending holes hold, else the walk branches on the first pending watched cell.
  No read path was found that could not be hooked.
- **A node** loads its parent's frame-start snapshot (scalars, queues and the cells written since the
  ground), places its letter, and runs to a verdict, a flag or a touch. On a touch it runs again from the
  snapshot to the start of the touching frame and saves that as its children's snapshot. A node whose
  written cells overflow the snapshot (`G3_SNAPC` 384) becomes a flagged leaf; flagged leaves' legal
  completions go to redsim (`probe --positions`), as the affine walk's flagged candidates do.
- **Support legality** is redsim's: its per-draw unary sets and pair tables (`probe --support-table`) are
  read, not derived. Every allowed letter makes a child; pairs between pending holes are counted exactly
  at the leaf (`g3_count`), as redsim counts them.
- **On the GPU** a draw is walked depth first by batches of up to 65,536 nodes (one per thread): the deepest
  level with nodes waiting gives the next batch, and a branching node's children (one per allowed letter, in
  letter order) become the next level's waiting nodes. A level's snapshot pool is rewritten only when every
  node below it is done, so memory is k pools of 65,536 snapshots (6 KB each) whatever the draw's size.
  Counters are integer sums and leaves are sorted by path, so the output is the twin's to the byte.
- **Checkpoints.** With `--split-depth s` the walk takes one node at a time above depth s and can stop there
  (`--draw-seconds`, `--cap-nodes`): the line has `"resume"`, the letters along the path to the first node not
  run, and `--resume` runs the rest; the chunks' counters, hit lists and verdict hashes add up to the whole
  draw's. Nothing is kept per candidate.
- **Alphabet.** `door_3x3_plane`'s case has A = 71, not 57: the 57 alphabet lines plus the slots' own states
  (redsim counts them the same way). Its `--plane` case has 70.
- `gpu/hostcuda/` is the part of CuPy the drivers use, on the CPU: the CUDA source compiled as C++ with the
  keywords stubbed, one thread. With it the GPU driver's host logic was checked against the twin (cmp) at
  k = 2 and 3, with batches of 256 and 512 nodes, before any GPU run.

## Gates (pass, MEASURED)
`door_3x3_plane`'s case (A = 71), support on unless stated; the GPU and its twin in one 2-CPU container on
the desktop, redsim on the laptop.

| Gate | Set | Result |
|---|---|---|
| Line for line with redsim's `probe --walk tree` (every field but `simulated` and `seconds`, and the `fewer` lines) | twin, k = 2 (40 draws), 3 (8), 4 (6) | 0 draws differ; at k = 4: 430,090 leaves, 39,640,971 covered, 112,829,115 filtered, 203,761 hits |
| Kernel = twin (`cmp` of the output lines) | GPU, k = 2 (40 draws), 3 (20), 4 (6), with verdict hashes | identical |
| Tree hits = affine hits minus the support-filtered, covered + filtered = space | GPU tree against the GPU affine walk's verdict of every candidate (`--outcomes`), k = 2 (40 draws, 201,640 candidates), 3 (20, 7,158,220), 4 (6, 152,470,086) | 0 draws differ: filtered count, hits, the exact hit set, fail-tick histogram and verdict hash |
| Metamorphic (a verdict with holes pending must hold for any letters there, through the same frames) | GPU, 2 x 1,000,000 tests at k = 4; twin on the first 50,000 of each (`cmp`); twin on `g3_fuzz`'s seven profiles, 33,600 tests | 0 differ (282,210 verdicts with pending holes per million on the GPU); GPU = twin |
| Chunks of a stopped and resumed draw add up to the whole draw | GPU, k = 4, draws 0-3, 2-4 chunks each | equal |
| G3 S1 (`g3_s1.sh`, unchanged) | affine kernel = twin on c1m and c2m, whole, chunked and refill | identical; S1's stream bench, master's `g3.h` against this one interleaved: 1.074-1.084e6/s against 1.078-1.082e6/s, same checksum |

The k = 4 hit sets were expanded pattern by pattern to their legal completions and compared with the
affine walk's hits as a set.
