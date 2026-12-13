"""The ledger is append-only: every row of the previous release tag is still there, unchanged, in order.

A save translated by an older release is recognised through these rows; losing or changing one
would leave such saves stuck on old text.
"""
import json
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER = "l10n/ledger.jsonl"


def _git(*args):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    except OSError:
        return None


def previous_tag():
    """The latest release tag before HEAD (HEAD's own tag excluded), or None."""
    r = _git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", "HEAD^")
    return r.stdout.strip() if r is not None and r.returncode == 0 else None


def rows(text):
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_ledger_keeps_the_previous_release():
    tag = previous_tag()
    if not tag:
        pytest.skip("no earlier release tag")
    old = _git("show", f"{tag}:{LEDGER}")
    if old.returncode:
        pytest.skip(f"{tag} has no {LEDGER}")
    with open(os.path.join(ROOT, LEDGER), encoding="utf-8") as f:
        cur = rows(f.read())
    before = rows(old.stdout)
    assert cur[:len(before)] == before, f"{LEDGER} lost or changed rows of {tag}"
