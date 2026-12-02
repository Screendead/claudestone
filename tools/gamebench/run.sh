#!/bin/sh
# Compile GameBench against the real 26.3 server classes and run it at Jack's load level:
#   tools/gamebench/run.sh serve <universe> <server.properties>
#   tools/gamebench/run.sh bench <universe> <server.properties> <case> <warm> <runs> [clear|flush] [all|overworld] [frames-out]
# SERVER: the checkout's server/ (server.jar's versions/ and libraries/); JAVA_OPTS: extra JVM flags.
set -e
here=$(cd "$(dirname "$0")" && pwd)
server=${SERVER:-$here/../../server}
java_home=${JAVA_HOME:-/opt/homebrew/opt/openjdk}
cp="$server/versions/26.3/server-26.3.jar:$(find "$server/libraries" -name '*.jar' | tr '\n' ':')"
out=$here/target
mkdir -p "$out"
if [ ! -f "$out/GameBench.class" ] || [ "$here/GameBench.java" -nt "$out/GameBench.class" ]; then
  "$java_home/bin/javac" -nowarn -d "$out" -cp "$cp" "$here/GameBench.java" "$here/GameBenchMain.java" 2>&1 | grep -v '^Picked up' || true
fi
level=$(cat "$HOME/Library/Application Support/ClaudeThrottle/level" 2>/dev/null || echo full)
case $level in
  gentle) prefix="nice -n 10 taskpolicy -c utility -d utility" ;;
  background) prefix="taskpolicy -b" ;;
  paused) echo "load level is paused" >&2; exit 3 ;;
  *) prefix="" ;;
esac
exec $prefix "$java_home/bin/java" -Xmx${XMX:-2g} $JAVA_OPTS -cp "$out:$cp" GameBenchMain "$@"
