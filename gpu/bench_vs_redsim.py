"""redsim against the G1 and G2 CPU twins on the same loads, one thread each: how much of a GPU
evaluator's speed comes from the model being C over fixed arrays, before any GPU.

    (cd redsim && cargo build --release --bin g2ref)
    cc -O3 -pthread -o gpu/build/g1_twin gpu/g1_twin.c && cc -O3 -pthread -o gpu/build/g2_twin gpu/g2_twin.c
    python gpu/bench_vs_redsim.py [--count 2000]

redsim: `g2ref --bench` places each case and runs its ticks and inputs, reading nothing back, and
times only that (no parsing, no output). Twins: their own `bench N 1` (generation and run, one thread).
Both run whole cases, no early exit. The twin's rate is over its own draws, redsim's over `count` of them.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import g1  # noqa: E402
import g2  # noqa: E402
import g2_authority as A  # noqa: E402


def redsim_rate(cases) -> float:
    out = subprocess.run([str(A.G2REF), "--bench"], input=A.to_ref(cases), capture_output=True, text=True, check=True).stdout
    return len(cases) / float(out.split()[-1])


def twin_rate(binary: str, n: int) -> float:
    out = subprocess.run([str(HERE / "build" / binary), "bench", str(n), "1"], capture_output=True, text=True, check=True)
    text = out.stdout + out.stderr
    rates = [float(x) for x in re.findall(r"([0-9.]+e[+-]?[0-9]+|[0-9]+\.[0-9]+)\s*(?:schedules|cases)?/s", text)]
    if not rates:
        raise SystemExit(f"no rate in {binary}'s output: {text!r}")
    return rates[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=2000)
    n = ap.parse_args().count
    origin = A.slots()[0]
    rows = [
        ("G1 door load (grid, pistons, slime, honey; 40 ticks)", "g1_twin",
         [(str(i), g1.case("door", 2, i, origin)[0]) for i in range(n)]),
        ("G2 base load (netlist wiring; 60 ticks)", "g2_twin",
         [(str(i), g2.case("base", 7, i, origin)[0]) for i in range(n)]),
    ]
    for name, binary, cases in rows:
        r, w = redsim_rate(cases), twin_rate(binary, 100 * n)
        print(f"{name}: redsim {r:,.0f}/s, twin {w:,.0f}/s, twin/redsim {w / r:.1f}x")
    return 0


if __name__ == "__main__":
    sys.exit(main())
