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
