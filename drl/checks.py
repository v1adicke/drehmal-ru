"""Acceptance checks over a build (`drl check <variant>`).

english    re-extract the built map: no Latin words in player-facing units outside
           the allow-list; the independent sweep finds nothing the units miss
logic      selector names, name injectivity, texture-rule match sets
fit        signs, books, lore, single-line surfaces, glyph coverage
integrity  § codes, markers, placeholders, digits; JSON validity of built packs
"""
from __future__ import annotations

import json
import os
import re
import zipfile
from collections import Counter, defaultdict
from functools import partial

from . import audit as A
from . import datapack as D
from . import engine as E
from . import fit as F
from . import paths
from . import respack as RP
from . import tm as T
from . import world as W
from .extract import load_units, require_units
from .rewrite import FMT_RE, MARK_RE, flatten_unit

LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
PLACEHOLDER = re.compile(r"%(?:\d+\$)?[sd%]|@[aeprs](?:\[[^\]]*\])?|https?://\S+")


def latin_words(text):
    t = PLACEHOLDER.sub(" ", FMT_RE.sub("", A.fold(text)))
    return LATIN_WORD.findall(t)


def is_english(text):
    words = latin_words(text)
    return any(len(w) >= 3 for w in words) or len(words) >= 2


def dev_only(u):
    return bool(u["areas"]) and all(a == "dp:hi_drehmal/dev" for a in u["areas"])


def internal(u):
    return set(u["roles"]) <= T.INTERNAL_ROLES


# --------------------------------------------------------------------------
# english


def collect_built(variant, procs=None):
    out = os.path.join(paths.BUILD, variant)
    known = RP.known_keys()
    col = E.Collector(known)
    for res in W.run_regions(paths.WORLD, partial(E.Collector, known), out=None, procs=procs, verify=False,
                             delta=os.path.join(out, "world")):
        col.merge(res["collected"])
    for rel, _role in W.nbt_files(paths.WORLD):
        W.process_nbt_file(W.layered([os.path.join(out, "world"), paths.WORLD], rel), rel, col, verify=False)
    for pack in D.PACKS:
        with zipfile.ZipFile(os.path.join(out, "datapacks", f"{pack}.zip")) as zf:
            for info in zf.infolist():
                if not info.is_dir():
                    D.process_entry(pack, info.filename, zf.read(info), col)
    with zipfile.ZipFile(os.path.join(out, "Drehmal-RU.zip")) as zf:
        lang = json.loads(zf.read("assets/minecraft/lang/ru_ru.json").decode("utf-8"))
        for k, v in lang.items():
            col._rec("plain", v, "lang", {"where": f"lang:{k}"})
        if "assets/minecraft/texts/splashes.txt" in zf.namelist():
            for line in zf.read("assets/minecraft/texts/splashes.txt").decode("utf-8").split("\n"):
                if line.strip():
                    col._rec("plain", line, "splash", {"where": "texts/splashes.txt"})
    return col


def check_english(variant, procs=None, col=None):
    col = col or collect_built(variant, procs)
    allow = E.load_unit_allow()
    units = require_units()
    tm = T.with_src(T.with_keep(T.load_tm(), units), units)
    kept_src = {e["src"] if isinstance(e["src"], str) else json.dumps(e["src"], ensure_ascii=False)
                for e in tm.values() if e.get("keep")}
    fails = []
    for u in col.units.values():
        if internal(u) or dev_only(u):
            continue
        role = max(u["roles"], key=u["roles"].get)
        src = u["src"]
        text = E.unit_letters(src)
        if not is_english(text):
            continue
        key = src if isinstance(src, str) else json.dumps(src, ensure_ascii=False)
        if key in kept_src:
            continue
        if isinstance(src, str) and E.kept(src, role, allow):
            continue
        fails.append({"kind": u["kind"], "role": role, "text": text[:200], "where": u["where"][:3]})
    out = os.path.join(paths.BUILD, variant)
    units = [dict(u, roles=dict(u["roles"])) for u in col.units.values()]
    cov = A.covered_text(units)
    runs = A.sweep_world_layered([os.path.join(out, "world"), paths.WORLD], procs=procs)
    for k, v in A.sweep_datapacks([(p, os.path.join(out, "datapacks", f"{p}.zip")) for p in D.PACKS]).items():
        runs.setdefault(k, v)
    unc = A.uncovered(runs, cov, A.load_allow())
    return {"english_units": fails, "sweep_uncovered": unc, "collector": col}


# --------------------------------------------------------------------------
# logic


def _rules(text):
    out = []
    for line in text.split("\n"):
        m = RP.NAME_KEY.match(line.rstrip("\r"))
        if m:
            out.append((m.group(1), m.group(2).strip()))
    return out


def check_logic(variant, built_col):
    units = load_units()
    _f, names, conflicts = __import__("drl.build", fromlist=["engine_factory"]).engine_factory(variant)
    en_names = {flatten_unit(u["src"]) for u in units if u["kind"] == "c" and "name" in u["roles"]}
    ru_names = {flatten_unit(u["src"]) for u in built_col.units.values() if u["kind"] == "c" and "name" in u["roles"]}
    problems = []
    with open(os.path.join(paths.WORK, "selector_names.json"), encoding="utf-8") as f:
        sel_en = json.load(f)
    sel_ru = built_col.selector_names
    for s in sel_en:
        s2 = names.get(s, s)
        if (s in en_names) != (s2 in ru_names):
            problems.append({"check": "selector", "name": s, "ru": s2, "matched_before": s in en_names})
        if s2 not in sel_ru:
            problems.append({"check": "selector_not_rewritten", "name": s, "ru": s2})
    # injectivity of names
    inv = defaultdict(set)
    for en, ru in names.items():
        inv[ru].add(en)
    logic_names = set(sel_en)
    rule_hits = set()
    # texture rules: same match set before and after
    with zipfile.ZipFile(os.path.join(paths.BUILD, variant, "Drehmal-RU.zip")) as zf:
        built_props = {n: zf.read(n).decode("latin-1") for n in zf.namelist() if n.endswith(".properties")}
    for name in RP.properties_files():
        mod = RP.mod_of(name)
        orig = RP.read_pack(name).decode("latin-1")
        new = built_props.get(name, orig)
        r_en, r_ru = _rules(orig), _rules(new)
        if len(r_en) != len(r_ru):
            problems.append({"check": "rule_count", "file": name})
            continue
        for (k1, v1), (k2, v2) in zip(r_en, r_ru):
            if mod == "etf" and v2 != v1 and (not v2.startswith("regex:") or '"' in v2):
                problems.append({"check": "rule_etf_form", "file": name, "rule": v2})
            if "\\" in v2.replace("\\u", ""):
                problems.append({"check": "rule_escape", "file": name, "rule": v2})
            try:
                rx1, rx2 = RP.rule_matcher(mod, v1), RP.rule_matcher(mod, v2)
            except re.error as e:
                problems.append({"check": "rule_regex", "file": name, "rule": v2, "error": str(e)})
                continue
            m1 = {n for n in en_names if rx1.fullmatch(n)}
            m2 = {n for n in ru_names if rx2.fullmatch(n)}
            rule_hits |= m1
            if {names.get(n, n) for n in m1} != m2:
                problems.append({"check": "rule_match", "file": name, "key": k1,
                                 "before": sorted(m1)[:5], "after": sorted(m2)[:5]})
    for ru, ens in inv.items():
        if len(ens) > 1:
            sev = "error" if ens & (logic_names | rule_hits) else "warning"
            problems.append({"check": "name_injective", "severity": sev, "ru": ru, "en": sorted(ens)})
    for en, v in conflicts.items():
        problems.append({"check": "name_two_renderings", "severity": "error" if en in logic_names | rule_hits
                         else "warning", "en": en, "ru": v})
    return problems


# --------------------------------------------------------------------------
# fit and integrity over (source, translation) pairs


def pairs(variant):
    """Yield (unit, translation) for every unit the variant translates."""
    units = load_units()
    if variant == "pseudo":
        allow = E.load_unit_allow()
        eng = E.Pseudo(RP.known_keys(), paginate=None, allow=allow)
    else:
        eng = None
        tm = T.with_keep(T.load_tm(), units)
    for u in units:
        role = max(u["roles"], key=u["roles"].get)
        k, src = u["kind"], u["src"]
        if eng is not None:
            if k == "c":
                out = eng.component(src, role, {})
            elif k == "sign":
                out = eng.sign(src, {})
            elif k == "book":
                out = eng.book(src, {})
            elif k == "dialog":
                out = eng.dialog(src, {})
            else:
                out = eng.plain(src, role, {})
        else:
            e = tm.get(u["id"])
            out = e["ru"] if e else None
        if out is not None:
            yield u, role, out


SINGLE_LINE = {"name", "title", "subtitle", "actionbar", "bossbar", "adv_title", "map_marker", "book_title"}


def check_fit(variant):
    rows = list(pairs(variant))
    widest = defaultdict(int)
    for u, role, out in rows:
        if u["kind"] == "c" and role in SINGLE_LINE:
            widest[role] = max(widest[role], F.width(flatten_unit(u["src"])))
    problems = []
    glyphs = F.advances()
    for u, role, out in rows:
        texts = out if isinstance(out, list) else [out]
        for t in texts:
            if t is None:
                continue
            src_chars = set(E.unit_letters(u["src"]))
            bad = sorted({c for c in MARK_RE.sub("", FMT_RE.sub("", t))
                          if c not in glyphs and c not in "\n\r\t" and c not in src_chars})
            if bad:
                problems.append({"check": "glyph", "id": u["id"], "chars": "".join(bad)[:20]})
        if u["kind"] == "sign":
            limit = F.HANGING_SIGN_WIDTH if any("hanging_sign" in w for w in u["where"]) else F.SIGN_WIDTH
            for s_line, r_line in zip(u["src"], out):
                if r_line is None:
                    continue
                wr = F.width(flatten_unit(r_line))
                ws = F.width(flatten_unit(s_line or ""))
                if wr > limit and wr > ws:
                    problems.append({"check": "sign", "id": u["id"], "width": wr, "limit": limit,
                                     "line": flatten_unit(r_line)[:60]})
        elif u["kind"] == "book":
            pages = F.paginate(out)
            if len(pages) > 100:
                problems.append({"check": "book_pages", "id": u["id"], "pages": len(pages)})
        elif u["kind"] == "c" and role in SINGLE_LINE:
            wr, ws = F.width(flatten_unit(out)), F.width(flatten_unit(u["src"]))
            limit = max(int(widest[role] * 1.1), ws)
            if wr > limit:
                problems.append({"check": "single_line", "role": role, "id": u["id"], "width": wr,
                                 "limit": limit, "text": flatten_unit(out)[:60]})
        elif u["kind"] == "dialog":
            if F.width(out) > max(F.width(u["src"]) * 1.25, 300):
                problems.append({"check": "dialog", "id": u["id"], "width": F.width(out)})
        elif role == "holotext" and isinstance(out, str) and out != u["src"]:
            from . import holotext as H
            for w in u["where"]:
                fit = H.check_fit(w.split(":", 1)[1], out)
                if fit:
                    problems.append({"check": f"holo_{fit}", "id": u["id"], "panel": w,
                                     **({"severity": "warning"} if fit == "small" else {})})
    # lore: per item block, widest Russian line vs widest English line
    tr = {u["src"]: out for u, role, out in rows if u["kind"] == "c"}
    for b in T.read_jsonl(os.path.join(paths.WORK, "lore_blocks.jsonl")):
        lines = [x for x in b["lines"] if x]
        if not lines:
            continue
        ws = max(F.width(flatten_unit(x)) for x in lines)
        wr = max(F.width(flatten_unit(tr.get(x, x))) for x in lines)
        if wr > max(ws * 1.3, 220):
            problems.append({"check": "lore", "name": b.get("name"), "width": wr, "src_width": ws})
    return problems


SECTION = re.compile(r"§.", re.S)
DIGITS = re.compile(r"\d+")
PRINTF = re.compile(r"%(?:\d+\$)?[sd]")


def check_integrity(variant):
    problems = []
    for u, role, out in pairs(variant):
        srcs = u["src"] if isinstance(u["src"], list) else [u["src"]]
        outs = out if isinstance(out, list) else [out]
        if u["kind"] == "book":
            srcs, outs = ["\n".join(srcs)], ["\n".join(outs)]
        for s, o in zip(srcs, outs):
            if s is None or o is None:
                continue
            if Counter(SECTION.findall(s)) != Counter(SECTION.findall(o)):
                problems.append({"check": "section_codes", "id": u["id"], "src": s[:80], "ru": o[:80]})
            if MARK_RE.findall(s) != MARK_RE.findall(o):
                problems.append({"check": "markers", "id": u["id"], "src": s[:80], "ru": o[:80]})
            if Counter(PRINTF.findall(s)) != Counter(PRINTF.findall(o)):
                problems.append({"check": "placeholders", "id": u["id"], "src": s[:80], "ru": o[:80]})
            if Counter(DIGITS.findall(s)) != Counter(DIGITS.findall(o)):
                problems.append({"check": "digits", "severity": "warning", "id": u["id"], "src": s[:80],
                                 "ru": o[:80]})
    # built JSON files must be strict JSON
    for pack in D.PACKS:
        with zipfile.ZipFile(os.path.join(paths.BUILD, variant, "datapacks", f"{pack}.zip")) as zf, \
                zipfile.ZipFile(os.path.join(paths.DATAPACK_DIR, f"{pack}.zip")) as zo:
            for n in zf.namelist():
                if n.endswith(".json"):
                    try:
                        json.loads(zf.read(n).decode("utf-8"))
                    except ValueError as e:
                        try:
                            json.loads(zo.read(n).decode("utf-8"))
                        except ValueError:
                            continue  # the original is not strict JSON either
                        problems.append({"check": "json", "file": f"{pack}/{n}", "error": str(e)[:100]})
    if variant == "ru":
        problems += check_glossary()
        problems += check_names_in_text()
    return problems


def check_glossary():
    """Warnings: a curated glossary term occurs in the English but none of its Russian stems in the TM text."""
    from . import glossary as G
    from .batches import _stems, has_term
    terms = [e for e in G.load() if e.get("type") not in ("vanilla", "keep", "hint")]
    pats = [(re.compile(r"(?<![A-Za-z])" + re.escape(e["en"]) + r"(?![a-z])"), _stems(e["ru"]), e) for e in terms]
    out = []
    for e in T.with_src(T.load_tm()).values():
        src = json.dumps(e["src"], ensure_ascii=False)
        ru = json.dumps(e["ru"], ensure_ascii=False).lower()
        for pat, stems, g in pats:
            if stems and pat.search(src) and not has_term(ru, stems):
                out.append({"check": "glossary", "severity": "warning", "id": e["id"], "en": g["en"], "ru": g["ru"]})
    return out


def check_names_in_text():
    """Warnings: an item/mob name occurs in another text, but its Russian name does not.

    Names come from the TM's name units. Multi-word names always count; a
    one-word name counts only if the English corpus never has it in lower
    case (so "Awe" or "Warmth" as ordinary words do not).
    """
    from .batches import _stems, has_term
    from .engine import unit_letters
    units = {u["id"]: u for u in load_units()}
    tm = T.with_src(T.load_tm(), units.values())
    names = {}
    for i, e in tm.items():
        u = units.get(i)
        if u and u["kind"] in ("c", "plain") and ({"name", "track"} & set(u["roles"])) and isinstance(e["ru"], str):
            en, ru = flatten_unit(e["src"]).strip(), flatten_unit(e["ru"]).strip()
            if len(en) >= 4 and en != ru:
                names.setdefault(en, ru)
    corpus = " ".join(unit_letters(u["src"]) for u in units.values())
    keep = {}
    for en, ru in names.items():
        if " " in en or (en[:1].isupper() and not re.search(r"(?<![A-Za-z])" + re.escape(en.lower()) + r"(?![a-z])", corpus)):
            keep[en] = (re.compile(r"(?<![A-Za-z])" + re.escape(en) + r"(?![a-z])"), _stems(ru), ru)
    out = []
    for i, e in tm.items():
        u = units.get(i)
        if u is None or ({"name", "track"} & set(u["roles"]) and u["kind"] in ("c", "plain")):
            continue
        src = unit_letters(e["src"])
        ru = json.dumps(e["ru"], ensure_ascii=False).lower()
        for en, (pat, stems, ru_name) in keep.items():
            if stems and pat.search(src) and not has_term(ru, stems):
                out.append({"check": "name_in_text", "severity": "warning", "id": i, "en": en, "ru": ru_name})
    return out
