"""`drl apply` / `drl install`: put the translation into a save.

Apply is content-addressed (plan rule 4). A text slot is recognised by what
it holds: the English source, the current Russian, or a Russian rendering
shipped earlier (l10n/ledger.jsonl, append-only), and is moved to the
current rendering. Anything else, such as a book the player wrote in, is
left alone and reported. Running apply twice changes nothing the second time.

Safety: the world must be closed (session.lock is free); every file that
changes is first hard-linked (or copied) into backups/<save>-<stamp>/ and
then replaced by an atomic rename. An interrupted apply is finished by
running it again.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from collections import Counter, defaultdict

from . import datapack as D
from . import fit as F
from . import lock as L
from . import paths
from . import region as R
from . import tm as T
from . import world as W
from .engine import Engine, unit_key
from .rewrite import flatten_unit, has_letters


def ledger_path():
    return os.path.join(paths.L10N, "ledger.jsonl")


def shipped(entry, paginate=True):
    """What the build writes for a TM entry (books are paginated)."""
    if entry["kind"] == "book" and paginate:
        return F.paginate(entry["ru"])
    return entry["ru"]


def _h(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=False)


def load_ledger(path=None):
    return T.read_jsonl(path or ledger_path())


def ledger_rows(tm, have=(), stamp=None):
    stamp = stamp or time.strftime("%Y-%m-%d")
    have = set(have)
    out = []
    for i, e in sorted(tm.items()):
        s = shipped(e)
        if (i, _h(s)) not in have:
            out.append({"id": i, "kind": e["kind"], "shipped": s, "since": stamp})
    return out


def record_ledger(tm, path=None):
    """Append every current rendering the ledger does not hold yet; returns how many."""
    path = path or ledger_path()
    rows = load_ledger(path)
    new = ledger_rows(tm, {(r["id"], _h(r["shipped"])) for r in rows})
    if new:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            for r in new:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(new)


def locked_line_changes(tm, ledger):
    """Sign ids whose current rendering changes a line that a shipped rendering had without letters
    ("№ 2"): a save holding that rendering reads such a line as locked, so no update can change it
    there, and the sign would no longer be recognised afterwards."""
    cur = {i: shipped(e) for i, e in tm.items() if e["kind"] == "sign"}
    out = set()
    for r in ledger:
        v, c = r["shipped"], cur.get(r["id"])
        if r["kind"] != "sign" or not isinstance(v, list) or not isinstance(c, list) or len(v) != len(c):
            continue
        if any(x is not None and x.strip() and not has_letters(x) and c[k] != x for k, x in enumerate(v)):
            out.add(r["id"])
    return sorted(out)


class Index:
    """Reverse index of every rendering the saves may hold (built once, shared by workers)."""

    def __init__(self, tm, names, ledger=(), keep=None):
        self.tm = tm
        self.names = names
        self.keep = frozenset(T.load_keep() if keep is None else keep)  # ids left as the map has them
        self.cur = {i: shipped(e) for i, e in tm.items()}
        self.cur_h = {i: _h(v) for i, v in self.cur.items()}
        self.rev = defaultdict(dict)  # kind -> shipped json -> set of ids
        self.rev_names = {}  # earlier or current Russian flat name -> English flat name
        for i, e in tm.items():
            self.rev[e["kind"]].setdefault(self.cur_h[i], set()).add(i)
        flat_en = {i: n for i, n in load_index_names().items() if i in tm}
        for r in ledger:
            self.rev[r["kind"]].setdefault(_h(r["shipped"]), set()).add(r["id"])
            if r["kind"] == "c" and flat_en.get(r["id"]) in names:
                self.rev_names.setdefault(flatten_unit(r["shipped"]), flat_en[r["id"]])
        for en, ru in names.items():
            self.rev_names[ru] = en
        self.roles, self.at, self.where_of = load_units_index()
        # a shipped sign line without letters ("№ 2") reads back as locked (None):
        # index signs with such lines masked, so they are still recognised
        self.rev_sign = defaultdict(set)
        sign_rows = [(i, self.cur[i]) for i, e in tm.items() if e["kind"] == "sign"]
        sign_rows += [(r["id"], r["shipped"]) for r in ledger if r["kind"] == "sign"]
        for i, v in sign_rows:
            if isinstance(v, list):
                masked = [None if (x is not None and x.strip() and not has_letters(x)) else x for x in v]
                if masked != v:
                    self.rev_sign[_h(masked)].add(i)


BOOK_ROLES = ("wbook_page", "book_title", "book_author")
FIXED_BLOCKS = ("sign", "hanging_sign", "command_block", "repeating_command_block", "chain_command_block")


def _fixed(ctx):
    """The slot sits in a block that stays where the map put it."""
    w = ctx.get("where") or ""
    return w.rsplit(":", 1)[-1] in FIXED_BLOCKS and w.count(":") >= 3


def index_path():
    return os.path.join(paths.L10N, "index", "units.jsonl")


def load_index_names(path=None):
    """id -> flat English name, for the units used as names (from the slim unit index)."""
    out = {}
    with open(path or index_path(), encoding="utf-8") as f:
        for line in f:
            u = json.loads(line)
            if "name" in u:
                out[u["id"]] = u["name"]
    return out


def load_units_index(path=None):
    """From the slim unit index (l10n/index/units.jsonl): id -> roles for units with written-book
    roles, and the placement index, pristine location -> ids found there (to split equal
    renderings), and id -> locations for written-book units whose location list is complete."""
    path = path or index_path()
    roles, at, where_of = {}, defaultdict(set), {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                u = json.loads(line)
                r = set(u.get("roles") or ())
                if r & set(BOOK_ROLES):
                    roles[u["id"]] = r
                    if len(u.get("where") or ()) >= u.get("n", 0):
                        where_of[u["id"]] = set(u["where"])
                for w in u.get("where") or ():
                    at[w].add(u["id"])
    return roles, at, where_of


class ApplyEngine(Engine):
    """Moves English, current or earlier Russian to the current rendering."""

    whole_books = True  # signed books change only when recognised as a whole

    def __init__(self, known_keys, index):
        super().__init__(known_keys)
        self.ix = index
        self.miss = Counter()

    track = None  # ids resolved while a written book is being read

    def _resolve(self, kind, value, role, ctx):
        i = self._resolve_id(kind, value, role, ctx)
        if i is not None and self.track is not None:
            self.track.append(i)
        return i

    def same_book(self, ids):
        """The recognised fields all come from one map book (where the locations are known)."""
        sets = [self.ix.where_of[i] for i in set(ids) if i in self.ix.where_of]
        return len(sets) < 2 or bool(set.intersection(*sets))

    def _resolve_id(self, kind, value, role, ctx):
        """Current TM id for a slot value, or None (left alone)."""
        ix = self.ix
        if ctx.get("storage_default"):
            # a playlist or horse name in storage may be the player's own: only the default moves
            allowed = unit_key("c", ctx["storage_default"])
            ok = lambda j: j == allowed
        elif role in BOOK_ROLES:
            # a written book may be the player's own: touch its fields only with units
            # that were extracted from map-issued written books in that very role
            ok = lambda j: role in ix.roles.get(j, ())
        else:
            ok = lambda j: True
        i = unit_key(kind, value)
        if i in ix.keep and ok(i):  # the map's own text, staying as it is
            return None
        if i in ix.tm and ok(i):
            return i
        ids = ix.rev[kind].get(_h(value))
        if ids:
            cur = sorted(i for i in ids if i in ix.tm and ok(i))
            forms = {ix.cur_h[i] for i in cur}
            if len(forms) == 1:
                return cur[0]
            if len(forms) > 1:
                # equal renderings of different sources: the pristine placement decides,
                # for blocks that cannot move (items in containers can)
                here = [i for i in cur if i in ix.at.get(ctx.get("where"), ())] if _fixed(ctx) else []
                if len({ix.cur_h[i] for i in here}) == 1:
                    return here[0]
                self.issue("ambiguous_rendering", {"kind": kind, "ids": cur}, ctx)
                return None
        if role not in T.INTERNAL_ROLES:
            self.miss[kind] += 1
            if kind in ("book", "sign", "dialog") or role in ("wbook_page", "book_title", "book_author"):
                self.issue("unknown_text", {"kind": kind, "role": role,
                                            "text": unit_text(value)[:120]}, ctx)
        return None

    def _cur(self, kind, value, role, ctx):
        i = self._resolve(kind, value, role, ctx)
        return None if i is None else self.ix.cur[i]

    def component(self, unit, role, ctx):
        return self._cur("c", unit, role, ctx)

    def sign(self, units, ctx):
        units = list(units)
        if any(u is None for u in units):
            cur = sorted(i for i in self.ix.rev_sign.get(_h(units), ()) if i in self.ix.tm)
            # only the writable lines matter: signs that differ just in a locked line agree
            outs = {_h([r if u is not None else None for u, r in zip(units, self.ix.cur[i])]) for i in cur}
            if len(outs) > 1:  # a sign does not move: its pristine placement decides
                here = [i for i in cur if i in self.ix.at.get(ctx.get("where"), ())]
                outs = {_h([r if u is not None else None for u, r in zip(units, self.ix.cur[i])]) for i in here}
            if len(outs) == 1:
                return json.loads(outs.pop())
        ru = self._cur("sign", units, "sign", ctx)
        if ru is None:
            return None
        return [r if u is not None else None for u, r in zip(units, ru)]

    def book(self, pages, ctx):
        return self._cur("book", list(pages), "book", ctx)

    def plain(self, text, role, ctx):
        return self._cur("plain", text, role, ctx)

    def dialog(self, text, ctx):
        return self._cur("dialog", text, "dialog", ctx)

    def selector_name(self, name, ctx):
        ix = self.ix
        if name in ix.names:
            return ix.names[name]
        en = ix.rev_names.get(name)
        return ix.names.get(en) if en else None


def unit_text(value):
    return " | ".join(x or "" for x in value) if isinstance(value, list) else str(value)


# --------------------------------------------------------------------------
# the save


class WorldOpen(RuntimeError):
    pass


def pristine_dirs():
    """The maintainer's pristine inputs, never written."""
    return [os.path.join(paths.ROOT, "extracted"), os.path.join(paths.ROOT, "downloads")]


def _pristine(path):
    real = os.path.realpath(path)
    for p in pristine_dirs():
        rp = os.path.realpath(p)
        if real == rp or real.startswith(rp + os.sep):
            return p
    return None


def guard_target(save, rels=()):
    """Refuse a target inside the pristine inputs (through any symlink on the way to a file
    it would write), or one that is not a world."""
    for path in [save] + [os.path.dirname(os.path.join(save, r)) for r in rels]:
        p = _pristine(path)
        if p:
            raise ValueError(f"{path}: inside the pristine inputs ({p}); apply only to a copy")
    real = os.path.realpath(save)
    if not os.path.isfile(os.path.join(real, "level.dat")):
        raise ValueError(f"{save}: no level.dat, not a Minecraft world")
    for r in rels:  # a link on the way out of the save: the backup could not be put back there
        d = os.path.realpath(os.path.dirname(os.path.join(save, r)))
        if d != real and not d.startswith(real + os.sep):
            raise ValueError(f"{os.path.join(save, r)}: leads out of the save through a link; refusing to write")


class SaveLock:
    """Holds session.lock of a save for the whole update, so Minecraft cannot open it meanwhile."""

    def __init__(self, save, create=True):
        self.path = os.path.join(save, "session.lock")
        self.f = None
        self.create = create

    def __enter__(self):
        if not self.create and not os.path.exists(self.path):
            return self  # a dry run writes nothing, not even a lock file
        self.f = open(self.path, "a+b")
        try:
            L.try_lock(self.f)
        except L.Busy:
            self.f.close()
            raise WorldOpen(f"{os.path.dirname(self.path)} is open in Minecraft "
                            f"(session.lock is held); close the world first") from None
        except BaseException:
            self.f.close()
            raise
        return self

    def __exit__(self, *exc):
        if self.f is None:
            return False
        try:
            L.unlock(self.f)
        finally:
            self.f.close()
        return False


def check_closed(save):
    """Raise WorldOpen if Minecraft holds session.lock of this save."""
    if L.is_held(os.path.join(save, "session.lock")):
        raise WorldOpen(f"{save} is open in Minecraft (session.lock is held); close the world first")


def _backup_and_replace(save, rel, staged, backup_dir):
    dst = os.path.join(save, rel)
    if os.path.exists(dst):
        b = os.path.join(backup_dir, rel)
        os.makedirs(os.path.dirname(b), exist_ok=True)
        if os.path.exists(b):  # left by a stopped run: the copy made then is the original
            pass
        else:
            try:
                os.link(dst, b)  # the old inode survives the rename below
            except OSError:
                shutil.copy2(dst, b + ".drl-tmp")  # a cut-off copy never takes the backup's name
                os.replace(b + ".drl-tmp", b)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    R.replace(staged, dst)


def apply_save(save, factory, pack_dir=None, procs=None, backups=None, log=print, dry_run=False, work=None):
    """Bring every text slot of `save` to the current rendering.

    `factory()` makes the engine (an ApplyEngine); `pack_dir` holds the built
    datapack zips that replace the save's own. Returns a report dict.
    The save's session.lock is held from the first read to the last write. `work`: the caller's own
    backup folder to work in (made and marked by it), else a new one under `backups`.
    """
    backups = backups or paths.BACKUPS
    guard_target(save)
    if os.path.islink(os.path.join(save, "session.lock")):
        raise ValueError(f"{save}: session.lock is a symlink; refusing to open it")
    with SaveLock(save, create=not dry_run):
        return _apply_locked(save, factory, pack_dir, procs, backups, log, dry_run, work)


def new_backup_dir(backups, save):
    """A new folder <backups>/<save name>-<YYYYmmdd-HHMMSS>[-N] (N when one of this second exists)."""
    base = os.path.join(backups, f"{os.path.basename(os.path.normpath(save))}-{time.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(backups, exist_ok=True)
    path, k = base, 2
    while True:
        try:
            os.mkdir(path)
            return path
        except FileExistsError:
            path = f"{base}-{k}"
            k += 1


def _apply_locked(save, factory, pack_dir, procs, backups, log, dry_run, work=None):
    own = work is None
    if own:
        work = new_backup_dir(backups, save)
    staging = os.path.join(work, "staged")
    backup_dir = os.path.join(work, "original")
    os.makedirs(staging, exist_ok=not own)
    try:
        return _apply_staged(save, factory, pack_dir, procs, log, dry_run, work, staging, backup_dir, own)
    finally:
        if dry_run:  # also when the scan fails: a dry run leaves nothing behind
            shutil.rmtree(work if own else staging, ignore_errors=True)


def _apply_staged(save, factory, pack_dir, procs, log, dry_run, work, staging, backup_dir, own=True):
    # the build's datapacks are copied before the world is read: a rebuild meanwhile cannot mix in
    packs_src = os.path.join(work, "packs")
    if pack_dir:
        os.makedirs(packs_src, exist_ok=not own)
        for pack in D.PACKS:
            shutil.copy2(os.path.join(pack_dir, f"{pack}.zip"), os.path.join(packs_src, f"{pack}.zip"))
    t0 = time.time()
    stats = Counter()
    miss = Counter()
    issues = []
    for res in W.run_regions(save, factory, out=staging, procs=procs, verify=True):
        stats.update(res["stats"])
        miss.update(res.get("miss", {}))
        issues += res["issues"]
    eng = factory()
    for rel, _role in W.nbt_files(save):
        new, n = W.process_nbt_file(os.path.join(save, rel), rel, eng)
        if new is not None:
            dst = os.path.join(staging, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(new)
            stats["nbt_files"] += 1
            stats["changes"] += n
    miss.update(eng.miss)
    issues += eng.issues
    unknown = [i for i in issues if i["kind"] == "unknown_text"]
    staged = []
    for root, _dirs, files in os.walk(staging):
        for f in files:
            staged.append(os.path.relpath(os.path.join(root, f), staging))
    packs = []
    if pack_dir:
        for pack in D.PACKS:
            src = os.path.join(packs_src, f"{pack}.zip")
            dst = os.path.join(save, "datapacks", f"{pack}.zip")
            if not os.path.exists(dst) or _differs(src, dst):
                packs.append(pack)
    report = {"save": save, "files": len(staged), "datapacks": packs, "stats": dict(stats),
              "miss": dict(miss), "issues": dict(Counter(i["kind"] for i in issues)),
              "issue_samples": [i for i in issues if i["kind"] != "unknown_text"][:30],
              "unknown_texts": len(unknown),
              "unknown_samples": unknown[:30], "backup": work}
    if dry_run:
        report["backup"] = None
        return report
    guard_target(save, staged + [os.path.join("datapacks", f"{p}.zip") for p in packs])
    for rel in sorted(staged):
        _backup_and_replace(save, rel, os.path.join(staging, rel), backup_dir)
    for pack in packs:
        tmp = os.path.join(staging, "datapacks", f"{pack}.zip")
        os.makedirs(os.path.dirname(tmp), exist_ok=True)
        shutil.copy2(os.path.join(packs_src, f"{pack}.zip"), tmp)
        _backup_and_replace(save, os.path.join("datapacks", f"{pack}.zip"), tmp, backup_dir)
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(packs_src, ignore_errors=True)
    report["seconds"] = round(time.time() - t0)
    with open(os.path.join(work, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    if not staged and not packs:
        if own:
            shutil.rmtree(work, ignore_errors=True)
        else:
            os.remove(os.path.join(work, "report.json"))
        report["backup"] = None
    log(f"apply: {len(staged)} files, datapacks {packs or 'unchanged'}, {report['seconds']}s")
    return report


def _differs(a, b):
    if os.path.getsize(a) != os.path.getsize(b):
        return True
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            x, y = fa.read(1 << 20), fb.read(1 << 20)
            if x != y:
                return True
            if not x:
                return False
