"""The official inputs the translation is built from, pinned by hash: l10n/inputs.json.

Nothing of the map is published with the tool; a player's machine gets the
map from its official sources and every file is checked against these
hashes: the three world shards and the resource pack (sha256), the four
datapacks inside the world (sha256 of the pristine zips), the 1.20.1 client
jar (sha1, Mojang's content address), the 25 mods of the official installer
(sha512) and the Fabric loader version.

`drl lock-inputs` writes the file from the maintainer's verified local copies.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import urllib.parse

from . import paths

MAP_VERSION = "2.2.2f"
MC_VERSION = "1.20.1"
RELEASE = f"https://github.com/Drehmal-Team/map/releases/download/v{MAP_VERSION}"
PACK_URLS = [f"{RELEASE}/resources.zip",
             "https://www.drehmal.net/_files/archives/a539b0_c4fdf77a5ea3495d80466bd940b832ae.zip"]
PACK_NAME = f"Drehmal Resource Pack v{MAP_VERSION}.zip"
CLIENT_URL = "https://piston-data.mojang.com/v1/objects/{sha1}/client.jar"
DATAPACKS = ("hi_drehmal", "bern", "emis", "mael")


def inputs_path(l10n=None):
    return os.path.join(l10n or paths.L10N, "inputs.json")


def load(l10n=None):
    with open(inputs_path(l10n), encoding="utf-8") as f:
        return json.load(f)


def file_hash(path, algo="sha256"):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _recorded(sums_file):
    """name -> sha256 from a `sha256sum` listing (downloads.sha256)."""
    out = {}
    with open(sums_file, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                digest, name = line.rstrip("\n").split("  ", 1)
                out[name.removeprefix("./")] = digest
    return out


def names_digest(zip_path):
    """Digest of a zip's member names: the same for a datapack before and after translation."""
    import zipfile
    with zipfile.ZipFile(zip_path) as zf:
        return hashlib.sha256("\n".join(sorted(zf.namelist())).encode("utf-8")).hexdigest()


def text_members(pack, index=None):
    """Members of a datapack that the unit index names (they hold map text)."""
    if index is None:
        from .extract import load_index
        index = load_index()
    pre = f"dp:{pack}/"
    return {w[len(pre):].split(":")[0] for u in index for w in u.get("where", ()) if w.startswith(pre)}


def kept_digest(zip_path, skip):
    """Digest of a zip's members outside `skip`, names and contents."""
    import zipfile
    h = hashlib.sha256()
    with zipfile.ZipFile(zip_path) as zf:
        for n in sorted(set(zf.namelist()) - set(skip)):
            h.update(n.encode("utf-8") + b"\0" + hashlib.sha256(zf.read(n)).digest())
    return h.hexdigest()


def kept_pin(pristine, built, pack, index=None):
    """What a translation leaves alone in a datapack: the members neither named in the index nor
    changed by this build. `skip` lists the changed members the index does not name (selectors with
    translated names); the digest covers the rest."""
    import zipfile
    text = text_members(pack, index)
    with zipfile.ZipFile(pristine) as a, zipfile.ZipFile(built) as b:
        have = set(b.namelist())
        skip = sorted(n for n in a.namelist() if n not in text and (n not in have or a.read(n) != b.read(n)))
    return {"skip": skip, "sha256": kept_digest(pristine, text | set(skip))}


def is_this_map(zip_path, pin, pack, index=None):
    """A datapack of this map version, translated by any release or not: the same member names, and
    the members no translation touches are the pinned ones."""
    kept = pin.get("kept")
    if not kept or names_digest(zip_path) != pin["names"]:
        return False
    return kept_digest(zip_path, text_members(pack, index) | set(kept["skip"])) == kept["sha256"]


def mod_id(jar):
    """The Fabric mod id of a jar (fabric.mod.json "id"), or None."""
    import zipfile
    try:
        with zipfile.ZipFile(jar) as zf:
            data = json.loads(zf.read("fabric.mod.json").decode("utf-8", "replace"), strict=False)
        return data.get("id") if isinstance(data, dict) else None
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None


def lock_inputs(log=print):
    """Write l10n/inputs.json from the local archives (checked against downloads.sha256), the pristine
    datapacks, the client jar and the mod cache (the installer manifest's mods)."""
    from . import instance as I
    root = paths.ROOT
    downloads = os.path.join(root, "downloads")
    recorded = _recorded(os.path.join(root, "downloads.sha256"))
    man = I.manifest()

    def pinned(rel):
        path = os.path.join(downloads, rel)
        got = file_hash(path)
        if recorded.get(rel) != got:
            raise ValueError(f"{rel}: sha256 {got} differs from downloads.sha256")
        return {"sha256": got, "size": os.path.getsize(path)}

    import zipfile
    shards = []
    for url in man["map"]["shards"]:
        name = url.rsplit("/", 1)[-1]
        entry = {"name": name, "url": url, **pinned(f"world/{name}")}
        path = os.path.join(downloads, "world", name)
        with zipfile.ZipFile(path) as zf:
            entry["unpacked"] = sum(i.file_size for i in zf.infolist())
            if all(f"datapacks/{p}.zip" in zf.namelist() for p in DATAPACKS):
                entry["datapacks"] = True  # the shard to take pristine datapacks from
        shards.append(entry)
        log(f"{name}: ok")
    pack = {"name": PACK_NAME, "urls": PACK_URLS, **pinned(f"resourcepack/{PACK_NAME}")}
    datapacks = {}
    for p in DATAPACKS:
        path = os.path.join(paths.DATAPACK_DIR, f"{p}.zip")
        datapacks[p] = {"sha256": file_hash(path), "size": os.path.getsize(path), "names": names_digest(path)}
        built = os.path.join(paths.BUILD, "ru", "datapacks", f"{p}.zip")
        if not os.path.exists(built):
            raise FileNotFoundError(f"{built}: run drl build ru first (what translation leaves alone is pinned)")
        datapacks[p]["kept"] = kept_pin(path, built, p)
    jar = paths.CLIENT_JAR
    sha1 = file_hash(jar, "sha1")
    client = {"version": MC_VERSION, "url": CLIENT_URL.format(sha1=sha1), "sha1": sha1,
              "size": os.path.getsize(jar)}
    mods = []
    for m in man["launcher"]["modList"]:
        fname = urllib.parse.unquote(m["source"].rsplit("/", 1)[-1])
        path = os.path.join(I.mod_cache(), fname)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"{path}: run drl install once to fill the mod cache")
        mods.append({"name": m["name"], "id": mod_id(path), "file": fname, "url": m["source"],
                     "version": m.get("mod_version"), "sha512": file_hash(path, "sha512"),
                     "size": os.path.getsize(path)})
    data = {
        "map": {"version": MAP_VERSION, "minecraft": MC_VERSION, "shards": shards, "datapacks": datapacks},
        "resourcepack": pack,
        "client_jar": client,
        "fabric": {"minecraft": MC_VERSION, "loader": man["launcher"]["fabric"]["version"]},
        "mods": mods,
    }
    with open(inputs_path(), "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    log(f"{inputs_path()}: {len(shards)} shards, pack, {len(datapacks)} datapacks, client jar, {len(mods)} mods")
    return data


# --------------------------------------------------------------------------
# getting the inputs: downloads, files the player already has, extraction

UA = "drehmal-ru-installer"
CHUNK = 1 << 20


class InputError(Exception):
    """An input could not be obtained or did not match its pinned hash."""


def _ssl_context():
    """The system certificate store when truststore is available (standalone Pythons may not
    find the system's certificates otherwise)."""
    try:
        import ssl

        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return None


def matches(path, size, digest, algo="sha256"):
    return os.path.isfile(path) and os.path.getsize(path) == size and file_hash(path, algo) == digest


def download(urls, dest, size, digest, algo="sha256", log=print, progress=None, tries=4, timeout=60, backoff=2):
    """Fetch the first URL that works into `dest`, resuming `dest`.part, then check size and hash.
    `progress`: a callback(bytes so far), as for extract().

    Returns `dest`. A file already in place with the right hash is kept. Raises InputError. One
    process at a time fetches a given file (runs on other game folders share the cache).
    """
    if matches(dest, size, digest, algo):
        return dest
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    with held(dest):  # another run fetching the same file: wait for it, then the file is there
        if matches(dest, size, digest, algo):
            return dest
        return _download(urls, dest, size, digest, algo, log, progress, tries, timeout, backoff)


_HELD = set()


@contextlib.contextmanager
def held(path):
    """Hold this process's lock on `path` (a lock file in the cache, keyed by the real path),
    waiting for another process that holds it; nested use in one process just goes on."""
    from . import lock as L
    key = hashlib.sha1(os.path.realpath(path).encode("utf-8", "surrogateescape")).hexdigest()[:16]
    if key in _HELD:
        yield
        return
    locks = os.path.join(paths.CACHE, "locks")
    os.makedirs(locks, exist_ok=True)
    with open(os.path.join(locks, f"file-{key}.lock"), "a+b") as lf:
        L.lock(lf)
        _HELD.add(key)
        try:
            yield
        finally:
            _HELD.discard(key)
            L.unlock(lf)


def _download(urls, dest, size, digest, algo, log, progress, tries, timeout, backoff):
    import http.client
    import time
    import urllib.error
    import urllib.request
    part = dest + ".part"
    ctx = _ssl_context()
    last = None
    for url in ([urls] if isinstance(urls, str) else urls):
        for attempt in range(tries):
            have = os.path.getsize(part) if os.path.exists(part) else 0
            if have > size:
                os.remove(part)
                have = 0
            if have < size:
                headers = {"User-Agent": UA}
                if have:
                    headers["Range"] = f"bytes={have}-"
                try:
                    req = urllib.request.Request(url, headers=headers)
                    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                        if have and r.status != 206:
                            have = 0  # the server ignored the range: start over
                        with open(part, "ab" if have else "wb") as f:
                            got = have
                            while True:
                                b = r.read(CHUNK)
                                if not b:
                                    break
                                f.write(b)
                                got += len(b)
                                if progress:
                                    progress(got)
                except urllib.error.HTTPError as ex:
                    last = ex
                    if ex.code == 416 and have == size:
                        pass  # complete already
                    elif ex.code in (403, 404, 410):
                        log(f"{url}: HTTP {ex.code}, пробую другой адрес")
                        break  # this address will not work: try the next one
                    else:
                        log(f"{url}: HTTP {ex.code}, пробую ещё раз")
                        time.sleep(backoff * (attempt + 1))
                        continue
                except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException,
                        OSError) as ex:
                    last = ex
                    log(f"{url}: {ex}, пробую ещё раз")
                    time.sleep(backoff * (attempt + 1))
                    continue
            if os.path.getsize(part) != size:
                last = InputError(f"{url}: получено {os.path.getsize(part)} байт из {size}")
                continue
            if file_hash(part, algo) != digest:
                os.remove(part)
                raise InputError(f"{os.path.basename(dest)}: скачанный файл не совпадает с ожидаемым ({algo}, "
                                 f"{url}); он удалён, попробуйте позже")
            from .region import replace
            replace(part, dest)
            return dest
    raise InputError(f"{os.path.basename(dest)}: не удалось скачать ({last})")


def find_local(dirs, names, size, digest, algo="sha256"):
    """A file the player already has (by any of `names`, in any of `dirs`) with the right hash."""
    for d in dirs or ():
        for n in names:
            p = os.path.join(d, n)
            if matches(p, size, digest, algo):
                return p
    return None


def obtain(entry, cache, archives=(), log=print, progress=None, names=None):
    """Path of an input (a shard or the pack): from `archives`, from the cache, or downloaded into it."""
    names = names or [entry["name"]]
    local = find_local(archives, names, entry["size"], entry["sha256"])
    if local:
        log(f"{entry['name']}: беру {local}")
        return local
    urls = entry.get("urls") or [entry["url"]]
    dest = os.path.join(cache, entry["name"])
    if not matches(dest, entry["size"], entry["sha256"]):
        log(f"{entry['name']}: скачиваю {entry['size'] >> 20} МБ")
    return download(urls, dest, entry["size"], entry["sha256"], log=log, progress=progress)


def pack_names(entry):
    """File names the original resource pack goes by."""
    return [entry["name"], "resources.zip"]


def client_jar(cache=None, log=print):
    """The 1.20.1 client jar (fonts, vanilla en_us): the configured one if it matches, else Mojang's
    download in the cache. Sets paths.CLIENT_JAR."""
    c = load()["client_jar"]
    if os.path.isfile(paths.CLIENT_JAR) and file_hash(paths.CLIENT_JAR, "sha1") == c["sha1"]:
        return paths.CLIENT_JAR
    dest = os.path.join(cache or paths.CACHE, paths.CLIENT_JAR_NAME)
    if not matches(dest, c["size"], c["sha1"], "sha1"):
        log(f"Клиент Minecraft {c['version']}: скачиваю {c['size'] >> 20} МБ с сайта Mojang")
    download(c["url"], dest, c["size"], c["sha1"], algo="sha1", log=log)
    paths.configure(CLIENT_JAR=dest)
    return dest


def _member_target(dest_real, name):
    """Where an archive member goes, or InputError for a name that leaves `dest` (path traversal)."""
    parts = name.replace("\\", "/").split("/")
    if (name.startswith(("/", "\\")) or ":" in name or ".." in parts or any(p in (".",) for p in parts[:-1])):
        raise InputError(f"опасное имя в архиве: {name!r}")
    target = os.path.realpath(os.path.join(dest_real, *[p for p in parts if p]))
    if not (target == dest_real or target.startswith(dest_real + os.sep)):
        raise InputError(f"опасное имя в архиве: {name!r}")
    return target


def unpacked_size(zip_path):
    import zipfile
    with zipfile.ZipFile(zip_path) as zf:
        return sum(i.file_size for i in zf.infolist())


def extract(zip_path, dest, only=None, progress=None, skip=()):
    """Unzip `zip_path` into `dest` (members named in `only`, if given; none named in `skip`),
    refusing names that leave it."""
    import shutil
    import zipfile
    os.makedirs(dest, exist_ok=True)
    real = os.path.realpath(dest)
    with zipfile.ZipFile(zip_path) as zf:
        infos = [i for i in zf.infolist() if (only is None or i.filename in only) and i.filename not in skip]
        targets = [(_member_target(real, i.filename), i) for i in infos]  # all checked before writing
        done = 0
        for target, info in targets:
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, CHUNK)
            done += info.file_size
            if progress:
                progress(done)
    return len(targets)
