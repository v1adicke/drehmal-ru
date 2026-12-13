"""Content fingerprint of a translated save, its datapacks and the overlay pack.

Raw file hashes cannot be compared across machines: zlib output differs
between Python builds. The fingerprint hashes content instead: decompressed
region chunks, decompressed gzip NBT, zip entries by name and content, and
decoded PNG pixels. Two installs with equal fingerprints hold the same map.

`l10n/expected.json` holds the fingerprint of the maintainer's reference
build (the pristine world layered with build/ru), tied to the TM digest;
`drehmal-ru --verify` and the CI compare a player's install with it.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import struct
import zipfile

from . import paths
from . import region as R

SKIP = ("session.lock",)
SKIP_DIRS = ("drehmal-ru", "datapacks")  # our state folder; datapacks are fingerprinted on their own


def _h(data):
    return hashlib.sha256(data).hexdigest()


def content_digest(name, data):
    """Digest of one file's content, independent of how it was compressed."""
    if name.endswith(".png"):
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(data))
            img = img.convert("RGBA")
            return _h(b"png" + struct.pack(">II", *img.size) + img.tobytes())
        except Exception:  # not a decodable PNG: its bytes
            return _h(data)
    if data[:2] == b"\x1f\x8b":
        try:
            return _h(b"gz" + gzip.decompress(data))
        except (OSError, EOFError):
            return _h(data)
    return _h(data)


def zip_digest(path):
    h = hashlib.sha256()
    with zipfile.ZipFile(path) as zf:
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            data = b"" if info.is_dir() else zf.read(info)
            h.update(json.dumps([info.filename, content_digest(info.filename, data)]).encode())
    return h.hexdigest()


def region_digest(path):
    h = hashlib.sha256(b"region")
    reg = R.Region(path)
    for i, off, _cnt in reg.entries():
        try:
            got = reg.chunk(i, off)
        except (OSError, ValueError, Exception):  # a damaged chunk is part of the content too
            got = None
        h.update(struct.pack(">H", i))
        h.update(b"-" if got is None else bytes.fromhex(_h(got[1])))
    return h.hexdigest()


def file_digest(path):
    if path.endswith(".mca"):
        return region_digest(path)
    if path.endswith(".zip"):
        return zip_digest(path)
    with open(path, "rb") as f:
        return content_digest(path, f.read())


def save_files(layers):
    """Relative paths ('/'-separated) of the save's files, over layers (first wins)."""
    rels = set()
    for base in layers:
        for root, dirs, files in os.walk(base):
            rel_root = os.path.relpath(root, base).replace(os.sep, "/")
            if rel_root == ".":
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                rel_root = ""
            for f in files:
                rel = f"{rel_root}/{f}" if rel_root else f
                if rel not in SKIP and not f.endswith((".drl-tmp", ".part")):
                    rels.add(rel)
    return sorted(rels)


def _layered(layers, rel):
    for base in layers:
        p = os.path.join(base, *rel.split("/"))
        if os.path.exists(p):
            return p
    raise FileNotFoundError(rel)


_LAYERS = None


def _init(layers):
    global _LAYERS
    _LAYERS = layers


def _job(rel):
    return rel, file_digest(_layered(_LAYERS, rel))


def save_fingerprint(layers, procs=None):
    """{"digest", "files": {rel: 16-hex digest}} of a save (or of a world layered with a build delta)."""
    from . import world as W
    layers = [layers] if isinstance(layers, str) else list(layers)
    rels = save_files(layers)
    files = {}
    with W.pool(procs, _init, (layers,)) as pool:
        for rel, d in pool.imap(_job, rels, chunksize=8):
            files[rel] = d[:16]
    total = hashlib.sha256(json.dumps(sorted(files.items())).encode()).hexdigest()
    return {"digest": total, "files": files}


def fingerprint(save_layers, pack_dir, overlay, procs=None, packs=None):
    """The whole install: save files, the four datapacks, the overlay pack."""
    from . import datapack as D
    packs = packs or D.PACKS
    return {
        "save": save_fingerprint(save_layers, procs),
        "datapacks": {p: zip_digest(os.path.join(pack_dir, f"{p}.zip")) for p in packs},
        "overlay": zip_digest(overlay),
    }


def compare(got, want):
    """Differences between two fingerprints, as readable lines (empty when equal)."""
    out = []
    gs, ws = got["save"], want["save"]
    if gs["digest"] != ws["digest"]:
        for rel in sorted(set(gs["files"]) | set(ws["files"])):
            a, b = gs["files"].get(rel), ws["files"].get(rel)
            if a != b:
                out.append(f"save/{rel}: {'missing' if a is None else 'extra' if b is None else 'differs'}")
    for p in sorted(set(got["datapacks"]) | set(want["datapacks"])):
        if got["datapacks"].get(p) != want["datapacks"].get(p):
            out.append(f"datapacks/{p}.zip differs")
    if got["overlay"] != want["overlay"]:
        out.append("overlay pack differs")
    return out


def expected_path(l10n=None):
    return os.path.join(l10n or paths.L10N, "expected.json")


def load_expected(l10n=None):
    with open(expected_path(l10n), encoding="utf-8") as f:
        return json.load(f)


def write_expected(variant="ru", procs=None, log=print):
    """l10n/expected.json from the pristine world layered with build/<variant>, tied to the TM digest."""
    build = os.path.join(paths.BUILD, variant)
    with open(os.path.join(build, "report.json"), encoding="utf-8") as f:
        tm_digest = json.load(f)["tm_digest"]
    from . import tm as T
    if tm_digest != T.digest(T.load_tm()):
        raise ValueError("build/ru is older than the translation: run drl build ru first")
    fp = fingerprint([os.path.join(build, "world"), paths.WORLD], os.path.join(build, "datapacks"),
                     os.path.join(build, "Drehmal-RU.zip"), procs)
    data = {"tm_digest": tm_digest, **fp}
    with open(expected_path(), "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=0, sort_keys=True)
        f.write("\n")
    log(f"{expected_path()}: {len(fp['save']['files'])} save files, save {fp['save']['digest'][:16]}")
    return data
