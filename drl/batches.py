"""Translation batches: `drl export` writes them, translators answer, `drl import` checks.

A batch is work/batches/<wave>/<name>.json:
  {"batch", "wave", "glossary": {en: ru}, "items": [...]}
An answer is <name>.ru.json: {"<unit id>": "<Russian>" | [lines]} — one entry per
unit id the batch asks for (see prompts/translate.md for the item types).

Import checks every answer (markers, § codes, placeholders, glyphs, widths,
line counts, glossary, name collisions), writes accepted units to
l10n/tm/<wave>.jsonl and rejected ones, with the reason and the measured
overflow, to <name>.rej.json; `drl export <wave> --requeue` turns those into
fix batches.
"""
from __future__ import annotations

import glob
import json
import os
import re
from collections import Counter, defaultdict

from . import fit as F
from . import glossary as G
from . import paths
from . import respack as RP
from . import tm as T
from .engine import unit_key, unit_letters
from .rewrite import MARK_RE, flatten_unit


def batches_dir():
    return os.path.join(paths.WORK, "batches")


WORDS_PER_BATCH = 2400
SINGLE_LINE = {"name", "title", "subtitle", "actionbar", "bossbar", "adv_title", "map_marker", "book_title"}
TALK = {"chat", "say", "hover", "actionbar", "title", "subtitle", "bossbar", "track", "track_place",
        "map_marker", "book_title", "book_author", "flavor", "display_text", "dialog"}
WAVE_B = {"book", "wbook_page", "splash", "holotext"}
SECTION = re.compile(r"§.", re.S)
PRINTF = re.compile(r"%(?:\d+\$)?[sd%]")
LATIN_WORD = re.compile(r"[A-Za-z]{3,}")


def primary_role(u):
    return max(u["roles"], key=lambda r: (u["roles"][r], r))


def words(src):
    return len(unit_letters(src).split())


def _where_key(w):
    """Sort key that keeps a function file's lines in order and nearby blocks together."""
    if w.startswith("dp:"):
        path, _, line = w.rpartition(":")
        return (0, path, int(line) if line.isdigit() else 0, 0)
    parts = w.split(":")
    if len(parts) >= 2 and re.fullmatch(r"-?\d+,-?\d+,-?\d+", parts[1]):
        x, _y, z = (int(v) for v in parts[1].split(","))
        return (1, parts[0], (x // 256) * 10000 + (z // 256), x * 100000 + z)
    return (2, w, 0, 0)


def _group(w):
    k = _where_key(w)
    return f"{k[0]}|{k[1]}|{k[2]}" if k[0] < 2 else f"2|{w.split(':')[0]}"


# --------------------------------------------------------------------------
# export


def load_units():
    return T.read_jsonl(os.path.join(paths.WORK, "units.jsonl"))


def _paragraphs(lines):
    out, cur = [], []
    for x in lines:
        if x is None:
            if cur:
                out.append(tuple(cur))
            cur = []
        else:
            cur.append(x)
    if cur:
        out.append(tuple(cur))
    return out


def _px(lines):
    return max((F.width(flatten_unit(x)) for x in lines if x), default=0)


def lore_limit(lines):
    """Widest allowed Russian lore line (px) for a block whose English lines are `lines`."""
    return max(int(_px(lines) * 1.3), 220)


def plan_wave_a(units, tm, skip=()):
    """Items of wave A, grouped: (group name, item list)."""
    by_id = {u["id"]: u for u in units}
    done = set(tm) | set(skip)
    used = set()
    names = defaultdict(list)
    for u in units:
        if u["kind"] == "c" and "name" in u["roles"]:
            names[flatten_unit(u["src"])].append(u["id"])
    blocks = T.read_jsonl(os.path.join(paths.WORK, "lore_blocks.jsonl"))
    # lines that occur in two different paragraphs are translated once, on their own
    para_of = defaultdict(set)
    for b in blocks:
        for p in _paragraphs(b["lines"]):
            for x in p:
                para_of[x].add(p)
    common = {x for x, ps in para_of.items() if len(ps) > 1}
    groups = defaultdict(list)
    for x in sorted(common):
        i = unit_key("c", x)
        if i in done or i in used:
            continue
        used.add(i)
        groups["lore_common"].append({"t": "text", "id": i, "role": "lore", "src": x,
                                      "max_px": lore_limit([x])})
    seen_para = set()
    for b in sorted(blocks, key=lambda b: (b.get("name") or "~", b["lines"][:1] == [None])):
        lim = lore_limit(b["lines"])
        name = None
        for i in names.get(b.get("name") or "", [])[:1]:
            if i not in done and i not in used:
                used.add(i)
                name = {"id": i, "src": by_id[i]["src"]}
        paras = []
        todo = 0
        for p in _paragraphs(b["lines"]):
            own = p not in seen_para
            seen_para.add(p)
            lines = []
            for x in p:
                i = unit_key("c", x)
                if own and x not in common and i not in done and i not in used:
                    used.add(i)
                    lines.append({"id": i, "src": x})
                    todo += 1
                else:
                    fx = {"fixed": x}
                    if i in tm:
                        fx["ru"] = tm[i]["ru"]  # already translated: the new lines must join it
                    lines.append(fx)
            paras.append(lines)
        if name is None and not todo:
            continue
        where = (by_id.get((names.get(b.get("name") or "") or [None])[0]) or {}).get("where", [])[:1]
        groups["items"].append({"t": "item", "name": name, "paragraphs": paras, "max_px": lim,
                                "where": where})
    for u in sorted(units, key=lambda u: _where_key(u["where"][0] if u["where"] else "")):
        if u["id"] in done or u["id"] in used:
            continue
        role = primary_role(u)
        if role in T.INTERNAL_ROLES or role in WAVE_B or set(u["roles"]) <= T.INTERNAL_ROLES:
            continue
        if all(w.startswith("dp:hi_drehmal/data/dev/") for w in u["where"]):
            continue
        used.add(u["id"])
        w0 = u["where"][0] if u["where"] else ""
        if u["kind"] == "sign":
            lim = F.HANGING_SIGN_WIDTH if any("hanging_sign" in w for w in u["where"]) else F.SIGN_WIDTH
            groups["signs"].append({"t": "sign", "id": u["id"], "src": u["src"], "max_px": lim, "where": w0})
        elif role == "lang":
            groups["lang"].append(_lang_item(u))
        elif role in ("adv_title", "adv_desc"):
            groups["advancements"].append({"t": "text", "id": u["id"], "role": role, "src": u["src"],
                                           "where": w0})
        elif role == "name":
            groups["names"].append({"t": "text", "id": u["id"], "role": "name", "src": u["src"], "where": w0})
        elif role == "lore":
            groups["lore_common"].append({"t": "text", "id": u["id"], "role": "lore", "src": u["src"],
                                          "where": w0, "max_px": lore_limit([u["src"]])})
        else:
            it = {"t": "dialog" if u["kind"] == "dialog" else "text", "id": u["id"], "role": role,
                  "src": u["src"], "where": w0}
            groups["talk"].append(it)
    return groups


START = (500, 1200)  # Capital Valley, where the story starts (wiki: Stasis Facility, Drabyel)
LOBBY = (26520, -83)  # world spawn: the lobby


def start_distance(u):
    ps = [p for p in u.get("pos", []) if p[0] == "overworld"]
    if not ps:
        return 1e9
    return min(min(((p[1] - cx) ** 2 + (p[3] - cz) ** 2) ** 0.5 for p in ps)
               for cx, cz in (START, LOBBY))


def plan_wave_b(units, tm, max_distance=None, skip=()):
    """Books (one whole book per item, nearest to the start first), written books, splashes."""
    done = set(tm) | set(skip)
    groups = defaultdict(list)
    wbooks = defaultdict(list)
    for u in sorted(units, key=lambda u: (start_distance(u), u["where"][:1])):
        if u["id"] in done or set(u["roles"]) <= T.INTERNAL_ROLES:
            continue
        if all(w.startswith("dp:hi_drehmal/data/dev/") for w in u["where"]):
            continue
        if max_distance is not None and start_distance(u) > max_distance:
            continue
        role = primary_role(u)
        w0 = u["where"][0] if u["where"] else ""
        if u["kind"] == "book":
            groups["books"].append({"t": "book", "id": u["id"], "src": u["src"], "where": w0})
        elif role == "wbook_page":
            wbooks[w0].append(u)
        elif role == "splash" and max_distance is None:
            groups["splashes"].append({"t": "text", "id": u["id"], "role": "splash", "src": u["src"]})
        elif role == "holotext":
            groups["holo"].append(_holo_item(u))
    for w0, us in wbooks.items():
        groups["books"].append({"t": "wbook", "where": w0,
                                "pages": [{"id": u["id"], "src": u["src"]} for u in us]})
    return groups


def _holo_item(u):
    from . import holotext as H
    name = u["where"][0].split(":", 1)[1]
    e = H.load_sources()[name]
    p = H.Panel(name, e["xcf"], e["png"])
    _n, room, _room2 = p.fits(e["runs"])
    return {"t": "text", "id": u["id"], "role": "holotext", "src": u["src"], "where": u["where"],
            "lines": room, "line_px": p.box[2]}


_VANILLA = None


def _lang_item(u):
    global _VANILLA
    if _VANILLA is None:
        _VANILLA = (RP.vanilla_lang("en_us"), RP.vanilla_lang("ru_ru"))
    key = u["where"][0].split(":", 1)[1] if u["where"] else ""
    it = {"t": "text", "id": u["id"], "role": "lang", "src": u["src"], "key": key}
    if key in _VANILLA[0]:
        it["vanilla_en"] = _VANILLA[0][key]
        it["vanilla_ru"] = _VANILLA[1].get(key)
    return it


def item_words(it):
    if it["t"] == "item":
        n = words(it["name"]["src"]) if it["name"] else 0
        return n + sum(words(x["src"]) for p in it["paragraphs"] for x in p if "src" in x)
    if it["t"] == "sign":
        return words([x for x in it["src"] if x])
    if it["t"] == "wbook":
        return sum(words(x["src"]) for x in it["pages"])
    return words(it["src"])


def item_ids(it):
    if it["t"] == "item":
        ids = [it["name"]["id"]] if it["name"] else []
        return ids + [x["id"] for p in it["paragraphs"] for x in p if "id" in x]
    if it["t"] == "wbook":
        return [x["id"] for x in it["pages"]]
    return [it["id"]]


def item_text(it):
    if it["t"] == "item":
        parts = [it["name"]["src"]] if it["name"] else []
        return "\n".join(parts + [x.get("src") or x.get("fixed") for p in it["paragraphs"] for x in p])
    if it["t"] == "sign":
        return "\n".join(x or "" for x in it["src"])
    if it["t"] == "book":
        return "\n".join(it["src"])
    if it["t"] == "wbook":
        return "\n".join(x["src"] for x in it["pages"])
    return it["src"]


MAX_ITEMS = 600


def split_batches(items, limit=WORDS_PER_BATCH, keep_together=None):
    """Consecutive items into batches of about `limit` words; a run of items with the
    same keep_together(item) value is not split unless it alone exceeds the limit."""
    out, cur, n = [], [], 0
    prev = None
    for it in items:
        w = item_words(it)
        k = keep_together(it) if keep_together else None
        if cur and (len(cur) >= MAX_ITEMS or n + w > limit and (k is None or k != prev or n > 2 * limit)):
            out.append(cur)
            cur, n = [], 0
        cur.append(it)
        n += w
        prev = k
    if cur:
        out.append(cur)
    return out


def _glossary_for(texts, gl, vanilla):
    big = "\n".join(texts)
    out = {}
    for e in gl:
        if re.search(r"(?<![A-Za-z])" + re.escape(e["en"]) + r"(?![a-z])", big):
            out[e["en"]] = e["ru"] + (f" ({e['what']})" if e.get("what") else "")
    for e in vanilla:
        if (" " in e["en"] or e["en"] in texts) and e["en"] in big and e["en"] not in out:
            out[e["en"]] = e["ru"] + " (Minecraft)"
    return out


def in_flight(wave):
    """Ids already handed out in a batch file of this wave (answered or not): never exported twice.

    Accepted answers are in the TM; rejected ones go back through `export --requeue`.
    """
    ids = set()
    for path in glob.glob(os.path.join(batches_dir(), wave, "*.json")):
        if path.endswith((".ru.json", ".rej.json", ".warn.json")):
            continue
        with open(path, encoding="utf-8") as f:
            for it in json.load(f)["items"]:
                ids.update(item_ids(it))
    return ids


def export_wave(wave, log=print, max_distance=None, only=None):
    units = load_units()
    tm = T.with_keep(T.load_tm(), units)
    skip = in_flight(wave)
    groups = plan_wave_a(units, tm, skip) if wave == "A" else plan_wave_b(units, tm, max_distance, skip)
    curated = [e for e in G.load() if e.get("type") != "vanilla"]
    vanilla = [e for e in G.load() if e.get("type") == "vanilla"]
    d = os.path.join(batches_dir(), wave)
    os.makedirs(d, exist_ok=True)
    # a later export (what is still missing) gets its own round prefix
    rnd = 1
    while glob.glob(os.path.join(d, f"{wave}{'' if rnd == 1 else rnd}-*.json")):
        rnd += 1
    prefix = f"{wave}{'' if rnd == 1 else rnd}"
    made = []
    keep = {"talk": lambda it: _group(it.get("where") or ""),
            "advancements": lambda it: it.get("where"),
            "signs": lambda it: _group(it.get("where") or "")}
    for gname in ("lore_common", "items", "names", "talk", "signs", "advancements", "lang", "books", "holo",
                  "splashes"):
        if only and gname not in only:
            continue
        items = groups.get(gname, [])
        limit = 2600 if gname == "books" else WORDS_PER_BATCH
        for k, chunk in enumerate(split_batches(items, limit, keep_together=keep.get(gname)), 1):
            name = f"{prefix}-{gname}-{k:02d}"
            data = {"batch": name, "wave": wave, "group": gname,
                    "glossary": _glossary_for([item_text(it) for it in chunk], curated, vanilla),
                    "items": chunk}
            path = os.path.join(d, name + ".json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            made.append((name, len(chunk), sum(item_words(it) for it in chunk)))
    for m in made:
        log(f"{m[0]:28s} {m[1]:5d} items {m[2]:6d} words")
    return made


# --------------------------------------------------------------------------
# import


def _stems(ru):
    """Regexes for the stems of a Russian glossary form (short words: all but the last letter + a letter)."""
    out = []
    for w in re.findall(r"[А-Яа-яЁё’'0-9]+", ru.split(" (")[0]):
        w = w.lower()
        if w.isdigit():
            continue
        if any(c.isdigit() for c in w) or len(w) < 3:
            out.append(re.compile(re.escape(w)))
        elif len(w) >= 5:
            out.append(re.compile(re.escape(w[:len(w) - 2])))
        elif len(w) >= 3:
            out.append(re.compile(re.escape(w[:-1]) + r"[а-яё]"))
    return out


def has_term(ru_text, stems):
    return any(st.search(ru_text) for st in stems)


def check_text(src, ru, role=None, max_px=None):
    """Problems of one translated string (list of str)."""
    p = []
    if not isinstance(ru, str):
        return ["not a string"]
    if MARK_RE.findall(src) != MARK_RE.findall(ru):
        p.append(f"markers differ: {MARK_RE.findall(src)} vs {MARK_RE.findall(ru)}")
    if Counter(SECTION.findall(src)) != Counter(SECTION.findall(ru)):
        p.append("§ codes differ")
    if Counter(PRINTF.findall(src)) != Counter(PRINTF.findall(ru)):
        p.append("placeholders (%s) differ")
    glyphs = F.advances()
    src_chars = set(src)
    bad = sorted({c for c in MARK_RE.sub("", SECTION.sub("", ru)) if c not in glyphs and c not in "\n\r\t"
                  and c not in src_chars})
    if bad:
        p.append(f"characters missing from the game font: {''.join(bad)}")
    if max_px:
        for line in flatten_unit(ru).split("\n"):
            w = F.width(line)
            if w > max_px:
                p.append(f"too wide: {w} px > {max_px} px: {line[:50]!r}")
    if "\n" not in src and "\n" in ru:
        p.append("line break added")
    return p


def import_file(path, log=print):
    """Check an answer file; accepted units go to l10n/tm/<wave>.jsonl. Returns counts.

    Imports may run at the same time (several translators): the TM update is
    done under an exclusive lock.
    """
    from .lock import Held
    os.makedirs(os.path.join(paths.L10N, "tm"), exist_ok=True)
    with Held(os.path.join(paths.L10N, "tm", ".lock")):
        return _import_file(path, log)


def _import_file(path, log=print):
    ans_path = path if path.endswith(".ru.json") else path[:-5] + ".ru.json"
    batch_path = ans_path[:-8] + ".json"
    with open(batch_path, encoding="utf-8") as f:
        batch = json.load(f)
    with open(ans_path, encoding="utf-8") as f:
        ans = json.load(f)
    wave = batch["wave"]
    units = {u["id"]: u for u in load_units()}
    tm_path = os.path.join(paths.L10N, "tm", f"{wave}.jsonl")
    tm_rows = {r["id"]: r for r in T.read_jsonl(tm_path)}
    all_tm = T.with_keep(T.load_tm(), units.values())
    # Russian names already taken by other English names (names must stay distinct)
    taken = {}
    for r in all_tm.values():
        if r["kind"] == "c" and "name" in (units.get(r["id"], {}).get("roles") or {}):
            taken.setdefault(flatten_unit(r["ru"]), flatten_unit(units[r["id"]]["src"]))
    gl = [e for e in G.load() if e.get("type") != "vanilla"]
    accepted, rejected, warnings = {}, [], []

    def reject(it, why, got=None):
        rejected.append({"item": it, "problems": why, "answer": got})

    for it in batch["items"]:
        ids = item_ids(it)
        missing = [i for i in ids if i not in ans]
        if missing:
            reject(it, [f"no answer for {len(missing)} of {len(ids)} ids"], {i: ans.get(i) for i in ids})
            continue
        probs = []
        out = {}
        if it["t"] == "item":
            if it["name"]:
                r = ans[it["name"]["id"]]
                probs += [f"name: {x}" for x in check_text(it["name"]["src"], r)]
                out[it["name"]["id"]] = (it["name"]["src"], r)
            for para in it["paragraphs"]:
                for x in para:
                    if "id" in x:
                        r = ans[x["id"]]
                        probs += [f"{x['src'][:30]!r}: {y}" for y in check_text(x["src"], r, max_px=it["max_px"])]
                        out[x["id"]] = (x["src"], r)
        elif it["t"] == "book":
            r = ans[it["id"]]
            if not isinstance(r, list) or not r or not all(isinstance(x, str) for x in r):
                probs.append("a book answer is a list of page strings")
            else:
                if len(r) != len(it["src"]):
                    probs.append(f"{len(r)} pages instead of {len(it['src'])}: keep one Russian page per source page")
                else:
                    for k, (s, pg) in enumerate(zip(it["src"], r), 1):
                        probs += [f"page {k}: {y}" for y in check_text(s, pg)
                                  if not y.startswith("line break added")]
                        n = F.line_count(pg)
                        if n > 2 * F.BOOK_LINES:
                            probs.append(f"page {k} takes {n} lines (a page holds {F.BOOK_LINES}); shorten it")
                        elif n > F.BOOK_LINES:
                            warnings.append({"ids": [it["id"]], "warn": f"page {k}: {n} lines, spills to a new page"})
            out[it["id"]] = (it["src"], r)
        elif it["t"] == "wbook":
            for x in it["pages"]:
                r = ans[x["id"]]
                probs += [f"page {x['id']}: {y}" for y in check_text(x["src"], r)
                          if not y.startswith("line break added")]
                out[x["id"]] = (x["src"], r)
        elif it["t"] == "sign":
            r = ans[it["id"]]
            if not isinstance(r, list) or len(r) != len(it["src"]):
                probs.append(f"a sign answer is a list of {len(it['src'])} lines")
            else:
                for s, line in zip(it["src"], r):
                    if (s is None) != (line is None):
                        probs.append("null lines must stay null (and only those)")
                    elif s is not None:
                        lim = max(it["max_px"], F.width(flatten_unit(s)))
                        probs += check_text(s, line, max_px=lim)
            out[it["id"]] = (it["src"], r)
        else:
            r = ans[it["id"]]
            lim = it.get("max_px")
            probs += check_text(it["src"], r, it.get("role"), lim)
            if it["t"] == "dialog" and isinstance(r, str) and F.width(r) > max(F.width(it["src"]) * 1.25, 300):
                probs.append(f"dialogue too long: {F.width(r)} px")
            if it.get("role") == "holotext" and isinstance(r, str) and not probs:
                from . import holotext as H
                for w in it["where"]:
                    fit = H.check_fit(w.split(":", 1)[1], r)
                    if fit == "overflow":
                        probs.append("the panel cannot hold this text even in small letters: shorten it a lot")
                    elif fit == "small":
                        warnings.append({"ids": [it["id"]], "warn": f"longer than {it['lines']} lines: "
                                         "drawn in small letters; condense it if you can"})
            out[it["id"]] = (it["src"], r)
        # names must not collide with another English name's Russian
        for i, (src, r) in out.items():
            u = units.get(i)
            if u and u["kind"] == "c" and "name" in u["roles"] and isinstance(r, str):
                other = taken.get(flatten_unit(r))
                if other is not None and other != flatten_unit(src):
                    probs.append(f"name {flatten_unit(r)!r} is already the translation of {other!r}")
        if probs:
            reject(it, probs, {i: ans.get(i) for i in ids})
            continue
        # soft checks: glossary and leftover English
        text_src = item_text(it)
        text_ru = " ".join(" ".join(x for x in v[1] if x is not None) if isinstance(v[1], list) else v[1]
                           for v in out.values() if v[1] is not None).lower()
        for e in gl:
            if re.search(r"(?<![A-Za-z])" + re.escape(e["en"]) + r"(?![a-z])", text_src):
                if e["type"] == "keep":
                    continue
                if not has_term(text_ru, _stems(e["ru"])):
                    warnings.append({"ids": ids[:3], "warn": f"glossary: {e['en']} → {e['ru']}"})
        latin = set(LATIN_WORD.findall(text_ru)) - {w.lower() for w in LATIN_WORD.findall(text_src)}
        if latin:
            warnings.append({"ids": ids[:3], "warn": f"new Latin words: {sorted(latin)[:5]}"})
        for i, (src, r) in out.items():
            accepted[i] = (src, r)
            u = units.get(i)
            if u and u["kind"] == "c" and "name" in u["roles"]:
                taken.setdefault(flatten_unit(r), flatten_unit(src))
    for i, (src, r) in accepted.items():
        kind = units[i]["kind"] if i in units else i.split(":")[0]
        tm_rows[i] = {"id": i, "kind": kind, "ru": r, "batch": batch["batch"]}
    T.write_jsonl(tm_path, [tm_rows[k] for k in sorted(tm_rows)])
    rej_path = ans_path[:-8] + ".rej.json"
    if rejected:
        with open(rej_path, "w", encoding="utf-8") as f:
            json.dump(rejected, f, ensure_ascii=False, indent=1)
    elif os.path.exists(rej_path):
        os.remove(rej_path)
    warn_path = ans_path[:-8] + ".warn.json"
    with open(warn_path, "w", encoding="utf-8") as f:
        json.dump(warnings, f, ensure_ascii=False, indent=1)
    res = {"batch": batch["batch"], "accepted_units": len(accepted), "rejected_items": len(rejected),
           "warnings": len(warnings)}
    log(json.dumps(res, ensure_ascii=False))
    return res


def requeue(wave, log=print):
    """Fix batches from every .rej.json of the wave: the item, the rejected answer and why."""
    d = os.path.join(batches_dir(), wave)
    made = []
    for rej in sorted(glob.glob(os.path.join(d, "*.rej.json"))):
        base = os.path.basename(rej)[:-9]
        with open(rej, encoding="utf-8") as f:
            rows = json.load(f)
        with open(os.path.join(d, base + ".json"), encoding="utf-8") as f:
            batch = json.load(f)
        items = []
        for r in rows:
            it = dict(r["item"])
            it["previous_answer"] = r["answer"]
            it["problems"] = r["problems"]
            items.append(it)
        k = 1
        while os.path.exists(os.path.join(d, f"{base}-fix{k}.json")):
            k += 1
        name = f"{base}-fix{k}"
        with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(dict(batch, batch=name, items=items), f, ensure_ascii=False, indent=1)
        os.replace(rej, rej + ".done")
        made.append(name)
        log(f"{name}: {len(items)} items")
    return made


def status(log=print):
    from . import engine as E
    units = load_units()
    tm = T.with_keep(T.load_tm(), units)
    allow = E.load_unit_allow()
    need = Counter()
    have = Counter()
    for u in units:
        role = primary_role(u)
        if role in T.INTERNAL_ROLES or set(u["roles"]) <= T.INTERNAL_ROLES:
            continue
        if u["kind"] == "c" and isinstance(u["src"], str) and E.kept(u["src"], role, allow):
            continue
        if all(w.startswith("dp:hi_drehmal/data/dev/") for w in u["where"]):
            continue
        g = "B" if role in WAVE_B else "A"
        need[g] += words(u["src"])
        if u["id"] in tm:
            have[g] += words(u["src"])
    for g in sorted(need):
        log(f"wave {g}: {have[g]} of {need[g]} words translated ({100 * have[g] // max(need[g], 1)}%)")
    return need, have
