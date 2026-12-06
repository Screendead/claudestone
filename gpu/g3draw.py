"""Redsim's probe (redsim/src/bin/probe.rs) on the Python side: the case's build, slots and alphabet as
probe reads them, and each draw's slots and affine walk, with no GPU. Shared by g3_search.py and the tree
walk's gates."""
M64 = (1 << 64) - 1


def rel(w):
    return tuple(int(x.lstrip('~') or 0) for x in w)


class ProbeCase:
    """cmds: [(relative position, state)], slots: build command index per slot, alpha: alphabet names in
    probe's order (each slot's own state as met, then the `alpha` lines)."""
    def __init__(self, path):
        self.cmds, self.slots, self.alpha = [], [], []
        for line in open(path):
            w = line.split()
            if not w: continue
            if w[0] == 'cmd': self.cmds.append((rel(w[2:5]), w[5]))
            elif w[0] == 'slot':
                p = rel(w[1:4])
                self.slots.append([i for i, c in enumerate(self.cmds) if c[0] == p][0])
                if w[4] not in self.alpha: self.alpha.append(w[4])
            elif w[0] == 'alpha' and w[1] not in self.alpha: self.alpha.append(w[1])
        self.air = self.alpha.index('air') if 'air' in self.alpha else -1


class Rng:
    def __init__(self, s): self.s = s & M64

    def next(self):
        self.s = (self.s + 0x9E3779B97F4A7C15) & M64
        z = self.s
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M64
        return z ^ (z >> 31)

    def below(self, n): return (self.next() * n) >> 64


def gcd(x, y):
    while y: x, y = y, x % y
    return x


class Draw:
    """probe's Draw::new: the k slots (build command indices, in build order) and the walk
    position -> (mul * position + add) mod |alphabet|^k, digit j of which is slot j's letter."""
    def __init__(self, case, k, draw, seed, every=False):
        self.k, self.a, self.draw = k, len(case.alpha), draw
        self.space = self.a ** k
        rng = Rng(seed ^ (k << 48) ^ ((draw * 0x2545F4914F6CDD1D) & M64))
        pool = list(range(len(case.slots)))
        if every:
            if k != 1: raise SystemExit('--every walks the slots one at a time')
            pool = [draw % len(case.slots)]
        chosen = []
        for _ in range(k):
            j = rng.below(len(pool))
            pool[j], pool[-1] = pool[-1], pool[j]
            chosen.append(pool.pop())
        self.cmd_of = sorted(case.slots[s] for s in chosen)
        sp = self.space
        mul = (rng.next() % max(sp, 1)) | 1
        while gcd(mul, sp) != 1: mul = (mul + 2) % max(sp, 2)
        self.mul, self.add = mul, rng.next() % max(sp, 1)
        self.inv = pow(mul, -1, sp) if sp > 1 else 0

    def digits(self, x):
        d = []
        for _ in range(self.k): d.append(x % self.a); x //= self.a
        return d

    def letters(self, pos):
        return self.digits((self.mul * pos + self.add) % self.space)

    def position(self, letters):
        idx = 0
        for x in reversed(letters): idx = idx * self.a + x
        return (idx - self.add) * self.inv % self.space
