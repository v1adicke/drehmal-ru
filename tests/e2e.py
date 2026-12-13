"""End-to-end steps of the e2e workflow (run with `uv run python tests/e2e.py ...` in a checkout of the tag).

    modpack <game folder>     unpack the official Drehmal 2.2.2f modpack's overrides (options.txt,
                              the resource pack, configs) into a new game folder, as a launcher would
    rerun <game folder> <tag> run the published install line again on the new save: nothing changes;
                              then a modified translation, then the original again (with a ledger
                              that knows both): the save must equal l10n/expected.json exactly

The install line runs as a player runs it: `curl … | sh` or `irm … | iex`.
"""
from __future__ import annotations

import glob
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.environ.get("GITHUB_REPOSITORY", "v1adicke/drehmal-ru")
MRPACK_URL = ("https://cdn.modrinth.com/data/o7LSRnO9/versions/PlB74b6H/"
              "Drehmal%20APOTHEOSIS%202.2.2f.mrpack")
MRPACK_SHA512 = ("1210f8305289921a953be6dbbd7339f73a2c09bb60749c1dd143be35b5b8ef4b"
                 "94d97b558377abdc6b0d357a32cb8adfde39b5c59065f36f6e8de528188dd658")
SAVE = "Drehmal APOTHEOSIS RU"


def modpack(game):
    req = urllib.request.Request(MRPACK_URL, headers={"User-Agent": "drehmal-ru-e2e"})
    with urllib.request.urlopen(req, timeout=300) as r:
        data = r.read()
    if hashlib.sha512(data).hexdigest() != MRPACK_SHA512:
        raise SystemExit("the modpack does not match its sha512")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.filename.startswith("overrides/") and not info.is_dir():
                dst = os.path.join(game, *info.filename[len("overrides/"):].split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(zf.read(info))
    print(f"game folder: {game}")


def install(tag, args, env=None):
    """Run the published install line with `args`; returns its output (also printed)."""
    env = dict(os.environ, **(env or {}))
    base = f"https://github.com/{REPO}/releases/download/{tag}"
    if sys.platform == "win32":
        env["DREHMAL_RU_ARGS"] = subprocess.list2cmdline(args)
        cmd = ["pwsh", "-NoProfile", "-Command", f"irm {base}/install.ps1 | iex; exit $LASTEXITCODE"]
    else:
        quoted = " ".join("'" + a.replace("'", "'\\''") + "'" for a in args)
        cmd = ["sh", "-c", f"curl -LsSf {base}/install.sh | sh -s -- {quoted}"]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(p.stdout + p.stderr)
    if p.returncode:
        raise SystemExit(f"install line failed ({p.returncode})")
    return p.stdout + p.stderr


def bumped_l10n(dest, game):
    """A copy of l10n/ whose every Russian text has one more letter, its renderings in the ledger
    (books are paginated with the game's font: the map's pack in the game folder, the client jar the
    installer put in its cache)."""
    from drl import apply as A
    from drl import inputs as IN
    from drl import paths
    from drl import tm as T
    pk = IN.load()["resourcepack"]
    pack = os.path.join(game, "resourcepacks", pk["name"])
    if not IN.matches(pack, pk["size"], pk["sha256"]):
        raise SystemExit(f"{pack}: not the map's resource pack")
    paths.configure(PACK_ZIP=pack)
    shutil.copytree(os.path.join(ROOT, "l10n"), dest)

    from drl.rewrite import has_letters

    def bump(v):  # a text without letters ("№ 2") stays: saves keep such a sign line as it is
        if isinstance(v, list):
            return [bump(x) if x is not None else None for x in v]
        return v + "ъ" if has_letters(v) else v
    for path in glob.glob(os.path.join(dest, "tm", "*.jsonl")) + [os.path.join(dest, "overrides.jsonl")]:
        T.write_jsonl(path, [dict(r, ru=bump(r["ru"])) if r.get("ru") is not None else r for r in T.read_jsonl(path)])
    A.record_ledger(T.load_tm(dest), os.path.join(dest, "ledger.jsonl"))
    return dest


def rerun(game, tag):
    out = install(tag, ["--game-dir", game, "--save", SAVE, "--verify", "--yes"])
    for same in ("Изменено файлов сохранения: 0; датапаков: 0.", "Ресурспак перевода: без изменений; "
                 "options.txt: без изменений."):
        if same not in out:
            raise SystemExit(f"the second run changed something: {same!r} not in its output")
    tmp = tempfile.mkdtemp()
    mod = bumped_l10n(os.path.join(tmp, "l10n-modified"), game)
    out = install(tag, ["--game-dir", game, "--save", SAVE, "--yes"], {"DRL_L10N": mod})
    if "Изменено файлов сохранения: 0;" in out:
        raise SystemExit("the modified translation changed nothing")
    back = os.path.join(tmp, "l10n-original")
    shutil.copytree(os.path.join(ROOT, "l10n"), back)
    shutil.copy2(os.path.join(mod, "ledger.jsonl"), os.path.join(back, "ledger.jsonl"))
    install(tag, ["--game-dir", game, "--save", SAVE, "--yes"], {"DRL_L10N": back})
    from drl.cli import main
    save = os.path.join(game, "saves", SAVE)
    if main(["fingerprint", "--save", save, "--overlay", os.path.join(game, "resourcepacks", "Drehmal-RU.zip")]):
        raise SystemExit("after the round trip the save differs from l10n/expected.json")
    print("round trip: equal to l10n/expected.json")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # Cyrillic paths and messages on a Windows console
        stream.reconfigure(encoding="utf-8", errors="replace")
    what = sys.argv[1]
    if what == "modpack":
        modpack(sys.argv[2])
    elif what == "rerun":
        rerun(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)
