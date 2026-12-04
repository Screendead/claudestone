#!/bin/sh
# twin/ is what remote_run uploads for the CPU side: the same headers and sources, plus ziglang for
# a C compiler (the satellite image has none); gpurun/ is the GPU side without this folder's
# build outputs. Both regenerated from this folder; untracked.
set -e
cd "$(dirname "$0")"
mkdir -p twin
cp kin_expand.h sched.h sched_twin.c sched_ref.py kin_bfs_scale.c g1.h g1_twin.c door.h door_twin.c twin/
mkdir -p gpurun
cp cudaenv.py requirements.txt g1.h g1_gpu.py g1.py door.h door.py door_gpu.py seeds/door_2x2.json seeds/door_3x3_hand.json door_matrix.sh door_resident.sh door_resident.py gpurun/
printf "ziglang\nnumpy\n" > twin/requirements.txt
cat > twin/run.sh <<'EOS'
set -e
CC="python3 -m ziglang cc"
$CC -O3 -march=native -pthread -o sched_twin sched_twin.c
$CC -O3 -march=native -o kin_bfs_scale kin_bfs_scale.c
$CC -O3 -march=native -pthread -o g1_twin g1_twin.c
$CC -O3 -march=native -pthread -DG1_PROFILE=G1_WALL -o g1_twin_wall g1_twin.c
$CC -O3 -march=native -pthread -o door_twin door_twin.c
"$@"
rm -f sched_twin kin_bfs_scale g1_twin g1_twin_wall door_twin
EOS
