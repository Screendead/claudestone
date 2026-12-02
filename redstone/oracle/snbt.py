"""Reads the text `data get` prints. Typed arrays of integers take a fast path: a frame set
is megabytes of them."""

import re

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_END = re.compile(r"[,\]}]")


def parse(s: str, i: int = 0):
    """(value, index after it). Numbers lose their type suffix; bare words stay strings."""
    while s[i] == " ":
        i += 1
    c = s[i]
    if c == "{":
        out, i = {}, i + 1
        while True:
            while s[i] in " ,":
                i += 1
            if s[i] == "}":
                return out, i + 1
            if s[i] in "\"'":
                key, i = _string(s, i)
            else:
                j = s.index(":", i)
                key, i = s[i:j], j
            value, i = parse(s, i + 1)
            out[key] = value
    if c == "[":
        if s[i + 2:i + 3] == ";":
            j = s.index("]", i)
            body = s[i + 3:j].replace("b", "").replace("L", "").replace("B", "")
            return ([int(x) for x in body.split(",")] if body.strip() else []), j + 1
        out, i = [], i + 1
        while True:
            while s[i] in " ,":
                i += 1
            if s[i] == "]":
                return out, i + 1
            value, i = parse(s, i)
            out.append(value)
    if c in "\"'":
        return _string(s, i)
    j = _END.search(s, i).start()
    word = s[i:j].strip()
    m = _NUMBER.match(word)
    if m and len(word) - m.end() <= 1:
        return (float(m.group()) if any(ch in m.group() for ch in ".eE") or word[-1] in "fdFD" else int(m.group())), j
    return word, j


def _string(s: str, i: int) -> tuple[str, int]:
    quote, out, i = s[i], [], i + 1
    while s[i] != quote:
        if s[i] == "\\":
            i += 1
        out.append(s[i])
        i += 1
    return "".join(out), i + 1


def reply(text: str):
    """The value in a `data get` reply, or None when it has none (nothing at that path)."""
    _, sep, body = text.partition("contents: ")
    return parse(body)[0] if sep else None
