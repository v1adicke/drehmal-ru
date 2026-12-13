"""Guards added after the code review: apply targets, the save lock, written books, manual fixes."""
import os
import subprocess
import sys

import pytest

from drl import apply as A
from drl.cli import fix_problems
from drl.engine import unit_key
from drl.paths import ROOT, WORK


class _AnyGlyph(dict):
    """A font with every character, 6 px wide: the structure checks do not depend on the real font
    (the client jar and the map's pack are not in a clean checkout)."""

    def __contains__(self, c):
        return True

    def get(self, c, default=None):
        return 6


@pytest.fixture
def any_font(monkeypatch):
    from drl import fit as F
    monkeypatch.setattr(F, "advances", lambda: _AnyGlyph())


def _can_symlink(tmp):
    try:
        os.symlink(tmp, os.path.join(tmp, "probe-link"))
    except (OSError, NotImplementedError):
        return False
    return True


def test_apply_refuses_pristine_and_non_worlds(tmp_path):
    with pytest.raises(ValueError, match="pristine"):
        A.guard_target(os.path.join(ROOT, "extracted", "world"))
    if _can_symlink(str(tmp_path)):
        link = tmp_path / "link"
        link.symlink_to(os.path.join(ROOT, "extracted"))
        with pytest.raises(ValueError, match="pristine"):
            A.guard_target(str(link / "world"))
    with pytest.raises(ValueError, match="level.dat"):
        A.guard_target(str(tmp_path))
    (tmp_path / "level.dat").write_bytes(b"")
    A.guard_target(str(tmp_path))


def test_save_lock_is_held_for_the_whole_update(tmp_path):
    probe = "import sys;from drl import lock;print('held' if lock.is_held(sys.argv[1]) else 'free')"
    with A.SaveLock(str(tmp_path)):
        out = subprocess.run([sys.executable, "-c", probe, str(tmp_path / "session.lock")],
                             capture_output=True, text=True, encoding="utf-8").stdout.strip()
        assert out == "held"
    out = subprocess.run([sys.executable, "-c", probe, str(tmp_path / "session.lock")],
                         capture_output=True, text=True, encoding="utf-8").stdout.strip()
    assert out == "free"


def test_written_book_fields_only_match_book_units():
    src = "Zenith"  # an item name, never a written-book page
    i = unit_key("c", src)
    tm = {i: {"id": i, "kind": "c", "src": src, "ru": "Зенит"}}
    eng = A.ApplyEngine(set(), A.Index(tm, {}, []))
    assert eng._resolve("c", src, "name", {}) == i
    assert eng._resolve("c", src, "wbook_page", {}) is None
    assert eng._resolve("c", src, "book_title", {}) is None


def test_fix_checks_structure(any_font):
    book = {"kind": "book", "src": ["We are almost there!"]}
    assert fix_problems(book, "Мы почти у цели!")  # a plain string for a book
    assert not fix_problems(book, ["Мы почти у цели!"])
    sign = {"kind": "sign", "src": ["", "corner #2", None, ""]}
    assert fix_problems(sign, ["", "угол № 2", "x", ""])  # a locked line filled in
    assert not fix_problems(sign, ["", "угол № 2", None, ""])
    c = {"kind": "c", "src": "Zenith ‹1›%s"}
    assert fix_problems(c, "Зенит %s")  # marker lost
    assert not fix_problems(c, "Зенит ‹1›%s")


def test_equal_renderings_split_by_placement():
    # two signs shipped the same Russian; only the first was corrected later
    a, b = "sign:3983574d6888cb", "sign:881f530cfe94bc"
    old = ["", "НЕ", "ВХОДИТЬ!", ""]
    tm = {a: {"id": a, "kind": "sign", "ru": ["", "НЕ", "ВХОДИ!", ""]},
          b: {"id": b, "kind": "sign", "ru": old}}
    ledger = [{"id": a, "kind": "sign", "shipped": old}]
    eng = A.ApplyEngine(set(), A.Index(tm, {}, ledger))
    assert eng._resolve("sign", old, "sign", {"where": "overworld:-2858,60,5169:minecraft:sign"}) == a
    assert eng._resolve("sign", old, "sign", {"where": "overworld:0,0,0:minecraft:sign"}) is None


def test_nested_symlink_into_pristine_is_refused(tmp_path):
    if not _can_symlink(str(tmp_path)):
        pytest.skip("symlinks are not available here")
    (tmp_path / "level.dat").write_bytes(b"")
    (tmp_path / "region").symlink_to(os.path.join(ROOT, "extracted", "world", "region"))
    A.guard_target(str(tmp_path))
    with pytest.raises(ValueError, match="pristine"):
        A.guard_target(str(tmp_path), ["region/r.0.0.mca"])


def test_dry_run_lock_creates_nothing(tmp_path):
    with A.SaveLock(str(tmp_path), create=False):
        pass
    assert not (tmp_path / "session.lock").exists()


def test_storage_names_move_only_defaults_and_containers_do_not_decide():
    apple, unt = unit_key("c", "Apple"), unit_key("c", "Untitled")
    tm = {apple: {"id": apple, "kind": "c", "src": "Apple", "ru": "Яблоко"},
          unt: {"id": unt, "kind": "c", "src": "Untitled", "ru": "Без названия"}}
    eng = A.ApplyEngine(set(), A.Index(tm, {}, []))
    assert eng._resolve("c", "Apple", "name", {"storage_default": "Untitled"}) is None
    assert eng._resolve("c", "Untitled", "name", {"storage_default": "Untitled"}) == unt
    assert eng._resolve("c", "Untitled", "name", {"storage_default": "Unnamed"}) is None
    assert not A._fixed({"where": "overworld:-1752,143,-1647:minecraft:chest"})
    assert A._fixed({"where": "overworld:-2858,60,5169:minecraft:sign"})


@pytest.mark.skipif(not os.path.exists(os.path.join(WORK, "units.jsonl")), reason="needs work/units.jsonl")
def test_player_book_with_one_unknown_page_is_left_alone():
    from drl import rewrite as R
    roles = A.load_units_index()[0]
    import json

    from drl import tm as T
    tm = T.with_src(T.load_tm())
    page_id = next(i for i, r in roles.items() if "wbook_page" in r and "‹" not in str(tm.get(i, {}).get("src", "‹")))
    known_page = json.dumps({"text": tm[page_id]["src"]}) if isinstance(tm[page_id]["src"], str) else None
    if known_page is None:
        pytest.skip("first page unit is not a plain string")
    eng = A.ApplyEngine(set(), A.Index(tm, {}, []))
    from drl import snbt as S
    def changes(pages):
        text = '{title:"",author:"",pages:[' + ",".join(S.quote(p) for p in pages) + "]}"
        tag, _end = S.parse(text, 0)
        ch = R.Changes()
        R.walk(tag, ("tag",), {"item": "minecraft:written_book", "where": "test"}, eng, ch)
        return ch.items
    assert changes([known_page])  # the map's page alone moves
    assert changes([known_page, json.dumps({"text": "my private notes"})]) == []


def test_fix_refuses_a_signed_page_past_its_last_line(any_font):
    page = {"kind": "c", "src": "One line"}
    assert fix_problems(page, "\n".join(["строка"] * 18), ("wbook_page",))
    assert not fix_problems(page, "\n".join(["строка"] * 14), ("wbook_page",))
    assert fix_problems(page, "раз\nдва", ("name",))  # a name may not gain a line break
