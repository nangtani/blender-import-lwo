# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

"""
Read the ILBM images of the Amiga, which Blender can't open.

This follows the description of the format by Electronic Arts, "ILBM" IFF Interleaved
Bitmap, with the notes in the LightWave SDK. A row of the image is stored as one row of
bits for each plane, and the bits at the same place in all planes are one pixel.
"""

import struct

import numpy as np

# Bits of the display mode, in the CAMG chunk
HOLD_AND_MODIFY = 0x800
HALF_BRIGHT = 0x80

HAS_MASK = 1


def is_ilbm(start):
    """Return whether a file is an ILBM image, from its first 12 bytes."""
    return start[:4] == b"FORM" and start[8:12] == b"ILBM"


def read_chunks(data):
    """Return the data of each chunk by its name."""
    chunks: dict[bytes, bytes] = {}
    place = 12
    while place + 8 <= len(data):
        name, size = struct.unpack_from(">4sI", data, place)
        chunks.setdefault(name, data[place + 8 : place + 8 + size])
        place += 8 + size + size % 2
    return chunks


def unpack(packed, size):
    """Return size bytes from data that is packed with ByteRun1.

    If the data ends too early the rest is zero.
    """
    result = bytearray()
    place = 0
    while len(result) < size and place + 1 < len(packed):
        count = packed[place]
        if count < 128:
            result += packed[place + 1 : place + 2 + count]
            place += 2 + count
        else:
            # 128 should do nothing, but Photoshop repeats with it as well.
            result += packed[place + 1 : place + 2] * (257 - count)
            place += 2
    return bytes(result[:size]).ljust(size, b"\0")


def join_bits(planes):
    """Return a number for each pixel, the first plane has the lowest bit."""
    numbers = np.zeros(planes.shape[::2], np.uint8)
    for i in range(planes.shape[1]):
        numbers |= planes[:, i] << i
    return numbers


def read_palette(chunks, count):
    """Return count colors, those that aren't in the file are black."""
    data = chunks[b"CMAP"]
    stored = np.frombuffer(data, np.uint8, len(data) // 3 * 3).reshape(-1, 3)[:count]
    if b"CAMG" in chunks and not (stored & 15).any():
        # Older programs on the Amiga only have the upper 4 bits, white is 240 there.
        stored = stored | stored >> 4
    colors = np.zeros((count, 3), np.uint8)
    colors[: len(stored)] = stored
    return colors


def hold_and_modify(numbers, palette, bits):
    """Return the colors of an image where a pixel can change the one before it.

    The bits above the lowest ones say what a pixel has: 0 is a color of the palette,
    and 1, 2 and 3 are a new value for blue, red or green. The other two values are
    those of the pixel to the left.
    """
    kinds = numbers >> bits
    values = numbers & ((1 << bits) - 1)
    levels = (values * (255.0 / ((1 << bits) - 1))).round().astype(np.uint8)
    columns = np.arange(numbers.shape[1])
    colors = np.zeros((*numbers.shape, 3), np.uint8)
    for channel, kind in enumerate((2, 3, 1)):
        is_set = (kinds == 0) | (kinds == kind)
        new = np.where(kinds == 0, palette[values, channel], levels)
        # Take each value from the last pixel that has set it, a row starts black.
        last = np.maximum.accumulate(np.where(is_set, columns, -1), axis=1)
        held = np.take_along_axis(new, np.maximum(last, 0), axis=1)
        colors[..., channel] = np.where(last < 0, 0, held)
    return colors


def read_indexed(numbers, chunks, depth):
    """Return the colors of an image with a palette."""
    data = chunks.get(b"CMAP", b"")
    if len(data) < 3:
        # Without a palette it is gray.
        gray = (numbers * (255.0 / ((1 << depth) - 1))).round().astype(np.uint8)
        return np.repeat(gray[..., None], 3, axis=2)
    mode = int.from_bytes(chunks.get(b"CAMG", b"")[:4], "big")
    if b"CAMG" not in chunks and depth == 6 and len(data) <= 32 * 3:
        # There are too few colors for 6 planes, so it has to be one of these.
        mode = HOLD_AND_MODIFY if len(data) <= 16 * 3 else HALF_BRIGHT
    if mode & HOLD_AND_MODIFY and depth in (5, 6, 7, 8):
        bits = 4 if depth < 7 else 6
        return hold_and_modify(numbers, read_palette(chunks, 1 << bits), bits)
    palette = read_palette(chunks, 1 << depth)
    if mode & HALF_BRIGHT and depth == 6:
        palette[32:] = palette[:32] >> 1
    return palette[numbers]


def read_ilbm(data):
    """Return the red, green, blue and alpha of each pixel, from 0 to 255.

    The first row is the one at the top. Raise ValueError if it can't be read.
    """
    chunks = read_chunks(data)
    header = chunks.get(b"BMHD", b"")
    if len(header) < 11 or b"BODY" not in chunks:
        raise ValueError("It has no image")
    width, height, depth, masking, packing = struct.unpack_from(">HH4xBBB", header)
    if not width or not height or not (1 <= depth <= 8 or depth in (24, 32)):
        raise ValueError(f"Unknown size: {width} x {height}, {depth} planes")
    if packing > 1:
        raise ValueError(f"Unknown compression: {packing}")

    # A row of a plane has a whole number of 16 bit words.
    stride = (width + 15) // 16 * 2
    planes = depth + (masking == HAS_MASK)
    size = height * planes * stride
    body = chunks[b"BODY"]
    body = unpack(body, size) if packing else body[:size].ljust(size, b"\0")
    rows = np.frombuffer(body, np.uint8).reshape(height, planes, stride)
    # LightWave doesn't use the mask, that is the last plane.
    bits = np.unpackbits(rows[:, :depth], axis=2, count=width)

    pixels = np.full((height, width, 4), 255, np.uint8)
    if depth > 8:
        for channel in range(depth // 8):
            first = 8 * channel
            pixels[..., channel] = join_bits(bits[:, first : first + 8])
    else:
        pixels[..., :3] = read_indexed(join_bits(bits), chunks, depth)
    return pixels
