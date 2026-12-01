#!/bin/sh
# Compile and run the oracle against the real 26.3 server classes: jvm/run.sh hash 100000 1 out.txt
set -e
here=$(cd "$(dirname "$0")" && pwd)
server=${SERVER:-$HOME/development/redstone-ai/server}
java_home=${JAVA_HOME:-/opt/homebrew/opt/openjdk}
cp="$server/versions/26.3/server-26.3.jar:$(find "$server/libraries" -name '*.jar' | tr '\n' ':')"
mkdir -p "$here/../target/jvm"
"$java_home/bin/javac" -nowarn -d "$here/../target/jvm" -cp "$cp" "$here/Oracle.java" 2>&1 | grep -v '^Picked up' || true
exec "$java_home/bin/java" -Xmx2g --add-opens java.base/java.util=ALL-UNNAMED -cp "$here/../target/jvm:$cp" Oracle "$@"
