#!/bin/sh
# What remote_run uploads for G2: g2twin/ (the header and the twin, plus ziglang for a C compiler,
# since the satellite image has none) and g2run/ (the GPU side). Both regenerated; untracked.
set -e
cd "$(dirname "$0")"
mkdir -p g2twin g2run
cp g2.h g2_twin.c g2twin/
cp cudaenv.py requirements.txt g2.h g2_gpu.py g2run/
printf "ziglang\n" > g2twin/requirements.txt
cat > g2twin/run.sh <<'EOS'
set -e
python3 -m ziglang cc -O3 -march=native -pthread -o g2_twin g2_twin.c
"$@"
rm -f g2_twin
EOS
# g2bench/: the GPU and the twin in one --gpus container (2 CPUs), for the twin's 1-thread rate on the
# desktop next to the GPU's, and a cmp of their results there.
mkdir -p g2bench
cp cudaenv.py g2.h g2_gpu.py g2_twin.c g2_diag.sh g2bench/
cat requirements.txt > g2bench/requirements.txt; printf "ziglang\n" >> g2bench/requirements.txt
cat > g2bench/run.sh <<'EOS2'
set -e
python3 -m ziglang cc -O3 -march=native -pthread -o g2_twin g2_twin.c
"$@"
rm -f g2_twin *.bin
EOS2
