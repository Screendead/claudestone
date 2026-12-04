# Everything G3 measures on the GPU, in one remote_run (one wait for the GPU lock), run inside g3run/
# by run.sh (which builds ./g3_twin first). A failed step does not stop the later ones.
#   python -m scripts.remote_run gpu/g3run --gpus --jobs 2 --memory 4g -- sh run.sh sh g3_gpu_all.sh
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv
echo '== smoke: every schedule and level on the first 4096'
python3 g3_gpu.py bench case.g3 cands.txt --limit 4096 --reps 1 --sched refill,static --level local,global
echo '== twin, 2 threads and 1 thread here'
./g3_twin verify case.g3 cands.txt 2 twin.bin
./g3_twin bench case.g3 cands.txt 1 1
for sc in refill static; do for lv in local global; do
  echo "== kernel = twin: $sc $lv"
  python3 g3_gpu.py verify case.g3 cands.txt gpu.bin --sched $sc --level $lv --block 128 --blocks-per-sm 8 && cmp gpu.bin twin.bin && echo "cmp $sc $lv: identical"
done; done
echo "== kernel = twin: the defaults"
python3 g3_gpu.py verify case.g3 cands.txt gpu.bin && cmp gpu.bin twin.bin && echo "cmp defaults: identical"
echo '== bench'
python3 g3_gpu.py bench case.g3 cands.txt --reps 2 --sched refill,static --level local,global --block 64,128,256 --blocks-per-sm 4,8
python3 g3_gpu.py bench case.g3 cands.txt --reps 2 --sched static --level local --block 128,256,512 --blocks-per-sm 4,6,8,12,16
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv
rm -f gpu.bin twin.bin
