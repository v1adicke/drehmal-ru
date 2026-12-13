"""Command line: `uv run drl <command>`."""
from __future__ import annotations

import argparse
import os
import sys


def version():
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as v
    try:
        return v("drehmal-ru")
    except PackageNotFoundError:
        return "dev"


def cmd_extract(args):
    from . import extract as X
    from . import respack as RP
    known = RP.known_keys()
    col = X.collect_all(known, procs=args.procs)
    X.write_db(col)
    units = X.load_units()
    X.write_index(units, col.keys)
    by, words = X.summary(units)
    total = sum(words.values())
    print(f"units: {len(units)}, words: {total}")
    for k in sorted(by, key=lambda k: -words[k]):
        print(f"  {k:28s} {by[k]:6d} units {words[k]:7d} words")
    print(f"issues: {len(col.issues)} (work/issues.jsonl)")


def cmd_audit(args):
    import json
    import os

    from . import audit as A
    from . import datapack as D
    from . import extract as X
    from . import paths
    units = X.load_units()
    cov = A.covered_text(units)
    runs = A.sweep_world(paths.WORLD, procs=args.procs)
    runs.update({k: v for k, v in A.sweep_datapacks(
        [(p, os.path.join(paths.DATAPACK_DIR, f"{p}.zip")) for p in D.PACKS]).items() if k not in runs})
    unc = A.uncovered(runs, cov, A.load_allow())
    with open(os.path.join(paths.WORK, "audit.jsonl"), "w", encoding="utf-8") as f:
        for k in sorted(unc, key=lambda k: (unc[k][0], k)):
            f.write(json.dumps({"run": k, "where": unc[k]}, ensure_ascii=False) + "\n")
    c = A.classify([w[0] for w in unc.values()])
    print(f"english runs: {len(runs)}, not covered by any unit: {len(unc)} (work/audit.jsonl)")
    for k, n in c.most_common(40):
        print(f"  {k:60s} {n}")


def cmd_build(args):
    import json

    from . import build as B
    rep = B.build(args.variant, procs=args.procs)
    show = {k: rep[k] for k in ("stats", "miss", "issues", "seconds")}
    show["overlay"] = {k: v for k, v in rep["overlay"].items() if k != "rule_names_unmapped"}
    show["rule_names_unmapped"] = len(rep["overlay"]["rule_names_unmapped"])
    show["name_conflicts"] = len(rep["name_conflicts"])
    print(json.dumps(show, ensure_ascii=False, indent=1))


def cmd_check(args):
    import json
    import os
    from collections import Counter

    from . import checks as C
    from . import paths
    which = args.only or ["english", "logic", "fit", "integrity"]
    result = {}
    col = None
    if "english" in which or "logic" in which:
        col = C.collect_built(args.variant, args.procs)
    if "english" in which:
        r = C.check_english(args.variant, args.procs, col)
        result["english_units"] = r["english_units"]
        result["sweep_uncovered"] = r["sweep_uncovered"]
    if "logic" in which:
        result["logic"] = C.check_logic(args.variant, col)
    if "fit" in which:
        result["fit"] = C.check_fit(args.variant)
        if args.variant == "pseudo":  # fake Cyrillic is not meant to fit; reported only
            for x in result["fit"]:
                x["severity"] = "warning"
    if "integrity" in which:
        result["integrity"] = C.check_integrity(args.variant)
    if "server" in which:
        from . import server as S
        r = S.check(args.variant, accept_eula=args.accept_eula)
        with open(os.path.join(paths.BUILD, args.variant, "server.json"), "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        print(f"server: up={r['up']} baseline problems={r['baseline_problems']} "
              f"problems={r['problems']} new={len(r['new'])} gone={len(r['gone'])}")
        result["server"] = r["new"] if r["up"] else ["server did not come up"]
    path = os.path.join(paths.BUILD, args.variant, "checks.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    failed = False
    for k, v in result.items():
        errs = [x for x in v if not (isinstance(x, dict) and x.get("severity") == "warning")] \
            if isinstance(v, list) else list(v)
        warn = len(v) - len(errs)
        kinds = Counter((x.get("check") or x.get("role") or "?") if isinstance(x, dict) else "run" for x in errs)
        print(f"{k:16s} errors={len(errs):5d} warnings={warn:5d} {dict(kinds.most_common(6))}")
        failed |= bool(errs)
    print(f"details: {path}")
    return 1 if failed else 0


def cmd_apply(args):
    import json
    import os

    from . import apply as A
    from . import build as B
    from . import paths
    from . import respack as RP
    from . import tm as T
    tm = T.load_tm()
    _f, names, conflicts = B.engine_factory("ru")
    if conflicts:
        print(f"refusing: {len(conflicts)} names have two renderings (see drl check ru --only logic)")
        return 1
    ix = A.Index(tm, names, A.load_ledger())
    known = RP.known_keys()
    pack_dir = os.path.join(paths.BUILD, "ru", "datapacks")
    from . import datapack as D
    missing = [p for p in D.PACKS if not os.path.isfile(os.path.join(pack_dir, f"{p}.zip"))]
    if missing:
        print(f"refusing: build/ru/datapacks lacks {missing}; run drl build ru first")
        return 1
    # the world edits use the live TM, the datapacks come from the build: they must agree
    with open(os.path.join(paths.BUILD, "ru", "report.json"), encoding="utf-8") as f:
        built = json.load(f).get("tm_digest")
    if built != T.digest(tm) or B.TM_DIGEST.get("ru") != built:
        print("refusing: the translation differs from the one the last build used; "
              "run drl build ru first, so the datapacks match")
        return 1
    if not os.path.isfile(os.path.join(args.save, "datapacks", "hi_drehmal.zip")):
        print(f"refusing: {args.save} has no datapacks/hi_drehmal.zip, not a Drehmal save")
        return 1
    try:
        from functools import partial
        rep = A.apply_save(args.save, partial(A.ApplyEngine, known, ix), pack_dir=pack_dir,
                           procs=args.procs, dry_run=args.dry_run)
    except A.WorldOpen as ex:
        print(ex)
        return 2
    except ValueError as ex:
        print(f"refusing: {ex}")
        return 1
    if not args.dry_run:
        n = A.record_ledger(tm)
        rep["ledger_added"] = n
    print(json.dumps({k: rep[k] for k in rep if not k.endswith("_samples")}, ensure_ascii=False, indent=1))
    return 0


def cmd_install(args):
    import json

    from . import instance as I
    try:
        rep = I.install("ru", replace_save=args.replace_save)
    except (FileNotFoundError, OSError) as ex:
        print(ex)
        return 1
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


def cmd_lock_inputs(args):
    from . import inputs as IN
    try:
        IN.lock_inputs()
    except (OSError, ValueError) as ex:
        print(f"refusing: {ex}")
        return 1
    return 0


def cmd_fetch(args):
    """Download the official world shards and resource pack into downloads/ (hash-checked, resumable)."""
    from . import inputs as IN
    from . import paths
    data = IN.load()
    down = os.path.join(paths.ROOT, "downloads")
    try:
        for s in data["map"]["shards"]:
            IN.download(s["url"], os.path.join(down, "world", s["name"]), s["size"], s["sha256"])
            print(f"{s['name']}: ok")
        pk = data["resourcepack"]
        IN.download(pk["urls"], os.path.join(down, "resourcepack", pk["name"]), pk["size"], pk["sha256"])
        print(f"{pk['name']}: ok")
        print(f"client jar: {IN.client_jar()}")
    except IN.InputError as ex:
        print(ex)
        return 1
    return 0


def cmd_unpack(args):
    """Unzip the downloaded shards into extracted/world (the pristine world the tool reads)."""
    from . import inputs as IN
    from . import paths
    data = IN.load()
    world = paths.WORLD
    if os.path.isdir(world) and os.listdir(world):
        print(f"refusing: {world} is not empty")
        return 1
    for s in data["map"]["shards"]:
        z = os.path.join(paths.ROOT, "downloads", "world", s["name"])
        if not IN.matches(z, s["size"], s["sha256"]):
            print(f"refusing: {z} is missing or differs from l10n/inputs.json (drl fetch)")
            return 1
        n = IN.extract(z, world)
        print(f"{s['name']}: {n} entries")
    return 0


def cmd_fingerprint(args):
    import json

    from . import fingerprint as FP
    from . import paths
    if args.write_expected:
        FP.write_expected(procs=args.procs)
        return 0
    build = os.path.join(paths.BUILD, "ru")
    layers = [args.save] if args.save else [os.path.join(build, "world"), paths.WORLD]
    packs = args.packs or (os.path.join(args.save, "datapacks") if args.save else os.path.join(build, "datapacks"))
    overlay = args.overlay or os.path.join(build, "Drehmal-RU.zip")
    got = FP.fingerprint(layers, packs, overlay, args.procs)
    if args.json:
        print(json.dumps(got, indent=0, sort_keys=True))
        return 0
    diff = FP.compare(got, FP.load_expected())
    for line in diff[:50]:
        print(line)
    print("fingerprint: equal to l10n/expected.json" if not diff else f"fingerprint: {len(diff)} differences")
    return 1 if diff else 0


def cmd_release_assets(args):
    """dist/: the wheel, the three install scripts with this release's tag, version and wheel sha256,
    SHA256SUMS. A pre-release tag (v1.0.0-rc.1) carries the very wheel that becomes the release."""
    import glob
    import hashlib
    import re
    import shutil
    import subprocess
    import tomllib

    from . import paths
    probs, _missing = release_problems()
    if probs:
        print("release check failed:\n  " + "\n  ".join(probs))
        return 1
    root = paths.ROOT
    with open(os.path.join(root, "pyproject.toml"), "rb") as f:
        ver = tomllib.load(f)["project"]["version"]
    tag = args.tag or f"v{ver}"
    if not re.fullmatch(rf"v{re.escape(ver)}(-rc\.\d+)?", tag):
        print(f"tag {tag} does not belong to version {ver} (v{ver} or v{ver}-rc.N)")
        return 1
    dist = os.path.join(root, "dist")
    shutil.rmtree(dist, ignore_errors=True)
    subprocess.run(["uv", "build", "--wheel", "--out-dir", dist], cwd=root, check=True)
    wheel = os.path.join(dist, f"drehmal_ru-{ver}-py3-none-any.whl")
    if glob.glob(os.path.join(dist, "*.whl")) != [wheel]:
        print(f"expected exactly {wheel}")
        return 1

    def sha(path):
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    for name, nl in (("install.sh", "\n"), ("install.ps1", "\r\n"), ("drehmal-ru.cmd", "\r\n")):
        with open(os.path.join(root, "scripts", name), encoding="utf-8") as f:
            text = f.read().replace("@VERSION@", ver).replace("@WHEEL_SHA256@", sha(wheel))
            text = text.replace("@TAG@", tag)
        if re.search(r"@[A-Z0-9_]+@", text):
            print(f"{name}: a placeholder is left")
            return 1
        with open(os.path.join(dist, name), "w", encoding="utf-8", newline=nl) as f:
            f.write(text)
    names = sorted(n for n in os.listdir(dist) if not n.startswith("."))
    with open(os.path.join(dist, "SHA256SUMS"), "w", encoding="utf-8", newline="\n") as f:
        for n in names:
            f.write(f"{sha(os.path.join(dist, n))}  {n}\n")
    print(f"dist/: {', '.join(names)}, SHA256SUMS")
    return 0


def english_rows(l10n=None):
    """{file: ids} of published rows whose text is the unit's own English (the unit key of the text
    is the id itself): such text belongs in keep.jsonl, by id."""
    import glob

    from . import paths
    from . import tm as T
    from .engine import unit_key
    l10n = l10n or paths.L10N
    out = {}
    files = glob.glob(os.path.join(l10n, "tm", "*.jsonl")) + [os.path.join(l10n, "overrides.jsonl"),
                                                              os.path.join(l10n, "ledger.jsonl")]
    for path in sorted(files):
        rows = [(r, r.get("ru", r.get("shipped"))) for r in T.read_jsonl(path)]
        same = [r["id"] for r, text in rows if text is not None and unit_key(r["kind"], text) == r["id"]]
        if same:
            out[path] = same
    return out


def release_problems():
    """What stops a release: renderings missing from the ledger, English in the published rows,
    an expected fingerprint or index that does not belong to this translation."""
    import glob

    from . import apply as A
    from . import fingerprint as FP
    from . import paths
    from . import tm as T
    probs = []
    tm = T.load_tm()
    have = {(r["id"], A._h(r["shipped"])) for r in A.load_ledger()}
    missing = A.ledger_rows(tm, have)
    if missing:
        probs.append(f"{len(missing)} current renderings are not in l10n/ledger.jsonl (drl release-check --record)")
    rows = glob.glob(os.path.join(paths.L10N, "tm", "*.jsonl")) + [
        os.path.join(paths.L10N, "overrides.jsonl"), A.ledger_path()]
    for path in rows:
        if any("src" in r for r in T.read_jsonl(path)):
            probs.append(f"{os.path.relpath(path, paths.ROOT)}: rows carry English (src)")
    try:
        if FP.load_expected().get("tm_digest") != T.digest(tm):
            probs.append("l10n/expected.json belongs to another translation (drl build ru; drl fingerprint --write-expected)")
    except FileNotFoundError:
        probs.append("l10n/expected.json is missing")
    for path, same in english_rows().items():
        probs.append(f"{os.path.relpath(path, paths.ROOT)}: {len(same)} rows render the unit's own English "
                     f"(e.g. {same[0]}): list such units in l10n/keep.jsonl (drl fix <id> '<the English>') "
                     f"and drop the rows")
    locked = A.locked_line_changes(tm, A.load_ledger())
    if locked:
        probs.append(f"{len(locked)} signs change a line shipped without letters (e.g. {locked[0]}): saves read "
                     f"such a line as locked and keep it; leave that line as it was shipped")
    kept_shipped = sorted({r["id"] for r in A.load_ledger()} & set(T.load_keep()))
    if kept_shipped:
        probs.append(f"{len(kept_shipped)} kept units were shipped in Russian before (e.g. {kept_shipped[0]}): "
                     f"a save holding that Russian could not be brought back to the English")
    idx = {u["id"] for u in __import__("drl.extract", fromlist=["x"]).load_index()}
    stray = [i for i in tm if i not in idx]
    if stray:
        probs.append(f"{len(stray)} translated ids are not in l10n/index/units.jsonl (drl extract)")
    return probs, missing


def cmd_release_check(args):
    from . import apply as A
    from . import tm as T
    probs, missing = release_problems()
    if args.record and missing and english_rows():
        print("not recording: rows that render the English must go first")
    elif args.record and missing:
        print(f"ledger: {A.record_ledger(T.load_tm())} rows added")
        probs, missing = release_problems()
    for p in probs:
        print(p)
    print("release check: ok" if not probs else f"release check: {len(probs)} problems")
    return 1 if probs else 0


def cmd_export(args):
    from . import batches as BT
    if args.requeue:
        BT.requeue(args.wave)
    else:
        BT.export_wave(args.wave, max_distance=args.near, only=args.only.split(",") if args.only else None)
    return 0


def cmd_import(args):
    from . import batches as BT
    bad = 0
    for p in args.files:
        r = BT.import_file(p)
        bad += r["rejected_items"] > 0
    BT.status()
    return 0


def cmd_status(args):
    from . import batches as BT
    BT.status()
    return 0


def cmd_width(args):
    from . import fit as F
    from .rewrite import flatten_unit
    for t in args.text:
        for line in t.split("\n"):
            print(f"{F.width(flatten_unit(line)):4d} px  {line}")
    return 0


def cmd_review(args):
    from . import review as RV
    if args.todo:
        for f in args.files:
            path = f[:-8] + ".json" if f.endswith(".ru.json") else f
            print(f"{os.path.basename(path)}: {RV.todo(path)} to look at")
        return 0
    RV.run_reviews(args.files, parallel=args.parallel)
    return 0


def cmd_auto(args):
    from . import auto as AU
    from .extract import require_units
    AU.fill(require_units())
    return 0


def cmd_holo(args):
    from . import holotext as H
    H.make_sources(args.wiki)
    return 0


def cmd_find(args):
    """Find units by a fragment of their Russian (or English) text."""
    import json

    from . import extract as X
    from . import tm as T
    if args.english or X.have_units():
        units = X.require_units()
    else:  # without the extraction: Russian only, locations from the slim index
        units = X.load_index()
    tm = T.load_tm()
    if units and "src" in units[0]:
        tm = T.with_keep(tm, units)  # the kept units are found by their English
    tm = T.with_src(tm, units)
    units = {u["id"]: u for u in units}
    q = args.text.lower()
    n = 0
    for i, e in tm.items():
        ru = json.dumps(e["ru"], ensure_ascii=False)
        src = json.dumps(e["src"], ensure_ascii=False) if e["src"] is not None else None
        if q in ru.lower() or (args.english and src and q in src.lower()):
            u = units.get(i, {})
            print(f"{i}  [{', '.join(u.get('roles', {}))}]  {', '.join(u.get('where', [])[:2])}")
            if src is not None:
                print(f"   EN: {src[:300]}")
            print(f"   RU: {ru[:300]}")
            n += 1
            if n >= args.limit:
                break
    print(f"{n} found")
    return 0


def fix_problems(e, ru, roles=()):
    """Structural problems of a manual correction: shape, markers, § codes, placeholders, font,
    page size and count, sign lines."""
    from . import batches as BT
    from . import fit as F
    src = e["src"]
    # pages of books and written books may gain paragraph breaks; names, lore and sign lines may not
    breaks_ok = e["kind"] == "book" or "wbook_page" in roles
    if isinstance(src, list):
        if not isinstance(ru, list) or len(ru) != len(src):
            return [f"a {e['kind']} needs a JSON list of {len(src)} entries (use --json)"]
        probs = []
        for k, (s, r) in enumerate(zip(src, ru), 1):
            if (s is None) != (r is None):
                probs.append(f"entry {k}: null entries must stay null (and only those)")
            elif s is not None:
                probs += [f"entry {k}: {p}" for p in BT.check_text(s, r)
                          if not (breaks_ok and p.startswith("line break added"))]
                if e["kind"] == "book" and isinstance(r, str) and F.line_count(r) > 2 * F.BOOK_LINES:
                    probs.append(f"entry {k}: {F.line_count(r)} lines, a page holds {F.BOOK_LINES}")
                if e["kind"] == "sign" and isinstance(r, str) and "\n" in r:
                    probs.append(f"entry {k}: a sign line cannot hold a line break")
        if e["kind"] == "book" and not probs and len(F.paginate(ru)) > 100:
            probs.append(f"{len(F.paginate(ru))} pages after pagination; a book holds 100")
        return probs
    if not isinstance(src, str):
        return []
    probs = [p for p in BT.check_text(src, ru) if not (breaks_ok and p.startswith("line break added"))]
    if "wbook_page" in roles and isinstance(ru, str) and not probs:
        # a signed page is not repaginated: what passes the last line is not shown
        from .rewrite import flatten_unit
        n, limit = F.line_count(flatten_unit(ru)), max(F.BOOK_LINES, F.line_count(flatten_unit(src)))
        if n > limit:
            probs.append(f"{n} lines on a signed page, which shows {limit}")
    return probs


def cmd_fix(args):
    """Record a manual correction in l10n/overrides.jsonl (wins over the TM); the English itself
    (the map's own text again) goes into l10n/keep.jsonl by id."""
    import json
    import os

    from . import paths
    from . import tm as T
    from .extract import require_units
    units = require_units()
    tm = T.with_src(T.with_keep(T.load_tm(), units), units)
    if args.id not in tm:
        print(f"{args.id}: not in the TM")
        return 1
    e = tm[args.id]
    if e["src"] is None:
        print(f"{args.id}: not in work/units.jsonl; run drl extract")
        return 1
    try:
        ru = json.loads(args.ru) if args.json else args.ru
    except json.JSONDecodeError as ex:
        print(f"--json: {ex}")
        return 1
    from . import apply as A
    probs = fix_problems(e, ru, A.load_units_index()[0].get(args.id, ()))
    if probs and not args.force:
        print(f"{args.id}: not recorded:\n  " + "\n  ".join(probs) + "\n(--force records it anyway)")
        return 1
    path = os.path.join(paths.L10N, "overrides.jsonl")
    rows = [r for r in T.read_jsonl(path) if r["id"] != args.id]
    keep = [r for r in T.read_jsonl(T.keep_path()) if r["id"] != args.id]
    if ru == e["src"]:  # published by id only: the English is not repeated in l10n/
        keep = sorted(keep + [{"id": args.id, "kind": e["kind"]}], key=lambda r: r["id"])
    else:
        rows.append({"id": args.id, "kind": e["kind"], "ru": ru, "note": args.note or ""})
    T.write_jsonl(path, rows)
    T.write_jsonl(T.keep_path(), keep)
    print(f"{args.id}: {json.dumps(e['ru'], ensure_ascii=False)[:200]}\n  -> {json.dumps(ru, ensure_ascii=False)[:200]}")
    return 0


def main(argv=None):
    for s in (sys.stdout, sys.stderr):  # Russian messages on a console of another code page (Windows)
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="drl", description="Drehmal Russian localization tool")
    ap.add_argument("--version", action="version", version=f"%(prog)s {version()}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("extract", help="build work/units.jsonl from the pristine map")
    p.add_argument("--procs", type=int, help="worker processes (default: one per CPU but one, at most 7)")
    p.set_defaults(fn=cmd_extract)
    p = sub.add_parser("audit", help="sweep the pristine map for English the slot rules miss")
    p.add_argument("--procs", type=int, help="worker processes (default: one per CPU but one, at most 7)")
    p.set_defaults(fn=cmd_audit)
    p = sub.add_parser("build", help="build world delta, datapacks and overlay pack")
    p.add_argument("variant", choices=["pseudo", "ru"])
    p.add_argument("--procs", type=int, help="worker processes (default: one per CPU but one, at most 7)")
    p.set_defaults(fn=cmd_build)
    p = sub.add_parser("check", help="acceptance checks over a build")
    p.add_argument("variant", choices=["pseudo", "ru"])
    p.add_argument("--only", nargs="*", choices=["english", "logic", "fit", "integrity", "server"],
                   help="default: all but server (the server run takes minutes)")
    p.add_argument("--accept-eula", action="store_true",
                   help="accept Mojang's EULA for the local test server of --only server")
    p.add_argument("--procs", type=int, help="worker processes (default: one per CPU but one, at most 7)")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("apply", help="bring a save to the current translation (world must be closed)")
    p.add_argument("--save", required=True, help="the save folder (has level.dat)")
    p.add_argument("--dry-run", action="store_true", help="count what would change, write nothing")
    p.add_argument("--procs", type=int, help="worker processes (default: one per CPU but one, at most 7)")
    p.set_defaults(fn=cmd_apply)
    p = sub.add_parser("install", help="create or update the launcher instance and its save from build/ru")
    p.add_argument("--replace-save", action="store_true",
                   help="delete the instance's save and build a fresh one (the world must be closed)")
    p.set_defaults(fn=cmd_install)
    p = sub.add_parser("lock-inputs", help="write l10n/inputs.json from the verified local archives and mod cache")
    p.set_defaults(fn=cmd_lock_inputs)
    p = sub.add_parser("release-check", help="what stops a release: ledger, English in the data, expected fingerprint")
    p.add_argument("--record", action="store_true", help="append the missing renderings to the ledger first")
    p.set_defaults(fn=cmd_release_check)
    p = sub.add_parser("release-assets", help="dist/: wheel, install scripts for this version, SHA256SUMS")
    p.add_argument("--tag", help="the GitHub release tag the scripts download from (default v<version>; "
                                 "v<version>-rc.N for a pre-release)")
    p.set_defaults(fn=cmd_release_assets)
    p = sub.add_parser("fetch", help="download the official shards and resource pack into downloads/")
    p.set_defaults(fn=cmd_fetch)
    p = sub.add_parser("unpack", help="unzip the downloaded shards into extracted/world")
    p.set_defaults(fn=cmd_unpack)
    p = sub.add_parser("fingerprint", help="content fingerprint of an install, compared with l10n/expected.json")
    p.add_argument("--save", help="a save folder (default: the pristine world layered with build/ru)")
    p.add_argument("--packs", help="folder of the four datapack zips (default: the save's or build/ru's)")
    p.add_argument("--overlay", help="the overlay pack (default: build/ru/Drehmal-RU.zip)")
    p.add_argument("--json", action="store_true", help="print the fingerprint instead of comparing")
    p.add_argument("--write-expected", action="store_true", help="write l10n/expected.json from build/ru")
    p.add_argument("--procs", type=int)
    p.set_defaults(fn=cmd_fingerprint)
    p = sub.add_parser("export", help="write translation batches for a wave")
    p.add_argument("wave", choices=["A", "B"])
    p.add_argument("--requeue", action="store_true", help="fix batches from rejected answers")
    p.add_argument("--near", type=float, help="wave B: only books within this many blocks of the start")
    p.add_argument("--only", help="comma-separated groups to export (e.g. lore_common,names)")
    p.set_defaults(fn=cmd_export)
    p = sub.add_parser("import", help="check answers (*.ru.json) and add them to the TM")
    p.add_argument("files", nargs="+")
    p.set_defaults(fn=cmd_import)
    p = sub.add_parser("width", help="pixel width of text in the game font")
    p.add_argument("text", nargs="+")
    p.set_defaults(fn=cmd_width)
    p = sub.add_parser("review", help="GPT review of answered batches (*.ru.json) -> *.review.md")
    p.add_argument("files", nargs="+")
    p.add_argument("--parallel", type=int, default=4)
    p.add_argument("--todo", action="store_true", help="only write <batch>.todo.md (findings + term checks)")
    p.set_defaults(fn=cmd_review)
    p = sub.add_parser("auto", help="translate formulaic lines (stats, slot headers, rarity) by rule")
    p.set_defaults(fn=cmd_auto)
    p = sub.add_parser("holo-sources", help="reconcile holotext XCF text with the wiki -> l10n/holotext_src.json")
    p.add_argument("wiki", help="folder of the wiki's holotext pages")
    p.set_defaults(fn=cmd_holo)
    p = sub.add_parser("find", help="find a unit by a fragment of its Russian text")
    p.add_argument("text")
    p.add_argument("--english", action="store_true", help="also search the English source")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_find)
    p = sub.add_parser("fix", help="record a manual correction of one unit")
    p.add_argument("id")
    p.add_argument("ru", help="new Russian text (a JSON list with --json for signs and books)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--note")
    p.add_argument("--force", action="store_true", help="record it even if the structural checks fail")
    p.set_defaults(fn=cmd_fix)
    p = sub.add_parser("status", help="how much is translated")
    p.set_defaults(fn=cmd_status)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
