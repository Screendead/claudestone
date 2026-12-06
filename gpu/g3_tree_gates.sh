# The tree walk on the GPU, in one remote_run (one wait for the GPU lock), inside the dir g3_tree_make.sh
# stages, through its run.sh (which builds ./g3_twin and ./g3_tree). Support is on where sup<k>.jsonl is
# staged. Outputs stay in the dir and come back with it. A failed gate does not stop the later ones; the
# smoke test does.
#   sh run.sh sh g3_tree_gates.sh [gates] [speed]
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv
T=$(nproc)
want() { [ -z "$WHAT" ] || case " $WHAT " in *" $1 "*) true;; *) false;; esac; }
WHAT="$*"
sup() { [ -f sup$1.jsonl ] && echo "--support sup$1.jsonl"; }
tree() {  # tree BACKEND K DRAWS OUT [more]
  b=$1; k=$2; n=$3; o=$4; shift 4
  python3 g3_search.py case.txt case.g3 --k $k --draws $n --walk tree --backend $b --twin ./g3_tree --twin-threads $T \
    $(sup $k) --probe ./probe --threads $T --keep-hits 1000000 --no-seconds "$@" > $o
}
python3 g3_tree_gate.py draws case.txt case.g3 sm.bin --k 2 --draws 2 $(sup 2)
echo '== smoke: k = 2, 2 draws, GPU = twin'
tree twin 2 2 smoke_twin.jsonl --verdict-hash && tree gpu 2 2 smoke_gpu.jsonl --verdict-hash && cmp smoke_twin.jsonl smoke_gpu.jsonl \
  && echo 'smoke: identical' || { echo 'smoke: FAILED'; exit 1; }
if want gates; then
  for kn in 2:40 3:20 4:6; do
    k=${kn%:*}; n=${kn#*:}
    echo "== gate 3, k = $k, $n draws: GPU = twin (cmp)"
    tree twin $k $n tw$k.jsonl --verdict-hash && tree gpu $k $n gp$k.jsonl --verdict-hash && cmp tw$k.jsonl gp$k.jsonl && echo "k = $k: identical"
    echo "== gate 2, k = $k: the tree against the affine walk's every candidate"
    python3 g3_search.py case.txt case.g3 --k $k --draws $n --outcomes oc --probe ./probe --threads $T > aff$k.jsonl
    python3 g3_tree_gate.py affine case.txt --k $k --draws $n --outcomes oc $(sup $k) > aft$k.jsonl
    python3 g3_tree_gate.py compare case.txt gp$k.jsonl aft$k.jsonl $(sup $k)
    rm -rf oc
  done
  echo '== resume: k = 4, draws 0-3, each stopped about four times between nodes above depth 2; the chunks against the whole draw'
  for d in 0 1 2 3; do
    tree gpu 4 1 whole$d.jsonl --first $d --verdict-hash --split-depth 2
    cap=$(python3 -c "import json; print(max(1, [json.loads(x) for x in open('whole$d.jsonl') if x.startswith('{\"walk\"')][0]['nodes'] // 4))")
    r=""; i=0; : > chunks$d.jsonl
    while :; do
      tree gpu 4 1 c.jsonl --first $d --verdict-hash --split-depth 2 --cap-nodes $cap ${r:+--resume $r}
      cat c.jsonl >> chunks$d.jsonl; i=$((i + 1))
      r=$(python3 -c "import json,sys; l=[json.loads(x) for x in open('c.jsonl') if x.startswith('{\"walk\"')][-1]; print(','.join(map(str,l['resume'])) if 'resume' in l else '')")
      [ -z "$r" ] && break
    done
    python3 - $d $i <<'EOF'
import json, sys
d, n = sys.argv[1], sys.argv[2]
w = [json.loads(x) for x in open(f'whole{d}.jsonl') if x.startswith('{"walk"')][0]
cs = [json.loads(x) for x in open(f'chunks{d}.jsonl') if x.startswith('{"walk"')]
M = (1 << 64) - 1
s = {k: sum(c[k] for c in cs) for k in ('covered', 'filtered', 'hits', 'refused', 'hit_patterns')}
s['verdict_hash'] = sum(c['verdict_hash'] for c in cs) & M
s['fail_tick'] = [sum(x) for x in zip(*(c['fail_tick'] for c in cs))]
s['hit_list'] = [h for c in cs for h in c['hit_list']]
bad = [k for k in s if s[k] != w[k]]
print(f'draw {d}: {n} chunks; ' + ('sums equal the whole draw' if not bad else f'DIFFER in {bad}'))
EOF
  done
  echo '== gate 1: metamorphic, 1,000,000 tests on the GPU per draw set; the twin on the first 50,000 (cmp)'
  for s in nosup sup; do
    if [ $s = sup ]; then python3 g3_tree_gate.py draws case.txt case.g3 dm.bin --k 4 --draws 50 $(sup 4); else python3 g3_tree_gate.py draws case.txt case.g3 dm.bin --k 4 --draws 50; fi
    python3 g3_tree_gpu.py meta case.g3 dm.bin 1000000 11 meta_gpu.bin
    ./g3_tree meta case.g3 dm.bin 50000 11 meta_twin.bin
    cmp -n 800000 meta_gpu.bin meta_twin.bin && echo "meta $s: GPU = twin on the first 50,000"
  done
  rm -f meta_gpu.bin meta_twin.bin dm.bin
  echo '== gate 4: G3 S1, unchanged'
  sh g3_s1.sh
fi
if want ab && [ -f g3_master.h ]; then
  echo "== A/B: G3 S1's stream bench, master's g3.h against this g3.h, interleaved (the GPU may be shared: compare the pairs)"
  mkdir -p ab_master ab_branch
  for d in ab_master ab_branch; do cp g3_gpu.py g3case.py cudaenv.py case.g3 c2m.txt $d/; done
  cp g3_master.h ab_master/g3.h; cp g3.h ab_branch/g3.h
  for r in 1 2 3; do
    for d in ab_master ab_branch; do
      (cd $d && python3 g3_gpu.py bench case.g3 c2m.txt --reps 1 --block 512 --blocks-per-sm 16 --chunk 671744 2>/dev/null | grep '^bench' | sed "s/^/$d: /")
    done
  done
  rm -rf ab_master ab_branch
fi
if want whole; then
  echo '== whole draws: k = 4 (16 draws, affine over the whole space too) and k = 5 (6 draws, affine 60,000,000 each), no support filter'
  python3 g3_search.py case.txt case.g3 --k 4 --draws 16 --walk tree --probe ./probe --unresolved --draw-seconds 300 --keep-hits 0 > wh_tree4.jsonl
  python3 g3_search.py case.txt case.g3 --k 4 --draws 16 --probe ./probe --threads $T --keep-hits 0 > wh_aff4.jsonl
  python3 g3_search.py case.txt case.g3 --k 5 --draws 6 --walk tree --probe ./probe --unresolved --draw-seconds 300 --keep-hits 0 > wh_tree5.jsonl
  python3 g3_search.py case.txt case.g3 --k 5 --draws 6 --budget 60000000 --probe ./probe --threads $T --keep-hits 0 > wh_aff5.jsonl
  for k in 4 5; do python3 - $k <<'EOF2'
import json, sys
k = sys.argv[1]
t = [json.loads(x) for x in open(f'wh_tree{k}.jsonl') if x.startswith('{"walk"')]
f = [json.loads(x) for x in open(f'wh_aff{k}.jsonl') if x.startswith('{"k"')]
for a, b in zip(t, f):
    c = a['covered'] + a.get('unresolved', 0)
    print(f"k = {k}, draw {a['draw']}: {'whole' if not a.get('stopped') else 'STOPPED'}, {c} in {a['leaves']} leaves ({c / a['leaves']:.4g} per leaf), "
          f"{a['seconds']:.3g} s: {c / a['seconds']:.4g} covered/s; affine {b['evaluated'] / b['seconds']:.4g}/s; {c / a['seconds'] / (b['evaluated'] / b['seconds']):.4g}x")
w = [(a, b) for a, b in zip(t, f) if not a.get('stopped')]
tt = sum(a['seconds'] for a, _ in w); ta = sum(a['space'] / (b['evaluated'] / b['seconds']) for a, b in w)
print(f'k = {k}: {len(w)} whole draws, tree {tt:.4g} s against affine {ta:.4g} s for the same spaces: {ta / tt:.4g}x; '
      f"{sum(a['space'] for a, _ in w) / sum(a['leaves'] for a, _ in w):.4g} candidates per leaf over those draws")
EOF2
  done
fi
if want speed; then
  echo '== covered per leaf, k = 4, 64 draws, no support filter (redsim prune-measure: about 10.7 per run)'
  python3 g3_search.py case.txt case.g3 --k 4 --draws 64 --walk tree --probe ./probe --threads $T --unresolved --draw-seconds 120 > cpl4.jsonl
  python3 - <<'EOF'
import json
ls = [json.loads(x) for x in open('cpl4.jsonl') if x.startswith('{"walk"')]
done = [l for l in ls if not l.get('stopped')]
c = sum(l['covered'] + l.get('unresolved', 0) for l in done); v = sum(l['leaves'] for l in done)
per = sorted((l['covered'] + l.get('unresolved', 0)) / l['leaves'] for l in done)
print(f'k = 4: {len(done)} of {len(ls)} draws walked to the end; candidates per leaf {c / v:.4g} (pooled), per draw min {per[0]:.4g}, median {per[len(per)//2]:.4g}, max {per[-1]:.4g}')
EOF
  for k in ${SPEED_K:-6 8 10}; do
    echo "== speed, k = $k, draws 0-3: tree (60 s per draw, no support filter) against affine (60,000,000 per draw)"
    python3 g3_search.py case.txt case.g3 --k $k --draws 4 --walk tree --probe ./probe --unresolved --draw-seconds 60 --keep-hits 0 > sp_tree$k.jsonl
    python3 g3_search.py case.txt case.g3 --k $k --draws 4 --budget 60000000 --probe ./probe --threads $T --keep-hits 0 > sp_aff$k.jsonl
    python3 - $k <<'EOF'
import json, sys
k = sys.argv[1]
t = [json.loads(x) for x in open(f'sp_tree{k}.jsonl') if x.startswith('{"walk"')]
f = [json.loads(x) for x in open(f'sp_aff{k}.jsonl') if '"draw"' in x and 'fewer' not in x]
for a, b in zip(t, f):
    ct = (a['covered'] + a.get('unresolved', 0)) / a['seconds']
    print(f"draw {a['draw']}: tree {ct:.4g} covered/s ({a['leaves']} leaves, {a['nodes']} nodes, covered per leaf {(a['covered'] + a.get('unresolved', 0)) / max(a['leaves'], 1):.4g}), "
          f"affine {b['evaluated'] / b['seconds']:.4g}/s: {ct / (b['evaluated'] / b['seconds']):.4g}x")
hm = len(t) / sum(a['seconds'] / max(a['covered'] + a.get('unresolved', 0), 1) for a in t)
ha = len(f) / sum(b['seconds'] / b['evaluated'] for b in f)
print(f'k = {k}: harmonic mean over draws, tree {hm:.4g} covered/s, affine {ha:.4g}/s: {hm / ha:.4g}x')
EOF
  done
  if [ -f sup6.jsonl ]; then
    echo '== speed, k = 6 with the support filter, draws 0-3'
    python3 g3_search.py case.txt case.g3 --k 6 --draws 4 --walk tree --probe ./probe --unresolved --draw-seconds 60 --keep-hits 0 --support sup6.jsonl > sp_tree6s.jsonl
    python3 -c "
import json
for l in (json.loads(x) for x in open('sp_tree6s.jsonl') if x.startswith('{\"walk\"')):
    print(f\"draw {l['draw']}: {l['covered'] / l['seconds']:.4g} covered/s, {l['filtered']} filtered, {l['leaves']} leaves\")"
  fi
fi
nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv
