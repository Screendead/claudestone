# One --gpus container: the 1-thread twin, the GPU against the twin (cmp), and GPU rates under
# the given g2_gpu.py option sets (each a quoted string). With a base/ dir (another g2.h and
# g2_twin.c), its twin and GPU are timed first, in the same container.
#   sh run.sh sh g2_diag.sh "" "--same" "--launch 131072"
set -e
if [ -d base ]; then
  (cd base && python3 -m ziglang cc -O3 -march=native -o g2_twin g2_twin.c && ./g2_twin bench 3e5 1 &&
   echo "== base GPU" && python3 ../g2_gpu.py bench 1e7 --reps 1 && rm -f g2_twin)
fi
./g2_twin bench 3e5 1
python3 g2_gpu.py verify 1e6
./g2_twin verify 1e6 2 twin.bin
cmp g2_gpu.bin twin.bin && echo "cmp: GPU and twin results are the same bytes"
for o in "$@"; do echo "== options: $o"; python3 g2_gpu.py bench 1e7 --reps 1 $o; done
./g2_twin bench 3e5 1
