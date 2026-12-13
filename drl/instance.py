"""`drl install`: an ElyPrismLauncher instance that plays the localized map.

Instance: Minecraft 1.20.1, the Fabric loader and the 25 mods of the
official installer (pinned with their sha512 in l10n/inputs.json),
language ru_ru, the original resource pack with
the overlay above it, and a save built from the pristine world plus a build.
Java 21 comes from drl.local.toml; without it the launcher picks one (AutomaticJava).
The launcher folder also comes from drl.local.toml (maintainer only).
"""
from __future__ import annotations

import json
import os
import shutil

from . import apply as A
from . import datapack as D
from . import paths
from . import tm as T


def manifest_path():
    return os.path.join(paths.WORK, "installer-manifest.json")


def mod_cache():
    return os.path.join(paths.WORK, "mods")


INSTANCE = "Drehmal-RU"
SAVE_NAME = "Drehmal APOTHEOSIS RU"


def manifest():
    with open(manifest_path(), encoding="utf-8") as f:
        return json.load(f)["latest"]


def fetch_mods(dest=None, log=print):
    """The 25 mods of l10n/inputs.json in `dest` (default: work/mods), each checked against its
    pinned sha512; missing or damaged ones are downloaded from their Modrinth CDN address."""
    from . import inputs as IN
    dest = dest or mod_cache()
    os.makedirs(dest, exist_ok=True)
    out = []
    for mod in IN.load()["mods"]:
        path = os.path.join(dest, mod["file"])
        if not IN.matches(path, mod["size"], mod["sha512"], "sha512"):
            IN.download(mod["url"], path, mod["size"], mod["sha512"], algo="sha512", log=log)
            log(f"downloaded {mod['file']} ({mod['size'] // 1024} KiB)")
        out.append(path)
    return out


def fabric_version():
    from . import inputs as IN
    return IN.load()["fabric"]["loader"]


def instance_dir(name=INSTANCE):
    return os.path.join(paths.require("LAUNCHER", "launcher folder (launcher)"), "instances", name)


INSTANCE_CFG = """[General]
ConfigVersion=1.3
InstanceType=OneSix
{java}MaxMemAlloc=6144
MinMemAlloc=2048
OverrideMemory=true
iconKey=default
name=Drehmal: APOTHEOSIS (RU)
notes=Русский перевод карты Drehmal: APOTHEOSIS 2.2.2f. Собран инструментом drl.
"""
JAVA_CFG = """AutomaticJava=false
IgnoreJavaCompatibility=true
JavaPath={java}
OverrideJavaLocation=true
"""
AUTO_JAVA_CFG = "AutomaticJava=true\n"


def instance_cfg():
    """instance.cfg: the Java of drl.local.toml, or the launcher's own choice (AutomaticJava) without one."""
    java = JAVA_CFG.format(java=paths.JAVA) if paths.JAVA else AUTO_JAVA_CFG
    return INSTANCE_CFG.format(java=java)


def mmc_pack(fabric_version):
    return {
        "components": [
            {"uid": "net.minecraft", "version": "1.20.1", "important": True},
            {"uid": "net.fabricmc.intermediary", "version": "1.20.1", "dependencyOnly": True},
            {"uid": "net.fabricmc.fabric-loader", "version": fabric_version},
        ],
        "formatVersion": 1,
    }


def pack_entry(path):
    return "file/" + os.path.basename(path)


def options_txt(existing, packs):
    """options.txt with ru_ru and the pack order (later = higher), other lines kept."""
    lines = [ln for ln in existing.splitlines() if not ln.startswith(("lang:", "resourcePacks:"))]
    lines.append("lang:ru_ru")
    lines.append("resourcePacks:" + json.dumps(["vanilla", "fabric"] + packs, ensure_ascii=False))
    return "\n".join(lines) + "\n"


def install(variant="ru", name=INSTANCE, log=print, replace_save=False):
    """Create or update the instance; build a fresh save only if none exists (or replace_save)."""
    build = os.path.join(paths.BUILD, variant)
    if not os.path.isdir(build):
        raise FileNotFoundError(f"{build}: run drl build {variant} first")
    tm = T.load_tm() if variant == "ru" else None
    if tm is not None:
        with open(os.path.join(build, "report.json"), encoding="utf-8") as f:
            if json.load(f).get("tm_digest") != T.digest(tm):
                raise OSError("the translation differs from the one the last build used; run drl build ru first")
    mods = fetch_mods(log=log)
    inst = instance_dir(name)
    mc = os.path.join(inst, "minecraft")
    for d in ("mods", "resourcepacks", "saves"):
        os.makedirs(os.path.join(mc, d), exist_ok=True)
    cfg = os.path.join(inst, "instance.cfg")
    if not os.path.exists(cfg):
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(instance_cfg())
    fabric = fabric_version()
    with open(os.path.join(inst, "mmc-pack.json"), "w", encoding="utf-8") as f:
        json.dump(mmc_pack(fabric), f, indent=4)
    wanted = {os.path.basename(p) for p in mods}
    # remove only jars an earlier install put there; a mod the player added stays
    owned_file = os.path.join(mc, "mods", ".drl-installed.json")
    owned = set(json.load(open(owned_file, encoding="utf-8"))) if os.path.exists(owned_file) else set()
    for f in sorted(owned - wanted):
        if os.path.exists(os.path.join(mc, "mods", f)):
            os.remove(os.path.join(mc, "mods", f))
    with open(owned_file, "w", encoding="utf-8") as fh:
        json.dump(sorted(wanted), fh, indent=1)
    for p in mods:
        dst = os.path.join(mc, "mods", os.path.basename(p))
        if not os.path.exists(dst) or A._differs(p, dst):
            shutil.copy2(p, dst)
    rp = os.path.join(mc, "resourcepacks")
    orig = os.path.join(rp, os.path.basename(paths.PACK_ZIP))
    if not os.path.exists(orig) or os.path.getsize(orig) != os.path.getsize(paths.PACK_ZIP):
        shutil.copy2(paths.PACK_ZIP, orig)
    overlay = os.path.join(rp, "Drehmal-RU.zip")
    shutil.copy2(os.path.join(build, "Drehmal-RU.zip"), overlay)
    opts = os.path.join(mc, "options.txt")
    old = open(opts, encoding="utf-8").read() if os.path.exists(opts) else ""
    with open(opts, "w", encoding="utf-8") as f:
        f.write(options_txt(old, [pack_entry(orig), pack_entry(overlay)]))
    save = os.path.join(mc, "saves", SAVE_NAME)
    made = False
    if os.path.exists(save + ".replaced"):
        raise OSError(f"{save}.replaced exists (an earlier replace stopped half-way); look at it first")
    if not os.path.exists(save):
        os.replace(_fresh_save(save, build, log), save)
        os.remove(os.path.join(save, ".drl-partial"))
        made = True
    elif replace_save:
        A.check_closed(save)
        tmp = _fresh_save(save, build, log)  # the old save stays until the new one is complete
        old_save = save + ".replaced"
        with A.SaveLock(save):
            os.replace(save, old_save)
            try:
                os.replace(tmp, save)
            except BaseException:
                os.replace(old_save, save)
                raise
        os.remove(os.path.join(save, ".drl-partial"))
        shutil.rmtree(old_save)
        made = True
    if tm is not None:
        A.record_ledger(tm)
    return {"instance": inst, "save": save, "new_save": made, "mods": len(mods)}


def _fresh_save(save, build, log):
    """Pristine world + the build's changed files + the built datapacks, in save + ".partial".

    Returns that folder; the caller moves it into place."""
    tmp = save + ".partial"
    mark = os.path.join(tmp, ".drl-partial")
    if os.path.exists(tmp):
        if not os.path.exists(mark):
            raise OSError(f"{tmp} exists and was not made by drl; move it away first")
        shutil.rmtree(tmp)
    need = sum(os.path.getsize(os.path.join(r, f)) for r, _d, fs in os.walk(paths.WORLD) for f in fs)
    free = shutil.disk_usage(os.path.dirname(save)).free
    if free < need * 1.1:
        raise OSError(f"not enough disk for a new save: {free >> 20} MB free, {need >> 20} MB needed")
    log(f"copying the pristine world to {tmp}")
    os.makedirs(tmp)
    open(mark, "w", encoding="utf-8").close()
    try:
        shutil.copytree(paths.WORLD, tmp, dirs_exist_ok=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    delta = os.path.join(build, "world")
    for root, _dirs, files in os.walk(delta):
        for f in files:
            src = os.path.join(root, f)
            rel = os.path.relpath(src, delta)
            dst = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):
                os.remove(dst)
            shutil.copy2(src, dst)
    for pack in D.PACKS:
        shutil.copy2(os.path.join(build, "datapacks", f"{pack}.zip"), os.path.join(tmp, "datapacks", f"{pack}.zip"))
    log(f"save ready: {tmp}")
    return tmp
