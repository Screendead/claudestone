"""javahash.hashset_order against the JVM oracle's add-only HashSet cases (target/oracle/hash.txt)."""
import sys
from javahash import hashset_order

path = sys.argv[1] if len(sys.argv) > 1 else "../target/oracle/hash.txt"
checked = skipped = 0
with open(path) as f:
    for head in f:
        kind, n = head.split()
        ops = [f.readline().split() for _ in range(int(n))]
        want = f.readline().split()
        if kind != "S" or want[0] == "=T" or any(o[0] == "-" for o in ops):
            skipped += 1
            continue
        got = ["{},{},{}".format(*p) for p in hashset_order(tuple(map(int, o[1:4])) for o in ops)]
        assert got == want[1:], (checked, got[:5], want[1:6])
        checked += 1
print(f"{checked} add-only HashSet cases match the JVM ({skipped} others skipped)")
