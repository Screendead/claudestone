#!/bin/sh
# The game's probe in the satellite image (a scripts.remote_run or scripts.jobs dir staged by
# game/bench.sh: classes/ beside this script): game/run.sh probe's arguments after the universe.
#   sh probe.sh CASE --k K --draws D [--shard I/N] ...
here=$(cd "$(dirname "$0")" && pwd)
jar=$(ls /srv/versions/*/server-*.jar | head -1)
cp="$here/classes:$jar:$(find /srv/libraries -name '*.jar' | tr '\n' ':')"
u=$(mktemp -d /tmp/game.XXXXXX)
exec java -Xmx${XMX:-640m} -XX:+UseSerialGC -Dmax.bg.threads=1 -javaagent:"$here/classes/seeds.jar" -cp "$cp" GameMain probe \
  "$u" /srv/server.properties "$@"
