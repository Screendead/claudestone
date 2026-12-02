"""Finds the pulse train of door_3x3_motion on an abstract model: python sketches/door/door_3x3_words.py
The centre column is five cells (the one under the doorway, the three doorway cells, the one above) and a
parking cell beside the lowest. Each op is one 2 gt pulse on a resting sticky piston, which pushes a block
at +1 to +2 and leaves it, or fetches a block from +2: a (the lower piston moves the upper one up or down),
b (the upper piston, wherever it stands), s (the side piston), t (the top piston). A word toggles if it
takes a closed column to an open one and that open one back. Prints the shortest."""
import itertools, sys
# state: (bhigh, occ tuple for cells 2..6, park)
def step(st, op):
    bh, occ, park = st
    occ = list(occ)  # index i -> cell y=i+2 ; blocks only (B separately)
    def cell(y): return occ[y-2]
    def push_up(y0):  # push contiguous stack starting at y0 up one
        y = y0
        while y <= 6 and cell(y): y += 1
        if y > 6: return False
        for k in range(y, y0, -1): occ[k-2] = occ[k-3]
        occ[y0-2] = 0
        return True
    if op == 'a':
        if not bh:
            if cell(2):
                if not push_up(2): return st  # blocked: nothing
            bh = 1
        else:
            bh = 0
    elif op == 'b':
        base = 3 if bh else 2
        if cell(base):
            push_up(base)
        elif base+1 <= 6 and cell(base+1):
            occ[base-2] = 1; occ[base-1] = 0
    elif op == 't':
        if cell(6):
            y = 6
            lim = 3 if bh else 2
            while y >= lim and cell(y): y -= 1
            if y >= lim:
                for k in range(y, 6): occ[k-2] = occ[k-1]
                occ[4] = 0
        elif cell(5):
            occ[4] = 1; occ[3] = 0
    elif op == 's':
        if park:
            if not bh and not cell(2):
                park = 0; occ[0] = 1
        elif bh:
            return None
        elif cell(2):
            park = 1; occ[0] = 0
    return (bh, tuple(occ), park)
def run(st, w):
    for op in w:
        st = step(st, op)
        if st is None: return None
    return st
closed = lambda s: s[1][1] and s[1][2] and s[1][3]
opened = lambda s: not (s[1][1] or s[1][2] or s[1][3])
states = [(bh, occ, p) for bh in (0,1) for occ in itertools.product((0,1), repeat=5) for p in (0,1)
          if sum(occ)+p == 3 and not (bh and occ[0])]
Ks = [s for s in states if closed(s)]
if __name__ == "__main__":
    found = 0
    for n in range(1, 10):
        for w in itertools.product('abst', repeat=n):
            for K in Ks:
                O = run(K, w)
                if O and opened(O) and run(O, w) == K:
                    print(''.join(w), K, O); found += 1
        if found: break
