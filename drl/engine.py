"""Engines decide what each translation unit becomes.

- `Collector` records units and changes nothing (extraction).
- `Identity` returns every unit unchanged but forces re-encoding (codec gate).
- `Pseudo` returns fake Cyrillic of the same length (pipeline gate).
- `drl.tm.TMEngine` returns the translation memory's Russian.

Unit kinds and their TM keys:
  c       one component (names, lore lines, chat, titles, ...): src = unit text
  sign    one sign side: src = list of 4 line units (None for locked lines)
  book    one writable book: src = list of page strings
  plain   plain text (say, written book title, lang values): src = string
  dialog  boss-bar dialogue line decoded from a character array: src = string
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict

from .rewrite import MARK_RE, flatten_unit


def unit_key(kind, src):
    return kind + ":" + hashlib.sha1(json.dumps(src, ensure_ascii=False).encode()).hexdigest()[:14]


def area_of(where: str) -> str:
    """Coarse origin of a location: datapack namespace, 'world', 'lang', 'texts', ..."""
    if where.startswith("dp:"):
        parts = where[3:].split("/")
        return f"dp:{parts[0]}/{parts[2]}" if len(parts) > 2 and parts[1] == "data" else f"dp:{parts[0]}"
    head = where.split(":", 1)[0]
    if head in ("lang", "file", "bossbar", "map", "scoreboard") or head.startswith("texts"):
        return head
    return "world"


class Engine:
    force = False  # re-encode every leaf even when unchanged (codec gate)

    def __init__(self, known_keys=frozenset()):
        self.known_keys = known_keys
        self.issues = []

    def known_key(self, k):
        return k in self.known_keys

    def note_key(self, k):
        pass

    def issue(self, kind, detail, ctx):
        self.issues.append({"kind": kind, "detail": detail[:500] if isinstance(detail, str) else detail,
                            "where": ctx.get("where")})

    def component(self, unit, role, ctx) -> str | None:
        return None

    def sign(self, units, ctx) -> list | None:
        return None

    def book(self, pages, ctx) -> list | None:
        return None

    def plain(self, text, role, ctx) -> str | None:
        return None

    def dialog(self, text, ctx) -> str | None:
        return None

    def selector_name(self, name, ctx) -> str | None:
        return None


class Identity(Engine):
    force = True

    def component(self, unit, role, ctx):
        return unit

    def sign(self, units, ctx):
        return units

    def book(self, pages, ctx):
        return pages

    def plain(self, text, role, ctx):
        return text

    def dialog(self, text, ctx):
        return text

    def selector_name(self, name, ctx):
        return name


class Collector(Engine):
    """Records every unit with roles, counts and a few locations."""

    MAX_WHERE = 6

    def __init__(self, known_keys=frozenset()):
        super().__init__(known_keys)
        self.units = {}
        self.lore_blocks = Counter()
        self.selector_names = Counter()
        self.keys = Counter()

    def note_key(self, k):
        self.keys[k] += 1

    def _rec(self, kind, src, role, ctx, extra=None):
        k = unit_key(kind, src)
        u = self.units.get(k)
        if u is None:
            u = self.units[k] = {"id": k, "kind": kind, "src": src, "roles": Counter(), "n": 0, "where": [], "pos": [],
                                 "areas": []}
        u["roles"][role] += 1
        u["n"] += 1
        ar = area_of(ctx.get("where") or "")
        if ar not in u["areas"]:
            u["areas"].append(ar)
        w = ctx.get("where")
        if w and len(u["where"]) < self.MAX_WHERE and w not in u["where"]:
            u["where"].append(w)
        p = ctx.get("pos")
        if p and len(u["pos"]) < self.MAX_WHERE:
            u["pos"].append(p)
        if extra:
            for ek, ev in extra.items():
                u.setdefault(ek, ev)
        return k

    def component(self, unit, role, ctx):
        extra = {}
        if role in ("lore", "flavor") and ctx.get("line") == 0 and ctx.get("lore"):
            self.lore_blocks[(tuple(ctx["lore"]), ctx.get("item_name"))] += 1
        if ctx.get("item_name") and role in ("lore", "flavor"):
            extra["item_name"] = ctx["item_name"]
        self._rec("c", unit, role, ctx, extra)
        return None

    def sign(self, units, ctx):
        self._rec("sign", list(units), "sign", ctx)
        return None

    def book(self, pages, ctx):
        self._rec("book", list(pages), "book", ctx, {"item_name": ctx.get("item_name")})
        return None

    def plain(self, text, role, ctx):
        self._rec("plain", text, role, ctx)
        return None

    def dialog(self, text, ctx):
        self._rec("dialog", text, "dialog", ctx)
        return None

    def selector_name(self, name, ctx):
        self.selector_names[name] += 1
        return None

    # merging results of worker processes
    def export(self):
        return {
            "units": self.units,
            "lore_blocks": dict(self.lore_blocks),
            "selector_names": dict(self.selector_names),
            "keys": dict(self.keys),
            "issues": self.issues,
        }

    def merge(self, data):
        for k, u in data["units"].items():
            mine = self.units.get(k)
            if mine is None:
                self.units[k] = u
                continue
            mine["roles"].update(u["roles"])
            mine["n"] += u["n"]
            for ar in u["areas"]:
                if ar not in mine["areas"]:
                    mine["areas"].append(ar)
            for w in u["where"]:
                if len(mine["where"]) < self.MAX_WHERE and w not in mine["where"]:
                    mine["where"].append(w)
            for p in u["pos"]:
                if len(mine["pos"]) < self.MAX_WHERE:
                    mine["pos"].append(p)
            for ek in ("item_name",):
                if ek in u and ek not in mine:
                    mine[ek] = u[ek]
        self.lore_blocks.update(data["lore_blocks"])
        self.selector_names.update(data["selector_names"])
        self.keys.update(data.get("keys", {}))
        self.issues += data["issues"]


# --------------------------------------------------------------------------
# pseudo-localization

_LAT = "abcdefghijklmnopqrstuvwxyz"
_CYR = "абцдефгхийклмнопкрстуввжыз"
_MAP = {**{a: b for a, b in zip(_LAT, _CYR)}, **{a.upper(): b.upper() for a, b in zip(_LAT, _CYR)}}
# keep things the game interprets: section codes, markers, printf placeholders, selectors
_PROTECT = re.compile(r"§.|‹\d+›|%(?:\d+\$)?[sd%]|@[aeprs](?:\[[^\]]*\])?|\\n", re.S)


def pseudo(text: str) -> str:
    from .audit import fold
    text = fold(text)  # fullwidth / small-caps Latin becomes plain, as the real translation does
    out = []
    pos = 0
    for m in _PROTECT.finditer(text):
        out.append("".join(_MAP.get(c, c) for c in text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append("".join(_MAP.get(c, c) for c in text[pos:]))
    return "".join(out)


def load_unit_allow(path=None):
    """Regexes (with optional role) of units that stay English (l10n/allowlist.json 'units')."""
    import os

    from . import paths
    with open(path or os.path.join(paths.L10N, "allowlist.json"), encoding="utf-8") as f:
        data = json.load(f)
    return [(re.compile(e["text"]), e.get("role")) for e in data.get("units", [])]


def kept(unit, role, allow):
    return any(rx.search(unit) and (r is None or r == role) for rx, r in allow)


class Pseudo(Engine):
    """Same-length fake Cyrillic; names map injectively because the map is a bijection."""

    def __init__(self, known_keys=frozenset(), paginate=None, allow=None, names=None):
        super().__init__(known_keys)
        self.paginate = paginate
        self.allow = allow if allow is not None else load_unit_allow()
        self.names = names or {}

    def component(self, unit, role, ctx):
        if kept(unit, role, self.allow):
            return None
        return pseudo(unit)

    def sign(self, units, ctx):
        return [pseudo(u) if u is not None else None for u in units]

    def book(self, pages, ctx):
        out = [pseudo(p) for p in pages]
        return self.paginate(out) if self.paginate else out

    def plain(self, text, role, ctx):
        return pseudo(text)

    def dialog(self, text, ctx):
        return pseudo(text)

    def selector_name(self, name, ctx):
        return self.names.get(name)


def unit_letters(src) -> str:
    """Visible text of a unit of any kind, for detectors."""
    if isinstance(src, list):
        return "\n".join(flatten_unit(x) for x in src if x)
    return flatten_unit(src)


__all__ = ["Engine", "Identity", "Collector", "Pseudo", "pseudo", "unit_key", "unit_letters", "MARK_RE",
           "defaultdict"]
