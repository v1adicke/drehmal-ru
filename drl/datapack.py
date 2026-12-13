"""Datapacks: functions, advancements, loot tables, item modifiers, predicates, structures.

Packs are read straight from the original zips; a build writes new zips with
the same entry names, order, timestamps and compression.
"""
from __future__ import annotations

import gzip
import io
import zipfile

from . import jsonspan as J
from . import nbt as N
from . import snbt as S
from .region import write_atomic
from .rewrite import Changes, component_edits, ctxw, rewrite_command, rewrite_snbt_text, unit_of, walk

PACKS = ("hi_drehmal", "bern", "emis", "mael")


def function_edits(text, where, eng):
    """Rewrite every command line of a .mcfunction file; returns the new text."""
    lines = text.split("\n")
    changed = False
    for i, line in enumerate(lines):
        st = line.lstrip()
        if not st or st.startswith("#"):
            continue
        new = rewrite_command(line, {"where": f"{where}:{i + 1}"}, eng)
        if new != line:
            lines[i] = new
            changed = True
    return "\n".join(lines) if changed else text


def _fn_name(node):
    f = node.get("function") if isinstance(node, J.JObj) else None
    if isinstance(f, J.JStr):
        return f.value.removeprefix("minecraft:")
    return None


def json_edits(text, where, eng):
    """Edits for advancement / loot table / item modifier / predicate JSON."""
    try:
        root, _len = J.parse_all(text)
    except (J.JSONSpanError, ValueError, IndexError) as e:
        eng.issue("bad_json_file", f"{where}: {e}", {"where": where})
        return []
    edits = []
    ctx = {"where": where}

    def visit(node, key=None):
        if isinstance(node, J.JObj):
            fn = _fn_name(node)
            if fn == "set_name" and "name" in node:
                edits.extend(component_edits(node["name"], "name", ctx, eng))
            elif fn == "set_lore" and isinstance(node.get("lore"), J.JArr):
                lines = list(node["lore"])
                units = [unit_of(x, eng) for x in lines]
                for i, x in enumerate(lines):
                    edits.extend(component_edits(x, "lore", ctxw(ctx, lore=units, line=i), eng))
            elif fn == "set_nbt" and isinstance(node.get("tag"), J.JStr):
                _snbt_str(node["tag"], ("tag",))
            for k, v in node.items():
                if fn == "set_name" and k == "name":
                    continue
                if fn == "set_lore" and k == "lore":
                    continue
                if fn == "set_nbt" and k == "tag":
                    continue
                if k == "display" and isinstance(v, J.JObj):
                    for dk, role in (("title", "adv_title"), ("description", "adv_desc")):
                        if dk in v:
                            edits.extend(component_edits(v[dk], role, ctx, eng))
                    icon = v.get("icon")
                    if isinstance(icon, J.JObj) and isinstance(icon.get("nbt"), J.JStr):
                        _snbt_str(icon["nbt"], ("tag",))
                    continue
                if k == "nbt" and isinstance(v, J.JStr):
                    _snbt_str(v, ())
                    continue
                visit(v, k)
        elif isinstance(node, J.JArr):
            for x in node:
                visit(x, key)

    def _snbt_str(js, path):
        new = rewrite_snbt_text(js.value, path, ctxw(ctx, via="json_nbt"), eng)
        if new != js.value or eng.force:
            edits.append((js.start, js.end, J.quote(new, js.raw)))

    visit(root)
    return edits


def structure_edits(raw_gz, where, eng):
    raw = gzip.decompress(raw_gz)
    doc = N.parse(raw)
    ch = Changes()
    walk(doc.root, (), {"where": where}, eng, ch)
    if not ch.items:
        return None
    edits = []
    for n, val in ch.items:
        if isinstance(val, str):
            edits.append((n.start, n.end, N.encode_string_payload(val)))
        else:
            edits.append((n.start, n.end, N.encode_string_list(val)))
    new = N.patch(raw, edits)
    masked = {id(n) for n, _v in ch.items}
    if not N.masked_equal(doc.root, N.parse(new).root, masked):
        raise ValueError(f"masked diff failed in {where}")
    return N.gzip_bytes(new)


TEXT_DIRS = ("/advancements/", "/loot_tables/", "/item_modifiers/", "/predicates/")


def process_entry(pack, name, data: bytes, eng):
    """Return new bytes for one zip entry, or None when unchanged."""
    where = f"dp:{pack}/{name}"
    if name.endswith(".mcfunction"):
        text = data.decode("utf-8")
        new = function_edits(text, where, eng)
        return new.encode("utf-8") if new != text else None
    if name.endswith(".json") and any(d in name for d in TEXT_DIRS):
        text = data.decode("utf-8")
        edits = json_edits(text, where, eng)
        if not edits:
            return None
        new = S.splice(text, edits)
        return new.encode("utf-8") if new != text else None
    if name.endswith(".nbt") and "/structures/" in name:
        return structure_edits(data, where, eng)
    return None


def process_pack(zip_path, pack, eng, out_path=None):
    """Run the engine over one pack zip; write a rebuilt zip when out_path is given.

    The output is written after the input is closed (temp file and rename), so
    out_path may be zip_path itself, on Windows too.
    """
    changed = {}
    buf = None
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        for info in infos:
            if info.is_dir():
                continue
            data = zf.read(info)
            new = process_entry(pack, info.filename, data, eng)
            if new is not None and new != data:
                changed[info.filename] = new
        if out_path is not None:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as out:
                for info in infos:
                    data = changed.get(info.filename)
                    if data is None:
                        data = zf.read(info) if not info.is_dir() else b""
                    ni = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    ni.compress_type = info.compress_type
                    ni.external_attr = info.external_attr
                    ni.create_system = info.create_system
                    out.writestr(ni, data)
    if buf is not None:
        write_atomic(out_path, buf.getvalue())
    return changed
