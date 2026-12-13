"""Where inputs and outputs live: a late-bound registry.

Modules read `paths.X` when they need a location, never at import time, so
`configure()` can point the tool somewhere else (a player's game folder, a test
sandbox). The overrides are exported in the environment variable DRL_PATHS, so
worker processes started with `spawn` (and any child process) see the same
locations; `settings()` returns them for a pool initializer.

Defaults are relative to the repository. Machine-specific locations (the
launcher, its Java, the vanilla ru_ru asset object) come only from the
git-ignored `drl.local.toml` at the repository root; without it they are None.
The 1.20.1 client jar falls back to the tool's cache folder. DRL_DATA, DRL_CACHE and
DRL_L10N override the data, cache and translation folders (tests, a portable install).
"""
from __future__ import annotations

import json
import os
import sys

PKG = os.path.dirname(os.path.abspath(__file__))
APP = "drehmal-ru"
ENV = "DRL_PATHS"
LOCAL_CONFIG = "drl.local.toml"
CLIENT_JAR_NAME = "minecraft-1.20.1-client.jar"

NAMES = ("ROOT", "WORLD", "DATAPACK_DIR", "PACK_ZIP", "WORK", "BUILD", "BACKUPS", "L10N", "DATA", "CACHE",
         "LAUNCHER", "CLIENT_JAR", "VANILLA_RU_OBJECT", "JAVA")

# set by _apply(); listed for readers and linters
ROOT: str = ""
WORLD: str = ""
DATAPACK_DIR: str = ""
PACK_ZIP: str = ""
WORK: str = ""
BUILD: str = ""
BACKUPS: str = ""
L10N: str = ""
DATA: str = ""
CACHE: str = ""
CLIENT_JAR: str = ""
LAUNCHER: str | None = None
VANILLA_RU_OBJECT: str | None = None
JAVA: str | None = None

_over: dict = {}


def p(*parts):
    """A path inside the repository root."""
    return os.path.join(ROOT, *parts)


def user_dirs():
    """(data, cache) folders of the tool for this user, per operating system."""
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        return os.path.join(base, APP), os.path.join(base, APP, "cache")
    if sys.platform == "darwin":
        return (os.path.join(home, "Library", "Application Support", APP),
                os.path.join(home, "Library", "Caches", APP))
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(home, ".cache")
    return os.path.join(data, APP), os.path.join(cache, APP)


def local_config(root):
    """Settings of drl.local.toml (or the file named by DRL_LOCAL_CONFIG); {} when there is none."""
    path = os.environ.get("DRL_LOCAL_CONFIG") or os.path.join(root, LOCAL_CONFIG)
    if not os.path.isfile(path):
        return {}
    import tomllib
    with open(path, "rb") as f:
        return tomllib.load(f)


def _defaults(root):
    data, cache = user_dirs()
    data = os.environ.get("DRL_DATA") or data
    cache = os.environ.get("DRL_CACHE") or cache
    loc = local_config(root)

    def opt(key):
        v = loc.get(key)
        return os.path.expanduser(v) if v else None

    launcher = opt("launcher")
    jar = opt("client_jar")
    if jar is None and launcher:
        cand = os.path.join(launcher, "libraries", "com", "mojang", "minecraft", "1.20.1", CLIENT_JAR_NAME)
        jar = cand if os.path.isfile(cand) else None
    packaged = os.path.join(PKG, "l10n")
    return {
        "ROOT": root,
        "WORLD": os.path.join(root, "extracted", "world"),
        "DATAPACK_DIR": os.path.join(root, "extracted", "world", "datapacks"),
        "PACK_ZIP": os.path.join(root, "downloads", "resourcepack", "Drehmal Resource Pack v2.2.2f.zip"),
        "WORK": os.path.join(root, "work"),
        "BUILD": os.path.join(root, "build"),
        "BACKUPS": os.path.join(root, "backups"),
        "L10N": os.environ.get("DRL_L10N") or (packaged if os.path.isdir(packaged) else os.path.join(root, "l10n")),
        "DATA": data,
        "CACHE": cache,
        "LAUNCHER": launcher,
        "CLIENT_JAR": jar or os.path.join(cache, CLIENT_JAR_NAME),
        "VANILLA_RU_OBJECT": opt("vanilla_ru"),
        "JAVA": opt("java"),
    }


def _apply():
    vals = _defaults(_over.get("ROOT") or os.path.dirname(PKG))
    vals.update(_over)
    globals().update(vals)


def configure(**kw):
    """Rebind locations (keyword = a name of NAMES); None drops an override. Exported to children."""
    for k, v in kw.items():
        if k not in NAMES:
            raise KeyError(f"unknown location {k}")
        if v is None:
            _over.pop(k, None)
        else:
            _over[k] = os.fspath(v)
    if _over:
        os.environ[ENV] = json.dumps(_over)
    else:
        os.environ.pop(ENV, None)
    _apply()


def settings():
    """The overrides in force, for a worker initializer: `configure(**settings())`."""
    return dict(_over)


def reset():
    configure(**{k: None for k in list(_over)})


def require(name, what):
    """The location `name`, or a SystemExit saying how to set it."""
    v = globals()[name]
    if not v:
        raise SystemExit(f"{what}: not configured; set it in {LOCAL_CONFIG} at the repository root "
                         f"(see docs/maintaining.md)")
    return v


_over.update(json.loads(os.environ.get(ENV) or "{}"))
_apply()
