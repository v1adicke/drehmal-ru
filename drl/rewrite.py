"""Text rewriting shared by every source: JSON components, commands, NBT slots.

Everything here is a pure function of the text it is given plus an `Engine`
(see `drl.engine`), which decides what each translation unit becomes. The same
code extracts (engine records units, changes nothing), pseudo-localizes and
renders the real translation.

A component's translatable leaves (text with letters, in a readable font, not
obfuscated) form one unit; leaves are separated by markers ‹1›, ‹2›, ... in
order. Leaves without letters (brackets, spaces, numbers, glyphs) stay fixed.
"""
from __future__ import annotations

import re

from . import jsonspan as J
from . import nbt as N
from . import snbt as S

MARK_RE = re.compile(r"‹(\d+)›")
OK_FONTS = {None, "minecraft:default", "default", "minecraft:uniform", "uniform"}
FMT_RE = re.compile(r"§.", re.S)
LETTER_RE = re.compile(r"[^\W\d_]")
UNQUOTED_ARG = re.compile(r"[0-9A-Za-z_\-.+]+$")
ITEM_ID = re.compile(r"(?:[a-z0-9_.\-]+:)?[a-z0-9_.\-/]+")


def has_letters(s: str) -> bool:
    return bool(LETTER_RE.search(FMT_RE.sub("", s)))


def join_segments(segs):
    return segs[0] + "".join(f"‹{i}›{s}" for i, s in enumerate(segs[1:], 1))


def split_segments(text, n):
    """Split a unit back into n segments; markers must be ‹1›..‹n-1› in order."""
    parts = MARK_RE.split(text)
    segs = [parts[0]]
    expect = 1
    for i in range(1, len(parts), 2):
        if int(parts[i]) != expect:
            raise ValueError(f"marker order: got ‹{parts[i]}›, expected ‹{expect}›")
        expect += 1
        segs.append(parts[i + 1])
    if len(segs) != n:
        raise ValueError(f"expected {n} segments, got {len(segs)}")
    return segs


def flatten_unit(unit: str) -> str:
    return MARK_RE.sub("", unit)


def ctxw(ctx, **kw):
    d = dict(ctx)
    d.update(kw)
    return d


# --------------------------------------------------------------------------
# JSON text components


def _truthy(node):
    if isinstance(node, J.JLit):
        return node.raw == "true" or node.raw == "1"
    if isinstance(node, J.JStr):
        return node.value.lower() == "true"
    return False


def _style(node, inh):
    font_ok, obf = inh
    if isinstance(node, J.JObj):
        f = node.get("font")
        if isinstance(f, J.JStr):
            font_ok = f.value in OK_FONTS
        o = node.get("obfuscated")
        if o is not None:
            obf = _truthy(o)
    return font_ok, obf


def _collect(node, inh, leaves, events, eng):
    if isinstance(node, J.JStr):
        leaves.append((node, inh))
        return
    if isinstance(node, J.JArr):
        if not node:
            return
        first = node[0]
        _collect(first, inh, leaves, events, eng)
        st = _style(first, inh)
        for x in node[1:]:
            _collect(x, st, leaves, events, eng)
        return
    if isinstance(node, J.JObj):
        st = _style(node, inh)
        t = node.get("text")
        if isinstance(t, J.JStr):
            leaves.append((t, st))
        elif "translate" in node:
            tr = node["translate"]
            if isinstance(tr, J.JStr):
                if eng.known_key(tr.value):
                    eng.note_key(tr.value)
                else:
                    leaves.append((tr, st))
            w = node.get("with")
            if isinstance(w, J.JArr):
                for x in w:
                    _collect(x, st, leaves, events, eng)
        ex = node.get("extra")
        if isinstance(ex, J.JArr):
            for x in ex:
                _collect(x, st, leaves, events, eng)
        he = node.get("hoverEvent")
        if isinstance(he, J.JObj):
            events.append(("hover", he))
        ce = node.get("clickEvent")
        if isinstance(ce, J.JObj):
            events.append(("click", ce))


def component_leaves(node, eng):
    """(translatable leaves, all ok-styled leaves, events) of a parsed component.

    Obfuscated text counts as translatable: animation frames toggle obfuscation
    on the same words, and obfuscated fragments sit inside visible words.
    """
    leaves, events = [], []
    _collect(node, (True, False), leaves, events, eng)
    ok = [lf for lf, st in leaves if st[0]]
    tl = [lf for lf in ok if has_letters(lf.value)]
    return tl, ok, events


def unit_of(node, eng):
    tl, _ok, _ev = component_leaves(node, eng)
    return join_segments([lf.value for lf in tl]) if tl else None


def leaf_edits(tl, out, unit, eng, ctx):
    if out is None or (out == unit and not eng.force):
        return []
    try:
        segs = split_segments(out, len(tl))
    except ValueError as e:
        eng.issue("segments", f"{e}: {unit!r} -> {out!r}", ctx)
        return []
    return [(lf.start, lf.end, J.quote(seg, lf.raw)) for lf, seg in zip(tl, segs) if seg != lf.value or eng.force]


def component_edits(node, role, ctx, eng):
    """Edits (spans in the text the node was parsed from) for one component."""
    tl, _ok, events = component_leaves(node, eng)
    edits = []
    if tl:
        unit = join_segments([lf.value for lf in tl])
        out = eng.component(unit, role, ctx)
        edits += leaf_edits(tl, out, unit, eng, ctx)
    for kind, ev in events:
        edits += event_edits(kind, ev, ctx, eng)
    return edits


def event_edits(kind, ev, ctx, eng):
    act = ev.get("action")
    a = act.value if isinstance(act, J.JStr) else None
    out = []
    if kind == "hover":
        if a == "show_text":
            c = ev.get("contents", ev.get("value"))
            if c is not None:
                out += component_edits(c, "hover", ctxw(ctx, via="hover"), eng)
        elif a == "show_item":
            c = ev.get("contents")
            if isinstance(c, J.JObj):
                tag = c.get("tag")
                iid = c.get("id")
                if isinstance(tag, J.JStr):
                    ictx = ctxw(ctx, item=iid.value if isinstance(iid, J.JStr) else None, via="hover_item")
                    new = rewrite_snbt_text(tag.value, ("tag",), ictx, eng)
                    if new != tag.value or eng.force:
                        out.append((tag.start, tag.end, J.quote(new, tag.raw)))
            v = ev.get("value")
            if isinstance(v, J.JStr):
                new = rewrite_snbt_text(v.value, (), ctxw(ctx, via="hover_item"), eng)
                if new != v.value or eng.force:
                    out.append((v.start, v.end, J.quote(new, v.raw)))
        elif a == "show_entity":
            c = ev.get("contents")
            if isinstance(c, J.JObj) and "name" in c:
                out += component_edits(c["name"], "name", ctxw(ctx, via="hover_entity"), eng)
    elif kind == "click" and a in ("run_command", "suggest_command"):
        v = ev.get("value")
        if isinstance(v, J.JStr):
            new = rewrite_command(v.value, ctxw(ctx, via="click"), eng)
            if new != v.value or eng.force:
                out.append((v.start, v.end, J.quote(new, v.raw)))
    return out


def rewrite_component_text(text, role, ctx, eng):
    """A component stored as a string (NBT string, SNBT string)."""
    if not text:
        return text
    try:
        node, _lenient = J.parse_all(text)
    except (J.JSONSpanError, ValueError, IndexError):
        if has_letters(text):
            eng.issue("bad_json", text, ctx)
        return text
    return S.splice(text, component_edits(node, role, ctx, eng))


# --------------------------------------------------------------------------
# Commands

JSON_ROLE = {"tellraw": "chat", "bossbar": "bossbar", "team": "team", "scoreboard": "objective"}


def _skip_ws(s, p):
    n = len(s)
    while p < n and s[p] == " ":
        p += 1
    return p


def _skip_quoted(s, p):
    q = s[p]
    p += 1
    n = len(s)
    while p < n:
        c = s[p]
        if c == "\\":
            p += 2
            continue
        if c == q:
            return p + 1
        p += 1
    return n


def _token_end(s, p):
    depth = 0
    n = len(s)
    while p < n:
        c = s[p]
        if c in "\"'" and (depth > 0 or p == 0 or s[p - 1] in " =,:[{"):
            p = _skip_quoted(s, p)
            continue
        if c in "[{(":
            depth += 1
        elif c in "]})":
            depth = max(0, depth - 1)
        elif c == " " and depth == 0:
            break
        p += 1
    return p


def _tokens(s, p, limit=None):
    """Yield (start, end) of space-separated tokens from p (bracket/quote aware)."""
    n = len(s)
    count = 0
    while True:
        p = _skip_ws(s, p)
        if p >= n or (limit is not None and count >= limit):
            return
        e = _token_end(s, p)
        yield p, e
        count += 1
        p = e


def rewrite_command(cmd, ctx, eng):
    try:
        edits = command_edits(cmd, 0, ctx, eng)
    except (S.SNBTError, J.JSONSpanError, ValueError, IndexError) as e:
        eng.issue("command", f"{e}: {cmd[:200]}", ctx)
        return cmd
    return S.splice(cmd, edits)


def command_edits(s, p, ctx, eng):
    p = _skip_ws(s, p)
    if s.startswith("/", p):
        p += 1
    n = len(s)
    if p >= n:
        return []
    we = _token_end(s, p)
    word = s[p:we]
    if word == "execute":
        return _execute_edits(s, we, ctx, eng)
    if word in ("say", "me", "teammsg", "tm"):
        return _plain_tail(s, we, "say", ctx, eng)
    if word in ("tell", "msg", "w"):
        toks = list(_tokens(s, we, 1))
        if not toks:
            return []
        return _generic_token_edits(s, toks, ctx, eng) + _plain_tail(s, toks[0][1], "say", ctx, eng)
    if word == "tellraw":
        toks = list(_tokens(s, we, 1))
        if not toks:
            return []
        return _generic_token_edits(s, toks, ctx, eng) + _json_tail(s, toks[-1][1], "chat", ctx, eng)
    if word == "title":
        toks = list(_tokens(s, we, 2))
        if len(toks) == 2 and s[toks[1][0]:toks[1][1]] in ("title", "subtitle", "actionbar"):
            role = s[toks[1][0]:toks[1][1]]
            return _generic_token_edits(s, toks[:1], ctx, eng) + _json_tail(s, toks[1][1], role, ctx, eng)
        return _generic_token_edits(s, toks, ctx, eng)
    if word == "bossbar":
        toks = list(_tokens(s, we, 3))
        sub = s[toks[0][0]:toks[0][1]] if toks else ""
        if sub == "add" and len(toks) >= 2:
            return _json_tail(s, toks[1][1], "bossbar", ctx, eng)
        if sub == "set" and len(toks) == 3 and s[toks[2][0]:toks[2][1]] == "name":
            return _json_tail(s, toks[2][1], "bossbar", ctx, eng)
        return []
    if word == "team":
        toks = list(_tokens(s, we, 3))
        sub = s[toks[0][0]:toks[0][1]] if toks else ""
        if sub == "add" and len(toks) >= 2:
            return _json_tail(s, toks[1][1], "team", ctx, eng, optional=True)
        if sub == "modify" and len(toks) == 3 and s[toks[2][0]:toks[2][1]] in ("displayName", "prefix", "suffix"):
            return _json_tail(s, toks[2][1], "team", ctx, eng)
        return []
    if word == "scoreboard":
        toks = list(_tokens(s, we, 4))
        words = [s[a:b] for a, b in toks]
        if words[:2] == ["objectives", "add"] and len(toks) == 4:
            return _json_tail(s, toks[3][1], "objective", ctx, eng, optional=True)
        if words[:2] == ["objectives", "modify"] and len(words) == 4 and words[3] == "displayname":
            return _json_tail(s, toks[3][1], "objective", ctx, eng)
        return []
    toks = list(_tokens(s, we))
    if word == "data" and len(toks) >= 2:
        return _data_edits(s, toks, ctx, eng)
    return _generic_token_edits(s, toks, ctx, eng, head=word)


def _execute_edits(s, p, ctx, eng):
    edits = []
    pending = []
    for a, b in _tokens(s, p):
        if s[a:b] == "run":
            edits += _generic_token_edits(s, pending, ctx, eng)
            return edits + command_edits(s, b, ctx, eng)
        pending.append((a, b))
    return edits + _generic_token_edits(s, pending, ctx, eng)


def _plain_tail(s, p, role, ctx, eng):
    p = _skip_ws(s, p)
    text = s[p:]
    if not text or not has_letters(text):
        return []
    out = eng.plain(text, role, ctx)
    if out is None or (out == text and not eng.force):
        return []
    return [(p, len(s), out)]


def _json_tail(s, p, role, ctx, eng, optional=False):
    p = _skip_ws(s, p)
    if p >= len(s):
        if not optional:
            eng.issue("command", f"missing JSON argument: {s[:200]}", ctx)
        return []
    node, _end, _len = J.parse(s, p)
    return component_edits(node, role, ctx, eng)


def _generic_token_edits(s, toks, ctx, eng, head=None):
    edits = []
    for i, (a, b) in enumerate(toks):
        if s.startswith("@", a):
            edits += selector_edits(s, a, b, ctx, eng)
            continue
        edits += _braces_in(s, a, b, ctx, eng, head=head)
    return edits


def _braces_in(s, a, b, ctx, eng, head=None, path=()):
    """SNBT compounds inside one token (item{...}, block{...}, path[{...}], {...})."""
    edits = []
    p = a
    while p < b:
        c = s[p]
        if c in "\"'":
            p = _skip_quoted(s, p)
            continue
        if c == "{":
            item = s[a:p].split("[", 1)[0] if p > a else None
            sub = ctxw(ctx, item=item) if item and ITEM_ID.fullmatch(item) else ctx
            node, end = S.parse(s, p)
            edits += snbt_edits(node, ("tag",) if item else path, sub, eng)
            p = end
            continue
        p += 1
    return edits


def _data_edits(s, toks, ctx, eng):
    words = [s[a:b] for a, b in toks]
    edits = []
    # data modify <kind> <target> <path> <op> value <snbt>
    if words[0] == "modify" and "value" in words:
        vi = words.index("value")
        kind = words[1] if len(words) > 1 else ""
        tgt_n = 3 if kind == "block" else 1
        pi = 2 + tgt_n
        path = parse_nbt_path(words[pi]) if pi < len(words) else ()
        edits += _generic_token_edits(s, toks[:vi], ctx, eng)
        if vi + 1 < len(toks):
            a = toks[vi + 1][0]
            node, _end = S.parse(s, a)
            edits += snbt_edits(node, path, ctx, eng)
        return edits
    return _generic_token_edits(s, toks, ctx, eng)


def parse_nbt_path(path: str):
    keys = []
    p, n = 0, len(path)
    cur = []
    while p < n:
        c = path[p]
        if c in "\"'":
            e = _skip_quoted(path, p)
            cur.append(path[p + 1:e - 1])
            p = e
            continue
        if c in "[{":
            depth = 0
            while p < n:
                if path[p] in "\"'":
                    p = _skip_quoted(path, p)
                    continue
                if path[p] in "[{":
                    depth += 1
                elif path[p] in "]}":
                    depth -= 1
                    if depth == 0:
                        p += 1
                        break
                p += 1
            continue
        if c == ".":
            if cur:
                keys.append("".join(cur))
            cur = []
            p += 1
            continue
        cur.append(c)
        p += 1
    if cur:
        keys.append("".join(cur))
    return tuple(keys)


def selector_edits(s, a, b, ctx, eng):
    """name= and nbt= arguments of an entity selector token @x[...]."""
    edits = []
    lb = s.find("[", a, b)
    if lb < 0:
        return edits
    p = lb + 1
    end = b - 1 if s[b - 1] == "]" else b
    while p < end:
        p = _skip_ws(s, p)
        eq = s.find("=", p, end)
        if eq < 0:
            break
        key = s[p:eq].strip()
        v = _skip_ws(s, eq + 1)
        neg = s.startswith("!", v)
        vs = _skip_ws(s, v + 1) if neg else v
        if key == "nbt" and s.startswith("{", vs):
            node, ve = S.parse(s, vs)
            edits += snbt_edits(node, (), ctxw(ctx, via="selector_nbt"), eng)
        else:
            if vs < end and s[vs] in "\"'":
                ve = _skip_quoted(s, vs)
                raw = s[vs:ve]
                q = raw[0]
                val = raw[1:-1].replace("\\" + q, q).replace("\\\\", "\\")
            else:
                ve = vs
                depth = 0
                while ve < end:
                    ch = s[ve]
                    if ch in "{[":
                        depth += 1
                    elif ch in "}]":
                        depth -= 1
                    elif ch == "," and depth == 0:
                        break
                    ve += 1
                raw = s[vs:ve]
                q = None
                val = raw.strip()
            if key == "name" and val:
                new = eng.selector_name(val, ctx)
                if new is not None and new != val:
                    edits.append((vs, ve, S.quote(new, q) if (q or not UNQUOTED_ARG.match(new)) else new))
        p = ve
        p = _skip_ws(s, p)
        if p < end and s[p] == ",":
            p += 1
    return edits


# --------------------------------------------------------------------------
# NBT slots (binary and SNBT trees share the walker)


class Changes:
    """Collected replacements: node -> new value (str for Str, list[str] for List)."""

    def __init__(self):
        self.items = []

    def set(self, node, value):
        self.items.append((node, value))


def _storage_name(key, path):
    """The default a player-named storage slot starts with, or None for other slots."""
    if key == "MenuName":
        return "Unnamed"
    if key == "name" and "avpodPlaylists" in path:
        return "Untitled"
    return None


HORSE_STORAGE = ("avHorsePlayer", "horseMenu", "horses")


def walk(node, path, ctx, eng, ch: Changes):
    """Visit a node located at `path` (tuple of keys) and record text changes."""
    key = path[-1] if path else None
    parent = path[-2] if len(path) > 1 else None
    if isinstance(node, N.Str):
        if key == "CustomName":
            if any(k in path for k in HORSE_STORAGE):
                # a stored horse carries the name the player gave it: on a save, leave it
                ctx = ctxw(ctx, storage_default="\x00no default")
            _str_component(node, "name", ctx, eng, ch)
        elif key == "Name" and parent == "display":
            _str_component(node, "name", ctx, eng, ch)
        elif _storage_name(key, path) and node.value.lstrip().startswith("{"):
            # storage defaults the horse menu and the avPod playlists print as they are
            _str_component(node, "name", ctxw(ctx, storage_default=_storage_name(key, path)), eng, ch)
        elif key == "Command":
            new = rewrite_command(node.value, ctxw(ctx, via="command_block"), eng)
            if new != node.value or eng.force:
                ch.set(node, new)
        return
    if isinstance(node, N.List):
        if (_storage_name(key, path) and node and
                all(isinstance(x, N.Str) and len(x.value) == 1 for x in node)):
            # the avPod playlist name as typed: one string per character
            unit = "".join(x.value for x in node)
            if has_letters(unit):
                out = eng.component(unit, "name", ctxw(ctx, storage_default=_storage_name(key, path)))
                if out is not None and (out != unit or eng.force):
                    ch.set(node, list(out))
            return
        if key == "Lore" and parent == "display":
            _lore(node, "lore", ctx, eng, ch)
        elif key == "FlavorText":
            _lore(node, "flavor", ctx, eng, ch)
        elif key in ("Dialog", "tempDia"):
            _dialog(node, ctx, eng, ch)
        elif key == "avpodTempText":
            # [track title, place where it plays, duration] shown by the music player
            for x, role in zip(node, ("track", "track_place")):
                if isinstance(x, N.Str) and has_letters(x.value):
                    out = eng.plain(x.value, role, ctx)
                    if out is not None and (out != x.value or eng.force):
                        ch.set(x, out)
        elif key == "messages" and parent in ("front_text", "back_text"):
            _sign_lines(node, list(node), ctxw(ctx, side=parent), eng, ch)
        else:
            for i, x in enumerate(node):
                if isinstance(x, (N.Compound, N.List)):
                    walk(x, path + (i,), ctx, eng, ch)
        return
    if isinstance(node, N.Compound):
        _compound(node, path, ctx, eng, ch)


def _compound(c, path, ctx, eng, ch):
    iid = c.get("id")
    if isinstance(iid, N.Str) and ("Count" in c or "tag" in c or "count" in c):
        ctx = ctxw(ctx, item=iid.value)
    elif isinstance(iid, N.Str) and "Pos" in c:
        ctx = ctxw(ctx, entity=iid.value)
    elif isinstance(iid, N.Str):
        ctx = ctxw(ctx, be=iid.value)
    # old-format sign
    if all(isinstance(c.get(f"Text{i}"), N.Str) for i in (1, 2, 3, 4)):
        _sign_lines(None, [c[f"Text{i}"] for i in (1, 2, 3, 4)], ctxw(ctx, side="old"), eng, ch)
    # display: name first, then lore with the name as context
    disp = c.get("display")
    handled = set()
    if isinstance(disp, N.Compound):
        handled.add("display")
        name = disp.get("Name")
        name_unit = None
        if isinstance(name, N.Str):
            name_unit = _str_component(name, "name", ctx, eng, ch)
        lore = disp.get("Lore")
        if isinstance(lore, N.List):
            _lore(lore, "lore", ctxw(ctx, item_name=name_unit), eng, ch)
        for k, v in disp.items():
            if k not in ("Name", "Lore") and isinstance(v, (N.Compound, N.List)):
                walk(v, path + ("display", k), ctx, eng, ch)
    pages = c.get("pages")
    if isinstance(pages, N.List) and all(isinstance(x, N.Str) for x in pages):
        handled.add("pages")
        written = isinstance(c.get("title"), N.Str) or (ctx.get("item") or "").endswith("written_book")
        if written:
            handled.add("title")
            whole = getattr(eng, "whole_books", False)
            if whole:
                # a save may hold the player's own signed book: change nothing unless every
                # field with letters is recognised as the map's
                final, ch = ch, Changes()
                before = (sum(eng.miss.values()), len(eng.issues))
                eng.track = []
            t = c.get("title")
            if isinstance(t, N.Str) and has_letters(t.value):
                out = eng.plain(t.value, "book_title", ctx)
                if out is not None and (out != t.value or eng.force):
                    ch.set(t, out)
            for i, pg in enumerate(pages):
                _str_component(pg, "wbook_page", ctxw(ctx, page=i), eng, ch)
            au = c.get("author")
            if isinstance(au, N.Str) and has_letters(au.value):
                handled.add("author")
                out = eng.plain(au.value, "book_author", ctx)
                if out is not None and (out != au.value or eng.force):
                    ch.set(au, out)
            if whole:
                tmp, ch = ch, final
                ids, eng.track = eng.track, None
                if (sum(eng.miss.values()), len(eng.issues)) == before and eng.same_book(ids):
                    ch.items.extend(tmp.items)
                elif tmp.items:
                    eng.issue("book_left_alone", {"changes_withheld": len(tmp.items)}, ctx)
        else:
            vals = [x.value for x in pages]
            if any(has_letters(v) for v in vals):
                out = eng.book(vals, ctx)
                if out is not None and (out != vals or eng.force):
                    ch.set(pages, list(out))
    if ctx.get("entity") == "minecraft:text_display" and isinstance(c.get("text"), N.Str):
        handled.add("text")
        _str_component(c["text"], "display_text", ctx, eng, ch)
    for k, v in c.items():
        if k in handled or (k.startswith("Text") and k[4:] in ("1", "2", "3", "4")):
            continue
        if k == "LastOutput" and isinstance(v, N.Str):
            _str_component(v, "last_output", ctx, eng, ch)
            continue
        walk(v, path + (k,), ctx, eng, ch)


def _str_component(node, role, ctx, eng, ch):
    """Rewrite a component stored in an NBT/SNBT string; returns its source unit."""
    text = node.value
    if not text:
        return None
    try:
        jn, _len = J.parse_all(text)
    except (J.JSONSpanError, ValueError, IndexError):
        if has_letters(text):
            eng.issue("bad_json", text, ctx)
        return None
    unit = unit_of(jn, eng)
    new = S.splice(text, component_edits(jn, role, ctx, eng))
    if new != text or eng.force:
        ch.set(node, new)
    return unit


def _lore(lst, role, ctx, eng, ch):
    lines = []
    for x in lst:
        if not isinstance(x, N.Str):
            return
        lines.append(x)
    units = []
    parsed = []
    for x in lines:
        try:
            jn, _l = J.parse_all(x.value) if x.value else (None, False)
        except (J.JSONSpanError, ValueError, IndexError):
            jn = None
            if has_letters(x.value):
                eng.issue("bad_json", x.value, ctx)
        parsed.append(jn)
        units.append(unit_of(jn, eng) if jn is not None else None)
    for i, (x, jn) in enumerate(zip(lines, parsed)):
        if jn is None:
            continue
        lctx = ctxw(ctx, lore=units, line=i)
        new = S.splice(x.value, component_edits(jn, role, lctx, eng))
        if new != x.value or eng.force:
            ch.set(x, new)


def _sign_lines(lst, lines, ctx, eng, ch):
    """4 sign lines (JSON strings) translated together."""
    if len(lines) != 4 or not all(isinstance(x, N.Str) for x in lines):
        for x in lines:
            if isinstance(x, N.Str):
                _str_component(x, "sign", ctx, eng, ch)
        return
    parsed, units, writable = [], [], []
    for x in lines:
        try:
            jn, _l = J.parse_all(x.value) if x.value else (None, False)
        except (J.JSONSpanError, ValueError, IndexError):
            jn = None
            if has_letters(x.value):
                eng.issue("bad_json", x.value, ctx)
        parsed.append(jn)
        if jn is None:
            units.append(None)
            writable.append(None)
            continue
        tl, ok, _ev = component_leaves(jn, eng)
        if tl:
            units.append(join_segments([lf.value for lf in tl]))
            writable.append(tl)
        elif ok and all(not lf.value.strip() for lf in ok):
            # a blank line can receive text when the translation needs more lines
            units.append("")
            writable.append(ok[:1])
        else:
            units.append(None)
            writable.append(None)
    has_text = any(u for u in units)
    outs = eng.sign(units, ctx) if has_text else None
    for i, (x, jn) in enumerate(zip(lines, parsed)):
        if jn is None:
            continue
        edits = []
        if outs is not None and writable[i] is not None and outs[i] is not None:
            if not (units[i] == "" and not outs[i].strip()):
                edits += leaf_edits(writable[i], outs[i], units[i], eng, ctx)
        _tl, _ok, events = component_leaves(jn, eng)
        for kind, ev in events:
            edits += event_edits(kind, ev, ctx, eng)
        new = S.splice(x.value, edits)
        if new != x.value or eng.force:
            ch.set(x, new)


DIALOG_PREFIX = re.compile(r"^((?:§.)*)(.*)$", re.S)


def decode_dialog(values):
    """['§eT','§eh',...] -> (text, prefix) or None when not a per-character line."""
    chars, prefixes = [], set()
    for v in values:
        m = DIALOG_PREFIX.match(v)
        pre, ch_ = m.group(1), m.group(2)
        if len(ch_) != 1:
            return None
        prefixes.add(pre)
        chars.append(ch_)
    if len(prefixes) > 1:
        return None
    return "".join(chars), (prefixes.pop() if prefixes else "")


def encode_dialog(text, prefix):
    return [prefix + c for c in text]


def _dialog(lst, ctx, eng, ch):
    if not lst or not all(isinstance(x, N.Str) for x in lst):
        return
    dec = decode_dialog([x.value for x in lst])
    if dec is None:
        return
    text, prefix = dec
    if not has_letters(text) or len(set(text)) == 1:
        return
    out = eng.dialog(text, ctx)
    if out is not None and (out != text or eng.force):
        ch.set(lst, encode_dialog(out, prefix))


# --------------------------------------------------------------------------
# SNBT and binary encoders for collected changes


def snbt_edits(node, path, ctx, eng):
    ch = Changes()
    walk(node, path, ctx, eng, ch)
    edits = []
    for n, val in ch.items:
        if isinstance(val, str):
            edits.append((n.start, n.end, S.quote(val, getattr(n, "quote", None))))
        else:
            edits.append((n.start, n.end, "[" + ",".join(S.quote(v) for v in val) + "]"))
    return edits


def rewrite_snbt_text(text, path, ctx, eng):
    try:
        node, _end = S.parse(text)
    except (S.SNBTError, IndexError) as e:
        eng.issue("snbt", f"{e}: {text[:200]}", ctx)
        return text
    return S.splice(text, snbt_edits(node, path, ctx, eng))


def nbt_edits(root, ctx, eng):
    """Byte edits for a binary NBT tree."""
    ch = Changes()
    walk(root, (), ctx, eng, ch)
    edits = []
    for n, val in ch.items:
        if isinstance(val, str):
            edits.append((n.start, n.end, N.encode_string_payload(val)))
        else:
            edits.append((n.start, n.end, N.encode_string_list(val)))
    return edits, ch
