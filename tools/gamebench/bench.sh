#!/bin/sh
# The timing matrix: each case on redsim (native) and on the in-memory game, one after the other,
# single thread, at Jack's load level, and each engine's frames compared (cmp) with the other's.
#   SERVER=<checkout>/server tools/gamebench/bench.sh <case-name>:<warm>:<runs>...
# Game flags: serial GC and one background worker (else idle workers spin for 2x the main
# thread's CPU), forceload only the case's own chunks.
here=$(cd "$(dirname "$0")" && pwd)
server=${SERVER:-$here/../../server}
cases=$here/target/cases
out=$here/target/frames
mkdir -p "$out"
u=${TMPDIR:-/tmp}/gamebench-$$
export JAVA_OPTS="${JAVA_OPTS--Dgb.margin=0 -XX:+UseSerialGC -Dmax.bg.threads=1}"
for spec in "$@"; do
  name=${spec%%:*}; rest=${spec#*:}; warm=${rest%%:*}; runs=${rest#*:}
  taskpolicy -c utility -d utility "$here/rsbench/target/release/rsbench" "$cases/$name.case" "$warm" "$runs" "$out/$name.redsim" | sed "s/^/$name /"
  "$here/run.sh" bench "$u/$name" "$server/server.properties" "$cases/$name.case" "$warm" "$runs" clear overworld "$out/$name.game" 2>/dev/null | sed "s/^/$name engine=game /"
  cmp -s "$out/$name.redsim" "$out/$name.game" && echo "$name frames identical" || echo "$name FRAMES DIFFER"
done
trash "$u" 2>/dev/null
