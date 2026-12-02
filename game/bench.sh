#!/bin/sh
# Candidates per second of the game's probe (Probe.java) and redsim's (redsim/src/bin/probe.rs)
# on the same draws of a scripts.probe case, N processes of each at once on the desktop:
#   [XMX=640m MEMORY=<container memory>] game/bench.sh CASE K DRAWS BUDGET N...
# Each N runs both engines with --shard i/N; results (one JSON line per draw and shard, with the
# game's per-candidate trace hashes) come back to game/target/remote/out/.
set -e
here=$(cd "$(dirname "$0")" && pwd)
case=$1; k=$2; draws=$3; budget=$4; shift 4
stage=$here/target/remote
mkdir -p "$stage/classes" "$stage/out"
"$here/run.sh" compile
cp "$here"/target/*.class "$here/target/seeds.jar" "$stage/classes/"
cp "$here/../redsim/target/x86_64-unknown-linux-musl/release/probe" "$stage/probe"
cp "$case" "$stage/door.case"
cp "$here/bench_inner.sh" "$stage/inner.sh"
cp "$here/probe.sh" "$stage/probe.sh"
for n in "$@"; do
  python -m scripts.remote_run "$stage" --jobs "$n" ${MEMORY:+--memory "$MEMORY"} -- sh inner.sh "$k" "$draws" "$budget" "$n" "${XMX:-640m}"
done
