"""Text measurement with the vanilla 1.20.1 font, Minecraft's line splitter, book pagination.

Glyph advances come from the bitmap fonts in the client jar (ascii,
accented, nonlatin_european) exactly as BitmapProvider computes them; the
pack's private-use glyphs are added from its own providers. Characters no
bitmap covers fall back to unifont, estimated at 8 px.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from functools import lru_cache

from PIL import Image

from . import paths

BOOK_WIDTH = 114
BOOK_LINES = 14
SIGN_WIDTH = 90
HANGING_SIGN_WIDTH = 60
UNIFONT_ADVANCE = 8


def _bitmap_advances(img, chars, height):
    img = img.convert("RGBA")
    rows = len(chars)
    cols = max(len(r) for r in chars)
    cw, ch = img.width // cols, img.height // rows
    scale = height / ch
    alpha = img.getchannel("A")
    px = alpha.load()
    out = {}
    for r, row in enumerate(chars):
        for c, char in enumerate(row):
            if char in ("\u0000", " "):
                continue
            w = 0
            for x in range(cw - 1, -1, -1):
                if any(px[c * cw + x, r * ch + y] != 0 for y in range(ch)):
                    w = x + 1
                    break
            out[char] = int(0.5 + w * scale) + 1
    return out


def _load_providers(zf, ref, seen, out, namespace_files):
    ns, path = ref.split(":", 1) if ":" in ref else ("minecraft", ref)
    key = f"assets/{ns}/font/{path}.json"
    if key in seen:
        return
    seen.add(key)
    data = json.loads(zf.read(key).decode("utf-8"))
    for p in data.get("providers", []):
        t = p.get("type")
        if t == "reference":
            _load_providers(zf, p["id"], seen, out, namespace_files)
        elif t == "space":
            for k, v in p.get("advances", {}).items():
                out.setdefault(k, v)
        elif t == "bitmap":
            fns, fpath = p["file"].split(":", 1) if ":" in p["file"] else ("minecraft", p["file"])
            name = f"assets/{fns}/textures/{fpath}"
            if name not in namespace_files:
                continue
            img = Image.open(io.BytesIO(zf.read(name)))
            for k, v in _bitmap_advances(img, p["chars"], p.get("height", 8)).items():
                out.setdefault(k, v)


@lru_cache(maxsize=1)
def advances():
    """char -> advance (px) at GUI scale 1, non-bold."""
    out = {}
    with zipfile.ZipFile(paths.CLIENT_JAR) as zf:
        _load_providers(zf, "minecraft:default", set(), out, set(zf.namelist()))
    vanilla = dict(out)
    with zipfile.ZipFile(paths.PACK_ZIP) as zf:
        names = set(zf.namelist())
        try:
            data = json.loads(zf.read("assets/minecraft/font/default.json").decode("utf-8"))
        except KeyError:
            data = {"providers": []}
        pack = {}
        for p in data.get("providers", []):
            if p.get("type") == "bitmap":
                fns, fpath = p["file"].split(":", 1) if ":" in p["file"] else ("minecraft", p["file"])
                name = f"assets/{fns}/textures/{fpath}"
                if name in names:
                    img = Image.open(io.BytesIO(zf.read(name)))
                    for k, v in _bitmap_advances(img, p["chars"], p.get("height", 8)).items():
                        pack.setdefault(k, v)
            elif p.get("type") == "space":
                for k, v in p.get("advances", {}).items():
                    pack.setdefault(k, v)
    for k, v in pack.items():
        if k not in vanilla:
            out[k] = v
    return out


def has_glyph(c):
    return c in advances() or c == "\n"


FMT = re.compile(r"§(.)", re.S)


def _iter_styled(text, bold=False):
    """Yield (char, bold) honouring legacy § codes (colour codes reset bold)."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "§" and i + 1 < n:
            code = text[i + 1].lower()
            if code == "l":
                bold = True
            elif code == "r" or code in "0123456789abcdef":
                bold = False
            i += 2
            continue
        yield i, c, bold
        i += 1


def char_width(c, bold=False):
    a = advances().get(c)
    if a is None:
        a = UNIFONT_ADVANCE if c not in "\n\r" else 0
    return a + (1 if bold and a > 0 else 0)


def width(text, bold=False):
    return sum(char_width(c, b) for _i, c, b in _iter_styled(text, bold))


def split_spans(text, max_width, bold=False):
    """Minecraft's StringSplitter.splitLines for a plain string with § codes.

    Returns (start, end) offsets of every visual line; the character at a soft
    break (a space) or a hard break (newline) belongs to neither line.
    """
    styled = list(_iter_styled(text, bold))
    pos = [i for i, _c, _b in styled]
    n = len(text)
    spans = []
    start = 0
    k = 0
    while True:
        w = 0.0
        last_space = -1
        had = False
        split = None
        while k < len(styled):
            i, c, b = styled[k]
            if c == "\n":
                split = i
                break
            if c == " ":
                last_space = i
            f = char_width(c, b)
            w += f
            if had and w > max_width:
                split = last_space if last_space != -1 else i
                break
            had |= f != 0
            k += 1
        if split is None:
            spans.append((start, n))
            return spans
        spans.append((start, split))
        start = split + 1 if split < n and text[split] in "\n " else split
        # restart measuring right after the break (it may lie before k)
        lo, hi = 0, len(pos)
        while lo < hi:
            mid = (lo + hi) // 2
            if pos[mid] < start:
                lo = mid + 1
            else:
                hi = mid
        k = lo
        if start >= n and text[split:split + 1] != "\n":
            return spans


def split_lines(text, max_width, bold=False):
    return [text[a:b] for a, b in split_spans(text, max_width, bold)]


def _active_codes(text):
    """§ codes in effect at the end of text, as a prefix that restores them."""
    colour, fmt = "", []
    for m in FMT.finditer(text):
        c = m.group(1).lower()
        if c in "0123456789abcdef" or c == "r":
            colour, fmt = ("" if c == "r" else m.group(0)), []
        elif m.group(0) not in fmt:
            fmt.append(m.group(0))
    return colour + "".join(fmt)


def line_count(text, max_width=BOOK_WIDTH):
    return len(split_lines(text, max_width))


def paginate(pages, max_width=BOOK_WIDTH, max_lines=BOOK_LINES):
    """Each source page starts a new page; overflow spills to extra pages.

    A spilled page is cut at a line break of the original text, so every page
    lays out exactly as those lines did; § codes in effect at the cut are
    repeated at the top of the next page.
    """
    out = []
    for p in pages:
        spans = split_spans(p, max_width)
        if len(spans) <= max_lines:
            out.append(p)
            continue
        prefix = ""
        for j in range(0, len(spans), max_lines):
            group = spans[j:j + max_lines]
            body = p[group[0][0]:group[-1][1]]
            out.append(prefix + body)
            prefix = _active_codes(p[:group[-1][1]])
    return out
