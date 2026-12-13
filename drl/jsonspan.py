"""JSON parser that records spans, for byte-exact substitution of string values.

Objects are `JObj` (dict of key -> node, key order kept), arrays `JArr`
(list), strings `JStr` (decoded value plus the raw literal), other scalars
`JLit`. Leniency matches what Minecraft data actually contains: single-quoted
strings and unquoted literals are accepted (Gson lenient mode).
"""
from __future__ import annotations

import re

_LIT = re.compile(r"[^\s,:\]\}\[\{\"']+")
_UESC = re.compile(r"\\u([0-9a-fA-F]{4})")
_ESC = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


class JObj(dict):
    __slots__ = ("start", "end")


class JArr(list):
    __slots__ = ("start", "end")


class JStr:
    __slots__ = ("value", "start", "end", "raw")

    def __init__(self, value, start, end, raw):
        self.value, self.start, self.end, self.raw = value, start, end, raw

    def __repr__(self):
        return f"JStr({self.value!r})"


class JLit:
    __slots__ = ("raw", "start", "end")

    def __init__(self, raw, start, end):
        self.raw, self.start, self.end = raw, start, end

    @property
    def value(self):
        r = self.raw
        if r == "true":
            return True
        if r == "false":
            return False
        if r == "null":
            return None
        try:
            return int(r)
        except ValueError:
            try:
                return float(r)
            except ValueError:
                return r

    def __repr__(self):
        return f"JLit({self.raw})"


class JSONSpanError(ValueError):
    pass


class _P:
    __slots__ = ("s", "p", "lenient_used")

    def __init__(self, s, p):
        self.s, self.p, self.lenient_used = s, p, False

    def ws(self):
        s, p = self.s, self.p
        n = len(s)
        while p < n and s[p] in " \t\r\n":
            p += 1
        self.p = p

    def value(self):
        self.ws()
        if self.p >= len(self.s):
            raise JSONSpanError("unexpected end")
        c = self.s[self.p]
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        if c == '"' or c == "'":
            if c == "'":
                self.lenient_used = True
            return self.string()
        m = _LIT.match(self.s, self.p)
        if not m:
            raise JSONSpanError(f"bad value at {self.p}: {self.s[self.p:self.p + 20]!r}")
        raw = m.group(0)
        if raw not in ("true", "false", "null") and not re.fullmatch(r"-?\d+(\.\d+)?([eE][-+]?\d+)?", raw):
            self.lenient_used = True
            self.p = m.end()
            return JStr(raw, m.start(), m.end(), raw)
        self.p = m.end()
        return JLit(raw, m.start(), m.end())

    def string(self):
        s = self.s
        q = s[self.p]
        start = self.p
        p = start + 1
        out = []
        n = len(s)
        while True:
            if p >= n:
                raise JSONSpanError(f"unterminated string at {start}")
            c = s[p]
            if c == q:
                p += 1
                break
            if c == "\\":
                e = s[p + 1] if p + 1 < n else ""
                if e == "u":
                    out.append(chr(int(s[p + 2:p + 6], 16)))
                    p += 6
                    continue
                if e in _ESC:
                    out.append(_ESC[e])
                elif e == "'":
                    out.append("'")
                else:
                    raise JSONSpanError(f"bad escape \\{e} at {p}")
                p += 2
                continue
            out.append(c)
            p += 1
        self.p = p
        # join surrogate pairs produced by 😀 escapes
        val = "".join(out)
        if any("\ud800" <= ch <= "\udfff" for ch in val):
            val = val.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        return JStr(val, start, p, s[start:p])

    def obj(self):
        o = JObj()
        o.start = self.p
        self.p += 1
        self.ws()
        if self.s[self.p:self.p + 1] == "}":
            self.p += 1
            o.end = self.p
            return o
        while True:
            self.ws()
            k = self.value()
            if not isinstance(k, JStr):
                raise JSONSpanError(f"bad key at {self.p}")
            self.ws()
            if self.s[self.p:self.p + 1] not in (":", "="):
                raise JSONSpanError(f"expected ':' at {self.p}")
            self.p += 1
            o[k.value] = self.value()
            self.ws()
            c = self.s[self.p:self.p + 1]
            if c in (",", ";"):
                self.p += 1
                self.ws()
                if self.s[self.p:self.p + 1] == "}":
                    self.lenient_used = True
                    self.p += 1
                    break
                continue
            if c == "}":
                self.p += 1
                break
            raise JSONSpanError(f"expected ',' or '}}' at {self.p}: {self.s[self.p:self.p + 20]!r}")
        o.end = self.p
        return o

    def arr(self):
        a = JArr()
        a.start = self.p
        self.p += 1
        self.ws()
        if self.s[self.p:self.p + 1] == "]":
            self.p += 1
            a.end = self.p
            return a
        while True:
            a.append(self.value())
            self.ws()
            c = self.s[self.p:self.p + 1]
            if c == ",":
                self.p += 1
                self.ws()
                if self.s[self.p:self.p + 1] == "]":
                    self.lenient_used = True
                    self.p += 1
                    break
                continue
            if c == "]":
                self.p += 1
                break
            raise JSONSpanError(f"expected ',' or ']' at {self.p}")
        a.end = self.p
        return a


def parse(text, pos=0):
    """Parse one JSON value at `pos`. Returns (node, end, lenient_used)."""
    p = _P(text, pos)
    node = p.value()
    return node, p.p, p.lenient_used


def parse_all(text):
    node, end, lenient = parse(text)
    if text[end:].strip():
        raise JSONSpanError(f"trailing text at {end}")
    return node, lenient


def quote(value: str, like_raw: str | None = None) -> str:
    """JSON string literal for `value`.

    Cyrillic and other non-ASCII text is written as is. When the literal it
    replaces wrote section signs as \\u00a7, they are written that way again.
    """
    q = '"'
    if like_raw and like_raw.startswith("'"):
        q = "'"
    # characters the replaced literal wrote as \uXXXX are written that way again
    escaped = {chr(int(h, 16)) for h in _UESC.findall(like_raw)} if like_raw and "\\u" in like_raw else set()
    out = [q]
    for ch in value:
        o = ord(ch)
        if ch == q or ch == "\\":
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif o < 0x20:
            out.append(f"\\u{o:04x}")
        elif ch in escaped:
            out.append(f"\\u{o:04x}")
        elif 0xD800 <= o <= 0xDFFF:
            out.append(f"\\u{o:04x}")
        else:
            out.append(ch)
    out.append(q)
    return "".join(out)


def to_py(node):
    if isinstance(node, JObj):
        return {k: to_py(v) for k, v in node.items()}
    if isinstance(node, JArr):
        return [to_py(v) for v in node]
    if isinstance(node, JStr):
        return node.value
    if isinstance(node, JLit):
        return node.value
    return node
