"""Lossless binary NBT (Java edition) with span patching.

The parser builds a light tree (`Compound`, `List`, `Str`, `Num`, `Arr`) in which
every node remembers the byte span of its payload. Changing text never
re-serialises the tree: `patch()` splices new payload bytes into the original
buffer, so every byte outside a changed span stays identical.

Strings use Java's modified UTF-8 (NUL as C0 80, supplementary characters as
surrogate pairs).
"""
from __future__ import annotations

import gzip
import struct
import zlib

END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTES, STRING, LIST, COMPOUND, INTS, LONGS = range(13)

_NUM = {BYTE: (">b", 1), SHORT: (">h", 2), INT: (">i", 4), LONG: (">q", 8), FLOAT: (">f", 4), DOUBLE: (">d", 8)}
_ARR = {BYTES: 1, INTS: 4, LONGS: 8}


def mutf8_decode(b: bytes) -> str:
    if not b:
        return ""
    try:
        # fast path: plain UTF-8 without NUL or surrogates
        if b"\xc0\x80" not in b and b"\xed" not in b:
            return b.decode("utf-8")
    except UnicodeDecodeError:
        pass
    s = b.replace(b"\xc0\x80", b"\x00").decode("utf-8", "surrogatepass")
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le")


def mutf8_encode(s: str) -> bytes:
    out = bytearray()
    for ch in s:
        c = ord(ch)
        if c == 0:
            out += b"\xc0\x80"
        elif c < 0x10000:
            out += ch.encode("utf-8", "surrogatepass")
        else:
            c -= 0x10000
            for unit in (0xD800 + (c >> 10), 0xDC00 + (c & 0x3FF)):
                out += chr(unit).encode("utf-8", "surrogatepass")
    return bytes(out)


def encode_string_payload(s: str) -> bytes:
    b = mutf8_encode(s)
    if len(b) > 0xFFFF:
        raise ValueError(f"NBT string too long ({len(b)} bytes)")
    return struct.pack(">H", len(b)) + b


class Node:
    __slots__ = ("start", "end")
    tag = -1


class Str(Node):
    __slots__ = ("value",)
    tag = STRING

    def __init__(self, value, start, end):
        self.value, self.start, self.end = value, start, end

    def __repr__(self):
        return f"Str({self.value!r})"


class Num(Node):
    __slots__ = ("value", "tag")

    def __init__(self, tag, value, start, end):
        self.tag, self.value, self.start, self.end = tag, value, start, end

    def __repr__(self):
        return f"Num({self.tag},{self.value!r})"


class Arr(Node):
    __slots__ = ("tag", "raw")

    def __init__(self, tag, raw, start, end):
        self.tag, self.raw, self.start, self.end = tag, raw, start, end


class Compound(dict):
    """dict of key -> node; `start`/`end` span the payload (entries + END byte)."""
    tag = COMPOUND
    __slots__ = ("start", "end")


class List(list):
    """list of nodes; `start`/`end` span the payload (elem type + count + elems)."""
    tag = LIST
    __slots__ = ("start", "end", "etype")


class _Reader:
    __slots__ = ("b", "p")

    def __init__(self, b, p=0):
        self.b, self.p = b, p

    def payload(self, t):
        b = self.b
        start = self.p
        if t == STRING:
            n = struct.unpack_from(">H", b, start)[0]
            self.p = start + 2 + n
            return Str(mutf8_decode(b[start + 2:self.p]), start, self.p)
        if t == COMPOUND:
            d = Compound()
            d.start = start
            p = start
            while True:
                tt = b[p]
                p += 1
                if tt == END:
                    break
                n = struct.unpack_from(">H", b, p)[0]
                k = mutf8_decode(b[p + 2:p + 2 + n])
                self.p = p + 2 + n
                d[k] = self.payload(tt)
                p = self.p
            self.p = p
            d.end = p
            return d
        if t == LIST:
            et = b[start]
            if et > 12:
                raise ValueError(f"bad list element type {et} at {start}")
            n = struct.unpack_from(">i", b, start + 1)[0]
            lst = List()
            lst.start, lst.etype = start, et
            self.p = start + 5
            for _ in range(n):
                lst.append(self.payload(et))
            lst.end = self.p
            return lst
        if t in _NUM:
            fmt, size = _NUM[t]
            self.p = start + size
            return Num(t, struct.unpack_from(fmt, b, start)[0], start, self.p)
        if t in _ARR:
            n = struct.unpack_from(">i", b, start)[0]
            self.p = start + 4 + n * _ARR[t]
            return Arr(t, b[start + 4:self.p], start, self.p)
        raise ValueError(f"bad tag type {t} at {start}")


class Doc:
    """A parsed NBT buffer: root compound plus the bytes it came from."""
    __slots__ = ("buf", "root", "root_name")

    def __init__(self, buf: bytes):
        self.buf = buf
        if not buf or buf[0] != COMPOUND:
            raise ValueError("root is not a compound")
        n = struct.unpack_from(">H", buf, 1)[0]
        self.root_name = mutf8_decode(buf[3:3 + n])
        r = _Reader(buf, 3 + n)
        self.root = r.payload(COMPOUND)
        if r.p != len(buf):
            # trailing bytes are kept verbatim by patch(); note them for callers
            pass


def parse(buf: bytes) -> Doc:
    return Doc(buf)


def patch(buf: bytes, edits) -> bytes:
    """Apply [(start, end, new_bytes)] to buf. Spans must not overlap."""
    if not edits:
        return buf
    edits = sorted(edits, key=lambda e: e[0])
    out = bytearray()
    pos = 0
    for s, e, nb in edits:
        if s < pos:
            raise ValueError("overlapping NBT edits")
        out += buf[pos:s]
        out += nb
        pos = e
    out += buf[pos:]
    return bytes(out)


def encode_string_list(values) -> bytes:
    """Payload of a TAG_List of TAG_String (for replacing a whole list)."""
    if not values:
        return bytes([END]) + struct.pack(">i", 0)
    return bytes([STRING]) + struct.pack(">i", len(values)) + b"".join(encode_string_payload(v) for v in values)


def read_file(path) -> tuple[Doc, bool]:
    """Read an NBT file; returns (doc, gzipped)."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:2] == b"\x1f\x8b":
        return parse(gzip.decompress(raw)), True
    return parse(raw), False


def gzip_bytes(data: bytes) -> bytes:
    # deterministic gzip (mtime 0)
    return gzip.compress(data, compresslevel=6, mtime=0)


def zlib_bytes(data: bytes) -> bytes:
    return zlib.compress(data, 6)


def to_py(node):
    """Plain Python view (for tests and debugging)."""
    if isinstance(node, Compound):
        return {k: to_py(v) for k, v in node.items()}
    if isinstance(node, List):
        return [to_py(v) for v in node]
    if isinstance(node, (Str, Num)):
        return node.value
    if isinstance(node, Arr):
        return ("arr", node.tag, len(node.raw))
    return node


def iter_strings(node, path=()):
    """Yield (path, Str) for every string in the tree (used by the audit sweep)."""
    if isinstance(node, Compound):
        for k, v in node.items():
            yield from iter_strings(v, path + (k,))
    elif isinstance(node, List):
        for i, v in enumerate(node):
            yield from iter_strings(v, path + (i,))
    elif isinstance(node, Str):
        yield path, node


def masked_equal(a, b, masked_ids) -> bool:
    """Typed structural equality of two trees, skipping nodes whose original id is masked.

    `masked_ids` holds id() of nodes in tree `a` whose value may differ (text slots).
    """
    if id(a) in masked_ids:
        return type(a) is type(b) or (isinstance(a, (Str, List)) and isinstance(b, (Str, List)))
    if type(a) is not type(b):
        return False
    if isinstance(a, Compound):
        if list(a.keys()) != list(b.keys()):
            return False
        return all(masked_equal(a[k], b[k], masked_ids) for k in a)
    if isinstance(a, List):
        if a.etype != b.etype or len(a) != len(b):
            return False
        return all(masked_equal(x, y, masked_ids) for x, y in zip(a, b))
    if isinstance(a, Str):
        return a.value == b.value
    if isinstance(a, Num):
        return a.tag == b.tag and (a.value == b.value or (a.value != a.value and b.value != b.value))
    if isinstance(a, Arr):
        return a.tag == b.tag and a.raw == b.raw
    return False
