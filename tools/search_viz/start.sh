# The image's entry: the search's code into the data folder (/job), a first plan if there is none, every case
# compiled for G3, then the page and its Start/Stop. The log, plan.txt, cases and state.json in /job are kept.
set -e
cd /job
cp /app/search/* /job/
if [ ! -f plan.txt ]; then
  cp /app/tools/search_viz/demo/door_3x3_plane.txt /job/
  cat > plan.txt <<'EOF'
# CASE K DRAWS BUDGET, one step a line, worked in order. CASE.txt is a case file in this folder
# (python -m scripts.probe case SPEC OUT.txt --plane); the service compiles CASE.g3 from it when it starts.
door_3x3_plane 6 1000 2e8
EOF
fi
for c in *.txt; do
  grep -q '^cmd ' "$c" 2>/dev/null || continue
  ./g3ref compile "$c" "${c%.txt}.g3" || echo "start: $c does not compile; steps using it will fail" >&2
done
exec python3 -m tools.search_viz --serve /job --bind 0.0.0.0 --port 8765
