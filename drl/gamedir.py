"""A player's game folder: find the Drehmal saves, translate or update one, packs and options.txt.

The game folder is the one that holds saves/, resourcepacks/, mods/ and
options.txt; every launcher has one. In it:

- a new save is unzipped from the official shards straight into
  saves/<name>.partial, translated in place by the build engine (the same
  rendering as the reference build) and renamed into place;
- an existing save (English, or Russian from any release) is brought to the
  current translation by `apply` (content-addressed, idempotent, every
  changed file backed up); the world must be closed;
- the four datapacks are rebuilt from pristine copies stashed in
  <save>/drehmal-ru/pristine/, the overlay pack is built from the original
  pack and the 1.20.1 client jar, and options.txt gets lang:ru_ru and the
  pack order, every other line kept.

State: <save>/drehmal-ru/state.json. Backups: <game>/drehmal-ru-backups/
<save>-<stamp>/ (original/ = save files, game/ = options.txt and the overlay,
restore.json = the state before and the files this run added), the last two
per save; a run that changes nothing makes none. Messages are in Russian:
they are the player's.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
import zipfile
from dataclasses import dataclass
from functools import partial

from . import apply as A
from . import build as B
from . import datapack as D
from . import inputs as IN
from . import lock as L
from . import paths
from . import region as R
from . import respack as RP
from . import tm as T
from . import world as W

SAVE_NAME = "Drehmal APOTHEOSIS RU"
STATE_DIR = "drehmal-ru"
BACKUPS = "drehmal-ru-backups"
OVERLAY = "Drehmal-RU.zip"
KEEP_BACKUPS = 2
UPDATE_SPACE = 3 * 10 ** 9  # an English save: ~2.5 GB of regions change and their originals are kept


class GameDirError(Exception):
    """Something the player has to fix first (message in Russian)."""


def tool_version():
    from .cli import version
    return version()


def _noop(*_a, **_k):
    pass


def _bar(progress, label, total):
    """A callback(done) for one stage, or None. `progress(label, total)` makes it."""
    return progress(label, total) if progress else None


# --------------------------------------------------------------------------
# saves


@dataclass
class Save:
    path: str
    kind: str  # english | russian | other | partial
    state: dict | None = None

    @property
    def name(self):
        return os.path.basename(os.path.normpath(self.path)).removesuffix(".partial")


def state_path(save):
    return os.path.join(save, STATE_DIR, "state.json")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".drl-tmp", "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    R.replace(path + ".drl-tmp", path)


def id_path(save):
    return os.path.join(save, STATE_DIR, "id")


def save_id(save):
    """The save's own id, kept in our folder inside it (so it moves with the save): a backup belongs
    to the save of its name and id, never to another world that later takes the name."""
    try:
        with open(id_path(save), encoding="utf-8") as f:
            sid = f.read().strip()
    except OSError:
        return None
    return sid if re.fullmatch(r"[0-9a-f]{32}", sid) else None


def ensure_id(save, sid=None):
    """The save's id, written first if it has none (`sid`, or a new one)."""
    have = save_id(save)
    if have:
        return have
    sid = sid or uuid.uuid4().hex
    path = id_path(save)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".drl-tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write(sid + "\n")
    R.replace(path + ".drl-tmp", path)
    return sid


PARTIAL = "partial"  # marker file in our folder of a new save still being made (never in a finished one)


def is_partial(path):
    return path.endswith(".partial") and os.path.isfile(os.path.join(path, STATE_DIR, PARTIAL))


def read_state(save):
    st = _read_json(state_path(save))
    return st if isinstance(st, dict) else None


def write_state(save, status, tm_digest, **extra):
    data = {"tool": tool_version(), "map": IN.MAP_VERSION, "tm_digest": tm_digest, "status": status,
            "updated": time.strftime("%Y-%m-%dT%H:%M:%S"), **extra}
    _write_json(state_path(save), data)
    return data


def classify(save, pins=None):
    """Save for a Drehmal save of this map version, None for any other world.

    english: the four datapacks are the pristine ones; russian: our state file,
    or a hi_drehmal.zip with the pristine member names (translated by any
    release); other: some other version of Drehmal; partial: an interrupted
    new save of ours.
    """
    if save.endswith(".partial"):
        return Save(save, "partial", read_state(save)) if is_partial(save) else None
    if not os.path.isfile(os.path.join(save, "level.dat")):
        return None
    hi = os.path.join(save, "datapacks", "hi_drehmal.zip")
    if not os.path.isfile(hi):
        return None
    st = read_state(save)
    if st:  # ours: this map version, or a version another release of the tool was for
        return Save(save, "russian" if st.get("map") == IN.MAP_VERSION else "other", st)
    pins = pins or IN.load()["map"]["datapacks"]
    if all(IN.matches(os.path.join(save, "datapacks", f"{p}.zip"), e["size"], e["sha256"]) for p, e in pins.items()):
        return Save(save, "english")
    try:
        index = __import__("drl.extract", fromlist=["x"]).load_index()
        if all(IN.is_this_map(os.path.join(save, "datapacks", f"{p}.zip"), e, p, index) for p, e in pins.items()):
            return Save(save, "russian")  # translated without our state file (drl apply)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        pass
    return Save(save, "other")


def list_saves(game):
    """Drehmal saves of a game folder (interrupted new ones included), by folder name."""
    sd = os.path.join(game, "saves")
    if not os.path.isdir(sd):
        return []
    pins = IN.load()["map"]["datapacks"]
    out = []
    for n in sorted(os.listdir(sd)):
        p = os.path.join(sd, n)
        if os.path.isdir(p):
            try:
                s = classify(p, pins)
            except OSError:
                s = None
            if s:
                out.append(s)
    return out


# --------------------------------------------------------------------------
# disk space


def _existing(path):
    while not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return path


def _gb(n):
    return f"{n / 1e9:.1f} ГБ".replace(".", ",")


def need_space(needs, what):
    """`needs`: {path: bytes}; paths on the same disk are added up."""
    per_dev = {}
    for path, n in needs.items():
        p = _existing(path)
        dev = os.stat(p).st_dev
        first, total = per_dev.get(dev, (p, 0))
        per_dev[dev] = (first, total + n)
    for p, n in per_dev.values():
        free = shutil.disk_usage(p).free
        if free < n:
            raise GameDirError(f"{what}: на диске с {p} нужно {_gb(n)} свободного места, а есть {_gb(free)}")


# --------------------------------------------------------------------------
# inputs on the player's machine


def cache_dir(*parts):
    d = os.path.join(paths.CACHE, *parts)
    os.makedirs(d, exist_ok=True)
    return d


def _place(game, backup, rel, tmp, existed):
    if backup:
        backup.place(rel, tmp, existed)
    else:
        R.replace(tmp, os.path.join(game, rel))


def find_pack(game, archives=(), log=print, progress=None, backup=None):
    """The original resource pack in resourcepacks/ (found by hash under any name, copied there from
    the archives, or downloaded there; a different file under its name goes into `backup` first)."""
    pk = IN.load()["resourcepack"]
    rp = os.path.join(game, "resourcepacks")
    found = IN.find_local([rp], IN.pack_names(pk), pk["size"], pk["sha256"])
    if found:
        return found
    if os.path.isdir(rp):  # renamed by a launcher or by hand
        for n in sorted(os.listdir(rp)):
            p = os.path.join(rp, n)
            if n.endswith(".zip") and IN.matches(p, pk["size"], pk["sha256"]):
                return p
    os.makedirs(rp, exist_ok=True)
    rel = os.path.join("resourcepacks", pk["name"])
    dst = os.path.join(game, rel)
    with IN.held(dst):  # a resourcepacks/ shared with another game folder: one run places it
        if IN.matches(dst, pk["size"], pk["sha256"]):
            return dst
        existed = backup.keep_game_file(rel) if backup else True
        local = IN.find_local(archives, IN.pack_names(pk), pk["size"], pk["sha256"])
        tmp = dst + ".drl-new"  # the same name every time: a stopped download resumes
        if local:
            shutil.copy2(local, tmp)
        else:
            log(f"Оригинальный ресурспак карты не найден, скачиваю ({pk['size'] >> 20} МБ)")
            IN.download(pk["urls"], tmp, pk["size"], pk["sha256"], log=log,
                        progress=_bar(progress, "Ресурспак", pk["size"]))
        _place(game, backup, rel, tmp, existed)
    return dst


@dataclass
class Parts:
    """What a run translates with: the TM, its digest, the name map, the engines."""
    tm: dict
    digest: str
    names: dict
    known: frozenset
    factory: partial

    def apply_factory(self):
        return partial(A.ApplyEngine, self.known, A.Index(self.tm, self.names, A.load_ledger()))


def prepare(game, archives=(), log=print, progress=None, backup=None):
    """Client jar and original pack in place, paths configured; returns (pack path, Parts)."""
    try:
        IN.client_jar(cache_dir(), log=log)
        pack = find_pack(game, archives, log, progress, backup)
    except IN.InputError as ex:
        raise GameDirError(str(ex)) from ex
    paths.configure(PACK_ZIP=pack)
    known = RP.known_keys()
    factory, names, conflicts = B.engine_factory("ru", known)
    if conflicts:
        raise GameDirError(f"в переводе {len(conflicts)} неоднозначных имён; сообщите автору перевода")
    tm = T.load_tm()
    return pack, Parts(tm, T.digest(tm), names, frozenset(known), factory)


def stash_dir(save):
    return os.path.join(save, STATE_DIR, "pristine")


def ensure_stash(save, archives=(), log=print, low_disk=False, progress=None):
    """Pristine copies of the four datapacks in <save>/drehmal-ru/pristine: from the save itself
    while it is English, otherwise from the first shard of the world."""
    data = IN.load()
    pins = data["map"]["datapacks"]
    stash = stash_dir(save)
    os.makedirs(stash, exist_ok=True)
    missing = []
    for p, e in pins.items():
        dst = os.path.join(stash, f"{p}.zip")
        if IN.matches(dst, e["size"], e["sha256"]):
            continue
        own = os.path.join(save, "datapacks", f"{p}.zip")
        if IN.matches(own, e["size"], e["sha256"]):
            shutil.copy2(own, dst + ".drl-tmp")
            R.replace(dst + ".drl-tmp", dst)
        else:
            missing.append(p)
    if not missing:
        return stash
    shard = next(s for s in data["map"]["shards"] if s.get("datapacks"))
    log("Нужны оригинальные датапаки карты: беру их из первого архива мира")
    cache = cache_dir("archives")
    tmp = os.path.join(save, STATE_DIR, "pristine.tmp")
    try:
        path = IN.obtain(shard, cache, archives, log=log, progress=_bar(progress, shard["name"], shard["size"]))
        shutil.rmtree(tmp, ignore_errors=True)
        IN.extract(path, tmp, only={f"datapacks/{p}.zip" for p in missing})
    except IN.InputError as ex:
        raise GameDirError(str(ex)) from ex
    for p in missing:
        src = os.path.join(tmp, "datapacks", f"{p}.zip")
        if not IN.matches(src, pins[p]["size"], pins[p]["sha256"]):
            raise GameDirError(f"датапак {p}.zip в архиве не тот, что ожидался")
        R.replace(src, os.path.join(stash, f"{p}.zip"))
    shutil.rmtree(tmp, ignore_errors=True)
    if low_disk and os.path.dirname(path) == cache:
        os.remove(path)
    return stash


def build_datapacks(stash, eng, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for p in D.PACKS:
        D.process_pack(os.path.join(stash, f"{p}.zip"), p, eng, os.path.join(out_dir, f"{p}.zip"))
    return out_dir


# --------------------------------------------------------------------------
# a new save


def unique_name(game, base=SAVE_NAME):
    sd = os.path.join(game, "saves")
    name, k = base, 2
    while os.path.exists(os.path.join(sd, name)) or os.path.exists(os.path.join(sd, name + ".partial")):
        name = f"{base} ({k})"
        k += 1
    return name


def fresh_needs(game, archives=(), low_disk=False):
    """{path: bytes} a new save needs: the unpacked world, and the shards still to download."""
    shards = IN.load()["map"]["shards"]
    sd = os.path.join(game, "saves")
    cache = cache_dir("archives")
    fetch = [s["size"] for s in shards if not IN.find_local([*archives, cache], [s["name"]], s["size"], s["sha256"])]
    needs = {sd: int(sum(s["unpacked"] for s in shards) * 1.02) + (50 << 20)}
    if fetch:
        needs[cache] = needs.get(cache, 0) + (max(fetch) if low_disk else sum(fetch))
    return needs


def start_partial(game, name, archives=(), low_disk=False):
    """saves/<name>.partial with our marker, id and state, made before anything else of a new-save
    run (so its backup has a save to belong to); an interrupted one of ours is reused. Returns its
    id. The folder appears complete or not at all."""
    part = os.path.join(game, "saves", name + ".partial")
    if os.path.lexists(part):
        if not is_partial(part):
            raise GameDirError(f"папка «{name}.partial» уже есть и сделана не этой программой; уберите её")
        try:
            A.check_closed(part)
        except A.WorldOpen as ex:
            raise world_open(part) from ex
        return ensure_id(part)
    need_space(fresh_needs(game, archives, low_disk), "Новое сохранение")
    import tempfile
    tmp = tempfile.mkdtemp(prefix=os.path.basename(part) + ".", suffix=".tmp", dir=os.path.dirname(part))
    os.makedirs(os.path.join(tmp, STATE_DIR))
    with open(os.path.join(tmp, STATE_DIR, PARTIAL), "w", encoding="utf-8"):
        pass
    sid = ensure_id(tmp)
    write_state(tmp, "fresh", None)
    os.rename(tmp, part)
    return sid


def fresh_save(game, parts, name, archives=(), low_disk=False, procs=None, log=print, progress=None):
    """Unzip the official world into saves/<name>.partial (made by start_partial), translate it
    there, move it into place.

    An interrupted earlier run (its .partial) is started over, our folder in it kept (marker, id);
    shards already downloaded are reused from the cache. The .partial's session.lock is held
    throughout: the game cannot open it.
    """
    data = IN.load()
    final = os.path.join(game, "saves", name)
    part = final + ".partial"
    st = read_state(part) or {}
    if st.get("status") == "done" and st.get("map") == IN.MAP_VERSION and st.get("tm_digest") == parts.digest:
        _move_into_place(part, final)  # translated, only the move into place was missing
        return final
    left = sorted(set(os.listdir(part)) - {STATE_DIR})
    if left:
        log("Удаляю недоделанную прошлую установку")
    write_state(part, "fresh", parts.digest)
    cache = cache_dir("archives")
    try:
        with A.SaveLock(part):  # the game cannot open the half-made world meanwhile
            for n in left:
                p = os.path.join(part, n)
                if n == "session.lock":
                    continue
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p)
                else:
                    os.remove(p)
            shutil.rmtree(stash_dir(part), ignore_errors=True)
            need_space(fresh_needs(game, archives, low_disk), "Новое сохранение")
            for s in data["map"]["shards"]:
                with IN.held(os.path.join(cache, s["name"])):  # low_disk may remove a cached shard: one user at a time
                    local = IN.find_local([*archives, cache], [s["name"]], s["size"], s["sha256"])
                    try:
                        path = local or IN.obtain(s, cache, archives, log=log,
                                                  progress=_bar(progress, s["name"], s["size"]))
                        log(f"Распаковываю {s['name']}")
                        IN.extract(path, part, skip=("session.lock",),
                                   progress=_bar(progress, f"Распаковка {s['name']}", s["unpacked"]))
                    except IN.InputError as ex:
                        raise GameDirError(str(ex)) from ex
                    if low_disk and os.path.dirname(path) == cache:
                        os.remove(path)
            stash = ensure_stash(part, archives, log)
            log("Перевожу мир")
            translate_in_place(part, parts.factory, procs, progress)
            build_datapacks(stash, parts.factory(), os.path.join(part, "datapacks"))
            write_state(part, "done", parts.digest, origin="new")
    except A.WorldOpen as ex:
        raise world_open(part) from ex
    _move_into_place(part, final)
    return final


def _move_into_place(part, final):
    """Rename the made save into place; it is no longer a .partial of ours (the marker goes)."""
    for k in range(20):  # Windows may hold the folder a moment (an antivirus, the indexer)
        try:
            os.rename(part, final)
            try:
                os.remove(os.path.join(final, STATE_DIR, PARTIAL))
            except OSError:
                pass
            return
        except PermissionError:
            if k == 19:
                raise GameDirError(f"не удалось переименовать «{os.path.basename(part)}»; "
                                   f"запустите программу ещё раз") from None
            time.sleep(0.5)


def translate_in_place(world, factory, procs=None, progress=None):
    """The build engine over a pristine world, each changed file written back in place."""
    jobs = W.region_jobs(world)
    bar = _bar(progress, "Перевод мира", len(jobs))
    for _ in W.run_regions(world, factory, out=world, procs=procs, verify=True, jobs=jobs,
                           progress=(lambda k, _n: bar(k)) if bar else None):
        pass
    eng = factory()
    for rel, _role in W.nbt_files(world):
        new, _n = W.process_nbt_file(os.path.join(world, rel), rel, eng)
        if new is not None:
            R.write_atomic(os.path.join(world, rel), new)


# --------------------------------------------------------------------------
# backups


def backups_root(game):
    return os.path.join(game, BACKUPS)


UNFINISHED = "unfinished"  # marker file: the run that made this backup has not finished
_KEEP = object()


def _files(top):
    """Relative paths of the files under `top` (a copy cut off midway, *.drl-tmp, is not one)."""
    out = []
    for root, _dirs, names in os.walk(top):
        out += [os.path.relpath(os.path.join(root, n), top) for n in names if not n.endswith(".drl-tmp")]
    return out


def _move_files(src, dst, overwrite):
    for rel in _files(src):
        to = os.path.join(dst, rel)
        if os.path.exists(to) and not overwrite:
            continue
        os.makedirs(os.path.dirname(to), exist_ok=True)
        os.replace(os.path.join(src, rel), to)


def inside(base, rel):
    """<base>/<rel> if its folder stays inside `base` (links resolved on the way, the last name
    itself left as it is: a link there is replaced or removed, never what it points to); else None.
    `rel` uses / or this system's separator."""
    parts = [p for p in re.split(r"[/\\]" if os.sep == "\\" else "/", rel) if p]
    if not parts or any(p in (".", "..") for p in parts):
        return None
    real = os.path.realpath(base)
    parent = os.path.realpath(os.path.join(base, *parts[:-1]))
    if parent != real and not parent.startswith(real + os.sep):
        return None
    return os.path.join(parent, parts[-1])


def game_path(game, rel):
    """<game>/<rel> for a game file a backup names (resourcepacks/…, mods/…, options.txt), or None
    for a name that could leave the folder ("..", an absolute path, a drive). Links the player made
    on the way (a resourcepacks/ shared between instances) are followed, as the run followed them."""
    parts = re.split(r"[/\\]", rel)
    if not rel or rel.startswith(("/", "\\")) or ":" in rel or any(p in ("", ".", "..") for p in parts):
        return None
    return os.path.join(game, *parts)


def check_backup(game, b):
    """Refuse a backup whose list of added files names something outside the game folder."""
    added = _info(b).get("added", [])
    if not isinstance(added, list):
        added = [added]
    bad = [r for r in added if not isinstance(r, str) or game_path(game, r) is None]
    if bad:
        raise GameDirError(f"резервная копия {os.path.basename(b)} повреждена: {bad[0]!r}")


def _is_ours(path, meta):
    """Whether the file at `path` is the program's file a backup record names (by its hash)."""
    return bool(meta.get("sha256")) and os.path.isfile(path) and not os.path.islink(path) \
        and IN.file_hash(path, "sha256") == meta["sha256"]


def _where(path):
    """The real folder a game file is in (a link the player made on the way resolved)."""
    return os.path.realpath(os.path.dirname(path))


def _info(b):
    return _read_json(os.path.join(b, "restore.json")) or {}


def _holds(b):
    """Whether backup folder `b` holds anything to give back."""
    return bool(_files(os.path.join(b, "original")) or _files(os.path.join(b, "game")) or _info(b).get("added"))


class Backup:
    """This run's backup folder for one save (made on first use, with the save's id). It is marked
    unfinished until the run ends: a run that stops midway leaves it marked, and the next run takes
    it over, so that one --restore always undoes whole runs. apply works in it directly."""

    def __init__(self, game, name, sid):
        self.game = game
        self.name = name
        self.sid = sid
        self.path = None

    def dir(self):
        if self.path is None:
            path = A.new_backup_dir(backups_root(self.game), self.name)
            with open(os.path.join(path, UNFINISHED), "w", encoding="utf-8"):
                pass
            _write_json(os.path.join(path, "restore.json"), {"save_id": self.sid})
            self.path = path
        return self.path

    def _note(self, **kw):
        note = os.path.join(self.dir(), "restore.json")
        info = _read_json(note) or {}
        for k, v in kw.items():
            if k == "added":
                if v not in info.setdefault("added", []):
                    info["added"].append(v)
            elif k == "not_added":
                info["added"] = [x for x in info.get("added", []) if x != v]
                info.get("files", {}).pop(v, None)
            elif k == "file":  # (rel, {"where": real folder, "sha256": the program's file})
                info.setdefault("files", {})[v[0]] = v[1]
            else:
                info[k] = v
        _write_json(note, info)

    def keep_game_file(self, rel):
        """Copy <game>/rel into the backup before it is changed (the first copy of a run is the
        original). Returns whether the file was there before this run (False: place() notes the
        program's file as added, so that a restore removes it)."""
        src = os.path.join(self.game, rel)
        dst = os.path.join(self.dir(), "game", rel)
        if os.path.exists(dst):
            return True
        if rel.replace(os.sep, "/") in _info(self.path).get("added", []):
            return False
        if not os.path.exists(src):
            return False
        self._note(file=(rel.replace(os.sep, "/"), {"where": _where(src)}))  # first: a copy never lacks it
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst + ".drl-tmp")  # a cut-off copy never takes the backup's name
        os.replace(dst + ".drl-tmp", dst)
        return True

    def place(self, rel, tmp, existed):
        """Put the program's file `tmp` at <game>/rel. One that was not there before is noted first
        (a restore removes it), the note withdrawn if the move fails."""
        r = rel.replace(os.sep, "/")
        if not existed:
            self._note(added=r, file=(r, {"where": _where(os.path.join(self.game, rel)),
                                          "sha256": IN.file_hash(tmp, "sha256")}))
        try:
            R.replace(tmp, os.path.join(self.game, rel))
        except BaseException:
            if not existed:
                self._note(not_added=r)
            raise

    def take_over(self, older):
        """Backups of stopped runs of this save (oldest first) join this one; of two records of one
        file, the older one wins (its copy is the original; its "added" means there was none)."""
        for b in reversed(older):
            info = _info(b)
            check_backup(self.game, b)
            _move_files(os.path.join(b, "original"), os.path.join(self.dir(), "original"), overwrite=True)
            for rel in _files(os.path.join(b, "game")):
                self._note(not_added=rel.replace(os.sep, "/"))
            _move_files(os.path.join(b, "game"), os.path.join(self.dir(), "game"), overwrite=True)
            files = info.get("files") or {}
            for rel in info.get("added", []):
                copy = game_path(os.path.join(self.dir(), "game"), rel)
                if os.path.isfile(copy):
                    if not _is_ours(copy, files.get(rel, {})):
                        continue  # the player's own file came between: its copy stays the original
                    os.remove(copy)
                self._note(added=rel, file=(rel, files.get(rel, {})))
            for rel, meta in files.items():
                if rel not in info.get("added", []):
                    self._note(file=(rel, meta))
            if "state" in info:
                self._note(state=info["state"])
            shutil.rmtree(b, ignore_errors=True)

    def finish(self, state=_KEEP):
        """The run is over: note the save's state to give back (unless _KEEP, or an older run's is
        noted already), drop the mark; a backup with nothing in it goes."""
        if self.path is None or not os.path.isdir(self.path):
            return
        if not _holds(self.path):
            shutil.rmtree(self.path, ignore_errors=True)
            self.path = None
            try:
                os.rmdir(backups_root(self.game))  # only when nothing else is there
            except OSError:
                pass
            return
        if state is not _KEEP and _files(os.path.join(self.path, "original")) and "state" not in _info(self.path):
            self._note(state=state)
        mark = os.path.join(self.path, UNFINISHED)
        if os.path.exists(mark):
            os.remove(mark)


STAMP = re.compile(r"(\d{8})-(\d{6})(?:-(\d+))?")


_ANY = object()


def list_backups(game, save_name, sid=_ANY):
    """Backup folders of the save `save_name` and id `sid` (None: a save without an id, which has
    none; _ANY: every save of the name), oldest first."""
    root = backups_root(game)
    if not os.path.isdir(root):
        return []
    pre = save_name + "-"
    out = []
    for n in os.listdir(root):
        # exactly <save>-<YYYYmmdd>-<HHMMSS>[-N]: "World-2-…" is not a backup of "World"
        m = STAMP.fullmatch(n[len(pre):]) if n.startswith(pre) else None
        if m and os.path.isdir(os.path.join(root, n)):
            out.append([int(m[1]), int(m[2]), int(m[3] or 1), n])
    bs = [os.path.join(root, x[-1]) for x in sorted(out)]
    if sid is _ANY:
        return bs
    return [b for b in bs if sid is not None and _info(b).get("save_id") == sid]


def unfinished(b):
    return os.path.exists(os.path.join(b, UNFINISHED)) or os.path.isdir(os.path.join(b, "staged"))


def unfinished_backups(game, save_name, sid):
    """Backups the stopped runs of this save left, oldest first. What apply had only staged is
    dropped; an unfinished one (of any save of the name) that holds nothing else goes."""
    left = []
    for b in list_backups(game, save_name, _ANY):
        if not unfinished(b):
            continue
        if _info(b).get("save_id") != sid:
            if not _holds(b) and not os.path.isdir(os.path.join(b, "staged")):
                shutil.rmtree(b, ignore_errors=True)
            continue  # another world's, which once had this name: not touched
        for sub in ("staged", "packs"):
            shutil.rmtree(os.path.join(b, sub), ignore_errors=True)
        if _holds(b):
            with open(os.path.join(b, UNFINISHED), "w", encoding="utf-8"):
                pass
            left.append(b)
        else:
            shutil.rmtree(b, ignore_errors=True)
    return left


def prune_backups(game, save_name, sid, keep=KEEP_BACKUPS):
    for d in [b for b in list_backups(game, save_name, sid) if not unfinished(b)][:-keep]:
        shutil.rmtree(d, ignore_errors=True)


def restore_targets(game, save_name, sid):
    """What --restore gives back: the latest backup, or, when the last run stopped midway, every
    backup that run and the stopped ones before it left (oldest first). Call under RunLock."""
    left = unfinished_backups(game, save_name, sid)
    bs = list_backups(game, save_name, sid)
    if bs and unfinished(bs[-1]):
        return left
    return bs[-1:]


def _records(bs, meta=None):
    """What restoring backups `bs` (oldest first) does, the oldest record of a file winning:
    ({save rel: file to copy back}, {game rel: file to copy back, or None to remove}). Within one
    backup a copy wins over "added". `meta`, a dict, gets the winning record's {"where", "sha256"}."""
    save, game = {}, {}
    meta = {} if meta is None else meta
    for b in reversed(bs):
        files = _info(b).get("files") or {}
        for rel in _info(b).get("added", []):
            if game.get(rel) and not _is_ours(game[rel], files.get(rel, {})):
                continue  # a newer copy of the player's own file stays the original
            game[rel] = None
            meta[rel] = files.get(rel, {})
        for rel in _files(os.path.join(b, "game")):
            r = rel.replace(os.sep, "/")
            game[r] = os.path.join(b, "game", rel)
            meta[r] = files.get(r, {})
        for rel in _files(os.path.join(b, "original")):
            save[rel.replace(os.sep, "/")] = os.path.join(b, "original", rel)
    return save, game


def backup_contents(bs):
    """(save files, game files put back, game files removed) of backup folders, as restore() does it."""
    if isinstance(bs, str):
        bs = [bs]
    save, game = _records(bs)
    return len(save), sorted(r for r, src in game.items() if src), sorted(r for r, src in game.items() if not src)


def restore(game, save, bs=None, log=print):
    """Put back the files of the latest run's backup `bs` (save files, options.txt, packs, mods; by
    default restore_targets()) and the state file as it was; then that backup is removed. Returns
    the number of files."""
    name = os.path.basename(os.path.normpath(save)).removesuffix(".partial")
    if bs is None:
        bs = restore_targets(game, name, save_id(save))
    if not bs:
        raise GameDirError(f"для «{name}» нет резервных копий")
    try:
        A.check_closed(save)
        lock = A.SaveLock(save)
        lock.__enter__()
    except A.WorldOpen as ex:
        raise GameDirError(f"мир «{name}» открыт в игре; закройте его и запустите снова") from ex
    n = 0
    try:
        meta = {}
        recs_save, recs_game = _records(bs, meta)
        acts, left = {}, []  # target -> file to copy back, or None to remove (every path checked before any change)
        for rel, src in recs_save.items():
            dst = inside(save, rel)
            if dst is None:
                raise GameDirError(f"резервная копия ведёт за пределы сохранения: {rel}")
            acts[dst] = src
        for rel, src in recs_game.items():
            dst = game_path(game, rel)
            if dst is None:
                raise GameDirError(f"резервная копия ведёт за пределы папки игры: {rel}")
            m = meta.get(rel, {})
            if not m.get("where") or _where(dst) != m["where"]:
                left.append((rel, src))  # its folder is another one now (a link the player changed)
                continue
            if src is None and os.path.lexists(dst) and not _is_ours(dst, m):
                left.append((rel, src))  # not the program's file any more
                continue
            acts[dst] = src
        for dst, src in acts.items():
            if src is None:
                if os.path.isfile(dst):
                    os.remove(dst)
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = f"{dst}.{os.getpid()}.drl-tmp"  # a folder may be shared with another game folder
            shutil.copy2(src, tmp)
            R.replace(tmp, dst)
            n += 1
        kept = None
        if any(src for _rel, src in left):  # originals that could not go back are kept, never lost
            kept = os.path.join(backups_root(game), f"{name}.not-restored-{time.strftime('%Y%m%d-%H%M%S')}")
            for rel, src in left:
                if src:
                    to = game_path(kept, rel)
                    os.makedirs(os.path.dirname(to), exist_ok=True)
                    shutil.copy2(src, to)
        info = _info(bs[0])
        if "state" in info:
            old = info["state"]
        else:  # a run that stopped: the state from before it, if it got as far as noting one
            cur = read_state(save)
            old = cur.get("before", _KEEP) if cur and cur.get("status") == "in progress" else _KEEP
        if old is None:
            if os.path.exists(state_path(save)):
                os.remove(state_path(save))
        elif old is not _KEEP:
            _write_json(state_path(save), old)
    finally:
        lock.__exit__(None, None, None)
    for b in reversed(bs):  # the newest first: stopped midway, a restore again does what is left
        shutil.rmtree(b)
    try:
        os.rmdir(backups_root(game))  # only when nothing else is there
    except OSError:
        pass
    if left:
        log("Оставлены как есть (их изменили после установки): " + ", ".join(sorted(r for r, _s in left)))
    if kept:
        log(f"Их прежние копии лежат в {kept}")
    log(f"Восстановлено файлов: {n} (копия {os.path.basename(bs[-1])})")
    return n


# --------------------------------------------------------------------------
# an existing save


def world_open(save):
    return GameDirError(f"мир «{os.path.basename(os.path.normpath(save))}» открыт в игре; "
                        f"закройте его и запустите снова")


def update_save(save, parts, backup, archives=(), procs=None, log=print, low_disk=False, progress=None):
    """Bring an English or Russian save to the current translation; the save files apply replaces
    join `backup`. Returns (apply report, the save's state before the update)."""
    game = os.path.dirname(os.path.dirname(os.path.normpath(save)))
    try:
        A.check_closed(save)
    except A.WorldOpen as ex:
        raise world_open(save) from ex
    root = backups_root(game)
    need_space({root: UPDATE_SPACE}, "Обновление сохранения")
    stash = ensure_stash(save, archives, log, low_disk, progress)
    os.makedirs(root, exist_ok=True)
    built = os.path.join(root, f".datapacks-{os.getpid()}")
    shutil.rmtree(built, ignore_errors=True)
    old_state = read_state(save)
    origin = (old_state or {}).get("origin", "update")
    # the state to give back on --restore: after an update that stopped, the one before it
    before = old_state.get("before") if old_state and old_state.get("status") == "in progress" else old_state
    try:
        build_datapacks(stash, parts.factory(), built)
        write_state(save, "in progress", parts.digest, origin=origin, before=before)
        log("Обновляю сохранение")
        rep = A.apply_save(save, parts.apply_factory(), pack_dir=built, procs=procs, backups=root, log=_noop,
                           work=backup.dir())
    except A.WorldOpen as ex:
        raise world_open(save) from ex
    finally:
        shutil.rmtree(built, ignore_errors=True)
    return rep, before


# --------------------------------------------------------------------------
# packs, options.txt, mods


def install_overlay(game, parts, backup):
    """Build the overlay; put it in resourcepacks/ only if it differs from the one there.
    Returns (path, changed)."""
    rp = os.path.join(game, "resourcepacks")
    os.makedirs(rp, exist_ok=True)
    dst = os.path.join(rp, OVERLAY)
    tmp = f"{dst}.{os.getpid()}.drl-new"
    B.build_overlay(parts.factory(), parts.names, tmp)
    if os.path.exists(dst) and not A._differs(tmp, dst):
        os.remove(tmp)
        return dst, False
    rel = os.path.join("resourcepacks", OVERLAY)
    _place(game, backup, rel, tmp, backup.keep_game_file(rel) if backup else True)
    return dst, True


def pack_entry(path):
    return "file/" + os.path.basename(path)


def _packs_value(value):
    try:
        packs = json.loads(value)
    except ValueError:
        return None
    return packs if isinstance(packs, list) and all(isinstance(p, str) for p in packs) else None


def merge_options(text, original, overlay):
    """options.txt with lang:ru_ru and the original pack with the overlay right above it;
    every other line, and the player's other packs, kept."""
    lines = text.splitlines()
    packs = None
    for ln in lines:
        if ln.startswith("resourcePacks:"):
            packs = _packs_value(ln[len("resourcePacks:"):]) or packs
    packs = [p for p in (packs or ["vanilla"]) if p not in (original, overlay)]
    if "vanilla" not in packs:
        packs.insert(0, "vanilla")
    packs += [original, overlay]  # later in the list = higher priority
    compact = {"ensure_ascii": False, "separators": (",", ":")}
    line_packs = "resourcePacks:" + json.dumps(packs, **compact)
    out, put = [], set()
    for ln in lines:
        key = ln.split(":", 1)[0]
        if key == "lang":
            new = "lang:ru_ru"
        elif key == "resourcePacks":
            new = line_packs
        elif key == "incompatibleResourcePacks":
            have = _packs_value(ln[len("incompatibleResourcePacks:"):]) or []
            new = "incompatibleResourcePacks:" + json.dumps([p for p in have if p not in (original, overlay)],
                                                            **compact)
        else:
            out.append(ln)
            continue
        if key not in put:
            out.append(new)
            put.add(key)
    if "lang" not in put:
        out.append("lang:ru_ru")
    if "resourcePacks" not in put:
        out.append(line_packs)
    return "\n".join(out) + "\n"


def write_options(game, original, overlay, backup):
    """Merge lang and packs into options.txt; True if it changed."""
    path = os.path.join(game, "options.txt")
    old = ""
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="surrogateescape", newline="") as f:
            old = f.read()
    nl = "\r\n" if "\r\n" in old else "\n"
    new = merge_options(old.replace("\r\n", "\n"), pack_entry(original), pack_entry(overlay)).replace("\n", nl)
    if new == old:
        return False
    existed = backup.keep_game_file("options.txt") if backup else True
    tmp = f"{path}.{os.getpid()}.drl-new"
    with open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(new)
    _place(game, backup, "options.txt", tmp, existed)
    return True


def present_mods(game):
    """Fabric mod ids of the jars in mods/ (any file name: launchers rename them)."""
    md = os.path.join(game, "mods")
    try:
        names = os.listdir(md)
    except OSError:
        return set()
    return {i for i in (IN.mod_id(os.path.join(md, n)) for n in names if n.endswith(".jar")) if i}


def missing_mods(game):
    """Pinned mods whose mod id no jar in mods/ has (another version of a mod counts as present:
    a second copy would stop Fabric)."""
    have = present_mods(game)
    return [m for m in IN.load()["mods"] if m["id"] not in have]


def install_mods(game, archives=(), log=print, progress=None, backup=None):
    """Add the official installer's pinned mods that mods/ lacks (from the archives folders, or
    downloaded); nothing is removed (a different jar under the same file name goes into `backup`).
    Returns the count."""
    md = os.path.join(game, "mods")
    os.makedirs(md, exist_ok=True)
    todo = missing_mods(game)
    for m in todo:
        rel = os.path.join("mods", m["file"])
        dst = os.path.join(game, rel)
        with IN.held(dst):  # a mods/ shared with another game folder: one run places it
            if IN.matches(dst, m["size"], m["sha512"], "sha512"):
                continue
            existed = backup.keep_game_file(rel) if backup else True
            local = IN.find_local(archives, [m["file"]], m["size"], m["sha512"], "sha512")
            tmp = dst + ".drl-new"  # the same name every time: a stopped download resumes
            try:
                if local:
                    shutil.copy2(local, tmp)
                else:
                    IN.download(m["url"], tmp, m["size"], m["sha512"], algo="sha512", log=log,
                                progress=_bar(progress, m["file"], m["size"]))
            except IN.InputError as ex:
                raise GameDirError(str(ex)) from ex
            _place(game, backup, rel, tmp, existed)
    return len(todo)


# --------------------------------------------------------------------------
# the whole run


BAD_NAME = set('<>:"/\\|?*')


def valid_name(name):
    """A save folder name: one path component the game and every system accept."""
    if (not name or name in (".", "..") or name != name.strip() or name.endswith(".")
            or name.casefold().endswith(".partial") or any(c in BAD_NAME or ord(c) < 32 for c in name)):
        raise GameDirError(f"недопустимое имя сохранения: «{name}»")
    return name


class RunLock:
    """One run per game folder at a time (a lock file in the cache, keyed by the folder)."""

    def __init__(self, game):
        import hashlib
        key = hashlib.sha1(os.path.realpath(game).encode("utf-8", "surrogateescape")).hexdigest()[:16]
        self.path = os.path.join(cache_dir("locks"), f"{key}.lock")
        self.f = None

    def __enter__(self):
        self.f = open(self.path, "a+b")
        try:
            L.try_lock(self.f)
        except L.Busy:
            self.f.close()
            raise GameDirError("в этой папке игры уже идёт установка перевода; дождитесь её конца") from None
        return self

    def __exit__(self, *exc):
        try:
            L.unlock(self.f)
        finally:
            self.f.close()
        return False


def run(game, save=None, new_save=False, name=None, archives=(), mods=False, low_disk=False, procs=None,
        log=print, progress=None):
    """Translate a new save or update an existing one of `game`, then the overlay pack and options.txt.

    Returns a dict for the report.
    """
    if not os.path.isdir(game):
        raise GameDirError(f"папка {game} не найдена")
    with RunLock(game):
        return _run(game, save, new_save, name, archives, mods, low_disk, procs, log, progress)


def _run(game, save, new_save, name, archives, mods, low_disk, procs, log, progress):
    saves = os.path.join(game, "saves")
    if new_save:
        name = valid_name(name) if name else unique_name(game)
        if os.path.exists(os.path.join(saves, name)):
            raise GameDirError(f"сохранение «{name}» уже есть")
        os.makedirs(saves, exist_ok=True)
        sid = start_partial(game, name, archives, low_disk)
    else:
        if save is None:
            raise GameDirError("не выбрано сохранение")
        if os.path.dirname(os.path.realpath(save)) != os.path.realpath(saves):
            raise GameDirError(f"сохранение должно лежать в {saves}")
        s = classify(save)
        if s is None:
            raise GameDirError(f"«{os.path.basename(save)}» — не сохранение Drehmal")
        if s.kind == "partial":
            raise GameDirError(f"«{os.path.basename(save)}» — недоделанное новое сохранение; его доделывает "
                               f"установка с --new-save --name \"{s.name}\"")
        if s.kind == "other":
            raise GameDirError(f"«{os.path.basename(save)}» — другая версия карты; перевод сделан для "
                               f"{IN.MAP_VERSION}")
        try:
            A.check_closed(save)
        except A.WorldOpen as ex:
            raise world_open(save) from ex
        name = os.path.basename(os.path.normpath(save))
        sid = ensure_id(save)
    # backups of this save's runs that stopped midway, taken over at the end
    stopped = unfinished_backups(game, name, sid)
    for b in stopped:  # before anything changes
        check_backup(game, b)
    backup = Backup(game, name, sid)
    pack, parts = prepare(game, archives, log, progress, backup)
    report = {"game": game, "new": new_save}
    if mods:
        report["mods_added"] = install_mods(game, archives, log, progress, backup)
    if new_save:
        path = fresh_save(game, parts, name, archives, low_disk, procs, log, progress)
    else:
        rep, before = update_save(save, parts, backup, archives, procs, log, low_disk, progress)
        report.update(files=rep["files"], datapacks=rep["datapacks"], unknown_texts=rep["unknown_texts"])
        path = save
    report["save"] = path
    log("Собираю ресурспак перевода")
    overlay, report["overlay_changed"] = install_overlay(game, parts, backup)
    report["options_changed"] = write_options(game, pack, overlay, backup)
    report["overlay"] = overlay
    backup.take_over(stopped)
    if new_save:
        backup.finish()
    else:
        backup.finish(state=before)
        write_state(save, "done", parts.digest, origin=(read_state(save) or {}).get("origin", "update"))
    report["backup"] = backup.path
    if backup.path:
        prune_backups(game, name, sid)
    return report


def verify(save, game, whole_save, procs=None):
    """Differences between this install and the reference build (empty when equal).

    `whole_save`: compare the save files too (a new save nobody has played yet); without it only the
    datapacks and the overlay are compared, and the report says so."""
    from . import fingerprint as FP
    want = FP.load_expected()
    if T.digest(T.load_tm()) != want["tm_digest"]:
        return ["перевод в программе не совпадает с эталоном (l10n/expected.json)"]
    overlay = os.path.join(game, "resourcepacks", OVERLAY)
    packs = os.path.join(save, "datapacks")
    if whole_save:
        got = FP.fingerprint([save], packs, overlay, procs)
    else:
        got = {"save": want["save"], "overlay": FP.zip_digest(overlay),
               "datapacks": {p: FP.zip_digest(os.path.join(packs, f"{p}.zip")) for p in D.PACKS}}
    return FP.compare(got, want)
