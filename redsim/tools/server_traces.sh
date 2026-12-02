#!/bin/sh
# Run each named spec's tests on one Docker satellite, one pytest process per test (a stale
# RCON connection to main's status display fails every test after the first in one process),
# writing dense traces for run_specs.py. Usage: tools/server_traces.sh dsatN plot spec...
cd "$(dirname "$0")/../.." || exit 1
sat=$1 plot=$2
shift 2
py=${PYTHON:-.venv/bin/python}
for spec in "$@"; do
    $py - "$spec" <<'PY' | while IFS= read -r t; do
import sys
from redstone import fileformat, library
for t in fileformat.load(library.path_of(sys.argv[1])).tests:
    print(t["name"])
PY
        REDSTONE_TRACE=1 REDSTONE_SERVER=$sat REDSTONE_PLOT=$plot REDSTONE_WATCH=0 \
            $py -m pytest -q -p no:cacheprovider "tests/test_library.py::test_spec[$spec::$t]" 2>&1 | tail -1 | sed "s|^|$spec::$t: |"
    done
done
