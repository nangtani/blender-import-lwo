"""Check the mesh data itself, which the reference blends do not compare."""

import struct

import bpy
import pytest
from blend_helper import delete_everything

VERT_NORMALS = "tests/assimp/src/LWO/LWO2/ModoExport_vertNormals.lwo"

CUBE_POINTS = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
CUBE_POLYGONS = [
    (0, 1, 3, 2),
    (4, 6, 7, 5),
    (0, 4, 5, 1),
    (2, 3, 7, 6),
    (0, 2, 6, 4),
    (1, 5, 7, 3),
]


def chunk(name, data, size=">I"):
    return name + struct.pack(size, len(data)) + data + b"\0" * (len(data) % 2)


def write_lwo(
    path, points, polygons, edge_weights=(), surf_tags=None, uvs=(), polygon_uvs=()
):
    """Write a one layer LWO2 file, with "Default" as its only surface.

    edge_weights holds (point, polygon, weight), as LightWave stores them.
    surf_tags holds a tag for each polygon: 0 is "Default", 1 is "Missing", and
    None leaves the polygon without one.
    uvs holds (point, u, v), and polygon_uvs (point, polygon, u, v).
    """
    surf_tags = surf_tags or [0] * len(polygons)
    pnts = b"".join(struct.pack(">fff", *p) for p in points)
    pols = b"".join(struct.pack(f">H{len(p)}H", len(p), *p) for p in polygons)
    ptag = b"".join(
        struct.pack(">HH", i, tag) for i, tag in enumerate(surf_tags) if tag is not None
    )
    body = chunk(b"TAGS", b"Default\0Missing\0")
    body += chunk(b"LAYR", struct.pack(">HHfff", 0, 0, 0, 0, 0) + b"Mesh\0\0")
    body += chunk(b"PNTS", pnts)
    body += chunk(b"POLS", b"FACE" + pols)
    body += chunk(b"PTAG", b"SURF" + ptag)
    if uvs:
        vmap = b"".join(struct.pack(">Hff", *uv) for uv in uvs)
        body += chunk(b"VMAP", b"TXUV\0\2UV\0\0" + vmap)
    if polygon_uvs:
        vmad = b"".join(struct.pack(">HHff", *uv) for uv in polygon_uvs)
        body += chunk(b"VMAD", b"TXUV\0\2UV\0\0" + vmad)
    if edge_weights:
        vmad = b"".join(struct.pack(">HHf", *w) for w in edge_weights)
        body += chunk(b"VMAD", b"WGHT\0\1Edge Weight\0" + vmad)
    body += chunk(b"SURF", b"Default\0\0\0")
    path.write_bytes(chunk(b"FORM", b"LWO2" + body))


def import_mesh(path):
    delete_everything()
    ch = bpy.types.Scene.ch
    ch.cancel_search = True
    try:
        bpy.ops.import_scene.lwo(filepath=str(path))
    finally:
        ch.cancel_search = False
    (mesh,) = bpy.data.meshes
    return mesh


def corner_normals(mesh):
    return [n.vector.copy() for n in mesh.corner_normals]


def edge_creases(mesh):
    values = [c.value for c in mesh.edge_creases.data]
    return {
        tuple(sorted(e.vertices)): v for e, v in zip(mesh.edges, values, strict=True)
    }


def test_vertex_normals_are_applied():
    mesh = import_mesh(VERT_NORMALS)
    assert mesh.has_custom_normals

    # One normal from the file, for the point at (0.482, 2.083, -1.05). The Y
    # axis is mirrored in the file.
    expected = (0.328164, 0.667983, -0.667913)
    normals = corner_normals(mesh)
    found = [normals[c.index] for c in mesh.loops if c.vertex_index == 78]
    assert found
    for normal in found:
        assert tuple(normal) == pytest.approx(expected, abs=1e-3)


def test_vertex_normals_face_outwards():
    mesh = import_mesh(VERT_NORMALS)
    normals = corner_normals(mesh)
    for polygon in mesh.polygons:
        for li in polygon.loop_indices:
            assert polygon.normal.dot(normals[li]) > 0


def test_edge_weights_are_applied(tmp_path):
    # A weight belongs to the edge between the point and the one after it.
    # Values outside 0 to 1 are limited, as Blender creases have that range.
    path = tmp_path / "edge_weights.lwo"
    weights = [(0, 0, 0.5), (3, 0, 1.0), (4, 1, 2.0), (7, 1, -1.0)]
    write_lwo(path, CUBE_POINTS, CUBE_POLYGONS, weights)

    creases = edge_creases(import_mesh(path))
    assert len(creases) == 12
    # Blender 3.3 stores a crease in one byte.
    expected = [0.0] * 9 + [0.5, 1.0, 1.0]
    assert sorted(creases.values()) == pytest.approx(expected, abs=1 / 255)


def test_repeated_points_do_not_hang(tmp_path):
    # interceptor_nacell_L.lwo has polygons like these, which made Blender 5.x
    # loop forever.
    path = tmp_path / "repeated_points.lwo"
    polygons = CUBE_POLYGONS + [(0, 1, 1, 0), (1, 1, 0, 0), (0, 1, 1, 3, 2, 2)]
    write_lwo(path, CUBE_POINTS, polygons)

    mesh = import_mesh(path)
    assert len(mesh.polygons) == 6


@pytest.mark.parametrize(
    "tag, name", [(1, "Missing"), (7, "Default.001"), (None, "Default.001")]
)
def test_missing_surface_gets_its_own_material(tmp_path, tag, name):
    # The file has no surface for tag 1, there is no tag 7 at all, and with None
    # the polygons have no tag.
    path = tmp_path / "missing_surface.lwo"
    write_lwo(path, CUBE_POINTS, CUBE_POLYGONS, surf_tags=[tag] * 3 + [0] * 3)

    mesh = import_mesh(path)
    assert len(mesh.polygons) == 6
    names = [mesh.materials[p.material_index].name for p in mesh.polygons]
    assert names == [name] * 3 + ["Default"] * 3


def test_cut_short_file_keeps_what_is_there(tmp_path):
    # The end is missing, from the middle of the surface of a polygon.
    path = tmp_path / "cut_short.lwo"
    write_lwo(path, CUBE_POINTS, CUBE_POLYGONS)
    data = path.read_bytes()
    path.write_bytes(data[: data.index(b"PTAG") + 26])

    mesh = import_mesh(path)
    assert len(mesh.vertices) == 8
    assert len(mesh.polygons) == 6


def test_lwob_curves_leave_the_polygons_alone(tmp_path):
    # Curves aren't imported, but they use the points and surfaces of the mesh.
    pnts = b"".join(struct.pack(">fff", *p) for p in CUBE_POINTS)
    pols = b"".join(struct.pack(">5Hh", 4, *p, 1) for p in CUBE_POLYGONS)
    body = chunk(b"SRFS", b"Body\0\0Line\0\0")
    body += chunk(b"PNTS", pnts)
    body += chunk(b"CRVS", struct.pack(">4HhH", 3, 0, 1, 3, 2, 0))
    body += chunk(b"POLS", pols)
    body += chunk(b"SURF", b"Body\0\0") + chunk(b"SURF", b"Line\0\0")
    path = tmp_path / "curves.lwo"
    path.write_bytes(chunk(b"FORM", b"LWOB" + body))

    mesh = import_mesh(path)
    assert len(mesh.polygons) == 6
    names = [mesh.materials[p.material_index].name for p in mesh.polygons]
    assert names == ["Body"] * 6


def test_polygon_uvs_replace_point_uvs(tmp_path):
    """At a seam a point has another UV in one of the polygons that share it."""
    path = tmp_path / "seam.lwo"
    points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (2, 0, 0), (2, 1, 0)]
    polygons = [(0, 1, 2, 3), (1, 4, 5, 2)]
    uvs = [(i, 0.125 * i, 0.5) for i in range(len(points))]
    write_lwo(path, points, polygons, uvs=uvs, polygon_uvs=[(1, 1, 1.0, 0.25)])

    mesh = import_mesh(path)
    (layer,) = mesh.uv_layers
    assert layer.name == "UV"
    for polygon in mesh.polygons:
        for i in polygon.loop_indices:
            point = mesh.loops[i].vertex_index
            expected = (0.125 * point, 0.5)
            if (point, polygon.index) == (1, 1):
                expected = (1.0, 0.25)
            assert tuple(layer.data[i].uv) == expected
