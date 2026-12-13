"""Holotext panels: text from the .xcf sources, checked against the shipped PNG, re-drawn in Russian.

Every panel is a 512x512 texture (assets/minecraft/textures/holotext/<name>.png)
made in GIMP from a translucent base layer and one text layer (Pango markup,
font "Minecraft" at 10 px = the game's bitmap font at 1:1, spaces 2 px,
12 px per line). The XCF text is sometimes older than the PNG, so a panel's
English is trusted only when drawing it reproduces the PNG's text pixels;
other panels are listed for a manual transcription (l10n/holotext_src.json).

Russian is drawn the same way over the base. Text that does not fit the
panel is drawn at half size: the texture doubles to 1024x1024 (the model's
UVs are relative, so the panel stays the same) and the glyphs keep their
pixel size.
"""
from __future__ import annotations

import html
import io
import json
import os
import re

from PIL import Image, ImageChops

from . import bitmapfont as BF
from . import paths
from . import respack as RP
from .engine import unit_key
from .rewrite import MARK_RE, join_segments, split_segments
from .xcf import XCF

SPACE = 2  # advance of ' ' in the TTF used for the panels
PITCH = 12  # px per line at font-size 10
TEXTURES = "assets/minecraft/textures/holotext/"
def src_file():
    """l10n/holotext_src.json: the English runs of each panel (local only, not published)."""
    return os.path.join(paths.L10N, "holotext_src.json")


def panels():
    """name -> (xcf path, png path) for every holotext panel with a source."""
    names = RP.pack_names()
    pngs = {n[len(TEXTURES):-4]: n for n in names if n.startswith(TEXTURES) and n.endswith(".png")}
    out = {}
    for n in names:
        if n.endswith(".xcf") and "/holotext/" in n:
            name = os.path.basename(n)[:-4]
            if name in pngs:
                out[name] = (n, pngs[name])
    return dict(sorted(out.items()))


SPAN = re.compile(r'<span ([^>]*)>|</span>|([^<]+)', re.S)


def markup_runs(markup, default="#ffffff"):
    """[(text, '#rrggbb')] from GIMP's Pango markup (nested spans; colour = innermost foreground)."""
    runs = []
    stack = []
    for m in SPAN.finditer(markup.replace("<markup>", "").replace("</markup>", "")):
        if m.group(1) is not None:
            fg = re.search(r'foreground="(#[0-9a-fA-F]{6})"', m.group(1))
            stack.append(fg.group(1).lower() if fg else None)
        elif m.group(2) is not None:
            text = html.unescape(m.group(2))
            col = next((c for c in reversed(stack) if c), default)
            if runs and runs[-1][1] == col:
                runs[-1] = (runs[-1][0] + text, col)
            else:
                runs.append((text, col))
        elif stack:
            stack.pop()
    return runs


def _rgb(col):
    return tuple(int(col[i:i + 2], 16) for i in (1, 3, 5)) + (255,)


BLOCK = "\u2588"  # █, not in the vanilla bitmap font: drawn as a solid cell


def _with_panel_space(fn):
    def wrapped(*a, **k):
        g = BF.glyphs()
        saved = g.get(" ")
        g[" "] = BF.Glyph(None, SPACE, 0, 0)
        if BLOCK not in g:
            g[BLOCK] = BF.Glyph(Image.new("L", (6, 8), 255), 7, 7, 8)
        try:
            return fn(*a, **k)
        finally:
            if saved is not None:
                g[" "] = saved
    return wrapped


@_with_panel_space
def layout(runs, width):
    """Lines of (text, colour) for a box `width` px wide, the panel's spacing."""
    return BF.wrap(runs, width)


@_with_panel_space
def render_text(size, runs, box, scale=1, top=0, justify="left"):
    """Text layer image (RGBA, transparent) of `size` with runs laid out in box=(x, y, w, h).

    Returns (image, line count). At scale 2 the box is twice as large in pixels,
    so the same glyphs come out half as big on the panel.
    """
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    x0, y0, w, _h = box
    lines = layout(runs, w * scale)
    for k, line in enumerate(lines):
        x = x0 * scale
        if justify == "center":
            lw = sum(BF.text_width(t) for t, _c in line) - sum(SPACE for t, _c in line[-1:] if t.endswith(" "))
            x += max(0, (w * scale - lw) // 2)
        for text, col in line:
            x = BF.draw(img, x, y0 * scale + top + k * PITCH, text, _rgb(col))
    return img, len(lines)


def trim(runs):
    """Runs without the trailing blank lines (they only push the line count up)."""
    runs = list(runs)
    while runs and not runs[-1][0].strip():
        runs.pop()
    if runs:
        runs[-1] = (runs[-1][0].rstrip(), runs[-1][1])
    return runs


FACE = 192  # the panel's front face: the top-left 192x192 of the texture


def text_top(png, base):
    """First row with text ink in the shipped panel (to put the Russian at the same height)."""
    diff = ImageChops.difference(png.convert("RGB"), base.convert("RGB")).convert("L")
    diff = diff.crop((0, 0, FACE, FACE)).point(lambda v: 255 if v > 40 else 0)
    box = diff.getbbox()
    return box[1] if box else 0


class Panel:
    def __init__(self, name, xcf_path, png_path):
        self.name = name
        self.x = XCF(RP.read_pack(xcf_path))
        self.png = Image.open(io.BytesIO(RP.read_pack(png_path))).convert("RGBA")
        self.text_layer = next(lay for lay in self.x.layers if lay.text)
        t = self.text_layer.text
        self.font = t.get("font")
        self.justify = t.get("justify", "left")
        self.runs = markup_runs(t["markup"]) if "markup" in t else [(t.get("text", ""), "#ffffff")]
        self.box = (self.text_layer.x, self.text_layer.y, self.text_layer.width, self.text_layer.height)
        self.drawn = not self.text_layer.visible  # text rasterised into a layer by hand
        if self.drawn:
            self.base = self._erase_text(self.png)
        else:
            self.base = self.x.composite(skip=lambda lay: lay.text is not None)

    @staticmethod
    def _erase_text(png):
        """The PNG with its bright or coloured (text) pixels painted in the background colour."""
        from collections import Counter
        px = png.load()
        bg = Counter(px[x, y] for x in range(FACE) for y in range(FACE) if px[x, y][3]).most_common(1)[0][0]
        out = png.copy()
        po = out.load()
        hsv = png.convert("RGB").convert("HSV").load()
        lum = png.convert("L").load()
        for y in range(png.height):
            for x in range(png.width):
                p = px[x, y]
                if p[3] and (lum[x, y] > 45 or hsv[x, y][1] > 60):
                    # a text pixel: take the background from above (keeps its alpha gradient)
                    po[x, y] = po[x, y - 1] if y and po[x, y - 1][3] else bg
        return out

    def ink(self, img):
        """Mask of pixels where img differs from the base (the text)."""
        diff = ImageChops.difference(img.convert("RGB"), self.base.convert("RGB")).convert("L")
        return diff.point(lambda v: 255 if v > 40 else 0)

    def blotches(self):
        """Mask of the hand-drawn corruption: the holes punched through the panel (and their edges)."""
        return self.png.getchannel("A").point(lambda v: 255 if v < 180 else 0)

    def fits(self, runs):
        """(lines at full size, lines that fit at full size, lines that fit at half size)."""
        runs = trim(runs)
        x0, y0, w, _h = self.box
        top = text_top(self.png, self.base) - y0
        room = (FACE - y0 - top) // PITCH
        return len(layout(runs, w)), room, (2 * FACE - 2 * y0 - top) // PITCH

    def render(self, runs):
        """(PNG bytes, scale, fits): Russian runs drawn in place of the text layer.

        Full size when the text fits the front face, otherwise the texture doubles
        and the letters come out half as big. The other layers are composited as
        in the XCF (the shipped PNG's base is the XCF's non-text layers).
        """
        runs = trim(runs)
        x0, y0, w, _h = self.box
        top = max(0, text_top(self.png, self.base) - y0)
        n, room, room2 = self.fits(runs)
        scale = 1 if n <= room else 2
        size = (self.png.width * scale, self.png.height * scale)
        text_img, n = render_text(size, runs, self.box, scale, top, self.justify)
        out = Image.new("RGBA", size, (0, 0, 0, 0))
        if self.drawn:
            base = self.base if scale == 1 else self.base.resize(size, Image.NEAREST)
            out = Image.alpha_composite(base, text_img)
        for lay in ([] if self.drawn else reversed(self.x.layers)):
            if lay is self.text_layer:
                out = Image.alpha_composite(out, text_img)
                continue
            if not lay.visible:
                continue
            img = lay.image
            if lay.opacity < 1:
                img = img.copy()
                img.putalpha(img.getchannel("A").point(lambda v, o=lay.opacity: int(round(v * o))))
            layer = Image.new("RGBA", (self.png.width, self.png.height), (0, 0, 0, 0))
            layer.paste(img, (lay.x, lay.y))
            if scale != 1:
                layer = layer.resize(size, Image.NEAREST)
            out = Image.alpha_composite(out, layer)
        if self.drawn:
            # the shipped panel was drawn outside the XCF with "corruption" blotches over
            # the text: lay those blotch pixels of the PNG over the Russian
            mask = self.blotches()
            png = self.png
            if scale != 1:
                mask, png = mask.resize(size, Image.NEAREST), png.resize(size, Image.NEAREST)
            out.paste(png, (0, 0), mask)
        buf = io.BytesIO()
        out.save(buf, "PNG", optimize=True)
        return buf.getvalue(), scale, n <= (room if scale == 1 else room2)


_TOKEN = re.compile(r"\S+")


def _norm_token(t):
    t = (t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
         .replace("…", "...").replace("—", "-").replace("–", "-"))
    return re.sub(r"[\[\]*]|\[\^\d+\]", "", t)


def wiki_body(md):
    """The transcription of a wiki holotext page as plain text (None if there is none)."""
    parts = md.split("## Transcription", 1)
    if len(parts) < 2:
        return None
    body = re.split(r"\n## |\n--8<--|\n!!! ", parts[1])[0]
    body = body.replace("<br>", " ")
    body = re.sub(r"^\s*>\s?", "", body, flags=re.M)
    body = re.sub(r"^\[\^\d+\]:.*$", "", body, flags=re.M)
    body = re.sub(r"\[\^\d+\]", "", body)
    body = re.sub(r"\\(.)", r"\1", body)
    return re.sub(r"\s+", " ", body).strip()


def _alnum(s):
    return re.sub(r"[^0-9a-z]", "", s.lower())


def reconcile(runs, wiki):
    """Patch the XCF runs (title excluded) towards the wiki body, word by word.

    Returns (runs, status, notes). status: "same", "patched" (short edits applied:
    the wiki is transcribed from the shipped PNG), or "manual" (the texts diverge
    too much: transcribe the panel from its PNG).
    """
    import difflib
    text = "".join(t for t, _c in runs)
    owner = [k for k, (t, _c) in enumerate(runs) for _ch in t]
    nl = text.find("\n")
    body_start = nl if nl >= 0 and text[:nl].strip() else 0
    toks = [(m.start(), m.end(), _norm_token(m.group())) for m in _TOKEN.finditer(text) if m.start() >= body_start]
    toks = [t for t in toks if t[2]]
    a = [t[2] for t in toks]
    b = [w for w in (_norm_token(x) for x in wiki.split()) if w]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    edits, notes, manual, changed = [], [], False, 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        old, new = " ".join(a[i1:i2]), " ".join(b[j1:j2])
        if _alnum(old) == _alnum(new):
            continue  # punctuation, dashes, list formatting
        changed += max(i2 - i1, j2 - j1)
        if tag == "delete":
            edits.append((toks[i1][0], toks[i2 - 1][1], ""))
        elif j2 - j1 > 8 or i2 - i1 > 8 or re.search(r"[|#!`<>]", new):
            manual = True
        elif tag == "insert":
            pos = toks[i1][0] if i1 < len(toks) else len(text)
            edits.append((pos, pos, new + " "))
        else:
            edits.append((toks[i1][0], toks[i2 - 1][1], new))
        notes.append(f"{tag}: {old!r} -> {new!r}")
    if manual or changed > max(6, len(a) // 8):
        return runs, "manual", notes
    if not edits:
        return runs, "same", notes
    chars = list(text)
    own = list(owner)
    for start, end, new in sorted(edits, reverse=True):
        if not new and end < len(chars) and chars[end] == " ":
            end += 1
        k = own[start] if start < len(own) else own[-1]
        chars[start:end] = list(new)
        own[start:end] = [k] * len(new)
    out = []
    for ch, k in zip(chars, own):
        if out and out[-1][2] == k:
            out[-1][0] += ch
        else:
            out.append([ch, runs[k][1], k])
    return [(t, c) for t, c, _k in out], "patched", notes


def make_sources(wiki_dir, log=print):
    """Write l10n/holotext_src.json: the English of each panel, reconciled with the wiki.

    Entries marked "manual" (typed from the PNG) are kept as they are.
    """
    import glob
    old = {}
    if os.path.exists(src_file()):
        with open(src_file(), encoding="utf-8") as f:
            old = json.load(f)
    wiki = {}
    for path in glob.glob(os.path.join(wiki_dir, "**", "*.md"), recursive=True):
        with open(path, encoding="utf-8") as f:
            md = f.read()
        m = re.search(r"!\[\[([\w\-']+)\.png\]\]", md)
        body = wiki_body(md)
        if m and body:
            wiki.setdefault(m.group(1), (os.path.relpath(path, wiki_dir), body))
    out = {}
    for name, (xp, pp) in panels().items():
        if old.get(name, {}).get("status") in ("typed", "skip"):
            out[name] = old[name]
            continue
        p = Panel(name, xp, pp)
        entry = {"xcf": xp, "png": pp, "font": p.font, "box": list(p.box)}
        if name in wiki:
            runs, status, notes = reconcile(p.runs, wiki[name][1])
            entry.update(status=status, wiki=wiki[name][0], notes=notes)
        else:
            runs, entry["status"] = p.runs, "no_wiki"
        entry["runs"] = [list(r) for r in runs]
        out[name] = entry
    with open(src_file(), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    write_panels(out)
    from collections import Counter
    log(dict(Counter(e["status"] for e in out.values())))
    return out


USE = ("same", "patched", "typed", "no_wiki")


def load_sources():
    """name -> entry of l10n/holotext_src.json for the panels to translate."""
    if not os.path.exists(src_file()):
        return {}
    with open(src_file(), encoding="utf-8") as f:
        d = json.load(f)
    return {n: e for n, e in d.items() if e["status"] in USE}


def unit_text(runs):
    """Translation unit text: runs joined with markers (each run keeps its colour)."""
    return join_segments([t for t, _c in runs])


def colours(entry):
    """Run colours of a panel entry (published panels carry only these; sources carry the runs)."""
    return entry["colours"] if "colours" in entry else [c for _t, c in entry["runs"]]


def ru_runs(ru, cols):
    parts = split_segments(ru, len(cols))
    return list(zip(parts, cols))


def texture_path(entry):
    return entry["png"]


def render_panel(name, entry, ru):
    """(png bytes, scale, fits) for a translated panel."""
    p = Panel(name, entry["xcf"], entry["png"])
    return p.render(ru_runs(ru, colours(entry)))


def panels_file():
    """l10n/holotext_panels.json: per panel its files, status, unit id and run colours (no English)."""
    return os.path.join(paths.L10N, "holotext_panels.json")


def load_panels():
    """name -> published entry of the panels to translate."""
    if not os.path.exists(panels_file()):
        return {}
    with open(panels_file(), encoding="utf-8") as f:
        d = json.load(f)
    return {n: e for n, e in d.items() if e["status"] in USE}


def panel_entry(entry):
    """The published form of a holotext_src.json entry."""
    out = {k: entry[k] for k in ("xcf", "png", "font", "box", "status") if k in entry}
    if entry["status"] in USE:
        out["id"] = unit_key("plain", unit_text(entry["runs"]))
        out["colours"] = [c for _t, c in entry["runs"]]
    return out


def write_panels(sources=None):
    """Write l10n/holotext_panels.json from l10n/holotext_src.json."""
    if sources is None:
        with open(src_file(), encoding="utf-8") as f:
            sources = json.load(f)
    with open(panels_file(), "w", encoding="utf-8", newline="\n") as f:
        json.dump({n: panel_entry(e) for n, e in sorted(sources.items())}, f, ensure_ascii=False, indent=1)
        f.write("\n")


def record(engine):
    """Feed every holotext panel to an engine as a plain unit (role "holotext").

    Returns {panel name: Russian unit text} for the panels the engine translated.
    An engine that looks units up by id (the TM) gets the published panels; the others
    (extraction, pseudo-localization) need the English runs of l10n/holotext_src.json.
    """
    out = {}
    by_id = getattr(engine, "by_id", None)
    if by_id is not None:
        for name, e in load_panels().items():
            ru = by_id("plain", e["id"], "holotext")
            if ru is not None and unit_key("plain", ru) != e["id"]:  # i.e. ru differs from the English
                out[name] = ru
        return out
    for name, e in load_sources().items():
        src = unit_text(e["runs"])
        ru = engine.plain(src, "holotext", {"where": f"holo:{name}"})
        if ru is not None and ru != src:
            out[name] = ru
    return out


def check_fit(name, ru):
    """None if the Russian fits at full size, 'small' if only at half size, 'overflow' otherwise."""
    e = load_panels()[name]
    p = Panel(name, e["xcf"], e["png"])
    n, room, room2 = p.fits(ru_runs(ru, colours(e)))
    return None if n <= room else ("small" if n <= room2 else "overflow")
