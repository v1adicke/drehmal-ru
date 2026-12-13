"""Translation memory: l10n/tm/*.jsonl, l10n/overrides.jsonl, l10n/keep.jsonl, l10n/ledger.jsonl.

An entry is {"id", "kind", "ru", ...}; `id` is `engine.unit_key(kind, src)`, a hash of the
English source. The English itself is not part of the published data: the engine finds a
string by hashing the text it meets in the map, and maintainer commands that show or check
the English take it from work/units.jsonl (`with_src`). Overrides (manual fixes) win over
the TM. Units that stay as the map has them (names of things, lines in the map's own language)
are listed by id in keep.jsonl, which wins over both; a published row never repeats the English.
The engine renders TM Russian and records every unit it could not find.
"""
from __future__ import annotations

import glob
import json
import os
from collections import Counter, defaultdict

from . import fit as F
from . import paths
from .engine import Engine, unit_key
from .rewrite import flatten_unit

INTERNAL_ROLES = frozenset({"objective", "last_output", "team"})


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def digest(tm):
    """Fingerprint of the effective TM (ids and Russian), to tie a save update to its build."""
    import hashlib
    h = hashlib.sha1()
    for i in sorted(tm):
        h.update(json.dumps([i, tm[i]["ru"]], ensure_ascii=False).encode())
    return h.hexdigest()


def load_tm(l10n=None):
    """id -> entry of every unit with a Russian rendering (the kept ones are not in it)."""
    l10n = l10n or paths.L10N
    tm = {}
    for path in sorted(glob.glob(os.path.join(l10n, "tm", "*.jsonl"))):
        for e in read_jsonl(path):
            if e.get("ru") is not None:
                tm[e["id"]] = e
    for e in read_jsonl(os.path.join(l10n, "overrides.jsonl")):
        if e.get("ru") is not None:
            tm[e["id"]] = dict(e, override=True)
    for i in load_keep(l10n):
        tm.pop(i, None)
    return tm


def keep_path(l10n=None):
    return os.path.join(l10n or paths.L10N, "keep.jsonl")


def load_keep(l10n=None):
    """id -> kind of the units that stay as the map has them."""
    return {e["id"]: e["kind"] for e in read_jsonl(keep_path(l10n))}


def with_keep(tm, units):
    """The TM plus the kept units as entries rendering their own English (maintainer commands that
    plan, count or check translation treat them as done); `units` carry the English."""
    keep = load_keep()
    out = dict(tm)
    for u in units:
        if u["id"] in keep:
            out[u["id"]] = {"id": u["id"], "kind": u["kind"], "ru": u["src"], "keep": True}
    return out


def with_src(tm, units=None):
    """The TM with each entry's English source (None where the units lack it), for maintainer
    commands; `units` defaults to work/units.jsonl."""
    if units is None:
        from .extract import require_units
        units = require_units()
    src = {u["id"]: u.get("src") for u in units}
    return {i: dict(e, src=src.get(i)) for i, e in tm.items()}


def name_map(units, translate):
    """flat English name -> flat Russian name, from every unit used as a name.

    `translate(unit_src)` gives the Russian unit text or None. Returns
    (mapping, conflicts) where conflicts lists English names with two renderings.
    """
    seen = defaultdict(set)
    for u in units:
        if u["kind"] != "c" or "name" not in u["roles"]:
            continue
        ru = translate(u["src"])
        if ru is None:
            continue
        seen[flatten_unit(u["src"])].add(flatten_unit(ru))
    return _mapping(seen)


def names_from_index(index, tm):
    """name_map from the slim unit index (its `name` field) and the TM."""
    seen = defaultdict(set)
    for u in index:
        e = tm.get(u["id"]) if "name" in u else None
        if e is not None:
            seen[u["name"]].add(flatten_unit(e["ru"]))
    return _mapping(seen)


def _mapping(seen):
    mapping, conflicts = {}, {}
    for k, v in seen.items():
        if len(v) == 1:
            mapping[k] = next(iter(v))
        else:
            conflicts[k] = sorted(v)
            mapping[k] = sorted(v)[0]
    return mapping, conflicts


class TMEngine(Engine):
    def __init__(self, known_keys, tm, names, paginate=True, keep=frozenset()):
        super().__init__(known_keys)
        self.tm = tm
        self.names = names
        self.paginate = paginate
        self.keep = keep
        self.miss = Counter()

    def _get(self, kind, src, role):
        return self.by_id(kind, unit_key(kind, src), role)

    def by_id(self, kind, unit_id, role):
        """Russian of a unit known by its id (holotext panels are published without their English)."""
        e = self.tm.get(unit_id)
        if e is None:
            if role not in INTERNAL_ROLES and unit_id not in self.keep:
                self.miss[kind] += 1
            return None
        return e["ru"]

    def component(self, unit, role, ctx):
        return self._get("c", unit, role)

    def sign(self, units, ctx):
        ru = self._get("sign", list(units), "sign")
        if ru is None:
            return None
        return [r if u is not None else None for u, r in zip(units, ru)]

    def book(self, pages, ctx):
        ru = self._get("book", list(pages), "book")
        if ru is None:
            return None
        return F.paginate(ru) if self.paginate else ru

    def plain(self, text, role, ctx):
        return self._get("plain", text, role)

    def dialog(self, text, ctx):
        return self._get("dialog", text, "dialog")

    def selector_name(self, name, ctx):
        return self.names.get(name)


def from_engine(units, eng, allow=()):
    """A TM rendered by an engine (pseudo-localization), keyed like the real one."""
    from .engine import kept
    tm = {}
    ctx = {"where": "tm"}
    for u in units:
        kind, src, roles = u["kind"], u["src"], list(u.get("roles") or ["?"])
        if kind == "c":
            if allow and all(kept(src, r, allow) for r in roles):
                continue
            ru = eng.component(src, roles[0], ctx)
        elif kind == "sign":
            ru = eng.sign(src, ctx)
        elif kind == "book":
            ru = eng.book(src, ctx)
        elif kind == "dialog":
            ru = eng.dialog(src, ctx)
        else:
            ru = eng.plain(src, roles[0], ctx)
        if ru is not None:
            i = unit_key(kind, src)
            tm[i] = {"id": i, "kind": kind, "src": src, "ru": ru}
    return tm
