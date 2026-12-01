"""Iteration order of java.util.HashSet<BlockPos> / HashMap<BlockPos, V> (JDK 8+ layout).

BlockPos inherits Vec3i.hashCode: (y + z*31)*31 + x, in 32-bit arithmetic (Vec3i.java:53).
HashMap.hash spreads it as h ^ (h >>> 16); the bucket is that & (capacity - 1). A new
HashSet starts at capacity 16 and doubles when size exceeds 0.75 * capacity. Each bucket
is a list in insertion order, and a resize splits a bucket without reordering it, so the
iteration order is: by bucket under the final capacity, then by insertion. Valid while no
bucket is treeified (8+ entries in one bucket at capacity >= 64) and nothing is removed.
"""


def i32(v: int) -> int:
    v &= 0xFFFFFFFF
    return v - (1 << 32) if v & 0x80000000 else v


def pos_hash(p) -> int:
    x, y, z = p
    return i32((i32(y + i32(z * 31)) * 31) + x)


def spread(h: int) -> int:
    u = h & 0xFFFFFFFF
    return u ^ (u >> 16)


def capacity_for(n: int, initial: int = 16) -> int:
    cap = initial
    while n > cap * 3 // 4:
        cap *= 2
    return cap


def hashset_order(items, key=pos_hash, initial: int = 16) -> list:
    """The order a HashSet iterates `items`, added in this order (duplicates dropped)."""
    seen, unique = set(), []
    for it in items:
        if it not in seen:
            seen.add(it)
            unique.append(it)
    cap = capacity_for(len(unique), initial)
    return sorted(unique, key=lambda it: (spread(key(it)) & (cap - 1), unique.index(it)))
