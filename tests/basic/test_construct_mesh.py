"""Check the mesh data itself, which the reference blends do not compare."""

import math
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
    path,
    points,
    polygons,
    edge_weights=(),
    surf_tags=None,
    uvs=(),
    polygon_uvs=(),
    angles=(),
    polygon_type=b"FACE",
):
    """Write a one layer LWO2 file, with "Default" as its only surface.

    edge_weights holds (point, polygon, weight), as LightWave stores them.
    surf_tags holds a tag for each polygon: 0 is "Default", 1 is "Missing", and
    None leaves the polygon without one.
    uvs holds (point, u, v), and polygon_uvs (point, polygon, u, v).
    angles holds the smoothing angle of "Default", and of "Missing" if that has to
    be in the file too, in degrees.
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
    body += chunk(b"POLS", polygon_type + pols)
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
    for name, angle in zip((b"Default", b"Missing"), angles or [0], strict=False):
        sman = chunk(b"SMAN", struct.pack(">f", math.radians(angle)), ">H")
        body += chunk(b"SURF", name + b"\0\0\0" + sman)
    path.write_bytes(chunk(b"FORM", b"LWO2" + body))


def import_mesh(path, **options):
    delete_everything()
    ch = bpy.types.Scene.ch
    ch.cancel_search = True
    try:
        bpy.ops.import_scene.lwo(filepath=str(path), **options)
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


def bend(degrees):
    """Points and polygons of two squares, with this angle between them."""
    x, z = 1 + math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    points = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (x, 0, z), (x, 1, z)]
    return points, [(0, 1, 2, 3), (1, 4, 5, 2)]


def object_of(mesh):
    (ob,) = [ob for ob in bpy.data.objects if ob.data == mesh]
    return ob


def is_smooth(mesh):
    """Return whether the light goes on smoothly between the two squares."""
    (edge,) = [e for e in mesh.edges if tuple(sorted(e.vertices)) == (1, 2)]
    corners = zip(corner_normals(mesh), mesh.loops, strict=True)
    normals = [normal for normal, corner in corners if corner.vertex_index == 1]
    assert len(normals) == 2
    smooth = normals[0].angle(normals[1]) < 1e-3
    assert smooth != edge.use_edge_sharp or not mesh.polygons[0].use_smooth
    return smooth


@pytest.mark.parametrize(
    "degrees, angle, smooth",
    [
        (60, 89.5, True),
        (60, 60, True),
        (60, 45, False),
        (20, 15, False),
        (20, 0, False),
    ],
)
def test_smoothing_angle(tmp_path, degrees, angle, smooth):
    path = tmp_path / "bend.lwo"
    points, polygons = bend(degrees)
    write_lwo(path, points, polygons, angles=[angle])
    mesh = import_mesh(path)
    assert is_smooth(mesh) == smooth
    (modifier,) = object_of(mesh).modifiers
    # It splits the marked edges only, not those above an angle of its own.
    assert modifier.type == "EDGE_SPLIT"
    assert modifier.use_edge_sharp and not modifier.use_edge_angle


@pytest.mark.parametrize("angle, smooth", [(89.5, True), (30, False)])
def test_smoothing_angle_between_surfaces(tmp_path, angle, smooth):
    path = tmp_path / "bend.lwo"
    points, polygons = bend(60)
    write_lwo(path, points, polygons, surf_tags=[0, 1], angles=[89.5, angle])
    assert is_smooth(import_mesh(path)) == smooth


def test_smoothing_angle_of_subpatches(tmp_path):
    path = tmp_path / "subpatches.lwo"
    write_lwo(path, CUBE_POINTS, CUBE_POLYGONS, angles=[60], polygon_type=b"PTCH")
    # The cube is round once it is subdivided, so none of its edges are sharp.
    mesh = import_mesh(path)
    assert not any(e.use_edge_sharp for e in mesh.edges)
    ob = object_of(mesh)
    assert [m.type for m in ob.modifiers] == ["SUBSURF", "EDGE_SPLIT"]
    assert ob.modifiers[1].use_edge_angle
    assert ob.modifiers[1].split_angle == pytest.approx(math.radians(60))


def test_star_field(tmp_path):
    """Stars are polygons with a single point, Blender used to crash on them."""
    delete_everything()
    path = tmp_path / "stars.lwo"
    write_lwo(path, CUBE_POINTS, [(i,) for i in range(8)] + CUBE_POLYGONS[:1])
    assert bpy.ops.import_scene.lwo(filepath=str(path)) == {"FINISHED"}
    (me,) = bpy.data.meshes
    assert (len(me.vertices), len(me.polygons)) == (8, 1)
    delete_everything()


@pytest.mark.parametrize("short", [(8,), (8, 9)])
def test_hole_next_to_short_polygon(tmp_path, short):
    """A polygon with a hole uses points twice, it has to stay."""
    square = [(0, 0, 0), (3, 0, 0), (3, 3, 0), (0, 3, 0)]
    hole = [(1, 1, 0), (1, 2, 0), (2, 2, 0), (2, 1, 0)]
    other = [(5, 0, 0), (6, 0, 0), (6, 1, 0)]
    keyhole = (0, 1, 2, 3, 0, 4, 5, 6, 7, 4)
    path = tmp_path / "hole.lwo"
    write_lwo(
        path,
        square + hole + other,
        # The short one is first, so the numbers of the others change.
        [short, keyhole, (8, 9, 10)],
        surf_tags=[0, 0, 1],
        uvs=[(i, 0, 0) for i in range(11)],
        polygon_uvs=[(9, 2, 0.25, 0.75)],
    )
    mesh = import_mesh(path)

    areas = {0: 0.0, 1: 0.0}
    for polygon in mesh.polygons:
        areas[polygon.material_index] += polygon.area
    assert areas == pytest.approx({0: 8.0, 1: 0.5})

    uvs = mesh.uv_layers["UV"].data
    found = {loop.vertex_index: tuple(uvs[loop.index].uv) for loop in mesh.loops}
    assert found.pop(9) == (0.25, 0.75)
    assert set(found.values()) == {(0.0, 0.0)}


def test_polygon_with_two_points_is_an_edge(tmp_path):
    path = tmp_path / "edge.lwo"
    write_lwo(path, CUBE_POINTS, [(6, 7), CUBE_POLYGONS[0]])
    mesh = import_mesh(path)
    assert len(mesh.polygons) == 1
    assert (6, 7) in {tuple(sorted(edge.vertices)) for edge in mesh.edges}


@pytest.mark.parametrize(
    "hidden, names", [(False, ["Hull"]), (True, ["Hull", "Old Hull"])]
)
def test_background_layers(tmp_path, hidden, names):
    """LightWave 5 marks the active layers, the others are in the background."""
    body = chunk(b"SRFS", b"Default\0")
    for index, flags, name in ((1, 1, b"Hull\0\0"), (2, 0, b"Old Hull\0\0")):
        body += chunk(b"LAYR", struct.pack(">HH", index, flags) + name)
        body += chunk(b"PNTS", struct.pack(">9f", 0, 0, 0, 1, 0, 0, 0, 1, 0))
        body += chunk(b"POLS", struct.pack(">5h", 3, 0, 1, 2, 1))
    path = tmp_path / "layers.lwo"
    path.write_bytes(chunk(b"FORM", b"LWLO" + body))
    delete_everything()
    bpy.ops.import_scene.lwo(filepath=str(path), LOAD_HIDDEN=hidden)
    meshes = {ob.name: ob.data for ob in bpy.data.objects if ob.type == "MESH"}
    assert sorted(meshes) == names
    assert all(len(mesh.polygons) == 1 for mesh in meshes.values())


def test_doubled_polygon_with_a_hole(tmp_path):
    points = [(0, 0, 0), (3, 0, 0), (3, 3, 0), (0, 3, 0)]
    points += [(1, 1, 0), (1, 2, 0), (2, 2, 0), (2, 1, 0)]
    front = [0, 1, 2, 3, 0, 4, 5, 6, 7, 4]
    # The other side has its own points.
    back = [i + 8 for i in reversed(front)]
    path = tmp_path / "doubled.lwo"
    write_lwo(path, points * 2, [front, back])
    mesh = import_mesh(path)
    assert sum(polygon.area for polygon in mesh.polygons) == pytest.approx(8)


HEXAGON = [(0, 0, 0), (2, 0, 0), (3, 1, 0), (2, 2, 0), (0, 2, 0), (-1, 1, 0)]


@pytest.mark.parametrize("triangulate, sizes", [(False, [6]), (True, [3] * 4)])
def test_ngon(tmp_path, triangulate, sizes):
    path = tmp_path / "hexagon.lwo"
    write_lwo(path, HEXAGON, [range(6)], uvs=[(i, i / 8, 0) for i in range(6)])
    mesh = import_mesh(path, TRIANGULATE_NGONS=triangulate)
    assert [len(polygon.vertices) for polygon in mesh.polygons] == sizes
    for loop in mesh.loops:
        uv = mesh.uv_layers["UV"].data[loop.index].uv
        assert tuple(uv) == (loop.vertex_index / 8, 0)


def test_ngon_with_holes(tmp_path):
    """The parts have no hole, and no more edges than are needed."""
    points = [(0, 0, 0), (7, 0, 0), (7, 3, 0), (0, 3, 0)]
    for x in (1, 4):
        points += [(x, 1, 0), (x, 2, 0), (x + 2, 2, 0), (x + 2, 1, 0)]
    keyhole = (0, 4, 5, 6, 7, 4, 0, 1, 8, 9, 10, 11, 8, 1, 2, 3)
    path = tmp_path / "holes.lwo"
    write_lwo(path, points, [keyhole], uvs=[(i, i / 16, 0) for i in range(12)])
    mesh = import_mesh(path)

    assert sum(polygon.area for polygon in mesh.polygons) == pytest.approx(17)
    # Two holes need at least 3 parts, 14 triangles would fill it.
    assert 3 <= len(mesh.polygons) <= 5
    for polygon in mesh.polygons:
        assert len(set(polygon.vertices)) == len(polygon.vertices)
        assert polygon.normal.z == pytest.approx(mesh.polygons[0].normal.z)
    for loop in mesh.loops:
        uv = mesh.uv_layers["UV"].data[loop.index].uv
        assert tuple(uv) == (loop.vertex_index / 16, 0)


def test_bent_ngon_with_a_hole_keeps_its_shape(tmp_path):
    points = [(0, 0, 0), (3, 0, 0), (3, 3, 2), (0, 3, 0)]
    points += [(1, 1, 0), (1, 2, 0), (2, 2, 0), (2, 1, 0)]
    path = tmp_path / "bent.lwo"
    write_lwo(path, points, [(0, 1, 2, 3, 0, 4, 5, 6, 7, 4)])
    whole = import_mesh(path, TRIANGULATE_NGONS=True)
    area = sum(polygon.area for polygon in whole.polygons)
    mesh = import_mesh(path)
    assert sum(polygon.area for polygon in mesh.polygons) == pytest.approx(area)
