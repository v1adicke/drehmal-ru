"""The path registry: late binding, export to child processes, local config."""
import os
import subprocess
import sys

from drl import paths


def test_configure_rebinds_and_reaches_children(tmp_path):
    before = paths.WORK
    try:
        paths.configure(WORK=tmp_path / "w")
        assert paths.WORK == str(tmp_path / "w")
        assert paths.settings() == {"WORK": str(tmp_path / "w")}
        out = subprocess.run([sys.executable, "-c", "from drl import paths; print(paths.WORK)"],
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
        assert out == str(tmp_path / "w")
    finally:
        paths.reset()
    assert paths.WORK == before and paths.ENV not in os.environ


def test_machine_locations_come_only_from_the_local_config(tmp_path, monkeypatch):
    monkeypatch.setenv("DRL_LOCAL_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setenv("DRL_CACHE", str(tmp_path / "cache"))
    try:
        paths.reset()
        assert paths.LAUNCHER is None and paths.JAVA is None and paths.VANILLA_RU_OBJECT is None
        assert paths.CLIENT_JAR == os.path.join(str(tmp_path / "cache"), paths.CLIENT_JAR_NAME)
        (tmp_path / "local.toml").write_text('java = "/opt/java/bin/java"\nlauncher = "~/launcher"\n', encoding="utf-8")
        monkeypatch.setenv("DRL_LOCAL_CONFIG", str(tmp_path / "local.toml"))
        paths.reset()
        assert paths.JAVA == "/opt/java/bin/java"
        assert paths.LAUNCHER == os.path.expanduser("~/launcher")
    finally:
        monkeypatch.undo()
        paths.reset()


def test_unknown_location_is_refused():
    try:
        paths.configure(NOPE="x")
    except KeyError:
        pass
    else:
        raise AssertionError("configure accepted an unknown name")
