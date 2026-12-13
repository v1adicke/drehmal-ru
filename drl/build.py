"""`drl build`: world delta, datapacks and overlay pack from the pristine map.

build/<variant>/
  world/            changed region, entity and data files only (layer over the pristine world)
  datapacks/*.zip   the four packs, same file names as the originals
  Drehmal-RU.zip    overlay resource pack (goes above the original pack)
  report.json       counts, untranslated units, issues
"""
from __future__ import annotations

import io
import json
import os
import shutil
import time
import zipfile
from collections import Counter
from functools import partial

from . import datapack as D
from . import engine as E
from . import fit as F
from . import paths
from . import respack as RP
from . import tm as T
from . import world as W
from .extract import load_index, load_keys, load_units
from .region import write_atomic

PACK_DESC = "Drehmal: APOTHEOSIS 2.2.2f — русский перевод (поверх оригинального пакета)"


def engine_factory(variant, known=None):
    """(factory, name_map, name_conflicts) for 'pseudo' or 'ru'."""
    known = known if known is not None else RP.known_keys()
    if variant == "pseudo":
        units = load_units()  # the English of every unit: maintainer only
        allow = E.load_unit_allow()
        names, conflicts = T.name_map(units, lambda src: None if E.kept(src, "name", allow) else E.pseudo(src))
        return partial(E.Pseudo, known, paginate=F.paginate, allow=allow, names=names), names, conflicts
    tm = T.load_tm()
    TM_DIGEST[variant] = T.digest(tm)
    names, conflicts = T.names_from_index(load_index(), tm)
    return partial(T.TMEngine, known, tm, names, keep=frozenset(T.load_keep())), names, conflicts


def build_overlay(eng, names, out_path):
    """Overlay pack: ru_ru.json, rewritten texture rules, translated texts."""
    files = {}
    files["pack.mcmeta"] = json.dumps({"pack": {"pack_format": 15, "description": PACK_DESC}},
                                      ensure_ascii=False, indent=2).encode("utf-8")
    try:
        files["pack.png"] = RP.read_pack("pack.png")
    except KeyError:
        pass
    referenced = _referenced_keys() | RP.subtitle_keys()
    ru = {}
    for k, (en, van) in sorted(RP.lang_units().items()):
        if van is None and k not in referenced:
            continue
        out = eng.plain(en, "lang", {"where": f"lang:{k}"})
        if out is not None:
            ru[k] = out
    files["assets/minecraft/lang/ru_ru.json"] = json.dumps(ru, ensure_ascii=False, indent=1).encode("utf-8")
    missing = []
    en_names = sorted(names)
    for name in RP.properties_files():
        # latin-1 keeps every byte of the lines we do not touch; ours are ASCII
        text = RP.read_pack(name).decode("latin-1")
        new, changed = RP.rewrite_properties(text, names, en_names, missing, RP.mod_of(name))
        if changed:
            files[name] = new.encode("latin-1")
    tx = RP.texts()
    if "splashes.txt" in tx:
        lines = []
        for line in tx["splashes.txt"].split("\n"):
            out = eng.plain(line, "splash", {"where": "texts/splashes.txt"}) if line.strip() else None
            lines.append(out if out is not None else line)
        files["assets/minecraft/texts/splashes.txt"] = "\n".join(lines).encode("utf-8")
    from . import holotext as H
    holo = {"rendered": 0, "small": [], "overflow": []}
    panels = H.load_panels()
    for name, panel_ru in sorted(H.record(eng).items()):
        try:
            png, scale, fits = H.render_panel(name, panels[name], panel_ru)
        except ValueError as e:  # markers do not match the runs
            holo["overflow"].append(f"{name}: {e}")
            continue
        files[panels[name]["png"]] = png
        holo["rendered"] += 1
        if scale > 1:
            holo["small"].append(name)
        if not fits:
            holo["overflow"].append(name)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(files):
            zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(zi, files[name])
    write_atomic(out_path, buf.getvalue())
    return {"lang_keys": len(ru), "properties": sum(1 for n in files if n.endswith(".properties")),
            "rule_names_unmapped": sorted(set(missing)), "holotext": holo}


def _referenced_keys():
    return load_keys()


TM_DIGEST = {}


def build(variant, procs=None, log=print):
    t0 = time.time()
    out = os.path.join(paths.BUILD, variant)
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    known = RP.known_keys()
    factory, names, conflicts = engine_factory(variant, known)
    report = {"variant": variant, "name_conflicts": conflicts, "issues": Counter(), "miss": Counter(),
              "tm_digest": TM_DIGEST.get(variant)}
    delta = os.path.join(out, "world")
    stats = Counter()
    issues = []
    for res in W.run_regions(paths.WORLD, factory, out=delta, procs=procs, verify=True):
        stats.update(res["stats"])
        issues += res["issues"]
        report["miss"].update(res.get("miss", {}))
    log(f"world regions: {stats['changed_chunks']} chunks changed in {time.time() - t0:.0f}s")
    eng = factory()
    for rel, _role in W.nbt_files(paths.WORLD):
        new, n = W.process_nbt_file(os.path.join(paths.WORLD, rel), rel, eng)
        if new is not None:
            dst = os.path.join(delta, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            write_atomic(dst, new)
            stats["nbt_files"] += 1
    os.makedirs(os.path.join(out, "datapacks"))
    for pack in D.PACKS:
        ch = D.process_pack(os.path.join(paths.DATAPACK_DIR, f"{pack}.zip"), pack, eng,
                            os.path.join(out, "datapacks", f"{pack}.zip"))
        stats[f"dp_{pack}_files"] = len(ch)
    log(f"datapacks built, {time.time() - t0:.0f}s")
    report["overlay"] = build_overlay(eng, names, os.path.join(out, "Drehmal-RU.zip"))
    issues += eng.issues
    if hasattr(eng, "miss"):
        report["miss"].update(eng.miss)
    report["stats"] = dict(stats)
    report["issues"] = dict(Counter(i["kind"] for i in issues))
    report["issue_samples"] = issues[:50]
    report["miss"] = dict(report["miss"])
    report["seconds"] = round(time.time() - t0)
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    return report
