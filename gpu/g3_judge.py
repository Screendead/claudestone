"""Twin against redsim: `g3ref judge` and `g3_twin judge` files of the same candidates (the original door
first), compared frame by frame. A run redsim refused is skipped; a run the twin flagged is compared up to
the frame it flagged.

  python3 gpu/g3_judge.py REDSIM.bin TWIN.bin FRAMES"""
import struct
import sys

REFUSED, FLAGGED = 2**64 - 1, 2**64 - 2
a, b = open(sys.argv[1], 'rb').read(), open(sys.argv[2], 'rb').read()
nf = int(sys.argv[3])
if len(a) != len(b): raise SystemExit('the two files cover different runs')
n = len(a) // 8
A, B = struct.unpack(f'<{n}Q', a), struct.unpack(f'<{n}Q', b)
differ, flagged, refused, agree = [], 0, 0, 0
for r in range(n // nf):
    ra, rb = A[r * nf:(r + 1) * nf], B[r * nf:(r + 1) * nf]
    if ra[0] == REFUSED: refused += 1; continue
    fl = rb.index(FLAGGED) if FLAGGED in rb else nf
    flagged += fl < nf
    d = [f for f in range(fl) if ra[f] != rb[f]]
    if d: differ.append((r - 1, d[0], fl))
    else: agree += 1
print('runs', n // nf, 'agree', agree, 'flagged', flagged, 'refused by redsim', refused, 'differ', len(differ))
print('first differences (candidate, frame, flag frame):', differ[:20])
sys.exit(1 if differ else 0)
