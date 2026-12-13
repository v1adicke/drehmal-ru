"""`drl extract`: build the unit database from the pristine world, datapacks and pack."""
from __future__ import annotations

import json
import os
import time
import zipfile
from collections import Counter
from functools import partial

from . import datapack as D
from . import engine as E
from . import paths
from . import respack as RP
from . import world as W


def collect_all(known, procs=None, log=print):
    col = E.Collector(known)
    t = time.time()
    n = 0
    for res in W.run_regions(paths.WORLD, partial(E.Collector, known), out=None, procs=procs, verify=False):
        col.merge(res["collected"])
        n += 1
    log(f"world regions: {n} files, {time.time() - t:.0f}s")
    for rel, _role in W.nbt_files(paths.WORLD):
        W.process_nbt_file(os.path.join(paths.WORLD, rel), rel, col, verify=False)
    for pack in D.PACKS:
        with zipfile.ZipFile(os.path.join(paths.DATAPACK_DIR, f"{pack}.zip")) as zf:
            for info in zf.infolist():
                if not info.is_dir():
                    D.process_entry(pack, info.filename, zf.read(info), col)
    log(f"datapacks done, {time.time() - t:.0f}s")
    # resource pack text
    referenced = set(col.keys) | RP.subtitle_keys()
    for k, (en, van) in RP.lang_units().items():
        if van is None and k not in referenced:
            continue  # obsolete key nothing in the map uses
        col._rec("plain", en, "lang", {"where": f"lang:{k}"}, {"lang_key": k, "vanilla_en": van})
    tx = RP.texts()
    for line in tx.get("splashes.txt", "").split("\n"):
        if line.strip():
            col._rec("plain", line, "splash", {"where": "texts/splashes.txt"})
    if tx.get("end.txt", "").strip():
        col._rec("plain", tx["end.txt"], "end_text", {"where": "texts/end.txt"})
    from . import holotext as H
    H.record(col)
    return col


def write_db(col, out_dir=None):
    out_dir = out_dir or paths.WORK
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "units.jsonl"), "w", encoding="utf-8") as f:
        for k in sorted(col.units):
            u = dict(col.units[k])
            u["roles"] = dict(u["roles"])
            f.write(json.dumps(u, ensure_ascii=False) + "\n")
    with open(os.path.join(out_dir, "lore_blocks.jsonl"), "w", encoding="utf-8") as f:
        for (lines, name), n in sorted(col.lore_blocks.items(), key=lambda x: (-x[1], str(x[0]))):
            f.write(json.dumps({"lines": list(lines), "name": name, "n": n}, ensure_ascii=False) + "\n")
    with open(os.path.join(out_dir, "selector_names.json"), "w", encoding="utf-8") as f:
        json.dump(dict(col.selector_names), f, ensure_ascii=False, indent=1)
    with open(os.path.join(out_dir, "keys.json"), "w", encoding="utf-8") as f:
        json.dump(dict(col.keys), f, ensure_ascii=False, indent=1)
    with open(os.path.join(out_dir, "issues.jsonl"), "w", encoding="utf-8") as f:
        for i in col.issues:
            f.write(json.dumps(i, ensure_ascii=False) + "\n")


INDEX_FIELDS = ("id", "kind", "roles", "n", "where")


def index_row(u):
    """The published form of a unit: no English, except the flat name of a unit used as a name
    (item and mob names: selectors and texture rules match them)."""
    from .rewrite import flatten_unit
    row = {k: u[k] for k in INDEX_FIELDS}
    row["roles"] = dict(sorted(u["roles"].items()))
    if u["kind"] == "c" and "name" in u["roles"]:
        row["name"] = flatten_unit(u["src"])
    return row


def write_index(units, keys, l10n=None):
    """l10n/index/units.jsonl (slim unit index) and l10n/index/keys.json (referenced lang keys)."""
    from . import holotext as H
    d = os.path.join(l10n or paths.L10N, "index")
    os.makedirs(d, exist_ok=True)
    rows = {u["id"]: index_row(u) for u in units}
    if not os.path.exists(H.src_file()):
        # without the local English holotext transcriptions the panels are not collected: keep their rows
        panel_ids = {e["id"] for e in H.load_panels().values()}
        path = os.path.join(d, "units.jsonl")
        if os.path.exists(path):
            for r in load_index(l10n):
                if r["id"] in panel_ids:
                    rows.setdefault(r["id"], r)
    with open(os.path.join(d, "units.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        for i in sorted(rows):
            f.write(json.dumps(rows[i], ensure_ascii=False) + "\n")
    with open(os.path.join(d, "keys.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(sorted(keys), f, ensure_ascii=False, indent=1)
        f.write("\n")


def load_index(l10n=None):
    """The slim unit index (list of rows)."""
    with open(os.path.join(l10n or paths.L10N, "index", "units.jsonl"), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_keys(l10n=None):
    with open(os.path.join(l10n or paths.L10N, "index", "keys.json"), encoding="utf-8") as f:
        return set(json.load(f))


def units_path():
    return os.path.join(paths.WORK, "units.jsonl")


def have_units():
    return os.path.isfile(units_path())


def require_units():
    """work/units.jsonl (every unit with its English), or a SystemExit saying how to make it."""
    if not have_units():
        raise SystemExit(f"{units_path()} is missing: this command needs the English text of the map; "
                         f"run `drl extract` with the pristine map in extracted/ (see docs/maintaining.md)")
    return load_units()


def load_units(path=None):
    with open(path or os.path.join(paths.WORK, "units.jsonl"), encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def summary(units):
    by = Counter()
    words = Counter()
    for u in units:
        role = max(u["roles"], key=u["roles"].get)
        key = f"{u['kind']}/{role}"
        by[key] += 1
        words[key] += len(E.unit_letters(u["src"] if not isinstance(u["src"], list) else
                                         [x for x in u["src"] if x]).split())
    return by, words
