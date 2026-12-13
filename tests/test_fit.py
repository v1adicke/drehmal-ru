import os

import pytest

from drl import fit as F
from drl.paths import CLIENT_JAR

pytestmark = pytest.mark.skipif(not os.path.exists(CLIENT_JAR), reason="needs the 1.20.1 client jar")


def test_widths():
    assert F.char_width("i") == 2 and F.char_width("l") == 3 and F.char_width(" ") == 4
    assert F.char_width("A") == 6 and F.char_width("Ж") == 8
    assert F.width("§lAB") == 14  # bold adds 1 per glyph
    assert F.width("§l§eAB") == 12  # a colour code resets bold


def test_split_lines_like_minecraft():
    assert F.split_lines("a\n\nb", 114) == ["a", "", "b"]
    lines = F.split_lines("The quick brown fox jumps over the lazy dog and keeps running far away", 114)
    assert lines == ["The quick brown fox", "jumps over the lazy", "dog and keeps", "running far away"]
    assert all(F.width(x) <= 114 for x in lines)
    long_word = "x" * 60
    assert all(F.width(x) <= 114 for x in F.split_lines(long_word, 114))


def test_paginate_keeps_page_starts_and_limits():
    page = " ".join(["слово"] * 200)
    pages = F.paginate([page, "вторая"])
    assert len(pages) > 2 and pages[-1] == "вторая"
    assert all(len(F.split_lines(p, 114)) <= 14 for p in pages)


def test_paginate_repeats_codes_and_keeps_text():
    page = "§6§l" + " ".join(["слово"] * 200)
    pages = F.paginate([page])
    assert len(pages) > 1 and all(p.startswith("§6§l") for p in pages)
    words = [w for p in pages for w in p[4:].split()]
    assert words == page[4:].split()
    # a colour code resets bold, so nothing but the colour is carried over
    assert F.paginate(["§l§6" + " ".join(["слово"] * 200)])[1].startswith("§6с")
