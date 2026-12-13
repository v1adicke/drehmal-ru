"""The player's install on a synthetic map: new save, update, ledger, backups, restore, the command."""
import gzip
import io
import os
import shutil
import subprocess
import sys

import pytest
import synth

from drl import datapack as D
from drl import fingerprint as FP
from drl import gamedir as G
from drl import inputs as IN
from drl import nbt as N
from drl import paths
from drl import player as P
from drl import region as R


def quiet(*_a):
    pass




OPTIONS = "version:3465\r\nlang:en_us\r\nresourcePacks:[\"vanilla\",\"fabric\",\"file/Faithful.zip\"]\r\nfov:0.0\r\n"


def make_game(base):
    game = os.path.join(str(base), "game")
    os.makedirs(os.path.join(game, "saves"))
    with open(os.path.join(game, "options.txt"), "w", encoding="utf-8", newline="") as f:
        f.write(OPTIONS)
    return game


def run(release, game, **kw):
    return G.run(game, archives=[release["archives"]], procs=2, log=quiet, **kw)


def english_save(release, game, name="Drehmal APOTHEOSIS"):
    save = os.path.join(game, "saves", name)
    for s in sorted(os.listdir(release["archives"])):
        if s.startswith("shard_"):
            IN.extract(os.path.join(release["archives"], s), save)
    synth.write(os.path.join(save, "playerdata", f"{synth.UUID}.dat"), synth.player_dat())
    return save


def chunks(world):
    """{(region file, index): decompressed chunk} of a world."""
    out = {}
    for d in ("region", "entities"):
        top = os.path.join(world, d)
        for f in sorted(os.listdir(top)) if os.path.isdir(top) else ():
            reg = R.Region(os.path.join(top, f))
            for i, off, _c in reg.entries():
                got = reg.chunk(i, off)
                if got:
                    out[(f"{d}/{f}", i)] = got[1]
    return out


def nbt_file(path):
    with open(path, "rb") as f:
        return N.to_py(N.parse(gzip.decompress(f.read())).root)


def files(top, skip=("session.lock",), skip_dirs=("drehmal-ru",)):
    out = {}
    for root, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if not (root == top and d in skip_dirs)]
        for n in names:
            if n not in skip:
                p = os.path.join(root, n)
                with open(p, "rb") as f:
                    out[os.path.relpath(p, top)] = f.read()
    return out


def options(game):
    with open(os.path.join(game, "options.txt"), encoding="utf-8", newline="") as f:
        return f.read()


def test_new_save_matches_reference_then_noop(release, tmp_path):
    game = make_game(tmp_path)
    rep = run(release, game, new_save=True)
    save = rep["save"]
    assert os.path.basename(save) == G.SAVE_NAME and not os.path.exists(save + ".partial")
    assert G.verify(save, game, whole_save=True, procs=2) == []
    opts = options(game)
    assert "lang:ru_ru\r\n" in opts and "fov:0.0\r\n" in opts and "lang:en_us" not in opts
    assert ('resourcePacks:["vanilla","fabric","file/Faithful.zip","file/Drehmal Resource Pack v2.2.2f.zip",'
            '"file/Drehmal-RU.zip"]') in opts
    assert os.path.isfile(os.path.join(game, "resourcepacks", "Drehmal Resource Pack v2.2.2f.zip"))
    st = G.classify(save)
    assert st.kind == "russian" and st.state["status"] == "done" and st.state["origin"] == "new"

    # the run kept options.txt and noted the packs it added (the map's own came from the archives)
    (b,) = G.list_backups(game, G.SAVE_NAME)
    assert not G.unfinished(b)
    assert G.backup_contents(b) == (0, ["options.txt"], ["resourcepacks/Drehmal Resource Pack v2.2.2f.zip",
                                                         "resourcepacks/Drehmal-RU.zip"])

    # a second run changes nothing and makes no backup
    before = files(save)
    rep2 = run(release, game, save=save)
    assert rep2["files"] == 0 and rep2["datapacks"] == []
    assert not rep2["overlay_changed"] and not rep2["options_changed"] and rep2["backup"] is None
    assert files(save) == before
    assert G.list_backups(game, G.SAVE_NAME) == [b]

    # undo: options.txt back, the packs gone, the save kept
    G.restore(game, save, log=quiet)
    assert options(game) == OPTIONS and not os.path.exists(G.backups_root(game))
    assert os.listdir(os.path.join(game, "resourcepacks")) == []
    assert files(save) == before


def test_english_save_update_matches_build_and_restores(release, tmp_path):
    game = make_game(tmp_path)
    save = english_save(release, game)
    assert G.classify(save).kind == "english"
    original = files(save)

    rep = run(release, game, save=save)
    assert rep["files"] > 0 and sorted(rep["datapacks"]) == sorted(D.PACKS)
    assert rep["unknown_texts"] >= 1  # the player's own book
    assert G.verify(save, game, whole_save=False) == []
    # every chunk and level.dat as the reference build renders them
    built = os.path.join(release["base"], "build", "ru", "world")
    ref = {k: v for k, v in chunks(release["world"]).items()}
    ref.update(chunks(built))
    assert chunks(save) == ref
    assert nbt_file(os.path.join(save, "level.dat")) == nbt_file(os.path.join(built, "level.dat"))
    # the player's own book stays as written; the map's item in the inventory is translated
    inv = nbt_file(os.path.join(save, "playerdata", f"{synth.UUID}.dat"))["Inventory"]
    assert inv[1]["tag"]["pages"] == synth.OWN_PAGES
    assert "Runic" not in inv[0]["tag"]["display"]["Name"]

    # restore: the save, options.txt and resourcepacks/ as they were
    assert len(G.list_backups(game, "Drehmal APOTHEOSIS")) == 1
    G.restore(game, save, log=quiet)
    assert files(save) == original
    assert options(game) == OPTIONS
    assert not os.path.exists(os.path.join(game, "resourcepacks", G.OVERLAY))
    assert G.classify(save).kind == "english"
    assert G.list_backups(game, "Drehmal APOTHEOSIS") == []


def test_update_through_ledger_and_backup_retention(release, tmp_path):
    game = make_game(tmp_path / "a")
    save = run(release, game, new_save=True)["save"]
    try:
        for bump in (1, 2, 3):
            l10n = str(tmp_path / f"l10n{bump}")
            shutil.copytree(paths.L10N, l10n)
            synth.write_tm(l10n, synth.pseudo_tm(release["units"], release["known"], bump=bump))
            paths.configure(L10N=l10n)
            rep = run(release, game, save=save)
            assert rep["files"] > 0 and rep["backup"]
        # the updated save equals a new save made with the last release
        game2 = make_game(tmp_path / "b")
        fresh = run(release, game2, new_save=True)["save"]
        assert chunks(save) == chunks(fresh)
        assert nbt_file(os.path.join(save, "level.dat")) == nbt_file(os.path.join(fresh, "level.dat"))
        for p in D.PACKS:
            a, b = (FP.zip_digest(os.path.join(s, "datapacks", f"{p}.zip")) for s in (save, fresh))
            assert a == b
        overlays = [FP.zip_digest(os.path.join(g, "resourcepacks", G.OVERLAY)) for g in (game, game2)]
        assert overlays[0] == overlays[1]
        assert len(G.list_backups(game, G.SAVE_NAME)) == G.KEEP_BACKUPS
        # back to the first translation (its renderings are in the ledger): exactly the reference again
        l10n = str(tmp_path / "l10n-back")
        shutil.copytree(paths.L10N, l10n)
        synth.write_tm(l10n, release["tm"])
        shutil.copy2(os.path.join(release["l10n"], "expected.json"), os.path.join(l10n, "expected.json"))
        paths.configure(L10N=l10n)
        assert run(release, game, save=save)["files"] > 0
        assert G.verify(save, game, whole_save=True, procs=2) == []
    finally:
        paths.configure(L10N=release["l10n"])


def held_elsewhere(path):
    """Whether a lock on `path` is held, as another process sees it (locks are per process)."""
    out = subprocess.run([sys.executable, "-c", "import sys;from drl import lock;print(lock.is_held(sys.argv[1]))",
                          path], capture_output=True, text=True, encoding="utf-8", check=True)
    return out.stdout.strip() == "True"


def test_interrupted_new_save_is_redone(release, tmp_path, monkeypatch):
    game = make_game(tmp_path)
    extract, seen = IN.extract, []

    def watched(zip_path, dest, *a, **k):  # the half-made world is locked while it is unpacked
        seen.append(held_elsewhere(os.path.join(dest, "session.lock")))
        return extract(zip_path, dest, *a, **k)

    def boom(*_a, **_k):
        raise RuntimeError("power cut")
    monkeypatch.setattr(IN, "extract", watched)
    monkeypatch.setattr(G, "translate_in_place", boom)
    with pytest.raises(RuntimeError):
        run(release, game, new_save=True)
    monkeypatch.undo()
    assert seen and all(seen)
    saves = G.list_saves(game)
    assert [(s.kind, s.name) for s in saves] == [("partial", G.SAVE_NAME)]
    assert G.unique_name(game) == f"{G.SAVE_NAME} (2)"
    # it is finished as a new save, never updated as one
    with pytest.raises(G.GameDirError, match="недоделанное"):
        run(release, game, save=saves[0].path)
    args = P.parser().parse_args(["--save", G.SAVE_NAME + ".partial"])
    assert P.choose_save(args, None, game) == (None, True, G.SAVE_NAME)
    # stopped again before anything was unpacked: still ours, still resumable
    with monkeypatch.context() as m:
        m.setattr(G, "need_space", boom)
        with pytest.raises(RuntimeError):
            run(release, game, new_save=True, name=saves[0].name)
    assert [s.kind for s in G.list_saves(game)] == ["partial"]
    # translated by another release, only the move was missing: made again, not moved into place
    G.write_state(saves[0].path, "done", "another translation")
    rep = run(release, game, new_save=True, name=saves[0].name)
    assert not os.path.exists(rep["save"] + ".partial")
    assert G.verify(rep["save"], game, whole_save=True, procs=2) == []
    # a finished save renamed to *.partial by hand is not taken for one (never removed or redone)
    os.rename(rep["save"], rep["save"] + "-2.partial")
    assert G.classify(rep["save"] + "-2.partial") is None
    with pytest.raises(G.GameDirError, match="не этой программой"):
        run(release, game, new_save=True, name=G.SAVE_NAME + "-2")
    assert os.path.isfile(os.path.join(rep["save"] + "-2.partial", "level.dat"))


def test_stopped_update_is_finished_and_undone_by_one_restore(release, tmp_path, monkeypatch):
    from drl import apply as A
    game = make_game(tmp_path)
    save = english_save(release, game)
    original = files(save)

    # stopped after the translation was staged, before any file was replaced
    guard = A.guard_target

    def stop(save, rels=()):
        if rels:
            raise KeyboardInterrupt
        return guard(save, rels)
    monkeypatch.setattr(A, "guard_target", stop)
    with pytest.raises(KeyboardInterrupt):
        run(release, game, save=save)
    monkeypatch.undo()
    bs = G.list_backups(game, "Drehmal APOTHEOSIS")  # apply's staged files; the map's pack it added
    assert all(G.unfinished(b) for b in bs) and any(os.path.isdir(os.path.join(b, "staged")) for b in bs)

    # stopped again after two files were replaced
    real, done = A._backup_and_replace, []

    def two_then_stop(*a, **k):
        if len(done) == 2:
            raise KeyboardInterrupt
        done.append(a[1])
        return real(*a, **k)
    monkeypatch.setattr(A, "_backup_and_replace", two_then_stop)
    with pytest.raises(KeyboardInterrupt):
        run(release, game, save=save)
    monkeypatch.undo()
    bs = G.list_backups(game, "Drehmal APOTHEOSIS")  # what was only staged is gone
    assert not any(os.path.isdir(os.path.join(b, "staged")) and not os.path.isdir(os.path.join(b, "original"))
                   for b in bs)
    assert G.backup_contents(bs)[0] == 2
    assert G.read_state(save)["status"] == "in progress"

    rep = run(release, game, save=save)
    assert G.verify(save, game, whole_save=False) == []
    [b] = G.list_backups(game, "Drehmal APOTHEOSIS")
    assert b == rep["backup"] and not G.unfinished(b) and not os.path.exists(os.path.join(b, "staged"))
    assert G.backup_contents(b)[0] == rep["files"] + len(rep["datapacks"]) + len(done)

    # one restore gives back the save as it was before the first attempt, and options.txt and packs
    G.restore(game, save, log=quiet)
    assert files(save) == original
    assert G.classify(save).kind == "english"
    assert options(game) == OPTIONS and os.listdir(os.path.join(game, "resourcepacks")) == []


def test_run_stopped_after_the_save_is_undone_in_one_restore(release, tmp_path, monkeypatch):
    game = make_game(tmp_path)
    save = english_save(release, game)
    original = files(save)

    def stop(*_a, **_k):
        raise KeyboardInterrupt
    monkeypatch.setattr(G, "write_options", stop)  # after the save and the overlay, before options.txt
    with pytest.raises(KeyboardInterrupt):
        run(release, game, save=save)
    monkeypatch.undo()
    assert G.read_state(save)["status"] == "in progress"
    [b1] = G.list_backups(game, "Drehmal APOTHEOSIS")
    assert G.unfinished(b1)

    # undone right away: everything that run changed comes back
    G.restore(game, save, log=quiet)
    assert files(save) == original and G.classify(save).kind == "english"
    assert os.listdir(os.path.join(game, "resourcepacks")) == []

    # or finished by the next run, and then undone in one go
    with monkeypatch.context() as m:
        m.setattr(G, "write_options", stop)
        with pytest.raises(KeyboardInterrupt):
            run(release, game, save=save)
    rep = run(release, game, save=save)
    assert rep["files"] == 0 and rep["options_changed"]
    [b] = G.list_backups(game, "Drehmal APOTHEOSIS")
    assert b == rep["backup"]
    G.restore(game, save, log=quiet)
    assert files(save) == original and G.classify(save).kind == "english"
    assert options(game) == OPTIONS and os.listdir(os.path.join(game, "resourcepacks")) == []


def test_backup_names_and_save_names(release, tmp_path):
    game = make_game(tmp_path)
    root = G.backups_root(game)
    for n in ("World-20261213-120000", "World-20261213-120000-2", "World-2-20261213-120000",
              "World-20261213-120000-x", "World-2026121-120000"):
        os.makedirs(os.path.join(root, n))
    assert [os.path.basename(b) for b in G.list_backups(game, "World")] == [
        "World-20261213-120000", "World-20261213-120000-2"]
    assert [os.path.basename(b) for b in G.list_backups(game, "World-2")] == ["World-2-20261213-120000"]
    for bad in ("../x", "a/b", "a\\b", "..", "x.partial", "x ", "con:"):
        with pytest.raises(G.GameDirError):
            run(release, game, new_save=True, name=bad)
    outside = english_save(release, str(tmp_path / "elsewhere"))
    with pytest.raises(G.GameDirError, match="saves"):
        run(release, game, save=outside)
    assert G.inside(game, "../x") is None and G.inside(game, "options.txt")


def test_same_named_pack_and_mod_are_kept(release, tmp_path):
    game = make_game(tmp_path)
    rp = os.path.join(game, "resourcepacks")
    os.makedirs(rp)
    mine = os.path.join(rp, "Drehmal Resource Pack v2.2.2f.zip")
    with open(mine, "wb") as f:
        f.write(b"my own edit")
    md = os.path.join(game, "mods")
    os.makedirs(md)
    with open(os.path.join(md, synth.MOD_FILE), "wb") as f:
        f.write(b"not a mod")
    run(release, game, new_save=True, mods=True)
    G.restore(game, os.path.join(game, "saves", G.SAVE_NAME), log=quiet)
    with open(mine, "rb") as f:
        assert f.read() == b"my own edit"
    with open(os.path.join(md, synth.MOD_FILE), "rb") as f:
        assert f.read() == b"not a mod"


def test_open_world_is_refused(release, tmp_path):
    game = make_game(tmp_path)
    save = english_save(release, game)
    holder = subprocess.Popen([sys.executable, "-c",
                               "import sys,time;from drl import lock;f=open(sys.argv[1],'rb+');lock.try_lock(f);"
                               "print('locked',flush=True);time.sleep(30)", os.path.join(save, "session.lock")],
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(G.GameDirError, match="открыт в игре"):
            run(release, game, save=save)
    finally:
        holder.kill()
        holder.wait()
    assert G.classify(save).kind == "english"


def test_one_run_per_game_folder(release, tmp_path):
    game = make_game(tmp_path)
    lock = G.RunLock(game).path
    holder = subprocess.Popen([sys.executable, "-c",
                               "import sys,time;from drl import lock;f=open(sys.argv[1],'a+b');lock.try_lock(f);"
                               "print('locked',flush=True);time.sleep(30)", lock],
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(G.GameDirError, match="уже идёт"):
            run(release, game, new_save=True)
    finally:
        holder.kill()
        holder.wait()
    assert G.list_saves(game) == []


def test_other_version_is_refused(release, tmp_path):
    game = make_game(tmp_path)
    save = english_save(release, game)
    synth.write(os.path.join(save, "datapacks", "hi_drehmal.zip"), synth.datapack("hi_drehmal", ["say 2.3"]))
    assert G.classify(save).kind == "other"
    with pytest.raises(G.GameDirError, match="другая версия"):
        run(release, game, save=save)
    os.makedirs(os.path.join(game, "saves", "My World"))
    assert G.classify(os.path.join(game, "saves", "My World")) is None


def test_map_version_is_told_by_content(release, tmp_path):
    import zipfile
    game = make_game(tmp_path)
    save = run(release, game, new_save=True)["save"]
    hi = os.path.join(save, "datapacks", "hi_drehmal.zip")
    # translated without our state file (the maintainer's drl apply): still this map
    os.remove(G.state_path(save))
    assert G.classify(save).kind == "russian"
    # the same member names, but a file no translation touches differs: another version of the map
    pin = IN.load()["map"]["datapacks"]["hi_drehmal"]
    with zipfile.ZipFile(hi) as zf:
        items = [(i, zf.read(i)) for i in zf.infolist()]
    plain = sorted(set(i.filename for i, _d in items) - IN.text_members("hi_drehmal") - set(pin["kept"]["skip"]))
    assert plain
    with zipfile.ZipFile(hi, "w") as zf:
        for i, d in items:
            zf.writestr(i, d + b"\n" if i.filename == plain[0] else d)
    assert IN.names_digest(hi) == pin["names"]
    assert G.classify(save).kind == "other"
    # our state file for another map version
    G.write_state(save, "done", "x")
    st = G.read_state(save)
    G._write_json(G.state_path(save), dict(st, map="2.3"))
    assert G.classify(save).kind == "other"


def test_player_command(release, tmp_path):
    game = make_game(tmp_path)
    out = io.StringIO()
    code = P.main(["--game-dir", game, "--new-save", "--archives", release["archives"], "--yes", "--verify",
                   "--procs", "2"], ui=P.UI(True, out=out))
    assert code == 0, out.getvalue()
    assert "совпадает с эталоном" in out.getvalue()
    # interactive: the menu lists the Russian save; pick it and confirm
    english_save(release, game)
    out = io.StringIO()
    code = P.main(["--game-dir", game, "--archives", release["archives"], "--procs", "2"],
                  ui=P.UI(False, out=out, inp=io.StringIO("2\nд\n")))
    text = out.getvalue()
    assert code == 0, text
    assert "1) «Drehmal APOTHEOSIS» — английская" in text and "2) «Drehmal APOTHEOSIS RU» — русская" in text
    assert "Изменено файлов сохранения: 0; датапаков: 0." in text
    assert "Ресурспак перевода: без изменений; options.txt: без изменений." in text
    # --yes refuses to guess between two saves
    out = io.StringIO()
    assert P.main(["--game-dir", game, "--yes"], ui=P.UI(True, out=out)) == 1
    assert "--save" in out.getvalue()
    # closed input: stop instead of hanging
    out = io.StringIO()
    assert P.main(["--game-dir", game], ui=P.UI(False, out=out, inp=io.StringIO(""))) == 1


def test_mods_by_id_never_duplicated(release, tmp_path):
    game = make_game(tmp_path)
    assert [m["id"] for m in G.missing_mods(game)] == ["drehmal_test"]
    assert G.install_mods(game, [release["archives"]], log=quiet) == 1
    assert os.listdir(os.path.join(game, "mods")) == [synth.MOD_FILE]
    assert G.install_mods(game, [release["archives"]], log=quiet) == 0
    # a launcher renamed it, or the player has another version: present, nothing added
    os.rename(os.path.join(game, "mods", synth.MOD_FILE), os.path.join(game, "mods", "Test Mod - fabric1.0.jar"))
    assert G.missing_mods(game) == []
    synth.write(os.path.join(game, "mods", "Test Mod - fabric1.0.jar"), synth.mod_jar(version="2.0"))
    assert G.install_mods(game, [release["archives"]], log=quiet) == 0
    assert os.listdir(os.path.join(game, "mods")) == ["Test Mod - fabric1.0.jar"]


# --------------------------------------------------------------------------
# options.txt


def test_options_merge():
    a, o = "file/Drehmal Resource Pack v2.2.2f.zip", "file/Drehmal-RU.zip"
    assert G.merge_options("", a, o) == f'lang:ru_ru\nresourcePacks:["vanilla","{a}","{o}"]\n'
    text = (f'version:3465\nresourcePacks:["vanilla","{o}","file/x.zip","{a}"]\n'
            f'incompatibleResourcePacks:["{a}","file/old.zip"]\nlang:de_de\nlang:fr_fr\nkey_key.jump:key.keyboard.space\n')
    got = G.merge_options(text, a, o)
    assert got == (f'version:3465\nresourcePacks:["vanilla","file/x.zip","{a}","{o}"]\n'
                   f'incompatibleResourcePacks:["file/old.zip"]\nlang:ru_ru\nkey_key.jump:key.keyboard.space\n')
    assert G.merge_options(got, a, o) == got
    # a broken resourcePacks line is replaced, not kept
    assert G.merge_options("resourcePacks:[oops\n", a, o) == f'resourcePacks:["vanilla","{a}","{o}"]\nlang:ru_ru\n'


def test_backups_belong_to_one_world(release, tmp_path, monkeypatch):
    game = make_game(tmp_path)
    save = english_save(release, game, "World")

    def stop(*_a, **_k):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(G, "write_options", stop)
        with pytest.raises(KeyboardInterrupt):
            run(release, game, save=save)
    [b] = G.list_backups(game, "World")
    assert G.unfinished(b) and G.backup_contents(b)[0] > 0
    # the player moves that world aside and makes another one of the same name
    os.rename(save, save + "-old")
    other = english_save(release, game, "World")
    original = files(other)
    assert G.save_id(other) is None and G.list_backups(game, "World", G.save_id(other)) == []
    out = io.StringIO()
    assert P.main(["--game-dir", game, "--restore", "--save", "World", "--yes"], ui=P.UI(True, out=out)) == 1
    assert "резервных копий нет" in out.getvalue() and files(other) == original
    rep = run(release, game, save=other)
    assert os.path.isdir(b) and G.unfinished(b)  # the first world's backup is not taken over
    assert G.restore_targets(game, "World", G.save_id(other)) == [rep["backup"]]
    G.restore(game, other, log=quiet)
    assert files(other) == original and os.path.isdir(b)
    # nor removed by a new save of that name
    shutil.rmtree(other)
    run(release, game, new_save=True, name="World")
    assert os.path.isdir(b) and G.unfinished(b)


def test_restore_removes_only_what_the_program_put(release, tmp_path, monkeypatch):
    game = make_game(tmp_path)
    save = english_save(release, game)

    def no_network(*_a, **_k):
        raise IN.InputError("нет сети")
    with monkeypatch.context() as m:
        m.setattr(IN, "download", no_network)
        with pytest.raises(G.GameDirError, match="нет сети"):
            G.run(game, save=save, procs=2, log=quiet)
    # the player puts the map's pack there by hand, and runs again
    rp = os.path.join(game, "resourcepacks")
    os.makedirs(rp, exist_ok=True)
    shutil.copy2(os.path.join(release["archives"], "Drehmal Resource Pack v2.2.2f.zip"), rp)
    run(release, game, save=save)
    assert G.backup_contents(G.restore_targets(game, "Drehmal APOTHEOSIS", G.save_id(save)))[2] == [
        "resourcepacks/Drehmal-RU.zip"]
    G.restore(game, save, log=quiet)
    assert os.listdir(rp) == ["Drehmal Resource Pack v2.2.2f.zip"]


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need rights on Windows")
def test_restore_leaves_what_the_player_put_in_place(release, tmp_path):
    game = make_game(tmp_path)
    save = run(release, game, new_save=True)["save"]
    rp = os.path.join(game, "resourcepacks")
    mine = os.path.join(rp, "mine.zip")
    with open(mine, "wb") as f:
        f.write(b"my pack")
    # the overlay replaced by a link to the player's own pack, the map's pack by another file
    os.remove(os.path.join(rp, G.OVERLAY))
    os.symlink(mine, os.path.join(rp, G.OVERLAY))
    with open(os.path.join(rp, "Drehmal Resource Pack v2.2.2f.zip"), "wb") as f:
        f.write(b"a pack of the same name")
    said = []
    G.restore(game, save, log=said.append)
    with open(mine, "rb") as f:
        assert f.read() == b"my pack"
    assert sorted(os.listdir(rp)) == ["Drehmal Resource Pack v2.2.2f.zip", G.OVERLAY, "mine.zip"]
    assert "Оставлены как есть" in said[0] and options(game) == OPTIONS


def test_restore_waits_for_a_run_and_finds_the_last_real_backup(release, tmp_path):
    from drl import apply as A
    game = make_game(tmp_path)
    save = english_save(release, game)
    rep = run(release, game, save=save)
    lock = G.RunLock(game).path
    holder = subprocess.Popen([sys.executable, "-c",
                               "import sys,time;from drl import lock;f=open(sys.argv[1],'a+b');lock.try_lock(f);"
                               "print('locked',flush=True);time.sleep(30)", lock],
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert holder.stdout.readline().strip() == "locked"
        with pytest.raises(G.GameDirError, match="уже идёт"):
            P.do_restore(None, None, game)
    finally:
        holder.kill()
        holder.wait()
    # a later run stopped while it had only staged files: the backup before it is the one to restore
    b = A.new_backup_dir(G.backups_root(game), "Drehmal APOTHEOSIS")
    open(os.path.join(b, G.UNFINISHED), "w", encoding="utf-8").close()
    G._write_json(os.path.join(b, "restore.json"), {"save_id": G.save_id(save)})
    os.makedirs(os.path.join(b, "staged", "region"))
    open(os.path.join(b, "staged", "region", "r.0.0.mca"), "wb").close()
    open(os.path.join(b, "staged", "half.dat.drl-tmp"), "wb").close()
    assert G.restore_targets(game, "Drehmal APOTHEOSIS", G.save_id(save)) == [rep["backup"]]
    assert not os.path.exists(b)
    out = io.StringIO()
    assert P.main(["--game-dir", game, "--restore", "--yes"], ui=P.UI(True, out=out)) == 0, out.getvalue()
    assert G.classify(save).kind == "english"
    # a run, then one that changes nothing: one backup
    run(release, game, save=save)
    run(release, game, save=save)
    assert len(G.list_backups(game, "Drehmal APOTHEOSIS")) == 1


def test_save_named_in_another_case(tmp_path):
    game = make_game(tmp_path)
    os.makedirs(os.path.join(game, "saves", "World"))
    assert P.save_folder(game, "World") == "World" and P.save_folder(game, "world") == "World"
    with pytest.raises(P.Abort):
        P.save_folder(game, "Earth")
    assert G._files(os.path.join(game, "saves")) == []
    open(os.path.join(game, "saves", "World", "x.drl-tmp"), "w", encoding="utf-8").close()
    assert G._files(os.path.join(game, "saves")) == []


def test_a_damaged_backup_never_removes_outside(release, tmp_path):
    game = make_game(tmp_path)
    save = english_save(release, game)
    victim = os.path.join(str(tmp_path), "victim.txt")
    with open(victim, "w", encoding="utf-8") as f:
        f.write("mine")
    sid = G.ensure_id(save)
    b = G.Backup(game, "Drehmal APOTHEOSIS", sid).dir()
    G._write_json(os.path.join(b, "restore.json"), {"save_id": sid, "added": ["../victim.txt"]})
    os.makedirs(os.path.join(b, "game"))
    with open(os.path.join(b, "game", "options.txt"), "w", encoding="utf-8") as f:
        f.write("x")
    with pytest.raises(G.GameDirError, match="повреждена"):
        run(release, game, save=save)
    with pytest.raises(G.GameDirError, match="за пределы"):
        G.restore(game, save, log=quiet)
    assert os.path.exists(victim) and options(game) == OPTIONS


def test_restore_preview_is_what_restore_does(tmp_path):
    import hashlib
    game = make_game(tmp_path)
    root = G.backups_root(game)
    older, newer = os.path.join(root, "W-20261213-120000"), os.path.join(root, "W-20261213-120001")
    rel = "resourcepacks/Drehmal-RU.zip"
    os.makedirs(os.path.join(newer, "game", "resourcepacks"))
    G._write_json(os.path.join(newer, "restore.json"), {"save_id": "a" * 32})
    for content, expect in ((b"the program's overlay", (0, [], [rel])), (b"the player's own pack", (0, [rel], []))):
        with open(os.path.join(newer, "game", *rel.split("/")), "wb") as f:
            f.write(content)
        G._write_json(os.path.join(older, "restore.json"), {
            "save_id": "a" * 32, "added": [rel],
            "files": {rel: {"where": "x", "sha256": hashlib.sha256(b"the program's overlay").hexdigest()}}})
        # the older record wins (there was no overlay before the first run), unless the newer copy
        # is a file of the player's that came between the two runs
        assert G.backup_contents([older, newer]) == expect


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need rights on Windows")
def test_shared_resourcepacks_folder(release, tmp_path):
    game = make_game(tmp_path)
    shared = os.path.join(str(tmp_path), "shared-packs")
    os.makedirs(shared)
    os.symlink(shared, os.path.join(game, "resourcepacks"))
    with open(os.path.join(shared, G.OVERLAY), "wb") as f:
        f.write(b"a pack of mine under that name")
    save = run(release, game, new_save=True)["save"]
    assert sorted(os.listdir(shared)) == ["Drehmal Resource Pack v2.2.2f.zip", "Drehmal-RU.zip"]
    # the player points the link at another folder that has packs of the same names: not touched,
    # and the copy of the pack that could not go back is kept
    other = os.path.join(str(tmp_path), "other-packs")
    shutil.copytree(shared, other)
    os.remove(os.path.join(game, "resourcepacks"))
    os.symlink(other, os.path.join(game, "resourcepacks"))
    said = []
    G.restore(game, save, log=said.append)
    assert sorted(os.listdir(other)) == ["Drehmal Resource Pack v2.2.2f.zip", "Drehmal-RU.zip"]
    assert options(game) == OPTIONS
    kept = said[1].split(" лежат в ")[1]
    with open(os.path.join(kept, "resourcepacks", G.OVERLAY), "rb") as f:
        assert f.read() == b"a pack of mine under that name"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need rights on Windows")
def test_shared_resourcepacks_folder_restored(release, tmp_path):
    game = make_game(tmp_path)
    shared = os.path.join(str(tmp_path), "shared-packs")
    os.makedirs(shared)
    os.symlink(shared, os.path.join(game, "resourcepacks"))
    save = run(release, game, new_save=True)["save"]
    G.restore(game, save, log=quiet)
    assert os.listdir(shared) == [] and options(game) == OPTIONS


def test_a_pack_the_player_put_between_two_runs_is_kept(release, tmp_path, monkeypatch):
    game = make_game(tmp_path)
    save = english_save(release, game)

    def stop(*_a, **_k):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(G, "write_options", stop)
        with pytest.raises(KeyboardInterrupt):
            run(release, game, save=save)
    overlay = os.path.join(game, "resourcepacks", G.OVERLAY)
    with open(overlay, "wb") as f:
        f.write(b"the player's own pack")
    run(release, game, save=save)
    G.restore(game, save, log=quiet)
    with open(overlay, "rb") as f:
        assert f.read() == b"the player's own pack"
    assert options(game) == OPTIONS
