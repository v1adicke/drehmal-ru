"""Minimal reader for GIMP .xcf (v011, 8-bit, RLE or zlib tiles): layers and text-layer parasites.

Enough for the holotext sources: every layer's name, size, offsets,
opacity, visibility and RGBA pixels, plus the gimp-text-layer parasite
(Pango markup and text box settings) of text layers.
"""
from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass, field

from PIL import Image

PROP_END, PROP_OPACITY, PROP_VISIBLE, PROP_OFFSETS, PROP_COMPRESSION = 0, 6, 8, 15, 17
PROP_PARASITES, PROP_TEXT_LAYER_FLAGS, PROP_FLOAT_OPACITY = 21, 26, 33
TILE = 64


@dataclass
class Layer:
    name: str
    width: int
    height: int
    kind: int  # 0 RGB, 1 RGBA, 2 gray, 3 gray+alpha, 4/5 indexed
    x: int = 0
    y: int = 0
    opacity: float = 1.0
    visible: bool = True
    text: dict | None = None  # parsed gimp-text-layer parasite
    image: Image.Image | None = None
    parasites: dict = field(default_factory=dict)


class XCF:
    def __init__(self, data: bytes):
        if not data.startswith(b"gimp xcf "):
            raise ValueError("not an xcf file")
        self.d = data
        v = data[9:13]
        self.version = 0 if v.startswith(b"file") else int(v[1:4])
        pos = 14
        self.width, self.height, self.base = struct.unpack(">III", data[pos:pos + 12])
        pos += 12
        self.precision = 150
        if self.version >= 4:
            self.precision = struct.unpack(">I", data[pos:pos + 4])[0]
            pos += 4
        if self.precision not in (100, 150):
            raise ValueError(f"unsupported precision {self.precision}")
        props, pos = self._props(pos)
        self.compression = props.get(PROP_COMPRESSION, b"\x01")[0]
        self.psize = 8 if self.version >= 11 else 4
        ptrs = []
        while True:
            p = self._ptr(pos)
            pos += self.psize
            if p == 0:
                break
            ptrs.append(p)
        self.layers = [self._layer(p) for p in ptrs]  # top first, as GIMP stores them

    def _ptr(self, pos):
        return struct.unpack(">Q" if self.psize == 8 else ">I", self.d[pos:pos + self.psize])[0]

    def _props(self, pos):
        out = {}
        while True:
            t, n = struct.unpack(">II", self.d[pos:pos + 8])
            pos += 8
            out[t] = self.d[pos:pos + n]
            pos += n
            if t == PROP_END:
                return out, pos

    def _layer(self, p):
        d = self.d
        w, h, kind = struct.unpack(">III", d[p:p + 12])
        n = struct.unpack(">I", d[p + 12:p + 16])[0]
        name = d[p + 16:p + 16 + n - 1].decode("utf-8", "replace")
        props, pos = self._props(p + 16 + n)
        lay = Layer(name, w, h, kind)
        if PROP_OFFSETS in props:
            lay.x, lay.y = struct.unpack(">ii", props[PROP_OFFSETS])
        if PROP_FLOAT_OPACITY in props:
            lay.opacity = struct.unpack(">f", props[PROP_FLOAT_OPACITY])[0]
        elif PROP_OPACITY in props:
            lay.opacity = struct.unpack(">I", props[PROP_OPACITY])[0] / 255
        if PROP_VISIBLE in props:
            lay.visible = bool(struct.unpack(">I", props[PROP_VISIBLE])[0])
        if PROP_PARASITES in props:
            lay.parasites = _parasites(props[PROP_PARASITES])
            if "gimp-text-layer" in lay.parasites:
                lay.text = parse_text_parasite(lay.parasites["gimp-text-layer"])
        hier = self._ptr(pos)
        lay.image = self._hierarchy(hier, kind)
        return lay

    def _hierarchy(self, p, kind):
        d = self.d
        w, h, bpp = struct.unpack(">III", d[p:p + 12])
        level = self._ptr(p + 12)
        lw, lh = struct.unpack(">II", d[level:level + 8])
        pos = level + 8
        tiles = []
        while True:
            t = self._ptr(pos)
            pos += self.psize
            if t == 0:
                break
            tiles.append(t)
        tiles.append(None)
        buf = bytearray(lw * lh * bpp)
        tx = (lw + TILE - 1) // TILE
        for i in range(len(tiles) - 1):
            start = tiles[i]
            end = tiles[i + 1] if tiles[i + 1] is not None else len(d)
            cx, cy = i % tx, i // tx
            tw = min(TILE, lw - cx * TILE)
            th = min(TILE, lh - cy * TILE)
            raw = self._tile(d[start:end], tw * th, bpp)
            for row in range(th):
                o = ((cy * TILE + row) * lw + cx * TILE) * bpp
                buf[o:o + tw * bpp] = raw[row * tw * bpp:(row + 1) * tw * bpp]
        mode = {1: "L", 2: "LA", 3: "RGB", 4: "RGBA"}[bpp]
        img = Image.frombytes(mode, (lw, lh), bytes(buf))
        return img.convert("RGBA")

    def _tile(self, data, npix, bpp):
        if self.compression == 0:
            return data[:npix * bpp]
        if self.compression == 2:
            planar = zlib.decompress(data)
            return planar[:npix * bpp]
        # RLE, one channel after another, then interleave
        chans = []
        pos = 0
        for _c in range(bpp):
            out = bytearray()
            while len(out) < npix:
                n = data[pos]
                pos += 1
                if n >= 128:
                    if n == 128:
                        cnt = struct.unpack(">H", data[pos:pos + 2])[0]
                        pos += 2
                    else:
                        cnt = 256 - n
                    out += data[pos:pos + cnt]
                    pos += cnt
                else:
                    if n == 127:
                        cnt = struct.unpack(">H", data[pos:pos + 2])[0]
                        pos += 2
                    else:
                        cnt = n + 1
                    out += bytes([data[pos]]) * cnt
                    pos += 1
            chans.append(out[:npix])
        inter = bytearray(npix * bpp)
        for c in range(bpp):
            inter[c::bpp] = chans[c]
        return inter

    def composite(self, skip=lambda layer: False):
        """Visible layers blended bottom-up (normal mode), the layers `skip` selects left out."""
        out = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        for lay in reversed(self.layers):
            if not lay.visible or skip(lay):
                continue
            img = lay.image
            if lay.opacity < 1:
                a = img.getchannel("A").point(lambda v: int(round(v * lay.opacity)))
                img = img.copy()
                img.putalpha(a)
            layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
            layer.paste(img, (lay.x, lay.y))
            out = Image.alpha_composite(out, layer)
        return out


def _parasites(data):
    out = {}
    pos = 0
    while pos < len(data):
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        name = data[pos + 4:pos + 4 + n - 1].decode("utf-8", "replace")
        pos += 4 + n
        _flags, size = struct.unpack(">II", data[pos:pos + 8])
        pos += 8
        out[name] = data[pos:pos + size]
        pos += size
    return out


def _sexp_string(s, i):
    """Read a "..." string with backslash escapes starting at s[i] == '"'."""
    out = []
    i += 1
    esc = {"n": "\n", "t": "\t", "r": "\r"}
    while s[i] != '"':
        if s[i] == "\\":
            i += 1
            out.append(esc.get(s[i], s[i]))
        else:
            out.append(s[i])
        i += 1
    return "".join(out), i + 1


def parse_text_parasite(raw: bytes):
    """The gimp-text-layer s-expressions as a dict: text or markup, font, font-size, box, colour..."""
    s = raw.rstrip(b"\x00").decode("utf-8", "replace")
    out = {}
    i = 0
    while True:
        m = re.compile(r"\((\S+)\s+").search(s, i)
        if not m:
            break
        key = m.group(1)
        j = m.end()
        if s[j] == '"':
            val, j = _sexp_string(s, j)
        elif s[j] == "(":
            depth, k = 0, j
            while True:
                if s[k] == "(":
                    depth += 1
                elif s[k] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            val = s[j:k + 1]
            j = k + 1
        else:
            k = s.index(")", j)
            val = s[j:k].strip()
            j = k
        out[key] = val
        i = j
    return out
