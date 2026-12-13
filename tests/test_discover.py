"""Finding game folders with Drehmal on fake launcher trees (Linux, Windows, macOS layouts)."""
import json
import os

import synth

from drl import discover as DI


def drehmal_save(game, name="Drehmal APOTHEOSIS"):
    save = os.path.join(game, "saves", name)
    synth.write(os.path.join(save, "level.dat"), synth.level_dat())
    for p, data in synth.DATAPACKS.items():
        synth.write(os.path.join(save, "datapacks", f"{p}.zip"), data)
    return save


def touch(path, data=b""):
    synth.write(path, data)


def test_linux_launchers(release, tmp_path):
    home = str(tmp_path / "home")
    share = os.path.join(home, ".local", "share")
    # the official launcher: its own folder (nothing of Drehmal) and a profile's game folder with a save
    official = os.path.join(home, ".minecraft")
    profile_dir = os.path.join(home, "games", "drehmal")
    drehmal_save(profile_dir)
    touch(os.path.join(official, "launcher_profiles.json"),
          json.dumps({"profiles": {"x": {"name": "Drehmal", "gameDir": profile_dir}, "y": {"name": "Latest"}}}))
    # Prism: one instance named Drehmal (no save yet), one unrelated
    inst = os.path.join(share, "PrismLauncher", "instances")
    touch(os.path.join(inst, "dr", "instance.cfg"), b"[General]\nname=Drehmal APOTHEOSIS\n")
    os.makedirs(os.path.join(inst, "dr", "minecraft", "saves"))
    touch(os.path.join(inst, "vanilla", "instance.cfg"), b"name=Vanilla 1.21\n")
    os.makedirs(os.path.join(inst, "vanilla", "minecraft", "saves"))
    # Prism in Flatpak with the instances moved by InstanceDir
    fp = os.path.join(home, ".var", "app", "org.prismlauncher.PrismLauncher", "data", "PrismLauncher")
    touch(os.path.join(fp, "prismlauncher.cfg"), b"InstanceDir=elsewhere\n")
    os.makedirs(os.path.join(fp, "elsewhere", "map", ".minecraft"))
    drehmal_save(os.path.join(fp, "elsewhere", "map", ".minecraft"), "RU")
    # Modrinth App: a profile with only the original resource pack
    pk = release_pack_size()
    touch(os.path.join(share, "ModrinthApp", "profiles", "Some pack", "resourcepacks", "x.zip"), b"\0" * pk)

    found = DI.find(home=home, platform="linux", env={})
    got = {os.path.relpath(g.path, home).replace(os.sep, "/"): g for g in found}
    assert set(got) == {"games/drehmal", ".local/share/PrismLauncher/instances/dr/minecraft",
                        ".var/app/org.prismlauncher.PrismLauncher/data/PrismLauncher/elsewhere/map/.minecraft",
                        ".local/share/ModrinthApp/profiles/Some pack"}
    assert got["games/drehmal"].saves[0].kind == "english"
    assert got[".local/share/PrismLauncher/instances/dr/minecraft"].label == "Drehmal APOTHEOSIS"
    assert found[-1].saves == [] and not found[0].pack  # saves first


def release_pack_size():
    from drl import inputs as IN
    return IN.load()["resourcepack"]["size"]


def test_windows_and_macos_layouts(release, tmp_path):
    home = str(tmp_path / "home")
    appdata = os.path.join(home, "AppData", "Roaming")
    drehmal_save(os.path.join(appdata, ".minecraft"))
    os.makedirs(os.path.join(home, "curseforge", "minecraft", "Instances", "Drehmal 2.2.2f", "saves"))
    found = DI.find(home=home, platform="win32", env={"APPDATA": appdata})
    assert [(g.launcher, g.label) for g in found] == [("Minecraft Launcher", "основная папка"),
                                                       ("CurseForge", "Drehmal 2.2.2f")]

    mac = str(tmp_path / "mac")
    drehmal_save(os.path.join(mac, "Library", "Application Support", "ModrinthApp", "profiles", "Drehmal"))
    found = DI.find(home=mac, platform="darwin", env={})
    assert [(g.launcher, g.label, len(g.saves)) for g in found] == [("Modrinth App", "Drehmal", 1)]
    assert DI.find(home=str(tmp_path / "empty"), platform="linux", env={}) == []
