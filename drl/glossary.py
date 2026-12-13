"""Glossary: l10n/glossary.json (the map's own terms) and l10n/glossary_vanilla.json.

The vanilla part is generated: every Minecraft name (items, blocks, mobs,
effects, enchantments, attributes, biomes) whose English form occurs in the
corpus, with its official ru_ru form. The map's own terms are curated.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter

from . import paths
from . import respack as RP
from .engine import unit_letters
from .tm import INTERNAL_ROLES


def _file(name):
    return os.path.join(paths.L10N, name)


GLOSSARY, VANILLA = "glossary.json", "glossary_vanilla.json"
PREFIXES = ("item.minecraft.", "block.minecraft.", "entity.minecraft.", "effect.minecraft.",
            "enchantment.minecraft.", "attribute.name.", "biome.minecraft.")


def vanilla_pairs():
    """English name -> official Russian name, for names that map one way only."""
    en, ru = RP.vanilla_lang("en_us"), RP.vanilla_lang("ru_ru")
    seen = {}
    for k, v in en.items():
        if not k.startswith(PREFIXES) or k.count(".") > 2 + (k.startswith("attribute.name.")):
            continue
        if k not in ru or "%" in v or len(v) < 3:
            continue
        seen.setdefault(v, set()).add(ru[k])
    return {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}


def player_units(units):
    for u in units:
        if set(u["roles"]) <= INTERNAL_ROLES:
            continue
        if all(w.startswith("dp:hi_drehmal/data/dev/") for w in u.get("where", [])):
            continue
        yield u


def corpus_counts(units, terms):
    """term -> number of player-facing units that contain it as a whole phrase."""
    texts = [unit_letters(u["src"]) for u in player_units(units)]
    big = "\n\x00".join(texts)
    out = Counter()
    for t in terms:
        rx = re.compile(r"(?<![A-Za-z])" + re.escape(t) + r"(?![a-z])")
        if rx.search(big):
            out[t] = sum(1 for x in texts if rx.search(x))
    return out


def build_vanilla(units):
    pairs = vanilla_pairs()
    counts = corpus_counts(units, list(pairs))
    rows = [{"en": k, "ru": pairs[k], "type": "vanilla", "units": n}
            for k, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    os.makedirs(paths.L10N, exist_ok=True)
    with open(_file(VANILLA), "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    return rows


DECIDED = "terms_decided.json"  # terms settled during translation (not the approved list)


def load():
    """All glossary entries (curated first; vanilla fills the rest)."""
    out = []
    seen = set()
    for path in map(_file, (GLOSSARY, DECIDED, VANILLA)):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for e in data["terms"] if isinstance(data, dict) else data:
                if e["en"] not in seen:
                    seen.add(e["en"])
                    out.append(e)
    return out
