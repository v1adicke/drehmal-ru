import io
import os

import pytest

from drl import auto as AU
from drl import holotext as H
from drl import paths

HAVE_PACK = os.path.isfile(paths.PACK_ZIP) and os.path.isfile(paths.CLIENT_JAR) and bool(H.load_panels())


def test_auto_stat_lines():
    assert AU.translate("+5 Armor") == "+5 Броня"
    assert AU.translate("-8 Max Health") == "-8 Максимальное здоровье"
    assert AU.translate("+10% Attack Speed") == "+10% Скорость атаки"
    assert AU.translate("10 Attack Damage") == "Урон при атаке: 10"
    assert AU.translate("+0.01 Movement Speed") == "+0.01 Скорость передвижения"
    assert AU.translate("When on legs:") == "Когда надето на ноги:"
    assert AU.translate("When in Main Hand:") == "Когда в ведущей руке:"
    assert AU.translate("Artifact") == "Артефакт"
    assert AU.translate("+5 Armor of the gods") is None
    assert AU.translate("Armor") is None


def test_markup_runs():
    m = ('<markup><span font="Minecraft"><span foreground="#fe0216"><span size="8192">Title\n\n</span></span></span>'
         '<span foreground="#ffffff">It&apos;s </span><span foreground="#fff000">here</span></markup>')
    assert H.markup_runs(m) == [("Title\n\n", "#fe0216"), ("It's ", "#ffffff"), ("here", "#fff000")]


def test_reconcile_patches_short_edits_and_keeps_colours():
    runs = [("Title\n\n", "#f00"), ("Are the lamps like it, glowing under the ", "#fff"), ("Garden", "#ff0"),
            ("? The tea is gettin cold.", "#fff")]
    wiki = "Are there lamps like it, glowing under the Garden? The tea is getting cold."
    out, status, _notes = H.reconcile(runs, wiki)
    assert status == "patched"
    assert out == [("Title\n\n", "#f00"), ("Are there lamps like it, glowing under the ", "#fff"),
                   ("Garden", "#ff0"), ("? The tea is getting cold.", "#fff")]


def test_reconcile_flags_different_text():
    runs = [("T\n\n", "#f00"), ("Good evening, traveller! Sorry if the road was long.", "#fff")]
    wiki = "Notice to all night-shift gardeners. The fountain will be drained at dawn."
    assert H.reconcile(runs, wiki)[1] == "manual"


def test_trim_drops_trailing_blank_lines():
    assert H.trim([("A\n", "#f00"), ("b\n\n", "#fff"), ("\n\n", "#fff")]) == [("A\n", "#f00"), ("b", "#fff")]


@pytest.mark.skipif(not HAVE_PACK, reason="needs the resource pack and the client jar")
def test_render_panel_sizes():
    from PIL import Image
    e = H.load_panels()["stasis_first"]
    cols = H.colours(e)
    short = H.unit_text([("Сигнал тревоги\n\n", c) if k == 0 else ("Коротко.", c) for k, c in enumerate(cols)])
    png, scale, fits = H.render_panel("stasis_first", e, short)
    assert (scale, fits) == (1, True)
    assert Image.open(io.BytesIO(png)).size == (512, 512)
    long = H.unit_text([("Длинный текст панели, который не помещается. " * 12, c) for c in cols])
    png, scale, fits = H.render_panel("stasis_first", e, long)
    assert scale == 2 and Image.open(io.BytesIO(png)).size == (1024, 1024)
    assert H.check_fit("stasis_first", short) is None
    assert H.check_fit("stasis_first", long) in ("small", "overflow")
