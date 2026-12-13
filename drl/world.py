"""World save: iterate every text-bearing place, extract or patch.

Covers all dimensions (block entities in region files, entities in entity
files), level.dat (boss bars, the single-player player), data/*.dat (command
storage, map banner markers, scoreboard) and playerdata.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import struct

from . import nbt as N
from . import paths
from . import region as R
from .rewrite import Changes, _str_component, ctxw, walk

MARKERS = (b"CustomName", b"Command", b"messages", b"Text1", b"pages", b"display", b"FlavorText",
           b"Dialog", b"text_display")


def dimensions(world):
    dims = {"overworld": world, "nether": os.path.join(world, "DIM-1"), "end": os.path.join(world, "DIM1")}
    dd = os.path.join(world, "dimensions", "minecraft")
    if os.path.isdir(dd):
        for d in sorted(os.listdir(dd)):
            dims[d] = os.path.join(dd, d)
    return dims


def region_jobs(world):
    jobs = []
    for dim, base in dimensions(world).items():
        for kind in ("region", "entities"):
            p = os.path.join(base, kind)
            if os.path.isdir(p):
                for f in sorted(os.listdir(p)):
                    if f.endswith(".mca"):
                        rel = os.path.relpath(os.path.join(p, f), world).replace(os.sep, "/")
                        jobs.append((dim, kind, rel))
    return jobs


def _chunk_targets(root, kind):
    """(node, ctx-extra) for block entities or entities of one chunk."""
    if kind == "region":
        bes = root.get("block_entities")
        if bes is None and isinstance(root.get("Level"), N.Compound):
            bes = root["Level"].get("TileEntities")
        if isinstance(bes, N.List):
            for be in bes:
                if isinstance(be, N.Compound):
                    x, y, z = (be.get(k).value if isinstance(be.get(k), N.Num) else 0 for k in "xyz")
                    bid = be.get("id").value if isinstance(be.get("id"), N.Str) else "?"
                    yield be, (x, y, z), bid
    else:
        ents = root.get("Entities")
        if isinstance(ents, N.List):
            for e in ents:
                if isinstance(e, N.Compound):
                    pos = e.get("Pos")
                    if isinstance(pos, N.List) and len(pos) == 3:
                        x, y, z = (int(p.value) for p in pos)
                    else:
                        x = y = z = 0
                    eid = e.get("id").value if isinstance(e.get("id"), N.Str) else "?"
                    yield e, (x, y, z), eid


def process_chunk(raw, dim, kind, eng, verify=True):
    """Return (new_raw or None, n_changes). Raises on verification failure."""
    if not any(m in raw for m in MARKERS):
        return None, 0
    doc = N.parse(raw)
    ch = Changes()
    for node, (x, y, z), oid in _chunk_targets(doc.root, kind):
        ctx = {"where": f"{dim}:{x},{y},{z}:{oid}", "pos": [dim, x, y, z]}
        walk(node, (), ctx, eng, ch)
    if not ch.items:
        return None, 0
    edits = []
    for n, val in ch.items:
        if isinstance(val, str):
            edits.append((n.start, n.end, N.encode_string_payload(val)))
        else:
            edits.append((n.start, n.end, N.encode_string_list(val)))
    new = N.patch(raw, edits)
    if verify:
        masked = {id(n) for n, _v in ch.items}
        doc2 = N.parse(new)
        if not N.masked_equal(doc.root, doc2.root, masked):
            raise ValueError(f"masked diff failed in {dim} {kind}")
    return new, len(ch.items)


# worker state (one engine per process)
_ENGINE = None
_OPTS = {}


def default_procs():
    """Worker processes for the world passes: one per CPU but one, at most 7."""
    return max(1, min((os.cpu_count() or 2) - 1, 7))


def pool(procs, initializer, initargs):
    """A `spawn` process pool (the same on every system) whose workers see this process's paths."""
    ctx = mp.get_context("spawn")
    return ctx.Pool(procs or default_procs(), initializer=_init_paths,
                    initargs=(paths.settings(), initializer, initargs))


def _init_paths(settings, initializer, initargs):
    paths.configure(**settings)
    initializer(*initargs)


def _init_worker(factory, opts):
    global _ENGINE, _OPTS
    _ENGINE = factory()
    _OPTS = opts


def _job(job):
    dim, kind, rel = job
    out_dir = _OPTS.get("out")
    reg = R.Region(layered(_OPTS["layers"], rel))
    repl = {}
    stats = {"chunks": 0, "changed_chunks": 0, "changes": 0, "same": 0}
    for i, off, _cnt in reg.entries():
        got = reg.chunk(i, off)
        if got is None:
            continue
        stats["chunks"] += 1
        _ctype, raw = got
        new, n = process_chunk(raw, dim, kind, _ENGINE, verify=_OPTS.get("verify", True))
        if new is not None:
            if new == raw:
                stats["same"] += 1
                continue
            repl[i] = new
            stats["changed_chunks"] += 1
            stats["changes"] += n
    if repl and out_dir:
        data = R.rewrite(reg, repl)
        dst = os.path.join(out_dir, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        R.write_atomic(dst, data)
    result = {"stats": stats, "rel": rel, "issues": _ENGINE.issues}
    if hasattr(_ENGINE, "miss"):
        result["miss"] = dict(_ENGINE.miss)
        _ENGINE.miss.clear()
    if hasattr(_ENGINE, "export"):
        result["collected"] = _ENGINE.export()
        _ENGINE.__init__(_ENGINE.known_keys)  # reset per job to keep memory small
    else:
        _ENGINE.issues = []
    return result


def layered(layers, rel):
    """Path of `rel` in the first layer that has it (a build delta over the pristine world)."""
    for base in layers:
        p = os.path.join(base, rel)
        if os.path.exists(p):
            return p
    return os.path.join(layers[-1], rel)


def run_regions(world, factory, out=None, procs=None, verify=True, jobs=None, progress=None, delta=None):
    """Apply an engine to every region/entity file. Yields per-file results.

    `factory` must be picklable (a class or a functools.partial): the workers are spawned.
    `delta`: a build folder layered over `world` (read the built map).
    """
    jobs = jobs if jobs is not None else region_jobs(world)
    layers = [delta, world] if delta else [world]
    opts = {"layers": layers, "out": out, "verify": verify}
    with pool(procs, _init_worker, (factory, opts)) as workers:
        # in job order: what is merged from the results (extraction) is the same on every run
        for k, res in enumerate(workers.imap(_job, jobs, chunksize=2)):
            if progress:
                progress(k + 1, len(jobs))
            yield res


# --------------------------------------------------------------------------
# single NBT files


def nbt_files(world):
    """(relative path, role) of the loose NBT files that may hold text."""
    out = [("level.dat", "level")]
    data = os.path.join(world, "data")
    if os.path.isdir(data):
        for f in sorted(os.listdir(data)):
            if f.endswith(".dat"):
                out.append((f"data/{f}", "data"))
    pd = os.path.join(world, "playerdata")
    if os.path.isdir(pd):
        for f in sorted(os.listdir(pd)):
            if f.endswith(".dat"):
                out.append((f"playerdata/{f}", "player"))
    return out


def process_nbt_file(path, rel, eng, verify=True):
    """Return (new_file_bytes or None, n_changes)."""
    with open(path, "rb") as f:
        raw_file = f.read()
    gz = raw_file[:2] == b"\x1f\x8b"
    raw = __import__("gzip").decompress(raw_file) if gz else raw_file
    doc = N.parse(raw)
    ch = Changes()
    base = {"where": f"file:{rel}"}
    root = doc.root
    data = root.get("data") if isinstance(root.get("data"), N.Compound) else None
    if rel == "level.dat" and isinstance(root.get("Data"), N.Compound):
        d = root["Data"]
        be = d.get("CustomBossEvents")
        if isinstance(be, N.Compound):
            for bid, ev in be.items():
                if isinstance(ev, N.Compound) and isinstance(ev.get("Name"), N.Str):
                    _str_component(ev["Name"], "bossbar", ctxw(base, where=f"bossbar:{bid}"), eng, ch)
        for k, v in d.items():
            if k != "CustomBossEvents":
                walk(v, ("Data", k), base, eng, ch)
    elif os.path.basename(rel).startswith("map_") and data is not None:
        banners = data.get("banners")
        if isinstance(banners, N.List):
            for b in banners:
                if isinstance(b, N.Compound) and isinstance(b.get("Name"), N.Str):
                    _str_component(b["Name"], "map_marker", ctxw(base, where=f"map:{rel}"), eng, ch)
    elif os.path.basename(rel) == "scoreboard.dat" and data is not None:
        for sect, keys in (("Objectives", ("DisplayName",)), ("Teams", ("DisplayName", "MemberNamePrefix", "MemberNameSuffix"))):
            lst = data.get(sect)
            if isinstance(lst, N.List):
                for o in lst:
                    if isinstance(o, N.Compound):
                        for k in keys:
                            if isinstance(o.get(k), N.Str):
                                _str_component(o[k], "objective", ctxw(base, where=f"scoreboard:{sect}"), eng, ch)
    else:
        walk(root, (), base, eng, ch)
    if not ch.items:
        return None, 0
    edits = []
    for n, val in ch.items:
        if isinstance(val, str):
            edits.append((n.start, n.end, N.encode_string_payload(val)))
        else:
            edits.append((n.start, n.end, N.encode_string_list(val)))
    new = N.patch(raw, edits)
    if verify:
        masked = {id(n) for n, _v in ch.items}
        if not N.masked_equal(doc.root, N.parse(new).root, masked):
            raise ValueError(f"masked diff failed in {rel}")
    if new == raw:
        return None, 0
    return (N.gzip_bytes(new) if gz else new), len(ch.items)


__all__ = ["run_regions", "region_jobs", "process_chunk", "process_nbt_file", "nbt_files", "dimensions", "struct"]
