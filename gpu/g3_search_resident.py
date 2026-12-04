"""The resident G3 search's --resume: the next chunk's arguments, from plan.txt and the job's log.

    python -m scripts.jobs start NAME DIR --gpus --jobs 2 --resume 'python3 g3_search_resident.py' -- sh g3_search_resident.sh

plan.txt in DIR, one line a step, worked in order: CASE K DRAWS BUDGET (CASE.txt and CASE.g3 in DIR,
staged by g3_search_make.sh). A step is done when its DRAWS draws have a line in the log; each chunk
prints "chunk CASE K" first, so the log says which step a draw line belongs to. A chunk killed
mid-draw prints no line for that draw, so it is run again. Prints DONE when every step is done.
"""
import json
import os

steps = [line.split() for line in open('plan.txt') if line.strip() and not line.startswith('#')]
done = {}
cur = None
log = os.environ.get('JOB_LOG')
if log and os.path.exists(log):
    for line in open(log, errors='replace'):
        if line.startswith('chunk '):
            w = line.split()
            cur = (w[1], int(w[2]))
        elif line.startswith('{"k"') and cur:
            done.setdefault(cur, set()).add(json.loads(line)['draw'])
for case, k, draws, budget in steps:
    have = done.get((case, int(k)), set())
    left = [d for d in range(int(draws)) if d not in have]
    if left:
        print(case, k, left[0], int(draws) - left[0], budget)
        break
else:
    print('DONE')
