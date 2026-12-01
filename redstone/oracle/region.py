"""Reads chunks from a saved world's region files: block states, block entities and the
pending scheduled ticks (`block_ticks`), which no command shows."""

import gzip
import hashlib
import json
import struct
import zlib
from pathlib import Path

END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTES, STRING, LIST, COMPOUND, INTS, LONGS = range(13)
_FIXED = {BYTE: ">b", SHORT: ">h", INT: ">i", LONG: ">q", FLOAT: ">f", DOUBLE: ">d"}


def _payload(kind: int, b: bytes, i: int):
    if kind in _FIXED:
        fmt = _FIXED[kind]
        size = struct.calcsize(fmt)
        return struct.unpack_from(fmt, b, i)[0], i + size
    if kind == STRING:
        (n,) = struct.unpack_from(">H", b, i)
        return b[i + 2:i + 2 + n].decode("utf-8", "replace"), i + 2 + n
    if kind in (BYTES, INTS, LONGS):
        (n,) = struct.unpack_from(">i", b, i)
        fmt = {BYTES: "b", INTS: "i", LONGS: "q"}[kind]
        return list(struct.unpack_from(f">{n}{fmt}", b, i + 4)), i + 4 + n * struct.calcsize(fmt)
    if kind == LIST:
        inner, n = struct.unpack_from(">bi", b, i)
        i += 5
        out = []
        for _ in range(n):
            value, i = _payload(inner, b, i)
            out.append(value)
        return out, i
    if kind == COMPOUND:
        out = {}
        while (inner := b[i]) != END:
            (n,) = struct.unpack_from(">H", b, i + 1)
            name = b[i + 3:i + 3 + n].decode()
            out[name], i = _payload(inner, b, i + 3 + n)
        return out, i + 1
    raise ValueError(f"NBT tag type {kind}")


def nbt(data: bytes) -> dict:
    """The root compound of binary NBT."""
    if data[0] != COMPOUND:
        raise ValueError(f"NBT root is tag type {data[0]}")
    (n,) = struct.unpack_from(">H", data, 1)
    return _payload(COMPOUND, data, 3 + n)[0]


def chunk(region_dir: Path, cx: int, cz: int) -> dict | None:
    """A chunk's NBT, or None if the region file or the chunk is absent."""
    path = region_dir / f"r.{cx >> 5}.{cz >> 5}.mca"
    if not path.exists():
        return None
    with open(path, "rb") as f:
        f.seek(4 * ((cx & 31) + (cz & 31) * 32))
        entry = struct.unpack(">I", f.read(4))[0]
        if not entry:
            return None
        f.seek((entry >> 8) * 4096)
        length, compression = struct.unpack(">IB", f.read(5))
        body = f.read(length - 1)
    if compression == 2:
        return nbt(zlib.decompress(body))
    if compression == 1:
        return nbt(gzip.decompress(body))
    if compression == 3:
        return nbt(body)
    raise ValueError(f"{path.name}: chunk {cx},{cz} uses compression type {compression}")


def region_dir(level: Path) -> Path:
    for sub in ("region", "dimensions/minecraft/overworld/region"):
        if (level / sub).is_dir():
            return level / sub
    raise FileNotFoundError(f"no overworld region folder under {level}")


def summary(level: Path, chunks: list[tuple[int, int]]) -> dict:
    """Of the given chunks: the pending block ticks ({i, p, t, x, y, z}: block, priority,
    ticks until due, position), in saved order, and a digest of block states, block entities
    and block ticks together."""
    folder = region_dir(level)
    ticks, h = [], hashlib.sha256()
    for cx, cz in chunks:
        data = chunk(folder, cx, cz)
        if data is None:
            continue
        ticks += data.get("block_ticks", [])
        kept = {"sections": [(s.get("Y"), s.get("block_states")) for s in data.get("sections", [])],
                "block_entities": data.get("block_entities", []), "block_ticks": data.get("block_ticks", [])}
        h.update(json.dumps(kept, sort_keys=True).encode())
    return {"block_ticks": ticks, "digest": h.hexdigest()}
