#!/bin/sh
# twin/ is what remote_run uploads for the CPU side: the same headers and sources, plus ziglang for
# a C compiler (the satellite image has none). Regenerated from this folder; untracked.
set -e
cd "$(dirname "$0")"
mkdir -p twin
cp kin_expand.h sched.h sched_twin.c sched_ref.py kin_bfs_scale.c twin/
printf "ziglang\nnumpy\n" > twin/requirements.txt
cat > twin/run.sh <<'EOS'
set -e
CC="python3 -m ziglang cc"
$CC -O3 -march=native -pthread -o sched_twin sched_twin.c
$CC -O3 -march=native -o kin_bfs_scale kin_bfs_scale.c
"$@"
rm -f sched_twin kin_bfs_scale
EOS
