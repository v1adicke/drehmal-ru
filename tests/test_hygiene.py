"""What goes into the public repository: no machine paths, personal addresses, internal documents,
map files or English source text.

Checks the files git would commit: tracked and untracked ones that .gitignore does not exclude
(so it also guards the first commit), and what the index holds for each, staged content included.
"""
import json
import os
import re
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ME = os.path.relpath(os.path.abspath(__file__), ROOT).replace(os.sep, "/")

ABS_PATH = re.compile(r"""(?:^|[\s"'`(=])/(?:home|data|Users)/|[A-Za-z]:\\Users\\""", re.M)
EMAIL = re.compile(r"[\w.+-]+@(?:[\w-]+\.)+[A-Za-z]{2,}\b")  # a domain ends in letters: action@v10.4.2 is no address
EMAIL_OK = re.compile(r"(@users\.noreply\.github\.com|@example\.(?:com|org))$")
INTERNAL = re.compile(r"docs/(?:internal|plans/|plan\.md|brief\.md|playtest\.md|open_issues\.md|sources\.md)"
                      r"|release-(?:plan|brief)|\brecon/|side-session-notes")
BINARY_EXT = (".zip", ".jar", ".mrpack", ".mca", ".mcc", ".dat", ".dat_old", ".nbt", ".png", ".xcf", ".ogg", ".whl")
MAX_BYTES = 5 * 1024 * 1024
TEXT_EXT = (".py", ".md", ".json", ".jsonl", ".toml", ".txt", ".yml", ".yaml", ".ps1", ".sh", ".cmd", ".cfg",
            ".gitignore", ".gitattributes", ".lock", ".sha256")


def _git(*args, data=None):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True, input=data).stdout


def public_files():
    try:
        out = _git("ls-files", "--cached", "--others", "--exclude-standard", "-z")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout", allow_module_level=True)
    return sorted({f for f in out.decode("utf-8").split("\0") if f and os.path.isfile(os.path.join(ROOT, f))})


def staged():
    """path -> content of what the index holds (what the next commit takes, even when the working
    copy has changed since or is gone)."""
    blobs = {}
    for entry in _git("ls-files", "-s", "-z").decode("utf-8").split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            blobs[path] = meta.split()[1]
    if not blobs:
        return {}
    out = _git("cat-file", "--batch", data="".join(f"{b}\n" for b in blobs.values()).encode())
    contents, pos = [], 0
    for _ in blobs:
        nl = out.index(b"\n", pos)
        size = int(out[pos:nl].split()[2])
        contents.append(out[nl + 1:nl + 1 + size])
        pos = nl + 1 + size + 1
    return dict(zip(blobs, contents))


FILES = public_files()
STAGED = staged()


def versions():
    """(path, label, bytes) of every public file: the working copy, and the staged copy when it differs."""
    out = []
    for f in FILES:
        with open(os.path.join(ROOT, f), "rb") as fh:
            out.append((f, f, fh.read()))
    have = {f: d for f, _l, d in out}
    for f, d in STAGED.items():
        if have.get(f) != d:
            out.append((f, f"{f} (staged)", d))
    return out


VERSIONS = versions()


def test_no_map_files_or_large_files():
    bad = sorted({label for f, label, _d in VERSIONS if f.lower().endswith(BINARY_EXT)})
    assert bad == []
    big = [label for _f, label, d in VERSIONS if len(d) > MAX_BYTES]
    assert big == []


def test_no_local_paths_addresses_or_internal_documents():
    problems = []
    for f, label, data in VERSIONS:
        if f == ME or not (f.endswith(TEXT_EXT) or "." not in os.path.basename(f)):
            continue
        text = data.decode("utf-8", errors="replace")
        if ABS_PATH.search(text):
            problems.append(f"{label}: absolute local path")
        for m in EMAIL.finditer(text):
            if not EMAIL_OK.search(m.group(0)):
                problems.append(f"{label}: e-mail address {m.group(0)}")
        if f != ".gitignore":
            for m in INTERNAL.finditer(text):
                problems.append(f"{label}: mentions {m.group(0)}")
    assert problems == []


def test_no_english_source_in_translation_rows():
    from drl.engine import unit_key  # a unit's id is the key of its English: a row whose text has that key repeats it
    rows = [(f, label, d) for f, label, d in VERSIONS
            if f.startswith("l10n/") and f.endswith(".jsonl") and not f.startswith("l10n/index/")]
    assert rows, "no translation files found"
    for f, label, data in rows:
        for n, line in enumerate(data.decode("utf-8").splitlines(), 1):
            if line.strip():
                row = json.loads(line)
                assert "src" not in row, f"{label}:{n} carries English source text"
                text = row.get("ru", row.get("shipped"))
                if text is not None and "kind" in row:
                    assert unit_key(row["kind"], text) != row["id"], f"{label}:{n} renders the unit's own English"
                if f == "l10n/keep.jsonl":
                    assert set(row) == {"id", "kind"}, f"{label}:{n}: a kept unit is listed by id only"
    names = {f for f, _l, _d in VERSIONS}
    for f in ("l10n/holotext_src.json", "l10n/glossary_vanilla.json"):
        assert f not in names


def test_the_address_pattern():
    assert EMAIL.search("write to player.one@mail.ru today")
    assert not EMAIL.search("uses: astral-sh/setup-uv@v10.4.2")
