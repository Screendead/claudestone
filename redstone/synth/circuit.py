"""Boolean circuits that fold constants: with Python bools as inputs every gate returns a bool
(the circuit is evaluated), with variables it grows a CNF (Tseitin, hash-consed AND gates).

A literal is True, False or a nonzero int other than 1 and -1 (1 == True in Python, so
variable 1 is never made).
"""


class Circuit:
    def __init__(self):
        self.n = 1
        self.clauses = []
        self._and = {}

    def var(self):
        self.n += 1
        return self.n

    def and_(self, xs):
        key = tuple(sorted(set(xs)))
        if len(key) == 1:
            return key[0]
        got = self._and.get(key)
        if got is not None:
            return got
        have = set(key)
        if any(-x in have for x in key):
            return False
        v = self.var()
        self._and[key] = v
        for x in key:
            self.clauses.append((-v, x))
        self.clauses.append((v,) + tuple(-x for x in key))
        return v

    def evaluate(self, inputs):
        """Every variable's value given the input variables' ({var: bool}): gates are made in order."""
        val = dict(inputs)
        for key, v in self._and.items():
            val[v] = all(val[x] if x > 0 else not val[-x] for x in key)
        return val

    def require(self, x):
        if x is True:
            return
        self.clauses.append(() if x is False else (x,))


CIRCUIT = Circuit()


def use(circuit):
    global CIRCUIT
    CIRCUIT = circuit
    return circuit


def Not(x):
    if x is True:
        return False
    if x is False:
        return True
    return -x


def And(*xs):
    out = []
    for x in xs:
        if x is False:
            return False
        if x is not True:
            out.append(x)
    if not out:
        return True
    if len(out) == 1:
        return out[0]
    return CIRCUIT.and_(out)


def Or(*xs):
    out = []
    for x in xs:
        if x is True:
            return True
        if x is not False:
            out.append(-x)
    if not out:
        return False
    if len(out) == 1:
        return -out[0]
    r = CIRCUIT.and_(out)
    return True if r is False else -r


def Xor(a, b):
    if a is True:
        return Not(b)
    if a is False:
        return b
    if b is True:
        return Not(a)
    if b is False:
        return a
    return Or(And(a, -b), And(-a, b))


def Ite(c, a, b):
    if c is True:
        return a
    if c is False:
        return b
    return Or(And(c, a), And(Not(c), b))


def MoreThanOne(xs):
    """Whether two or more of xs hold."""
    seen, bad = False, False
    for x in xs:
        if x is False:
            continue
        bad = Or(bad, And(seen, x))
        seen = Or(seen, x)
    return bad


# Bit vectors: lists of literals, least significant first.

def bv(n, width):
    return [bool(n >> i & 1) for i in range(width)]


def bv_lt(a, b):
    lt = False
    for x, y in zip(a, b):
        lt = Or(And(Not(x), y), And(Not(Xor(x, y)), lt))
    return lt


def bv_eq(a, b):
    return And(*[Not(Xor(x, y)) for x, y in zip(a, b)])


def bv_ite(c, a, b):
    return [Ite(c, x, y) for x, y in zip(a, b)]


def bv_inc(a):
    out, carry = [], True
    for x in a:
        out.append(Xor(x, carry))
        carry = And(x, carry)
    return out


def bv_pick(pairs, width):
    """The bits of the one pair whose literal holds (all False if none does)."""
    return [Or(*[And(lit, bits[i]) for lit, bits in pairs]) for i in range(width)]


def select_min(items):
    """items: [(id, lit, bits)]. Returns ({id: it is the least of those whose lit holds}, any holds, two are least)."""
    items = [it for it in items if it[1] is not False]
    if not items:
        return {}, False, False
    have, m = items[0][1], items[0][2]
    for _, lit, bits in items[1:]:
        better = And(lit, Or(Not(have), bv_lt(bits, m)))
        m = bv_ite(better, bits, m)
        have = Or(have, lit)
    act = {i: And(lit, bv_eq(bits, m)) for i, lit, bits in items}
    return act, have, MoreThanOne(list(act.values()))
