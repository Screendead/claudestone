# G3 S1 on the GPU, in one remote_run (one wait for the GPU lock), run inside g3run/ by run.sh (which builds
# ./g3_twin first): kernel = twin on c1m.txt and c2m.txt, whole and chunked, then the stream bench.
#   python -m scripts.remote_run gpu/g3run --gpus --jobs 2 --memory 4g -- sh run.sh sh g3_s1.sh
# A failed step does not stop the later ones.
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv
T=$(nproc)
for c in c1m c2m; do
  echo "== twin verify $c, $T threads"
  ./g3_twin verify case.g3 $c.txt $T twin_$c.bin
done
echo '== kernel = twin, c1m: one launch'
python3 g3_gpu.py verify case.g3 c1m.txt gpu.bin && cmp gpu.bin twin_c1m.bin && echo 'cmp c1m one launch: identical'
for ch in 671744 250000; do
  echo "== kernel = twin, c1m: chunk $ch"
  python3 g3_gpu.py verify case.g3 c1m.txt gpu.bin --chunk $ch && cmp gpu.bin twin_c1m.bin && echo "cmp c1m chunk $ch: identical"
done
echo '== kernel = twin, c1m: refill, chunk 671744'
python3 g3_gpu.py verify case.g3 c1m.txt gpu.bin --sched refill --block 128 --blocks-per-sm 8 --chunk 671744 && cmp gpu.bin twin_c1m.bin && echo 'cmp c1m refill chunk: identical'
echo '== kernel = twin, c2m: chunk 671744'
python3 g3_gpu.py verify case.g3 c2m.txt gpu.bin --chunk 671744 && cmp gpu.bin twin_c2m.bin && echo 'cmp c2m chunk 671744: identical'
echo '== bench, 2,000,000 stream'
python3 g3_gpu.py bench case.g3 c2m.txt --reps 3 --block 512 --blocks-per-sm 16 --chunk 0,1343488,1000000,671744,500000,335872,250000
python3 g3_gpu.py bench case.g3 c2m.txt --reps 3 --block 256 --blocks-per-sm 24 --chunk 0,503808,251904
python3 g3_gpu.py bench case.g3 c1m.txt --reps 3 --block 512 --blocks-per-sm 16 --chunk 0,671744
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv
rm -f gpu.bin twin_c1m.bin twin_c2m.bin
