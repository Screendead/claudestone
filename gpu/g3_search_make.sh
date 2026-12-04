#!/bin/sh
# Stages DIR for `scripts.remote_run DIR --gpus` (or `scripts.jobs start NAME DIR --gpus`): the G3 search
# (g3.h, g3case.py, g3_search.py, cudaenv.py), redsim's probe cross-built for the satellite image (for
# what G3 flags), the resident job's scripts, and each CASE.txt with its CASE.g3 (`g3ref compile`).
#   sh gpu/g3_search_make.sh DIR CASE.txt...
set -e
dir=$1; shift
mkdir -p "$dir"
dir=$(cd "$dir" && pwd)
here=$(cd "$(dirname "$0")" && pwd)
(cd "$here/../redsim" && cargo build --release --bin g3ref -q && cargo build --release --bin probe --target x86_64-unknown-linux-musl -q)
cp "$here/../redsim/target/x86_64-unknown-linux-musl/release/probe" "$dir/probe"
cp "$here/g3.h" "$here/g3case.py" "$here/g3_search.py" "$here/cudaenv.py" "$here/g3_search_resident.py" "$here/g3_search_resident.sh" "$dir/"
cp "$here/requirements.txt" "$dir/requirements.txt"
for c in "$@"; do
  cp "$c" "$dir/"
  "$here/../redsim/target/release/g3ref" compile "$c" "$dir/$(basename "$c" .txt).g3"
done
