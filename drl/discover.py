"""Find the player's Minecraft game folders that hold Drehmal.

A game folder holds saves/, resourcepacks/, mods/ and options.txt. Launchers
keep them in different places:

- the official launcher (and TLauncher, Legacy Launcher): .minecraft, plus
  the gameDir of each profile in launcher_profiles.json;
- Prism Launcher, ElyPrism, PolyMC, MultiMC (Flatpak too): instances/<name>/
  minecraft or .minecraft (InstanceDir in the launcher's .cfg may move them);
- Modrinth App: profiles/<name>;
- CurseForge: curseforge/minecraft/Instances/<name>;
- ATLauncher: instances/<name>; GDLauncher: instances/<name>[/instance].

A folder counts when it holds a Drehmal save, the original Drehmal resource
pack, or most of the map's pinned mods, or its instance is named Drehmal.
Everything takes home/appdata/platform as arguments, so tests run on fake trees.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field

PRISM_LIKE = ("PrismLauncher", "ElyPrismLauncher", "PolyMC", "multimc", "MultiMC")
FLATPAK = {"PrismLauncher": "org.prismlauncher.PrismLauncher", "PolyMC": "org.polymc.PolyMC"}


@dataclass
class GameDir:
    path: str
    launcher: str
    label: str
    saves: list = field(default_factory=list)  # gamedir.Save of the Drehmal saves
    pack: bool = False
    mods: int = 0


def _env(name, env):
    return (env if env is not None else os.environ).get(name)


def roots(home=None, platform=None, env=None):
    """[(launcher, kind, path)]: kind is 'game' (a game folder), 'instances' (a folder of instances),
    'profiles' (each child is a game folder)."""
    home = home or os.path.expanduser("~")
    platform = platform or sys.platform
    out = []
    if platform == "win32":
        appdata = _env("APPDATA", env) or os.path.join(home, "AppData", "Roaming")
        official = os.path.join(appdata, ".minecraft")
        data = [appdata]
    elif platform == "darwin":
        sup = os.path.join(home, "Library", "Application Support")
        official = os.path.join(sup, "minecraft")
        data = [sup]
    else:
        official = os.path.join(home, ".minecraft")
        data = [_env("XDG_DATA_HOME", env) or os.path.join(home, ".local", "share")]
        for name, app in FLATPAK.items():
            out.append((name, "prism", os.path.join(home, ".var", "app", app, "data", name)))
        out.append(("Modrinth App", "profiles", os.path.join(home, ".var", "app", "com.modrinth.ModrinthApp", "data",
                                                            "ModrinthApp", "profiles")))
    out.insert(0, ("Minecraft Launcher", "official", official))
    for d in data:
        for name in PRISM_LIKE:
            out.append((name, "prism", os.path.join(d, name)))
        for app in ("ModrinthApp", "com.modrinth.theseus"):
            out.append(("Modrinth App", "profiles", os.path.join(d, app, "profiles")))
        out.append(("ATLauncher", "instances", os.path.join(d, "ATLauncher", "instances")))
        out.append(("GDLauncher", "instances", os.path.join(d, "gdlauncher_next", "instances")))
        out.append(("GDLauncher", "instances", os.path.join(d, "gdlauncher_carbon", "data", "instances")))
    docs = os.path.join(home, "Documents") if platform == "darwin" else home
    out.append(("CurseForge", "profiles", os.path.join(docs, "curseforge", "minecraft", "Instances")))
    return out


def _cfg_value(path, key):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                k, _, v = line.partition("=")
                if k.strip() == key:
                    return v.strip()
    except OSError:
        pass
    return None


def _prism_instances(root):
    for cfg in ("prismlauncher.cfg", "elyprismlauncher.cfg", "polymc.cfg", "multimc.cfg"):
        v = _cfg_value(os.path.join(root, cfg), "InstanceDir")
        if v:
            return v if os.path.isabs(v) else os.path.join(root, v)
    return os.path.join(root, "instances")


def _instance_game(inst):
    """The game folder inside an instance folder."""
    for sub in ("minecraft", ".minecraft", "instance"):
        p = os.path.join(inst, sub)
        if os.path.isdir(p):
            return p
    return inst


def _children(path):
    try:
        return sorted(n for n in os.listdir(path) if os.path.isdir(os.path.join(path, n)) and not n.startswith("_"))
    except OSError:
        return []


def candidates(home=None, platform=None, env=None):
    """Every game folder the launchers know of: [(path, launcher, label)], each path once."""
    seen, out = set(), []

    def add(path, launcher, label):
        key = os.path.normcase(os.path.realpath(path))
        if os.path.isdir(path) and key not in seen:
            seen.add(key)
            out.append((path, launcher, label))

    for launcher, kind, path in roots(home, platform, env):
        if kind == "official":
            add(path, launcher, "основная папка")
            for gd, name in _profile_dirs(path):
                add(gd, launcher, name)
        elif kind == "prism":
            inst = _prism_instances(path)
            for n in _children(inst):
                name = _cfg_value(os.path.join(inst, n, "instance.cfg"), "name") or n
                add(_instance_game(os.path.join(inst, n)), launcher, name)
        elif kind == "instances":
            for n in _children(path):
                add(_instance_game(os.path.join(path, n)), launcher, n)
        else:
            for n in _children(path):
                add(os.path.join(path, n), launcher, n)
    return out


def _profile_dirs(official):
    """gameDir of each profile in launcher_profiles.json."""
    try:
        with open(os.path.join(official, "launcher_profiles.json"), encoding="utf-8") as f:
            profiles = json.load(f).get("profiles", {})
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for p in profiles.values() if isinstance(profiles, dict) else []:
        if isinstance(p, dict) and isinstance(p.get("gameDir"), str) and p["gameDir"]:
            out.append((os.path.expanduser(p["gameDir"]), p.get("name") or os.path.basename(p["gameDir"])))
    return out


def inspect(path, launcher="", label=""):
    """A GameDir with its Drehmal traces."""
    from . import gamedir as G
    from . import inputs as IN
    data = IN.load()
    g = GameDir(path, launcher, label)
    g.saves = G.list_saves(path)
    pk = data["resourcepack"]
    rp = os.path.join(path, "resourcepacks")
    try:
        g.pack = any(os.path.getsize(os.path.join(rp, n)) == pk["size"] for n in os.listdir(rp)
                     if n.lower().endswith(".zip"))
    except OSError:
        g.pack = False
    have = G.present_mods(path)
    g.mods = sum(1 for m in data["mods"] if m["id"] in have)
    return g


def is_drehmal(g, n_mods):
    return bool(g.saves) or g.pack or (n_mods and g.mods * 2 > n_mods) or "drehmal" in g.label.lower() \
        or "drehmal" in os.path.basename(os.path.normpath(g.path)).lower()


def find(home=None, platform=None, env=None):
    """Game folders with Drehmal, best first (saves, then the pack, then the mods)."""
    from . import inputs as IN
    n_mods = len(IN.load()["mods"])
    out = []
    for path, launcher, label in candidates(home, platform, env):
        g = inspect(path, launcher, label)
        if is_drehmal(g, n_mods):
            out.append(g)
    out.sort(key=lambda g: (not g.saves, not g.pack, -g.mods))
    return out
