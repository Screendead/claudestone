"""Whether two searchers' per-draw JSON lines agree: every field `probe` prints but `seconds`, draw by draw.

    python3 gpu/probe_same.py REDSIM.jsonl G3.jsonl     prints the counts; exit 1 on any difference
"""
import json
import sys

FIELDS = ['k', 'draw', 'shard', 'shards', 'seed', 'alphabet', 'slots', 'original', 'space', 'evaluated', 'complete',
          'first_hit', 'hits', 'refused', 'hit_list', 'fail_tick']


def load(path):
    rows = [json.loads(line) for line in open(path) if line.startswith('{"k"')]
    return {(r['k'], r['seed'], r['draw']): r for r in rows}


ref, got = load(sys.argv[1]), load(sys.argv[2])
bad = [key for key in ref if key not in got or any(ref[key][f] != got[key][f] for f in FIELDS)]
bad += [key for key in got if key not in ref]
g = list(got.values())
print(f'{len(ref)} draws, {sum(r["evaluated"] for r in ref.values())} candidates, {sum(r["hits"] for r in ref.values())} hits, '
      f'{sum(r["refused"] for r in ref.values())} refused; G3 sent {sum(r.get("to_redsim", 0) for r in g)} to redsim; '
      f'{len(bad)} draws differ' + (f': {bad[:5]}' if bad else ''))
sys.exit(1 if bad else 0)
