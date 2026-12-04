#!/bin/sh
# What remote_run uploads for G3: g3twin/ (the header and the twin, plus ziglang for a C compiler,
# since the satellite image has none) and g3run/ (the GPU side, with ziglang too, so the GPU's
# container can build the twin for a cmp there). Both get the case and candidates given here, as
# case.g3 and cands.txt; any further files go into both under their own names (g3_s1.sh reads c1m.txt and
# c2m.txt). Regenerated; untracked.
#   sh gpu/g3_make.sh CASE.g3 CANDS.txt [MORE...]
set -e
case=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
cands=$(cd "$(dirname "$2")" && pwd)/$(basename "$2")
shift 2
more=""
for f in "$@"; do more="$more $(cd "$(dirname "$f")" && pwd)/$(basename "$f")"; done
cd "$(dirname "$0")"
mkdir -p g3twin g3run
cp g3.h g3_twin.c g3twin/
cp cudaenv.py g3.h g3_gpu.py g3_gpu_all.sh g3_s1.sh g3_twin.c g3run/
for d in g3twin g3run; do cp "$case" $d/case.g3; cp "$cands" $d/cands.txt; for f in $more; do cp "$f" $d/; done; done
printf "ziglang\n" > g3twin/requirements.txt
cat requirements.txt > g3run/requirements.txt; printf "ziglang\n" >> g3run/requirements.txt
for d in g3twin g3run; do
cat > $d/run.sh <<'EOS'
set -e
dims=$(awk '$1 == "dims" {print "-DG3_DX=" $2 " -DG3_DY=" $3 " -DG3_DZ=" $4}' case.g3)
python3 -m ziglang cc -O3 -march=native -pthread $dims -o g3_twin g3_twin.c
"$@"
rm -f g3_twin
EOS
done
