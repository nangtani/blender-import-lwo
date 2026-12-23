# From lws2blend, https://github.com/sandrum/lws2blend, version 0.6.0.
# Copyright (C) 2026 Ivan Sanchez
# SPDX-License-Identifier: GPL-3.0-or-later

"""Amiga IFF ILBM images, which Blender can't load.

LightWave on the Amiga saved and used ILBM for textures. This decodes them
to RGBA pixels (numpy) so the importer can make a Blender image: indexed
colour (1-8 bitplanes), Extra Half-Brite, HAM6/HAM8, and 24/32-bit deep
ILBMs, compressed with ByteRun1 or not.
"""

import struct

import numpy as np

_CAMG_HAM = 0x800
_CAMG_EHB = 0x80


def is_ilbm(data):
    return data[:4] == b"FORM" and data[8:12] in (b"ILBM", b"PBM ")


def _byterun1(src, size):
    out = bytearray()
    i = 0
    n = len(src)
    while len(out) < size and i < n:
        c = src[i]
        i += 1
        if c < 128:
            out += src[i : i + c + 1]
            i += c + 1
        elif c > 128:
            out += bytes([src[i]]) * (257 - c)
            i += 1
    return bytes(out[:size]).ljust(size, b"\0")


def decode(data):
    """ILBM file bytes -> (width, height, rgba uint8 array [h, w, 4],
    top row first)."""
    if not is_ilbm(data):
        raise ValueError("not an ILBM image")
    pbm = data[8:12] == b"PBM "
    total = min(len(data), 8 + struct.unpack(">I", data[4:8])[0])
    i = 12
    bmhd = cmap = body = None
    camg = 0
    while i + 8 <= total:
        cid = data[i : i + 4]
        sz = struct.unpack(">I", data[i + 4 : i + 8])[0]
        d = data[i + 8 : i + 8 + sz]
        if cid == b"BMHD":
            bmhd = struct.unpack(">HHhhBBBxHBBhh", d[:20])
        elif cid == b"CMAP":
            cmap = np.frombuffer(d[: len(d) // 3 * 3], np.uint8).reshape(-1, 3)
        elif cid == b"CAMG":
            camg = struct.unpack(">I", d[:4])[0]
        elif cid == b"BODY":
            body = d
        i += 8 + sz + (sz & 1)
    if bmhd is None or body is None:
        raise ValueError("ILBM without BMHD or BODY")
    w, h, _x, _y, planes, masking, comp, transp, _xa, _ya, _pw, _ph = bmhd
    row_bytes = ((w + 15) // 16) * 2
    if pbm:  # chunky 8-bit (Deluxe Paint PC)
        row = w + (w & 1)
        raw = _byterun1(body, row * h) if comp == 1 else body.ljust(row * h, b"\0")
        idx = np.frombuffer(raw, np.uint8).reshape(h, row)[:, :w]
        return w, h, _indexed(idx, cmap, transp if masking == 2 else None)
    nplanes = planes + (1 if masking == 1 else 0)
    size = row_bytes * nplanes * h
    raw = _byterun1(body, size) if comp == 1 else body.ljust(size, b"\0")
    bits = (
        np.unpackbits(np.frombuffer(raw[:size], np.uint8))
        .reshape(h, nplanes, row_bytes * 8)[:, :, :w]
        .astype(np.uint32)
    )
    if planes in (24, 32):
        val = np.zeros((h, w), np.uint32)
        for p in range(planes):
            val |= bits[:, p] << p
        rgba = np.empty((h, w, 4), np.uint8)
        rgba[..., 0] = val & 0xFF
        rgba[..., 1] = (val >> 8) & 0xFF
        rgba[..., 2] = (val >> 16) & 0xFF
        rgba[..., 3] = (val >> 24) & 0xFF if planes == 32 else 255
        return w, h, rgba
    idx = np.zeros((h, w), np.uint32)
    for p in range(planes):
        idx |= bits[:, p] << p
    if camg & _CAMG_HAM and planes in (6, 8):
        return w, h, _ham(idx, cmap, planes)
    if camg & _CAMG_EHB and cmap is not None and planes == 6:
        cmap = np.concatenate([cmap[:32], cmap[:32] // 2])
    rgba = _indexed(idx, cmap, transp if masking == 2 else None)
    if masking == 1:
        rgba[..., 3] = np.where(bits[:, planes] > 0, 255, 0)
    return w, h, rgba


def _indexed(idx, cmap, transparent):
    if cmap is None or len(cmap) == 0:  # greyscale ramp
        n = int(idx.max()) + 1 if idx.size else 1
        cmap = np.linspace(0, 255, max(n, 2)).astype(np.uint8)[:, None].repeat(3, 1)
    pal = np.zeros((256, 3), np.uint8)
    pal[: min(len(cmap), 256)] = cmap[:256]
    rgba = np.empty(idx.shape + (4,), np.uint8)
    rgba[..., :3] = pal[np.clip(idx, 0, 255)]
    rgba[..., 3] = 255
    if transparent is not None:
        rgba[..., 3] = np.where(idx == transparent, 0, 255)
    return rgba


def _ham(idx, cmap, planes):
    """Hold-And-Modify: the top two bits say whether the low bits pick a
    palette colour or replace one component of the pixel to the left."""
    lo_bits = planes - 2
    mask = (1 << lo_bits) - 1
    pal = np.zeros((1 << lo_bits, 3), np.int32)
    if cmap is not None:
        pal[: min(len(cmap), len(pal))] = cmap[: len(pal)]
    h, w = idx.shape
    out = np.zeros((h, w, 3), np.int32)
    ctrl = idx >> lo_bits
    val = idx & mask
    # scale the modified component back to 8 bits
    shift = 8 - lo_bits
    for y in range(h):
        r = g = b = 0
        if cmap is not None and len(cmap):
            r, g, b = (int(x) for x in pal[0])
        cr, vr = ctrl[y], val[y]
        row = out[y]
        for x in range(w):
            c = cr[x]
            v = int(vr[x])
            if c == 0:
                r, g, b = (int(t) for t in pal[v])
            elif c == 1:
                b = (v << shift) | (v >> (lo_bits - shift) if lo_bits > shift else 0)
            elif c == 2:
                r = (v << shift) | (v >> (lo_bits - shift) if lo_bits > shift else 0)
            else:
                g = (v << shift) | (v >> (lo_bits - shift) if lo_bits > shift else 0)
            row[x, 0], row[x, 1], row[x, 2] = r, g, b
    rgba = np.empty((h, w, 4), np.uint8)
    rgba[..., :3] = np.clip(out, 0, 255)
    rgba[..., 3] = 255
    return rgba
