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
