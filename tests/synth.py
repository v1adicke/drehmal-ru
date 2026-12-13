"""A tiny synthetic Drehmal: world, datapacks, resource pack, client jar, shards and a release l10n.

Everything the player's install needs, built in a temporary folder in a few
seconds, so the install, update, restore and discovery paths are tested
without the real map (and in CI).
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import struct
import zipfile
import zlib

from drl import nbt as N

UUID = "00000000-0000-0000-0000-000000000001"
OWN_PAGES = ["my own notes, not from the map"]


# --------------------------------------------------------------------------
# NBT and region files


class Byte(int):
    pass


class Double(float):
    pass


def _payload(v):
    if isinstance(v, Byte) or isinstance(v, bool):
        return N.BYTE, struct.pack(">b", int(v))
    if isinstance(v, int):
        return N.INT, struct.pack(">i", v)
    if isinstance(v, float):
        return N.DOUBLE, struct.pack(">d", v)
    if isinstance(v, str):
        return N.STRING, N.encode_string_payload(v)
    if isinstance(v, dict):
        out = b""
        for k, x in v.items():
            t, p = _payload(x)
            out += bytes([t]) + N.encode_string_payload(k) + p
        return N.COMPOUND, out + b"\x00"
    if isinstance(v, list):
        items = [_payload(x) for x in v]
        t = items[0][0] if items else N.END
        return N.LIST, bytes([t]) + struct.pack(">i", len(items)) + b"".join(p for _t, p in items)
    raise TypeError(type(v))


def nbt(root):
    _t, p = _payload(root)
    return bytes([N.COMPOUND]) + N.encode_string_payload("") + p


def region(chunks):
    """Bytes of a region file with {index: chunk NBT bytes} (zlib)."""
    header = bytearray(8192)
    body = bytearray()
    off = 2
    for i, payload in sorted(chunks.items()):
        comp = zlib.compress(payload)
        blob = struct.pack(">IB", len(comp) + 1, 2) + comp
        n = -(-len(blob) // 4096)
        body += blob + bytes(n * 4096 - len(blob))
        struct.pack_into(">I", header, i * 4, (off << 8) | n)
        off += n
    return bytes(header) + bytes(body)


def chunk(block_entities=(), entities=None):
    if entities is not None:
        return nbt({"DataVersion": 3465, "Position": [0, 0], "Entities": list(entities)})
    return nbt({"DataVersion": 3465, "xPos": 0, "zPos": 0, "Status": "minecraft:full",
                "block_entities": list(block_entities)})


def js(text, **kw):
    return json.dumps({"text": text, **kw}, ensure_ascii=False)


def sign(x, lines):
    msgs = [js(t) if t else '""' for t in lines] + ['""'] * (4 - len(lines))
    side = {"messages": msgs, "color": "black", "has_glowing_text": Byte(0)}
    return {"id": "minecraft:sign", "x": x, "y": 64, "z": 0, "is_waxed": Byte(0),
            "front_text": side, "back_text": {"messages": ['""'] * 4, "color": "black",
                                              "has_glowing_text": Byte(0)}}


def command_block(x, command):
    return {"id": "minecraft:command_block", "x": x, "y": 60, "z": 0, "Command": command, "CustomName": '{"text":"@"}',
            "auto": Byte(0), "powered": Byte(0), "conditionMet": Byte(0), "TrackOutput": Byte(1)}


def item(slot, iid, tag):
    return {"Slot": Byte(slot), "id": iid, "Count": Byte(1), "tag": tag}


NAMED = {"display": {"Name": js("Runic Catalyst", italic=False), "Lore": [js("A stone that hums softly")]}}


def chest(x):
    book = {"title": "Journal of the Tides", "author": "Mael", "resolved": Byte(1),
            "pages": [js("Day one. We arrived at the shore and made camp."),
                      js("Day two. The tower is taller than we thought.")]}
    return {"id": "minecraft:chest", "x": x, "y": 64, "z": 0,
            "Items": [item(0, "minecraft:written_book", book), item(1, "minecraft:paper", NAMED)]}


def level_dat():
    data = {"LevelName": "Drehmal", "DataVersion": 3465, "version": 19133,
            "CustomBossEvents": {"drehmal:boss": {"Name": js("Avsohm Sentinel"), "Max": 100, "Value": 100}}}
    return gzip.compress(nbt({"Data": data}), mtime=0)


def player_dat():
    own = {"pages": OWN_PAGES}
    inv = [item(0, "minecraft:paper", NAMED), item(1, "minecraft:writable_book", own)]
    return gzip.compress(nbt({"DataVersion": 3465, "Inventory": inv}), mtime=0)


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(files):
            zi = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            data = files[name]
            zf.writestr(zi, data.encode("utf-8") if isinstance(data, str) else data)
    return buf.getvalue()


def datapack(ns, lines, extra=None):
    files = {"pack.mcmeta": json.dumps({"pack": {"pack_format": 15, "description": ns}}),
             f"data/{ns}/functions/talk.mcfunction": "\n".join(lines) + "\n"}
    files.update(extra or {})
    return zip_bytes(files)


DATAPACKS = {
    "hi_drehmal": datapack("hi_drehmal", [
        'tellraw @a {"text":"A voice echoes through the hall","color":"gold"}',
        'title @a title {"text":"The Gates of Avsohm"}',
    ], {"data/hi_drehmal/advancements/root.json": json.dumps({
        "display": {"title": {"text": "Into the Unknown"}, "description": {"text": "Step onto the shores of Drehmal"},
                    "icon": {"item": "minecraft:compass"}},
        "criteria": {"t": {"trigger": "minecraft:tick"}}})}),
    "bern": datapack("bern", ['tellraw @a {"text":"Bern laughs at your misfortune"}']),
    "emis": datapack("emis", ['tellraw @a {"text":"Emis watches from afar"}']),
    "mael": datapack("mael", ['tellraw @a {"text":"The tide answers to Mael"}']),
}


def world_files():
    """{world-relative path: bytes} of the pristine synthetic world."""
    r00 = region({
        0: chunk([sign(1, ["Welcome", "to the", "Ancient City"]),
                  command_block(2, 'tellraw @a {"text":"The gates are open"}'),
                  command_block(3, 'kill @e[name="Runic Guardian"]'),
                  chest(4)]),
        1: chunk([sign(17, ["", "Beware the", "Runic Guardian"])]),
    })
    rm10 = region({5: chunk([sign(-5, ["Old Harbor"]), {"id": "minecraft:sign", "x": -6, "y": 64, "z": 0,
                                                       "is_waxed": Byte(0),
                                                       "front_text": {"messages": ['{"translate":"drehmal.relic"}',
                                                                                   '""', '""', '""'],
                                                                      "color": "black", "has_glowing_text": Byte(0)},
                                                       "back_text": {"messages": ['""'] * 4, "color": "black",
                                                                     "has_glowing_text": Byte(0)}}])})
    ents = region({0: chunk(entities=[{"id": "minecraft:armor_stand", "Pos": [Double(1.5), Double(64.0), Double(0.5)],
                                       "CustomName": js("Runic Guardian"), "CustomNameVisible": Byte(1)}])})
    files = {"level.dat": level_dat(), "session.lock": "☃".encode("utf-8"), "region/r.0.0.mca": r00,
             "region/r.-1.0.mca": rm10, "entities/r.0.0.mca": ents}
    for p, data in DATAPACKS.items():
        files[f"datapacks/{p}.zip"] = data
    return files


def resource_pack():
    lang = {"drehmal.relic": "Ancient Relic", "item.minecraft.stick": "Twig", "drehmal.unused": "Nobody reads this"}
    return zip_bytes({
        "pack.mcmeta": json.dumps({"pack": {"pack_format": 15, "description": "Drehmal pack"}}),
        "assets/minecraft/lang/en_us.json": json.dumps(lang),
        "assets/minecraft/optifine/cit/catalyst.properties":
            "type=item\nitems=paper\nnbt.display.Name=Runic Catalyst\n",
        "assets/minecraft/texts/splashes.txt": "Welcome to Drehmal!\nThe tides turn",
    })


def mod_jar(mod_id="drehmal_test", version="1.0"):
    return zip_bytes({"fabric.mod.json": json.dumps({"schemaVersion": 1, "id": mod_id, "version": version})})


MOD_FILE = "test-mod-1.0.jar"


def client_jar():
    lang = {"item.minecraft.stick": "Stick", "item.minecraft.paper": "Paper"}
    return zip_bytes({"assets/minecraft/lang/en_us.json": json.dumps(lang),
                      "assets/minecraft/font/default.json": json.dumps({"providers": []})})


# --------------------------------------------------------------------------
# the release: shards, archives folder, l10n


def sha(data, algo="sha256"):
    return hashlib.new(algo, data).hexdigest()


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def shards(files):
    """Two shards like the real ones: the first holds everything but some regions."""
    second = {k for k in files if k in ("region/r.-1.0.mca", "entities/r.0.0.mca")}
    return {"shard_1.zip": zip_bytes({k: v for k, v in files.items() if k not in second}),
            "shard_2.zip": zip_bytes({k: files[k] for k in sorted(second)})}


def pseudo_tm(units, known, bump=0):
    """A TM of fake Cyrillic for every unit (`bump` extra letters at the end of each text: a later release)."""
    from drl import engine as E
    from drl import tm as T
    tm = T.from_engine(units, E.Pseudo(known, paginate=None, allow=[]), [])

    def b(v):
        if isinstance(v, list):
            return [b(x) if x is not None else None for x in v]
        return v + "ъ" * bump if bump and v.strip() else v
    return {i: {"id": i, "kind": e["kind"], "ru": b(e["ru"])} for i, e in tm.items()}


def write_tm(l10n, tm):
    from drl import apply as A
    from drl import tm as T
    T.write_jsonl(os.path.join(l10n, "tm", "A.jsonl"), [tm[i] for i in sorted(tm)])
    A.record_ledger(T.load_tm(l10n), os.path.join(l10n, "ledger.jsonl"))


def make(base):
    """Build the synthetic map and its release under `base`; configures drl.paths. Returns a dict of paths."""
    from drl import apply as A
    from drl import build as B
    from drl import extract as X
    from drl import fingerprint as FP
    from drl import paths
    from drl import respack as RP
    base = str(base)
    world = os.path.join(base, "world")
    files = world_files()
    for rel, data in files.items():
        write(os.path.join(world, rel), data)
    write(os.path.join(base, "pack.zip"), resource_pack())
    write(os.path.join(base, "client.jar"), client_jar())
    archives = os.path.join(base, "archives")
    sh = shards(files)
    for n, data in sh.items():
        write(os.path.join(archives, n), data)
    l10n = os.path.join(base, "l10n")
    write(os.path.join(l10n, "allowlist.json"), json.dumps({"units": []}))
    paths.configure(ROOT=base, WORLD=world, DATAPACK_DIR=os.path.join(world, "datapacks"),
                    PACK_ZIP=os.path.join(base, "pack.zip"), CLIENT_JAR=os.path.join(base, "client.jar"),
                    L10N=l10n, WORK=os.path.join(base, "work"), BUILD=os.path.join(base, "build"),
                    BACKUPS=os.path.join(base, "backups"), CACHE=os.path.join(base, "cache"),
                    DATA=os.path.join(base, "data"))
    known = RP.known_keys()
    col = X.collect_all(known, procs=2, log=lambda *_: None)
    X.write_db(col)
    units = X.load_units()
    X.write_index(units, col.keys)
    tm = pseudo_tm(units, known)
    write_tm(l10n, tm)
    import zipfile as Z
    pins = {}
    for p, data in DATAPACKS.items():
        with Z.ZipFile(io.BytesIO(data)) as zf:
            names = hashlib.sha256("\n".join(sorted(zf.namelist())).encode("utf-8")).hexdigest()
        pins[p] = {"sha256": sha(data), "size": len(data), "names": names}
    unpacked = {}
    for n, data in sh.items():
        with Z.ZipFile(io.BytesIO(data)) as zf:
            unpacked[n] = sum(i.file_size for i in zf.infolist())
    pack, jar = resource_pack(), client_jar()
    inputs = {
        "map": {"version": "2.2.2f", "minecraft": "1.20.1", "datapacks": pins,
                "shards": [{"name": n, "url": f"http://127.0.0.1:9/{n}", "sha256": sha(d), "size": len(d),
                            "unpacked": unpacked[n], **({"datapacks": True} if n == "shard_1.zip" else {})}
                           for n, d in sh.items()]},
        "resourcepack": {"name": "Drehmal Resource Pack v2.2.2f.zip", "urls": ["http://127.0.0.1:9/pack.zip"],
                         "sha256": sha(pack), "size": len(pack)},
        "client_jar": {"version": "1.20.1", "url": "http://127.0.0.1:9/client.jar", "sha1": sha(jar, "sha1"),
                       "size": len(jar)},
        "fabric": {"minecraft": "1.20.1", "loader": "0.16.13"},
        "mods": [{"name": "Test mod", "id": "drehmal_test", "file": MOD_FILE, "url": f"http://127.0.0.1:9/{MOD_FILE}",
                  "version": "1.0", "sha512": sha(mod_jar(), "sha512"), "size": len(mod_jar())}],
    }
    write(os.path.join(l10n, "inputs.json"), json.dumps(inputs, indent=1))
    write(os.path.join(archives, "Drehmal Resource Pack v2.2.2f.zip"), pack)
    write(os.path.join(archives, MOD_FILE), mod_jar())
    B.build("ru", procs=2, log=lambda *_: None)
    from drl import inputs as IN
    for p in DATAPACKS:  # what the translation leaves alone, as drl lock-inputs pins it
        inputs["map"]["datapacks"][p]["kept"] = IN.kept_pin(
            os.path.join(world, "datapacks", f"{p}.zip"), os.path.join(base, "build", "ru", "datapacks", f"{p}.zip"), p)
    write(os.path.join(l10n, "inputs.json"), json.dumps(inputs, indent=1))
    FP.write_expected("ru", procs=2)
    return {"base": base, "world": world, "archives": archives, "l10n": l10n, "units": units, "known": known,
            "tm": tm, "ledger": A.load_ledger()}
