"""Anvil region files (.mca): read chunks, write a copy with some chunks replaced.

Only replaced chunks are recompressed. A replaced chunk goes back into its old
sectors when it fits, otherwise to the end of the file; every other byte of the
file (other chunks, timestamps, padding) is copied unchanged.
"""
from __future__ import annotations

import gzip
import os
import struct
import time
import zlib

SECTOR = 4096


class Region:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()

    def entries(self):
        """Yield (index, sector_offset, sector_count) of present chunks."""
        d = self.data
        if len(d) < 2 * SECTOR:
            return
        for i in range(1024):
            loc = struct.unpack_from(">I", d, i * 4)[0]
            off, cnt = loc >> 8, loc & 0xFF
            if off == 0 and cnt == 0:
                continue
            yield i, off, cnt

    def chunk(self, i, off):
        """Return (compression_type, decompressed_bytes) or None for a broken entry."""
        d = self.data
        start = off * SECTOR
        if start + 5 > len(d):
            return None
        length, ctype = struct.unpack_from(">IB", d, start)
        body = d[start + 5:start + 4 + length]
        if ctype & 0x80:
            x, z = self.coords(i)
            ext = os.path.join(os.path.dirname(self.path), f"c.{x}.{z}.mcc")
            with open(ext, "rb") as f:
                body = f.read()
        return ctype, _decompress(ctype & 0x7F, body)

    def coords(self, i):
        name = os.path.basename(self.path)  # r.X.Z.mca
        _, rx, rz, _ = name.split(".")
        return int(rx) * 32 + (i & 31), int(rz) * 32 + (i >> 5)

    def chunks(self):
        for i, off, _cnt in self.entries():
            got = self.chunk(i, off)
            if got is not None:
                yield i, got[0], got[1]


def _decompress(ctype, body):
    if ctype == 2:
        return zlib.decompress(body)
    if ctype == 1:
        return gzip.decompress(body)
    if ctype == 3:
        return body
    raise ValueError(f"unsupported chunk compression {ctype}")


def _compress(ctype, payload):
    if ctype == 2:
        return zlib.compress(payload, 6)
    if ctype == 1:
        return gzip.compress(payload, mtime=0)
    if ctype == 3:
        return payload
    raise ValueError(f"unsupported chunk compression {ctype}")


def rewrite(region: Region, replacements: dict) -> bytes:
    """Return the bytes of `region` with chunks {index: decompressed_payload} replaced."""
    data = bytearray(region.data)
    locs = {i: (off, cnt) for i, off, cnt in region.entries()}
    for i in sorted(replacements):
        off, cnt = locs[i]
        start = off * SECTOR
        _length, ctype = struct.unpack_from(">IB", data, start)
        if ctype & 0x80:
            raise ValueError(f"{region.path}: chunk {i} is external (.mcc); not supported")
        comp = _compress(ctype, replacements[i])
        blob = struct.pack(">IB", len(comp) + 1, ctype) + comp
        need = -(-len(blob) // SECTOR)
        if need > 255:
            raise ValueError(f"{region.path}: chunk {i} too large for a region sector run")
        if need <= cnt:
            data[start:start + cnt * SECTOR] = blob + bytes(cnt * SECTOR - len(blob))
            if need < cnt:
                # keep the header count as is: the extra sectors stay reserved (zeros)
                pass
        else:
            if len(data) % SECTOR:
                data += bytes(SECTOR - len(data) % SECTOR)
            new_off = len(data) // SECTOR
            data += blob + bytes(need * SECTOR - len(blob))
            struct.pack_into(">I", data, i * 4, (new_off << 8) | need)
            locs[i] = (new_off, need)
    return bytes(data)


def replace(src, dst, tries=8):
    """os.replace, retried a few times on PermissionError (on Windows a virus scanner or
    indexer may hold a file that was just written)."""
    for k in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if k == tries - 1:
                raise
            time.sleep(0.05 * 2 ** k)


def write_atomic(path, data: bytes):
    tmp = f"{path}.drl-tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    replace(tmp, path)
