"""Apply on a fixture save: idempotence, ledger upgrade, player-written books."""
import gzip
import os
import shutil
import struct
from functools import partial

import pytest

from drl import apply as A
from drl import engine as E
from drl import nbt as N
from drl import region as R
from drl import respack as RP
from drl import tm as T
from drl.paths import WORK, WORLD

pytestmark = pytest.mark.skipif(not (os.path.isdir(WORLD) and os.path.exists(os.path.join(WORK, "units.jsonl"))),
                                reason="needs the extracted map and work/units.jsonl")

N_REGIONS = 6


def _text_regions():
    """A few overworld region files that hold signs, books or command blocks."""
    out = []
    d = os.path.join(WORLD, "region")
    for f in sorted(os.listdir(d)):
        reg = R.Region(os.path.join(d, f))
        for i, off, _c in reg.entries():
            got = reg.chunk(i, off)
            if got and (b"front_text" in got[1] or b"pages" in got[1] or b"Command" in got[1]):
                out.append(os.path.join("region", f))
                break
        if len(out) >= N_REGIONS:
            break
    return out


@pytest.fixture(scope="module")
def pristine(tmp_path_factory):
    base = tmp_path_factory.mktemp("pristine")
    for rel in _text_regions():
        os.makedirs(os.path.dirname(base / rel), exist_ok=True)
        shutil.copy2(os.path.join(WORLD, rel), base / rel)
    shutil.copy2(os.path.join(WORLD, "level.dat"), base / "level.dat")
    os.makedirs(base / "playerdata")
    with open(base / "playerdata" / "00000000-0000-0000-0000-000000000001.dat", "wb") as f:
        f.write(gzip.compress(_player_nbt()))
    return base


@pytest.fixture(scope="module")
def setup():
    units = T.read_jsonl(os.path.join(WORK, "units.jsonl"))
    allow = E.load_unit_allow()
    tm1 = T.from_engine(units, E.Pseudo(allow=allow), allow)
    tm2 = {i: dict(e, ru=_bump(e["ru"])) for i, e in tm1.items()}

    def names(tm):
        return T.name_map(units, lambda src: (tm.get(E.unit_key("c", src)) or {}).get("ru"))[0]

    return {"known": RP.known_keys(), "tm1": tm1, "tm2": tm2, "names1": names(tm1), "names2": names(tm2)}


def _bump(ru):
    if isinstance(ru, list):
        return [_bump(x) if x is not None else None for x in ru]
    return ru + "ъ"


# a player file: a named item from the map and a book & quill the player wrote in
NAMED = '{"text":"Runic Catalyst","italic":false}'
OWN_PAGES = ["my own notes, not from the map"]


def _s(v):
    return N.encode_string_payload(v)


def _tag(t, name, payload):
    return bytes([t]) + _s(name) + payload


def _item(slot, iid, tag_payload):
    return (_tag(N.BYTE, "Slot", bytes([slot])) + _tag(N.STRING, "id", _s(iid)) + _tag(N.BYTE, "Count", b"\x01")
            + _tag(N.COMPOUND, "tag", tag_payload + b"\x00") + b"\x00")


def _player_nbt():
    named = _tag(N.COMPOUND, "display", _tag(N.STRING, "Name", _s(NAMED)) + b"\x00")
    pages = _tag(N.LIST, "pages", bytes([N.STRING]) + struct.pack(">i", len(OWN_PAGES))
                 + b"".join(_s(p) for p in OWN_PAGES))
    inv = bytes([N.COMPOUND]) + struct.pack(">i", 2) + _item(0, "minecraft:paper", named) \
        + _item(1, "minecraft:writable_book", pages)
    root = _tag(N.LIST, "Inventory", inv) + _tag(N.INT, "DataVersion", struct.pack(">i", 3465)) + b"\x00"
    return bytes([N.COMPOUND]) + _s("") + root


def _apply(save, tm, names, ledger, known, backups):
    ix = A.Index(tm, names, ledger, keep=())  # a pseudo translation renders every unit
    return A.apply_save(str(save), partial(A.ApplyEngine, known, ix), procs=2, backups=str(backups), log=lambda *_: None)


def _chunks(save):
    out = {}
    for dirpath, _d, files in os.walk(save):
        for f in files:
            if f.endswith(".mca"):
                p = os.path.join(dirpath, f)
                reg = R.Region(p)
                for i, off, _c in reg.entries():
                    got = reg.chunk(i, off)
                    if got:
                        out[(os.path.relpath(p, save), i)] = got[1]
    return out


def _player(save):
    p = os.path.join(save, "playerdata", "00000000-0000-0000-0000-000000000001.dat")
    with open(p, "rb") as f:
        return N.to_py(N.parse(gzip.decompress(f.read())).root)


def test_apply_idempotent_upgrade_and_player_books(pristine, setup, tmp_path):
    known, tm1, tm2 = setup["known"], setup["tm1"], setup["tm2"]
    a, b = tmp_path / "a", tmp_path / "b"
    shutil.copytree(pristine, a)
    shutil.copytree(pristine, b)
    backups = tmp_path / "backups"

    r1 = _apply(a, tm1, setup["names1"], [], known, backups)
    assert r1["files"] > 0 and r1["stats"]["changed_chunks"] > 0
    # the same chunks a direct pseudo render gives
    direct = {}
    for (rel, i), raw in _chunks(pristine).items():
        new, _n = __import__("drl.world", fromlist=["x"]).process_chunk(
            raw, "overworld", "region", E.Pseudo(known, allow=E.load_unit_allow(), paginate=A.F.paginate,
                                                 names=setup["names1"]))
        direct[(rel, i)] = new if new is not None else raw
    assert _chunks(a) == direct
    # backups hold the originals
    assert os.path.isdir(r1["backup"])

    # second run: nothing to do
    r2 = _apply(a, tm1, setup["names1"], [], known, backups)
    assert r2["files"] == 0 and r2["stats"]["changed_chunks"] == 0

    # the player's own book stays as written and is reported; the map's item is translated
    p = _player(a)
    assert p["Inventory"][1]["tag"]["pages"] == OWN_PAGES
    assert "Runic" not in p["Inventory"][0]["tag"]["display"]["Name"]
    assert any(s["kind"] == "unknown_text" for s in r1["issue_samples"]) is False  # kept apart
    assert r1["unknown_texts"] >= 1

    # ledger upgrade: earlier pseudo renderings move to the new ones
    ledger = A.ledger_rows(tm1)
    r3 = _apply(a, tm2, setup["names2"], ledger, known, backups)
    assert r3["files"] > 0
    _apply(b, tm2, setup["names2"], [], known, backups)
    assert _chunks(a) == _chunks(b)
    assert _player(a) == _player(b)
    # without the ledger the save would be stuck on the old rendering
    c = tmp_path / "c"
    shutil.copytree(a, c)
    r4 = _apply(c, tm2, setup["names2"], ledger, known, backups)
    assert r4["files"] == 0


def test_open_world_is_refused(tmp_path):
    import subprocess
    import sys
    lock = tmp_path / "session.lock"
    lock.write_bytes(b"\xe2\x98\x83")
    holder = subprocess.Popen([sys.executable, "-c",
                               "import sys,time;from drl import lock;f=open(sys.argv[1],'rb+');lock.try_lock(f);"
                               "print('locked',flush=True);time.sleep(30)", str(lock)],
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(A.WorldOpen):
            A.check_closed(str(tmp_path))
    finally:
        holder.kill()
        holder.wait()
    A.check_closed(str(tmp_path))


def test_a_sign_line_shipped_without_letters_must_stay():
    tm = {"sign:a": {"id": "sign:a", "kind": "sign", "ru": ["", "уголок", "№ 2", ""]},
          "sign:b": {"id": "sign:b", "kind": "sign", "ru": ["", "угол", "номер 2", ""]}}
    ledger = [{"id": "sign:a", "kind": "sign", "shipped": ["", "уголок общения", "№ 2", ""]},
              {"id": "sign:b", "kind": "sign", "shipped": ["", "угол", "№ 2", ""]}]
    assert A.locked_line_changes(tm, ledger) == ["sign:b"]
