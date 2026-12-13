"""SNBT (stringified NBT, Minecraft 1.20.1 grammar) with spans.

The tree uses the same node classes as `drl.nbt` (Compound, List, Str), so the
slot walker runs on both. Each node's `start`/`end` are offsets into the text.
Strings remember their quote character (None for unquoted).
"""
from __future__ import annotations

import re

from .nbt import Compound, List, Str

UNQUOTED_OK = re.compile(r"[0-9A-Za-z_\-.+]+")
_NUMBER = re.compile(
    r"[-+]?(?:[0-9]+[.]?|[0-9]*[.][0-9]+)(?:e[-+]?[0-9]+)?[dbfsl]?$", re.I)


class SStr(Str):
    __slots__ = ("quote",)

    def __init__(self, value, start, end, quote):
        super().__init__(value, start, end)
        self.quote = quote


class Lit:
    """Unquoted non-string scalar (number, boolean) kept as raw text."""
    __slots__ = ("raw", "start", "end")
    tag = -2

    def __init__(self, raw, start, end):
        self.raw, self.start, self.end = raw, start, end

    def __repr__(self):
        return f"Lit({self.raw})"


class SNBTError(ValueError):
    pass


class Parser:
    def __init__(self, text, pos=0):
        self.s, self.p = text, pos

    def ws(self):
        s, p = self.s, self.p
        while p < len(s) and s[p] in " \t\r\n":
            p += 1
        self.p = p

    def peek(self):
        return self.s[self.p] if self.p < len(self.s) else ""

    def expect(self, ch):
        self.ws()
        if self.peek() != ch:
            raise SNBTError(f"expected {ch!r} at {self.p}: {self.s[self.p:self.p + 30]!r}")
        self.p += 1

    def quoted(self):
        s = self.s
        q = s[self.p]
        start = self.p
        p = self.p + 1
        out = []
        while True:
            if p >= len(s):
                raise SNBTError(f"unterminated string at {start}")
            c = s[p]
            if c == "\\":
                if p + 1 >= len(s):
                    raise SNBTError("dangling escape")
                out.append(s[p + 1])
                p += 2
                continue
            if c == q:
                p += 1
                break
            out.append(c)
            p += 1
        self.p = p
        return "".join(out), start, p, q

    def unquoted(self):
        m = UNQUOTED_OK.match(self.s, self.p)
        if not m:
            raise SNBTError(f"expected value at {self.p}: {self.s[self.p:self.p + 30]!r}")
        self.p = m.end()
        return m.group(0), m.start(), m.end()

    def key(self):
        self.ws()
        if self.peek() in "\"'":
            v, _s, _e, _q = self.quoted()
            return v
        v, _s, _e = self.unquoted()
        return v

    def value(self):
        self.ws()
        c = self.peek()
        if c == "{":
            return self.compound()
        if c == "[":
            return self.list_or_array()
        if c in "\"'":
            v, s, e, q = self.quoted()
            return SStr(v, s, e, q)
        raw, s, e = self.unquoted()
        if _NUMBER.match(raw) or raw in ("true", "false"):
            return Lit(raw, s, e)
        return SStr(raw, s, e, None)

    def compound(self):
        d = Compound()
        d.start = self.p
        self.p += 1
        self.ws()
        while self.peek() != "}":
            k = self.key()
            self.expect(":")
            d[k] = self.value()
            self.ws()
            if self.peek() == ",":
                self.p += 1
                self.ws()
                continue
            break
        self.expect("}")
        d.end = self.p
        return d

    def list_or_array(self):
        lst = List()
        lst.start = self.p
        lst.etype = None
        s = self.s
        if self.p + 2 < len(s) and s[self.p + 1] in "BIL" and s[self.p + 2] == ";":
            lst.etype = "array:" + s[self.p + 1]
            self.p += 3
        else:
            self.p += 1
        self.ws()
        while self.peek() != "]":
            lst.append(self.value())
            self.ws()
            if self.peek() == ",":
                self.p += 1
                self.ws()
                continue
            break
        self.expect("]")
        lst.end = self.p
        return lst


def parse(text, pos=0):
    """Parse one SNBT value starting at `pos`; returns (node, end_pos)."""
    p = Parser(text, pos)
    node = p.value()
    return node, p.p


def parse_all(text):
    node, end = parse(text)
    if text[end:].strip():
        raise SNBTError(f"trailing text after SNBT at {end}")
    return node


def quote(value: str, prefer=None) -> str:
    """SNBT string literal. Keeps `prefer` quote when given; escapes \\ and the quote."""
    q = prefer
    if q is None:
        if UNQUOTED_OK.fullmatch(value) and not _NUMBER.match(value) and value not in ("true", "false"):
            return value
        q = "'" if ('"' in value and "'" not in value) else '"'
    return q + value.replace("\\", "\\\\").replace(q, "\\" + q) + q


def walk_strings(node, path=()):
    """Yield (path, SStr) for every string (audit sweep)."""
    if isinstance(node, Compound):
        for k, v in node.items():
            yield from walk_strings(v, path + (k,))
    elif isinstance(node, List):
        for i, v in enumerate(node):
            yield from walk_strings(v, path + (i,))
    elif isinstance(node, SStr):
        yield path, node


def splice(text, edits):
    """Apply [(start, end, new_text)] to text."""
    if not edits:
        return text
    out, pos = [], 0
    for s, e, nt in sorted(edits, key=lambda x: x[0]):
        if s < pos:
            raise ValueError("overlapping text edits")
        out.append(text[pos:s])
        out.append(nt)
        pos = e
    out.append(text[pos:])
    return "".join(out)
