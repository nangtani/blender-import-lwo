"""Check the images of the Amiga, which Blender can't open."""

import importlib
import struct

import bpy
import pytest
from blend_helper import delete_everything

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


def addon_module(name):
    # The name of the addon's package depends on how it was installed.
    package = type(bpy.types.Scene.ch).__module__
    return importlib.import_module(f"{package}.{name}")


def chunk(name, data):
    return name + struct.pack(">I", len(data)) + data + b"\0" * (len(data) % 2)


def write_ilbm(path, compressed=False):
    """Write an image of 3 x 2 pixels: red, green, blue, and all red below that."""
    header = struct.pack(">HHhhBBBxHBBhh", 3, 2, 0, 0, 2, 0, compressed, 0, 1, 1, 3, 2)
    # The colors have the numbers 1, 2 and 3. Each row has the lowest bits first.
    rows = [b"\xa0\0", b"\x60\0", b"\xe0\0", b"\0\0"]
    if compressed:
        rows = [b"\1" + rows[0], b"\1" + rows[1], b"\1" + rows[2], b"\xff\0"]
    body = chunk(b"BMHD", header)
    body += chunk(b"CMAP", bytes((0, 0, 0, *RED, *GREEN, *BLUE)))
    body += chunk(b"BODY", b"".join(rows))
    path.write_bytes(chunk(b"FORM", b"ILBM" + body))


@pytest.fixture(autouse=True)
def clean():
    delete_everything()
    yield
    delete_everything()


def get_colors(image):
    pixels = [round(x * 255) for x in image.pixels]
    return [tuple(pixels[i : i + 3]) for i in range(0, len(pixels), 4)]


@pytest.mark.parametrize("compressed", [False, True])
def test_colors(tmp_path, compressed):
    path = tmp_path / "hull.bru"  # They can have any name
    write_ilbm(path, compressed)
    image = addon_module("gen_material").load_image(str(path))
    assert tuple(image.size) == (3, 2)
    # Blender starts at the bottom.
    assert get_colors(image) == [RED, RED, RED, RED, GREEN, BLUE]


def test_saved(tmp_path):
    """The image is in the .blend file, as Blender can't open it again."""
    path = tmp_path / "hull.iff"
    write_ilbm(path)
    image = addon_module("gen_material").load_image(str(path))
    assert image.packed_file
    name = image.name
    blend = str(tmp_path / "test.blend")
    bpy.data.libraries.write(blend, {image})
    bpy.data.images.remove(image)
    path.unlink()
    with bpy.data.libraries.load(blend) as (_, new):
        new.images = [name]
    assert get_colors(new.images[0])[3:] == [RED, GREEN, BLUE]


def test_values(tmp_path):
    """An image for values and one for colors are not the same."""
    path = tmp_path / "hull.iff"
    write_ilbm(path)
    load_image = addon_module("gen_material").load_image
    colors, values = load_image(str(path)), load_image(str(path), False)
    assert not colors.colorspace_settings.is_data
    assert values.colorspace_settings.is_data
    assert get_colors(values) == get_colors(colors)
    assert load_image(str(path)) == colors


def test_damaged(tmp_path, capfd):
    path = tmp_path / "bad.iff"
    path.write_bytes(chunk(b"FORM", b"ILBM" + chunk(b"BMHD", b"\0" * 4)))
    image = addon_module("gen_material").load_image(str(path))
    assert not image.size[0]
    assert "can't be read" in capfd.readouterr().out


def pack_planes(rows, depth):
    """Return the rows of bits for rows of numbers, of up to 16 pixels."""
    data = b""
    for row in rows:
        for plane in range(depth):
            bits = sum((x >> plane & 1) << (15 - i) for i, x in enumerate(row))
            data += struct.pack(">H", bits)
    return data


def read(rows, depth, *chunks, masking=0, body=None):
    """Return the colors of the first row of an image."""
    size = len(rows[0]), len(rows)
    head = struct.pack(">HHhhBBBxHBBhh", *size, 0, 0, depth, masking, 0, 0, 1, 1, *size)
    parts = [chunk(b"BMHD", head), *chunks]
    parts.append(chunk(b"BODY", body or pack_planes(rows, depth)))
    data = chunk(b"FORM", b"ILBM" + b"".join(parts))
    pixels = addon_module("ilbm").read_ilbm(data)
    return [tuple(int(x) for x in color) for color in pixels[0]]


def colors(*values):
    return chunk(b"CMAP", b"".join(bytes(x) for x in values))


def mode(value):
    return chunk(b"CAMG", struct.pack(">I", value))


def test_hold_and_modify():
    palette = colors((0, 0, 0), (17, 34, 51))
    # Red before any color, color 1, blue, green, and the palette's black again
    row = [0x2F, 0x01, 0x1F, 0x30, 0x00]
    expected = [(255, 0, 0), (17, 34, 51), (17, 34, 255), (17, 0, 255), (0, 0, 0)]
    # Each row starts with black.
    for rows in ([row], [row, row]):
        assert read(rows, 6, mode(0x800), palette) == [(*x, 255) for x in expected]


def test_hold_and_modify_8():
    row = [0x01, 0x40 | 63, 0x80 | 21]
    expected = [(1, 2, 3, 255), (1, 2, 255, 255), (85, 2, 255, 255)]
    assert read([row], 8, mode(0x800), colors((0, 0, 0), (1, 2, 3))) == expected


def test_half_bright():
    palette = colors(*[(i, 100, 201) for i in range(32)])
    expected = [(31, 100, 201, 255), (15, 50, 100, 255)]
    assert read([[31, 63]], 6, mode(0x80), palette) == expected
    # Some files don't have the mode.
    assert read([[31, 63]], 6, palette) == expected


@pytest.mark.parametrize("depth, alpha", [(24, 255), (32, 7)])
def test_true_color(depth, alpha):
    value = 200 | 100 << 8 | 50 << 16 | 7 << 24
    assert read([[value, 0]], depth)[0] == (200, 100, 50, alpha)


def test_mask():
    """The mask is one more plane, it isn't used."""
    body = pack_planes([[5], [6]], 3)
    palette = colors((0, 0, 0), (9, 9, 9), (3, 1, 2))
    assert read([[1], [2]], 2, palette, masking=1, body=body) == [(9, 9, 9, 255)]


def test_gray():
    assert read([[0, 128, 255]], 8) == [(x, x, x, 255) for x in (0, 128, 255)]


def test_old_palette():
    """Older files of the Amiga have 240 for white."""
    palette = colors((0, 0, 0), (240, 240, 16))
    assert read([[0, 1]], 1, mode(0), palette)[1] == (255, 255, 17, 255)
    # Files from other computers have the right colors.
    assert read([[0, 1]], 1, palette)[1] == (240, 240, 16, 255)


def test_photoshop():
    """Photoshop repeats a byte 129 times with 128, which should do nothing."""
    unpack = addon_module("ilbm").unpack
    assert unpack(b"\x80\7\1\5\6", 131) == b"\7" * 129 + b"\5\6"


def test_short_body():
    """What is missing has the first color."""
    palette = colors((1, 2, 3), (4, 5, 6))
    assert read([[1] * 16] * 2, 1, palette, body=b"\xff") == [
        *[(4, 5, 6, 255)] * 8,
        *[(1, 2, 3, 255)] * 8,
    ]
