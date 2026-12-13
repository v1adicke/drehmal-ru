"""Resource pack: lang files, CIT and mob-texture name rules, texts.

The original pack is never modified. The build writes an overlay pack that
sits above it: ru_ru.json, rewritten .properties at their original paths,
re-rendered holotext textures and translated texts.
"""
from __future__ import annotations

import json
import os
import re
import zipfile

from . import paths

PACK_ROOT = ""  # the pack zip has assets/ at its root


def read_pack(name):
    with zipfile.ZipFile(paths.PACK_ZIP) as zf:
        return zf.read(name)


def pack_names():
    with zipfile.ZipFile(paths.PACK_ZIP) as zf:
        return [i.filename for i in zf.infolist() if not i.is_dir()]


def pack_lang(lang="en_us"):
    return json.loads(read_pack(f"assets/minecraft/lang/{lang}.json").decode("utf-8-sig"))


def vanilla_lang(lang="en_us"):
    if lang == "en_us":
        with zipfile.ZipFile(paths.CLIENT_JAR) as zf:
            return json.loads(zf.read("assets/minecraft/lang/en_us.json").decode("utf-8"))
    if lang == "ru_ru":
        with open(paths.require("VANILLA_RU_OBJECT", "vanilla ru_ru asset (vanilla_ru)"), encoding="utf-8") as f:
            return json.load(f)
    raise ValueError(lang)


def known_keys():
    keys = set(vanilla_lang("en_us"))
    keys |= set(pack_lang("en_us"))
    # keys of other namespaces' lang files in the pack (space.*, ...)
    for n in pack_names():
        if re.match(r"assets/[^/]+/lang/en_us\.json$", n) and not n.startswith("assets/minecraft/"):
            keys |= set(json.loads(read_pack(n).decode("utf-8-sig")))
    return frozenset(keys)


def subtitle_keys():
    """Language keys the pack's sounds.json files use as subtitles."""
    out = set()
    with zipfile.ZipFile(paths.PACK_ZIP) as zf:
        for n in zf.namelist():
            if n.startswith("assets/") and n.endswith("/sounds.json"):
                for v in json.loads(zf.read(n)).values():
                    if isinstance(v, dict) and isinstance(v.get("subtitle"), str):
                        out.add(v["subtitle"])
    return out


def lang_units():
    """Pack lang values that need a Russian value: renamed or new keys.

    Returns {key: (pack_en, vanilla_en or None)}.
    """
    pe, ve = pack_lang("en_us"), vanilla_lang("en_us")
    out = {}
    for k, v in pe.items():
        if not isinstance(v, str):
            continue
        if k not in ve or ve[k] != v:
            out[k] = (v, ve.get(k))
    return out


# --------------------------------------------------------------------------
# .properties name rules (CIT Resewn: nbt.display.Name, ETF: name.N)

NAME_KEY = re.compile(r"^(nbt\.display\.Name|name\.\d+)\s*=\s*(.*)$")


def properties_files():
    return [n for n in pack_names() if n.endswith(".properties") and "/optifine/" in n
            and ("/cit/" in n or "/random/entity/" in n)]


def parse_rule(value):
    """('ipattern'|'pattern'|'iregex'|'regex'|'exact', body)."""
    for pre in ("ipattern:", "pattern:", "iregex:", "regex:"):
        if value.startswith(pre):
            return pre[:-1], value[len(pre):]
    return "exact", value


def rule_names(kind, body):
    """Literal names inside a rule body (for mapping English -> Russian)."""
    if kind in ("ipattern", "pattern"):
        lit = body.strip("*")
        lit = lit.strip('"')
        return [lit] if "*" not in lit and "?" not in lit else [x.strip('"') for x in re.split(r"[*?]+", lit) if x]
    if kind in ("iregex", "regex"):
        m = re.fullmatch(r"\((.*)\)", body)
        inner = m.group(1) if m else body
        return [a for a in inner.split("|") if a and not re.search(r"[.*+?\[\]\\^$]", a)]
    return [body]


def java_escape(s):
    """\\uXXXX for every non-ASCII character (decoded by both Properties and java.util.regex)."""
    return "".join(c if ord(c) < 128 else f"\\u{ord(c):04x}" for c in s)


def regex_literal(s):
    out = []
    for c in s:
        if c == " ":
            out.append("[ ]")  # survives trimming of .properties values
        elif c.isalnum() or c in "'_-":
            out.append(java_escape(c))
        else:
            out.append("[" + java_escape(c) + "]" if c not in "^]\\" else "\\" + c)
    return "".join(out)


def rule_regex(kind, body):
    """Python regex equivalent of a rule body (CIT semantics; see rule_matcher)."""
    if kind in ("ipattern", "pattern"):
        rx = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in body)
        return re.compile(rx, re.I if kind == "ipattern" else 0)
    if kind in ("iregex", "regex"):
        body = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), body)
        return re.compile(body, re.I if kind == "iregex" else 0)
    return re.compile(re.escape(body))


def mod_of(path):
    """'cit' (CIT Resewn: nbt.display.Name) or 'etf' (Entity Texture Features: name.N)."""
    return "cit" if "/cit/" in path else "etf"


ETF_TOKEN = re.compile(r'([^"]\S*|".+?")\s*')


def etf_value(value):
    """What ETF 6.2.9 makes of a name.N value before matching (NameProperty)."""
    if value.startswith(("regex:", "pattern:")):
        return value
    return " ".join(m.group(1).replace('"', "").strip() for m in ETF_TOKEN.finditer(value))


def rule_matcher(mod, value):
    """Python regex that full-matches the visible names a rule selects.

    CIT Resewn tests the raw JSON, then the visible text; ETF tests the
    visible root text. Quotes in a CIT rule mark the edges of a JSON text
    leaf; against visible text they are dropped.
    """
    if mod == "etf":
        value = etf_value(value)
        kind, body = parse_rule(value)
        if kind == "exact":
            words = body.split()
            return re.compile("|".join(re.escape(w) for w in words + [body.strip()]))
        return rule_regex(kind, body)
    kind, body = parse_rule(value)
    return rule_regex(kind, body.replace('["]', "").replace('"', ""))


def _orig_java(mod, value):
    """(Java regex text with the rule's own semantics, case-insensitive?, contains-style?)."""
    if mod == "etf":
        value = etf_value(value)
    kind, body = parse_rule(value)
    if kind in ("ipattern", "pattern"):
        text = glob_to_regex(body)
        contains = body.startswith("*") and body.endswith("*")
    elif kind in ("iregex", "regex"):
        text = body
        contains = body.startswith(".*") and body.endswith(".*")
    elif mod == "etf":
        words = body.split()
        text = "|".join(regex_literal(w) for w in words + ([body.strip()] if len(words) > 1 else []))
        contains = False
    else:
        text = regex_literal(body)
        contains = False
    return text, kind in ("ipattern", "iregex"), contains


def glob_to_regex(body):
    """Java regex text for a glob, written without backslashes."""
    out = []
    for c in body:
        if c == "*":
            out.append(".*")
        elif c == "?":
            out.append(".")
        else:
            out.append(regex_literal(c))
    return "".join(out)


def rewrite_rule(mod, value, mapping, en_names):
    """New rule value: the original rule OR the Russian form of every name it matched.

    Written as `regex:` (ETF then skips its whitespace tokenizer), with
    `(?iu)` where the original ignored case (Unicode case folding for
    Cyrillic), Russian as \\uXXXX, spaces as `[ ]`, no quotes or backslashes.
    A contains-style rule (`*Name*`) keeps that form for the Russian names.
    Returns (new_value or None, matched English names without a Russian form).
    """
    try:
        rx = rule_matcher(mod, value)
    except re.error:
        return None, []
    matched = [n for n in en_names if rx.fullmatch(n)]
    ru = sorted({mapping[n] for n in matched if mapping.get(n) not in (None, n)})
    unmapped = [n for n in matched if n not in mapping]
    if not ru:
        return None, unmapped
    orig, ci, contains = _orig_java(mod, value)
    alts = []
    for r in ru:
        lit = regex_literal(r)
        alts.append(".*" + lit + ".*" if contains else lit)
    return "regex:" + ("(?iu)" if ci else "") + "(?:" + orig + ")|" + "|".join(alts), unmapped


def rewrite_properties(text, mapping, en_names, missing, mod="cit"):
    """Rewrite name rules in a .properties file. `missing` collects rule bodies matching no name."""
    out = []
    changed = False
    for line in text.split("\n"):
        m = NAME_KEY.match(line.rstrip("\r"))
        if m:
            value = m.group(2).strip()
            new, _unmapped = rewrite_rule(mod, value, mapping, en_names)
            if new is None:
                missing.append(value)
            else:
                line = f"{m.group(1)}={new}" + ("\r" if line.endswith("\r") else "")
                changed = True
        out.append(line)
    return "\n".join(out), changed


def texts():
    out = {}
    for n in ("splashes.txt", "end.txt", "credits.txt"):
        try:
            out[n] = read_pack(f"assets/minecraft/texts/{n}").decode("utf-8")
        except KeyError:
            pass
    return out


__all__ = ["known_keys", "lang_units", "properties_files", "rewrite_properties", "texts", "os"]
