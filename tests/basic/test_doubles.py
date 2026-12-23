"""Check that polygons that are in a file twice are only imported once."""

import struct

import bpy
import pytest
from blend_helper import delete_everything

SQUARE = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
FRONT, BACK = (0, 1, 2, 3), (7, 6, 5, 4)


def chunk(name, data):
    return name + struct.pack(">I", len(data)) + data + b"\0" * (len(data) % 2)


def text(name):
    data = name.encode() + b"\0"
    return data + b"\0" * (len(data) % 2)


def vmap(kind, size, name, values):
    """Return a map, values has the ones of each point."""
    data = kind + struct.pack(">H", size) + text(name)
    for point, value in values.items():
        data += struct.pack(f">H{size}f", point, *value)
    return chunk(b"VMAP", data)


@pytest.fixture
def load(tmp_path):
    delete_everything()

    def run(points, polygons, maps=(), surfaces=(0, 0)):
        data = chunk(b"TAGS", text("Front") + text("Back"))
        data += chunk(b"LAYR", struct.pack(">HHfff", 0, 0, 0, 0, 0) + text(""))
        data += chunk(b"PNTS", b"".join(struct.pack(">fff", *x) for x in points))
        data += b"".join(maps)
        faces = b"".join(struct.pack(f">H{len(x)}H", len(x), *x) for x in polygons)
        data += chunk(b"POLS", b"FACE" + faces)
        tags = b"".join(struct.pack(">HH", i, x) for i, x in enumerate(surfaces))
        data += chunk(b"PTAG", b"SURF" + tags)
        for name in ("Front", "Back"):
            data += chunk(b"SURF", text(name) + text(""))
        path = tmp_path / "Sheet.lwo"
        path.write_bytes(chunk(b"FORM", b"LWO2" + data))
        bpy.ops.import_scene.lwo(filepath=str(path))
        return bpy.data.objects["Sheet"].data

    yield run
    delete_everything()


@pytest.mark.parametrize("second", [BACK, (4, 5, 6, 7), (5, 6, 7, 4)])
def test_same(load, second):
    mesh = load(SQUARE * 2, [FRONT, second])
    assert len(mesh.polygons) == 1
    # Other things have the numbers of the points.
    assert len(mesh.vertices) == 8
    assert len(mesh.edges) == 4


def test_neighbor(load):
    """Only the copy goes, not what it shares its edges with."""
    points = [*SQUARE, *SQUARE, (2, 0, 0), (2, 1, 0)]
    mesh = load(points, [FRONT, BACK, (5, 8, 9, 6)], surfaces=(0, 0, 0))
    assert len(mesh.polygons) == 2
    assert len(mesh.edges) == 8


def test_other_place(load):
    moved = [(x, y, 1e-4) for x, y, _ in SQUARE]
    assert len(load([*SQUARE, *moved], [FRONT, BACK]).polygons) == 2


def test_other_surface(load):
    assert len(load(SQUARE * 2, [FRONT, BACK], surfaces=(0, 1)).polygons) == 2


@pytest.mark.parametrize("kind, size", [(b"TXUV", 2), (b"WGHT", 1), (b"MORF", 3)])
@pytest.mark.parametrize("is_same", [True, False])
def test_maps(load, kind, size, is_same):
    """A map can make the sides look different, or move them apart."""
    values = {i: [x + y / 2 + 0.25] * size for i, (x, y, _) in enumerate(SQUARE * 2)}
    if not is_same:
        values[7] = [0.9] * size
    mesh = load(SQUARE * 2, [FRONT, BACK], [vmap(kind, size, "Map", values)])
    assert len(mesh.polygons) == (1 if is_same else 2)
