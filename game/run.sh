#!/bin/sh
# Compile the in-memory game against the real 26.3 server classes and run it at Jack's load level:
#   game/run.sh serve <universe> <server.properties>
#   game/run.sh probe <universe> <server.properties> CASE --k K --draws D ...   (as redsim's probe)
#   game/run.sh compile
# SERVER: a server/ with versions/ and libraries/ (default: this checkout's); JAVA_HOME; JAVA_OPTS.
set -e
here=$(cd "$(dirname "$0")" && pwd)
server=${SERVER:-$here/../server}
java_home=${JAVA_HOME:-/opt/homebrew/opt/openjdk}
[ -x "$java_home/bin/java" ] || java_home=$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")
cp="$(ls "$server"/versions/*/server-*.jar | head -1):$(find "$server/libraries" -name '*.jar' | tr '\n' ':')"
out=${GAME_CLASSES:-$here/target}
mkdir -p "$out"
stamp="$out/Game.class"
if [ ! -f "$stamp" ] || [ -n "$(find "$here" -maxdepth 1 -name '*.java' -newer "$stamp")" ]; then
  # Java 25 bytecode: the satellite image's JRE runs the same classes.
  "$java_home/bin/javac" --release 25 -nowarn -d "$out" -cp "$cp" "$here"/*.java 2>&1 | grep -v '^Picked up' >&2 || true
  printf 'Premain-Class: Seeds\n' > "$out/seeds.mf"
  (cd "$out" && "$java_home/bin/jar" cfm seeds.jar seeds.mf Seeds.class)
fi
[ "$1" = compile ] && exit 0
level=$(cat "$HOME/Library/Application Support/ClaudeThrottle/level" 2>/dev/null || echo full)
case $level in
  gentle) prefix="nice -n 10 taskpolicy -c utility -d utility" ;;
  background) prefix="taskpolicy -b" ;;
  paused) echo "load level is paused" >&2; exit 3 ;;
  *) prefix="" ;;
esac
command -v taskpolicy >/dev/null || prefix=""
# Serial GC and one background worker: idle workers otherwise spin for twice the main thread's CPU.
exec $prefix "$java_home/bin/java" -Xmx${XMX:-1g} -XX:+UseSerialGC -Dmax.bg.threads=1 -javaagent:"$out/seeds.jar" $JAVA_OPTS -cp "$out:$cp" GameMain "$@"
