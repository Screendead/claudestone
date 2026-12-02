#!/bin/sh
# In the satellite image (game/bench.sh): N game processes, then N redsim processes, on the same draws.
k=$1; draws=$2; budget=$3; n=$4
mkdir -p out
jar=$(ls /srv/versions/*/server-*.jar | head -1)
cp="classes:$jar:$(find /srv/libraries -name '*.jar' | tr '\n' ':')"
now() { python3 -c 'import time; print(time.time())'; }
start=$(now)
for i in $(seq 0 $((n - 1))); do
  java -Xmx640m -XX:+UseSerialGC -Dmax.bg.threads=1 -javaagent:classes/seeds.jar -cp "$cp" GameMain probe \
    /tmp/u$i /srv/server.properties door.case --k "$k" --draws "$draws" --budget "$budget" --shard "$i/$n" \
    > out/game_n${n}_$i.jsonl 2> /tmp/err$i &
done
wait
echo "game n=$n wall_s=$(python3 -c "print(round($(now) - $start, 1))")"
tail -3 /tmp/err0 | cut -c1-300
start=$(now)
for i in $(seq 0 $((n - 1))); do
  ./probe door.case --k "$k" --draws "$draws" --budget "$budget" --shard "$i/$n" > out/redsim_n${n}_$i.jsonl &
done
wait
echo "redsim n=$n wall_s=$(python3 -c "print(round($(now) - $start, 1))")"
