#!/bin/sh
# Every doorway position of each box given as WxH, all cells free: one status line each.
#   sh scripts/synth_events_bounds.sh 6x3 [5x4 ...]      (WORKERS, SECONDS and PYTHON from the environment)
for box in "$@"; do
  w=${box%x*}; h=${box#*x}
  x=1; while [ "$x" -le $((w-1)) ]; do
    y=1; while [ "$y" -le $((h-1)) ]; do
      printf '%s at %s,%s: ' "$box" "$x" "$y"
      ${PYTHON:-python3} -m scripts.synth_events solve --box "$box" --at "$x,$y" --seconds "${SECONDS_EACH:-300}" \
        --workers "${WORKERS:-2}" --no-check --no-presolve 2>&1 | grep -E "^(OPTIMAL|FEASIBLE|INFEASIBLE|UNKNOWN)|^design"
      y=$((y+1)); done
    x=$((x+1)); done
done
