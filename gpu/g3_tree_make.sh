#!/bin/sh
# Stages DIR for the tree walk's gates and speed runs on the GPU (g3_tree_gates.sh), in one remote_run:
# the G3 sources and the tree walk, both twins built there by run.sh (ziglang), redsim's probe cross-built
# for the satellite image (what G3 flags), the case as case.txt and case.g3, the S1 candidates (c1m.txt,
# c2m.txt) and redsim's support tables per k (probe --support-table, from REDSIM_TREE_PROBE: a probe with
# the tree walk; without it the gates run with every letter legal). Regenerated; untracked.
#   REDSIM_TREE_PROBE=.../probe sh gpu/g3_tree_make.sh DIR CASE.txt
#   python -m scripts.remote_run DIR --gpus --jobs 2 -- sh run.sh sh g3_tree_gates.sh
set -e
dir=$1
case=$2
mkdir -p "$dir"
dir=$(cd "$dir" && pwd)
here=$(cd "$(dirname "$0")" && pwd)
(cd "$here/../redsim" && cargo build --release --bin g3ref -q && cargo build --release --bin probe --target x86_64-unknown-linux-musl -q)
cp "$here/../redsim/target/x86_64-unknown-linux-musl/release/probe" "$dir/probe"
for f in g3.h g3_tree.h g3_twin.c g3case.py cudaenv.py g3_search.py g3draw.py g3support.py g3_tree_search.py g3_tree_gpu.py \
         g3_tree_gate.py g3_gpu.py g3_s1.sh g3_tree_gates.sh; do
  cp "$here/$f" "$dir/"
done
cp "$case" "$dir/case.txt"
git -C "$here" show origin/master:gpu/g3.h > "$dir/g3_master.h"
g3ref="$here/../redsim/target/release/g3ref"
"$g3ref" compile "$dir/case.txt" "$dir/case.g3"
"$g3ref" draw "$dir/case.txt" --k 2 --draws 1000 --budget 1000 "$dir/c1m.txt"
"$g3ref" draw "$dir/case.txt" --k 2 --draws 2000 --budget 1000 "$dir/c2m.txt"
if [ -n "$REDSIM_TREE_PROBE" ]; then
  for k in 2 3 4 6 8 10; do "$REDSIM_TREE_PROBE" "$dir/case.txt" --k $k --draws 64 --support-table > "$dir/sup$k.jsonl"; done
fi
cat "$here/requirements.txt" > "$dir/requirements.txt"
printf "ziglang\n" >> "$dir/requirements.txt"
cat > "$dir/run.sh" <<'EOS'
set -e
dims=$(awk '$1 == "dims" {print "-DG3_DX=" $2 " -DG3_DY=" $3 " -DG3_DZ=" $4}' case.g3)
python3 -m ziglang cc -O3 -march=native -pthread $dims -o g3_twin g3_twin.c
python3 -m ziglang cc -O3 -march=native -pthread -DG3_TREE -DG3_MAXK=16 $dims -o g3_tree g3_twin.c
"$@"
rm -f g3_twin g3_tree
EOS
