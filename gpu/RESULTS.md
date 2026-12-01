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
1. M13, the slime/honey kinematic evaluator (G1), with its own C twin from the same header.
   Gate: 3x its 12-thread twin, bit-identical on 10^6 cases.
2. Before running BFS beyond about 1.5e8 states: hash-table dedup (v2), or chunked
   concatenate + unique.
