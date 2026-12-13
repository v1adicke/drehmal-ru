"""The vanilla Minecraft bitmap font as pixels: glyph masks, line layout, drawing.

Glyphs come from the 1.20.1 client jar (assets/minecraft/font/default.json:
ascii, accented, nonlatin_european, ...), cut the way BitmapProvider does:
cell = image size / chars grid, glyph width = rightmost opaque column + 1,
advance = width + 1 (at height 8). Used to draw Russian holotext panels.
"""
from __future__ import annotations

import io
import json
import zipfile
from functools import lru_cache

from PIL import Image

from . import paths


class Glyph:
    __slots__ = ("mask", "advance", "ascent", "height")

    def __init__(self, mask, advance, ascent, height):
        self.mask = mask  # PIL "1"/"L" image, `height` rows
        self.advance = advance
        self.ascent = ascent
        self.height = height


def _providers(zf, ref, seen, out):
    ns, path = ref.split(":", 1) if ":" in ref else ("minecraft", ref)
    key = f"assets/{ns}/font/{path}.json"
    if key in seen:
        return
    seen.add(key)
    data = json.loads(zf.read(key).decode("utf-8"))
    for p in data.get("providers", []):
        if p.get("type") == "reference":
            _providers(zf, p["id"], seen, out)
        else:
            out.append(p)


@lru_cache(maxsize=1)
def glyphs():
    out = {}
    with zipfile.ZipFile(paths.CLIENT_JAR) as zf:
        provs = []
        _providers(zf, "minecraft:default", set(), provs)
        names = set(zf.namelist())
        for p in provs:
            if p.get("type") == "space":
                for c, adv in p.get("advances", {}).items():
                    out.setdefault(c, Glyph(None, adv, 0, 0))
                continue
            if p.get("type") != "bitmap":
                continue
            fns, fpath = p["file"].split(":", 1) if ":" in p["file"] else ("minecraft", p["file"])
            name = f"assets/{fns}/textures/{fpath}"
            if name not in names:
                continue
            img = Image.open(io.BytesIO(zf.read(name))).convert("RGBA")
            rows = p["chars"]
            cols = max(len(r) for r in rows)
            cw, ch = img.width // cols, img.height // len(rows)
            height = p.get("height", 8)
            ascent = p["ascent"]
            alpha = img.getchannel("A")
            for r, row in enumerate(rows):
                for c, char in enumerate(row):
                    if char in ("\u0000", " ") or char in out:
                        continue
                    cell = alpha.crop((c * cw, r * ch, (c + 1) * cw, (r + 1) * ch))
                    bbox = cell.getbbox()
                    w = bbox[2] if bbox else 0
                    scale = height / ch
                    if scale != 1:
                        cell = cell.resize((max(1, round(cw * scale)), height), Image.NEAREST)
                        w = round(w * scale)
                    out[char] = Glyph(cell.crop((0, 0, max(w, 1), cell.height)), int(0.5 + w) + 1, ascent, height)
    return out


def advance(c, bold=False):
    g = glyphs().get(c)
    a = g.advance if g else 8
    return a + (1 if bold and a else 0)


def text_width(s):
    return sum(advance(c) for c in s)


def wrap(runs, width):
    """Word-wrap coloured runs [(text, colour)] to `width` px like Pango (break after spaces).

    Returns lines, each a list of (text, colour). Explicit '\\n' breaks a line.
    """
    # split into tokens that keep their colour: words with their trailing space, and newlines
    toks = []
    for text, col in runs:
        cur = ""
        for ch in text:
            if ch == "\n":
                if cur:
                    toks.append((cur, col))
                    cur = ""
                toks.append(("\n", col))
            else:
                cur += ch
                if ch == " ":
                    toks.append((cur, col))
                    cur = ""
        if cur:
            toks.append((cur, col))
    # merge tokens of one word split across colour runs
    words, cur = [], []
    for t, col in toks:
        if t == "\n":
            if cur:
                words.append(cur)
                cur = []
            words.append("\n")
            continue
        cur.append((t, col))
        if t.endswith(" "):
            words.append(cur)
            cur = []
    if cur:
        words.append(cur)
    lines, line, w = [], [], 0
    for word in words:
        if word == "\n":
            lines.append(line)
            line, w = [], 0
            continue
        ww = sum(text_width(t) for t, _ in word)
        trail = sum(advance(" ") for t, _ in word[-1:] if t.endswith(" "))
        if line and w + ww - trail > width:
            lines.append(line)
            line, w = [], 0
        line += word
        w += ww
    lines.append(line)
    return lines


def draw(img, x, y, text, colour, ascent_top=7):
    """Draw `text` with its baseline at y + ascent_top; returns the new x."""
    px = img.load()
    for c in text:
        g = glyphs().get(c)
        if g is None:
            x += 8
            continue
        if g.mask is not None:
            top = y + ascent_top - g.ascent
            m = g.mask.load()
            for gy in range(g.mask.height):
                for gx in range(g.mask.width):
                    if m[gx, gy] > 0:
                        X, Y = x + gx, top + gy
                        if 0 <= X < img.width and 0 <= Y < img.height:
                            px[X, Y] = colour
        x += g.advance
    return x
