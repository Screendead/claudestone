#!/bin/sh
# redsim's tests, at low priority. Needs cargo, java and the repo's server/ (the JVM oracle test).
cd "$(dirname "$0")" || exit 1
command -v cargo >/dev/null || { echo "redsim/check.sh: no cargo; skipped" >&2; exit 0; }
exec nice -n 10 cargo test --release --quiet
