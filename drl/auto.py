"""Formulaic lines translated by rule, the way the vanilla Russian tooltip writes them.

Attribute lines ("+5 Armor", "10 Attack Damage"), slot headers ("When on
legs:") and rarity labels come out the same in every item, so they are
filled into the TM as l10n/tm/auto.jsonl and never go to a translator.
Formats follow ru_ru: "+%s %s" for a modifier with a sign, "%2$s: %1$s"
for a plain value; numbers keep the dot, as the game prints them.
"""
from __future__ import annotations

import os
import re

from . import paths
from . import tm as T

ATTRS = {  # vanilla ru_ru names first, then the map's own attributes
    "Attack Damage": "Урон при атаке",
    "Attack Speed": "Скорость атаки",
    "Movement Speed": "Скорость передвижения",
    "Speed": "Скорость",
    "Max Health": "Максимальное здоровье",
    "Armor": "Броня",
    "Armor Toughness": "Твёрдость брони",
    "Knockback Resistance": "Сопротивление к отбрасыванию",
    "Attack Knockback": "Отбрасывание при атаке",
    "Jump Strength": "Сила прыжка",
    "Luck": "Везение",
    "Ability Damage": "Урон умений",
    "Ranged Damage": "Урон в дальнем бою",
    "Charisma": "Обаяние",
    "Charge From Damage": "Заряд от урона",
    "Cooldown Time": "Время перезарядки",
    "Dome Points": "Очки купола",
    "Inscription Level": "Уровень гравировки",
}

SLOTS = {
    "head": "Когда надето на голову:",
    "chest": "Когда надето:",
    "body": "Когда надето:",
    "legs": "Когда надето на ноги:",
    "feet": "Когда обуто:",
    "main hand": "Когда в ведущей руке:",
    "mainhand": "Когда в ведущей руке:",
    "offhand": "Когда во второстепенной руке:",
    "off hand": "Когда во второстепенной руке:",
    "horse": "Когда надето на лошадь:",
}

LABELS = {
    "Artifact": "Артефакт",
    "Legendary": "Легендарный",
    "Mythical": "Мифический",
    "Relic": "Реликвия",
    "Trinket": "Диковина",
    "Artisan": "Работа мастера",
    "Unbreakable": "Неразрушимый",
}

STAT = re.compile(r"^([+-]?)(\d+(?:\.\d+)?)(%?) (" + "|".join(sorted(map(re.escape, ATTRS), key=len, reverse=True)) + r")$")
SLOT = re.compile(r"^When (?:on|in) (" + "|".join(map(re.escape, SLOTS)) + r"):$", re.I)


def auto_file():
    return os.path.join(paths.L10N, "tm", "auto.jsonl")


def translate(src):
    """Russian for a formulaic line, or None."""
    if not isinstance(src, str):
        return None
    s = src.strip()
    m = STAT.match(s)
    if m:
        sign, num, pct, attr = m.groups()
        ru = ATTRS[attr]
        return f"{sign}{num}{pct} {ru}" if sign else f"{ru}: {num}{pct}"
    m = SLOT.match(s)
    if m:
        return SLOTS[m.group(1).lower()]
    if s in LABELS:
        return LABELS[s]
    return None


def fill(units, log=print):
    """Write l10n/tm/auto.jsonl for every formulaic unit (component or plain kinds)."""
    rows = []
    for u in units:
        if u["kind"] not in ("c", "plain"):
            continue
        ru = translate(u["src"])
        if ru is not None and u["src"] == u["src"].strip():
            rows.append({"id": u["id"], "kind": u["kind"], "ru": ru, "origin": "auto"})
    T.write_jsonl(auto_file(), rows)
    log(f"auto: {len(rows)} formulaic lines")
    return rows
