"""The `data` command on SimRig: SNBT, NBT paths (the subset the specs use) and the text the
server's `data get` replies with (NbtUtils.toPrettyComponent, keys in java.util.HashMap order).

A tag is a dict (compound, in insertion order), a list `("list", [...])`, an array
`("B[" | "I[" | "L[", [...])`, or a scalar `(type, value)` with type b, s16, i, l, f, d or s."""

import re


class PathError(Exception):
    pass


def parse(text: str):
    i = 0

    def ws():
        nonlocal i
        while i < len(text) and text[i].isspace():
            i += 1

    def string():
        nonlocal i
        q, i, out = text[i], i + 1, []
        while text[i] != q:
            if text[i] == "\\":
                i += 1
            out.append(text[i])
            i += 1
        i += 1
        return "".join(out)

    def word():
        nonlocal i
        j = i
        while i < len(text) and (text[i].isalnum() or text[i] in "_-.+"):
            i += 1
        return text[j:i]

    def value():
        nonlocal i
        ws()
        c = text[i]
        if c == "{":
            i += 1
            out = {}
            ws()
            while text[i] != "}":
                ws()
                key = string() if text[i] in "\"'" else word()
                ws()
                assert text[i] == ":", text
                i += 1
                out[key] = value()
                ws()
                if text[i] == ",":
                    i += 1
                ws()
            i += 1
            return out
        if c == "[":
            i += 1
            ws()
            if text[i] in "BIL" and text[i + 1] == ";":
                kind, i = text[i] + "[", i + 2
                xs = []
                ws()
                while text[i] != "]":
                    xs.append(value()[1])
                    ws()
                    if text[i] == ",":
                        i += 1
                    ws()
                i += 1
                return (kind, xs)
            xs = []
            while text[i] != "]":
                xs.append(value())
                ws()
                if text[i] == ",":
                    i += 1
                ws()
            i += 1
            return ("list", xs)
        if c in "\"'":
            return ("s", string())
        return scalar(word())

    v = value()
    ws()
    if i != len(text):
        raise PathError(f"trailing text: {text}")
    return v


def scalar(w: str):
    if w in ("true", "false"):
        return ("b", int(w == "true"))
    m = re.fullmatch(r"([-+]?\d+)([bBsSlL]?)", w)
    if m:
        return ({"b": "b", "s": "s16", "l": "l", "": "i"}[m.group(2).lower()], int(m.group(1)))
    m = re.fullmatch(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)([fFdD]?)", w)
    if m:
        return ("f" if m.group(2).lower() == "f" else "d", float(m.group(1)))
    return ("s", w)


SUFFIX = {"b": "b", "s16": "s", "i": "", "l": "L", "f": "f", "d": "d"}


def to_snbt(v) -> str:
    """SNBT for redsim's own parser."""
    if isinstance(v, dict):
        return "{" + ",".join(f'"{k}":{to_snbt(x)}' for k, x in v.items()) + "}"
    t, x = v
    if t == "list":
        return "[" + ",".join(to_snbt(e) for e in x) + "]"
    if t.endswith("["):
        return f"[{t[0]};" + ",".join(str(e) for e in x) + "]"
    if t == "s":
        return '"' + x.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return f"{_num(t, x)}{SUFFIX[t]}"


def _num(t, x):
    if t in ("f", "d"):
        s = repr(float(x))
        return s if "e" not in s else s.replace("e", "E")
    return str(x)


def _java_hash(s: str) -> int:
    h = 0
    for ch in s.encode("utf-16-be").decode("utf-16-be"):
        h = (31 * h + ord(ch)) & 0xFFFFFFFF
    return h


def hash_order(keys: list[str]) -> list[str]:
    """java.util.HashMap's iteration order for keys put in this order (no tree bins)."""
    cap = 16
    while len(keys) > cap * 3 // 4:
        cap *= 2
    def bucket(k):
        h = _java_hash(k)
        return (h ^ (h >> 16)) & (cap - 1)
    return sorted(keys, key=lambda k: (bucket(k), keys.index(k)))


SIMPLE_KEY = re.compile(r"[A-Za-z0-9._+-]+")


def pretty(v) -> str:
    """TextComponentTagVisitor's text, as `data get` prints it."""
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k if SIMPLE_KEY.fullmatch(k) else _quote(k)}: {pretty(v[k])}" for k in hash_order(list(v))) + "}"
    t, x = v
    if t == "list":
        return "[" + ", ".join(pretty(e) for e in x) + "]"
    if t.endswith("["):
        suf = {"B[": "B", "I[": "", "L[": "L"}[t]
        return f"[{t[0]}; " + ", ".join(f"{e}{suf}" for e in x) + "]"
    if t == "s":
        return _quote(x)
    return f"{_num(t, x)}{SUFFIX[t]}"


def _quote(s: str) -> str:
    """StringTag.quoteAndEscape."""
    q = "'" if '"' in s and "'" not in s else '"'
    return q + s.replace("\\", "\\\\").replace(q, "\\" + q) + q


def subset(want, have) -> bool:
    """NbtUtils.compareNbt(want, have, partial lists)."""
    if isinstance(want, dict):
        return isinstance(have, dict) and all(k in have and subset(x, have[k]) for k, x in want.items())
    if isinstance(have, dict):
        return False
    if want[0] == "list":
        return have[0] == "list" and (not want[1] and not have[1] or all(any(subset(w, h) for h in have[1]) for w in want[1]))
    if want[0] != have[0]:
        return False
    return want[1] == have[1]


_NODE = re.compile(r"""\s*(?:"([^"]*)"|([A-Za-z0-9_+-]+))""")


def path(text: str):
    """Nodes of an NBT path: ("root", filter), ("key", name), ("key_filter", name, filter),
    ("index", n), ("match", filter), ("all",)."""
    nodes, i = [], 0
    if text.startswith("{"):
        end = _balanced(text, 0, "{", "}")
        nodes.append(("root", parse(text[:end])))
        i = end
    while i < len(text):
        if text[i] == ".":
            i += 1
        if text[i] == "[":
            end = _balanced(text, i, "[", "]")
            inner = text[i + 1:end - 1].strip()
            if not inner:
                nodes.append(("all",))
            elif inner.startswith("{"):
                nodes.append(("match", parse(inner)))
            else:
                nodes.append(("index", int(inner)))
            i = end
            continue
        m = _NODE.match(text, i)
        if not m:
            raise PathError(f"path not modelled: {text}")
        name = m.group(1) if m.group(1) is not None else m.group(2)
        i = m.end()
        if i < len(text) and text[i] == "{":
            end = _balanced(text, i, "{", "}")
            nodes.append(("key_filter", name, parse(text[i:end])))
            i = end
        else:
            nodes.append(("key", name))
    return nodes


def _balanced(text, i, o, c):
    depth, q = 0, None
    for j in range(i, len(text)):
        ch = text[j]
        if q:
            if ch == q and text[j - 1] != "\\":
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == o:
            depth += 1
        elif ch == c:
            depth -= 1
            if depth == 0:
                return j + 1
    raise PathError(f"unbalanced: {text}")


def _step(node, tag):
    """The tags one node selects in `tag`, as (parent, key or index, tag)."""
    kind = node[0]
    if kind == "root":
        return [(None, None, tag)] if subset(node[1], tag) else []
    if kind in ("key", "key_filter"):
        if not isinstance(tag, dict) or node[1] not in tag:
            return []
        t = tag[node[1]]
        if kind == "key_filter" and not subset(node[2], t):
            return []
        return [(tag, node[1], t)]
    if isinstance(tag, dict) or tag[0] not in ("list", "B[", "I[", "L["):
        return []
    xs = tag[1]
    if kind == "index":
        n = node[1] if node[1] >= 0 else len(xs) + node[1]
        return [(tag, n, xs[n])] if 0 <= n < len(xs) else []
    if kind == "all":
        return [(tag, n, x) for n, x in enumerate(xs)]
    return [(tag, n, x) for n, x in enumerate(xs) if subset(node[1], x)]


def select(nodes, root):
    found = [(None, None, root)]
    for node in nodes:
        found = [r for _, _, t in found for r in _step(node, t)]
    return found


def remove(nodes, root) -> int:
    found = select(nodes, root)
    for parent, key, _ in sorted(found, key=lambda f: -f[1] if isinstance(f[1], int) else 0):
        if isinstance(parent, dict):
            del parent[key]
        elif parent is not None:
            del parent[1][key]
    return len(found)


def merge(into: dict, other: dict) -> dict:
    """CompoundTag.merge."""
    for k, v in other.items():
        if isinstance(v, dict) and isinstance(into.get(k), dict):
            merge(into[k], v)
        else:
            into[k] = _copy(v)
    return into


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if v[0] in ("list", "B[", "I[", "L["):
        return (v[0], [_copy(x) if not isinstance(x, (int, float)) else x for x in v[1]])
    return v


def same(a, b) -> bool:
    if isinstance(a, dict) or isinstance(b, dict):
        return isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if a[0] != b[0]:
        return False
    if a[0] == "list":
        return len(a[1]) == len(b[1]) and all(same(x, y) for x, y in zip(a[1], b[1]))
    return a[1] == b[1]


def copy(v):
    return _copy(v)
