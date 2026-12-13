import os
import struct

import pytest

from drl import engine as E
from drl import jsonspan as J
from drl import nbt as N
from drl import region as R
from drl import rewrite as RW
from drl import snbt as S
from drl.paths import WORLD


def _nbt(root_payload: bytes) -> bytes:
    return bytes([N.COMPOUND]) + struct.pack(">H", 0) + root_payload


def _str_tag(name, value):
    return bytes([N.STRING]) + N.encode_string_payload(name) + N.encode_string_payload(value)


def test_mutf8_roundtrip():
    for s in ["", "abc", "Привет", "\x00null", "emoji \U0001F600", "§eT"]:
        assert N.mutf8_decode(N.mutf8_encode(s)) == s
    assert N.mutf8_encode("\x00") == b"\xc0\x80"
    assert len(N.mutf8_encode("\U0001F600")) == 6


def test_nbt_patch_changes_only_the_string():
    buf = _nbt(_str_tag("CustomName", '{"text":"Bob"}') + bytes([N.INT]) + N.encode_string_payload("x")
               + struct.pack(">i", 7) + b"\x00")
    doc = N.parse(buf)
    node = doc.root["CustomName"]
    new = N.patch(buf, [(node.start, node.end, N.encode_string_payload('{"text":"Боб"}'))])
    doc2 = N.parse(new)
    assert doc2.root["CustomName"].value == '{"text":"Боб"}'
    assert doc2.root["x"].value == 7
    assert N.masked_equal(doc.root, doc2.root, {id(node)})
    assert not N.masked_equal(doc.root, doc2.root, set())


def test_snbt_spans_and_quoting():
    text = "{display:{Name:'{\"text\":\"Don\\'t\"}',Lore:['{\"text\":\"a\"}']},Dialog:[T,h,\" \"]}"
    node = S.parse_all(text)
    name = node["display"]["Name"]
    assert name.value == '{"text":"Don\'t"}' and name.quote == "'"
    assert text[name.start:name.end] == "'{\"text\":\"Don\\'t\"}'"
    assert S.quote("Т") == '"Т"'
    assert S.quote("T") == "T"
    assert S.quote("it's", "'") == "'it\\'s'"


def test_json_leaf_substitution_keeps_wrapper():
    text = '{"color":"gold","text":"Runic Catalyst","italic":false}'
    eng = type("X", (E.Engine,), {"component": lambda self, u, r, c: "Рунный катализатор"})()
    out = RW.rewrite_component_text(text, "name", {}, eng)
    assert out == '{"color":"gold","text":"Рунный катализатор","italic":false}'


def test_markers_and_fixed_leaves():
    text = '["",{"text":"[","color":"black"},{"text":"Tethlaen","color":"gray"},{"text":"] "},"my mind"]'
    node, _ = J.parse_all(text)
    assert RW.unit_of(node, E.Engine()) == "Tethlaen‹1›my mind"
    eng = type("X", (E.Engine,), {"component": lambda self, u, r, c: "Тетлаэн‹1›мой разум"})()
    out = RW.rewrite_component_text(text, "chat", {}, eng)
    assert '"Тетлаэн"' in out and '"мой разум"' in out and '"["' in out


def test_escape_style_preserved():
    assert J.quote("ａｖ", '"\\uff41\\uff56"') == '"\\uff41\\uff56"'
    assert J.quote("Привет", '"x"') == '"Привет"'


def test_command_scanner():
    eng = E.Pseudo(allow=[], names={"Runic Blacksmith": "Рунный кузнец"})
    cmd = ('execute as @e[name="Runic Blacksmith",nbt={CustomName:\'{"text":"X"}\'}] run '
           'tellraw @a {"text":"Hello","hoverEvent":{"action":"show_text","contents":"Hover"}}')
    out = RW.rewrite_command(cmd, {}, eng)
    assert 'name="Рунный кузнец"' in out
    assert '"Хелло"' in out and '"Ховер"' in out and "'{\"text\":\"Ж\"}'" in out
    out2 = RW.rewrite_command("say Hello world", {}, eng)
    assert out2 == "say Хелло ворлд"
    out3 = RW.rewrite_command("data merge storage drehmal:core {Dialog:[H,i]}", {}, eng)
    assert out3 == 'data merge storage drehmal:core {Dialog:["Х","и"]}'


def test_identity_engine_is_byte_exact():
    eng = E.Identity()
    cmd = ("give @s diamond_sword{display:{Name:'{\"text\":\"The Glass Fang\",\"italic\":\"false\"}',"
           "Lore:['{\"text\":\"When the Glass Kingdom\"}']}} 1")
    assert RW.rewrite_command(cmd, {}, eng) == cmd


@pytest.mark.skipif(not os.path.isdir(WORLD), reason="needs the extracted map")
def test_region_rewrite_roundtrip_real_chunks():
    # an old-format (DataVersion 2730) chunk and a current one, rewritten with identity text
    seen = set()
    for f in sorted(os.listdir(os.path.join(WORLD, "region")))[:200]:
        reg = R.Region(os.path.join(WORLD, "region", f))
        repl = {}
        for i, off, _c in reg.entries():
            ct, raw = reg.chunk(i, off)
            if b"messages" in raw or b"Text1" in raw:
                doc = N.parse(raw)
                dv = doc.root.get("DataVersion")
                seen.add(dv.value if dv else None)
                repl[i] = raw
        if repl:
            data = R.rewrite(reg, repl)
            reg2 = R.Region.__new__(R.Region)
            reg2.path, reg2.data = reg.path, data
            for i in repl:
                off = dict((j, o) for j, o, _ in reg2.entries())[i]
                assert reg2.chunk(i, off)[1] == repl[i]
        if len(seen) >= 2:
            break
    assert seen


def test_texture_rules_keep_semantics():
    from drl import respack as RP
    mapping = {"Runic Catalyst": "Рунный катализатор", "Dire Bear": "Лютый медведь", "Bob": "Боб",
               "Old Bob": "Старый Боб", "Tal'hal": "Тал'хал"}
    names = sorted(mapping)
    v, _ = RP.rewrite_rule("cit", "ipattern:*Runic Catalyst*", mapping, names)
    assert v.startswith("regex:(?iu)") and '"' not in v and "\\" not in v.replace("\\u", "")
    rx = RP.rule_matcher("cit", v)
    assert rx.fullmatch("Рунный катализатор") and rx.fullmatch("§6Рунный катализатор") and rx.fullmatch("runic catalyst")
    v, _ = RP.rewrite_rule("etf", "iregex:(Dire Bear|.*hal)", mapping, names)
    assert v.startswith("regex:(?iu)")
    assert RP.etf_value(v) == v  # ETF keeps a regex: value whole
    rx = RP.rule_matcher("etf", v)
    assert rx.fullmatch("Лютый медведь") and rx.fullmatch("Тал'хал") and rx.fullmatch("dire bear")
    assert not rx.fullmatch("Боб")
    # a plain ETF value matches any of its words or the whole value
    v, _ = RP.rewrite_rule("etf", "Old Bob", mapping, names)
    rx = RP.rule_matcher("etf", v)
    assert rx.fullmatch("Боб") and rx.fullmatch("Старый Боб") and rx.fullmatch("Old") and not rx.fullmatch("old")


def test_quoted_cit_rule():
    from drl import respack as RP
    mapping = {"Avsohm'Kohl": "Авсом'Коль", "admin_contact": "admin_contact"}
    v, _ = RP.rewrite_rule("cit", "ipattern:*\"Avsohm'Kohl\"*", mapping, sorted(mapping))
    rx = RP.rule_matcher("cit", v)
    assert rx.fullmatch("Авсом'Коль") and rx.fullmatch("Avsohm'Kohl") and not rx.fullmatch("admin_contact")
