"""Check the UV maps that are made from projected images."""

import math
import os
import struct

import bpy
import pytest
from blend_helper import delete_everything

MODES = "tests/assimp/src/LWO/LWO2/MappingModes/"
IMAGE = os.path.abspath("tests/assimp/src/LWO/LWO2/boxuv.png")
PLANAR, CYLINDRICAL, SPHERICAL, CUBIC = range(4)

SQUARE = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
# Around the Y axis of LightWave, with the seam in the middle of a side.
BOX = [(x, y, z) for y in (-0.5, 0.5) for x, z in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
SIDES = [(i, (i + 1) % 4, (i + 1) % 4 + 4, i + 4) for i in range(4)]


def chunk(name, data, size=">I"):
    return name + struct.pack(size, len(data)) + data + b"\0" * (len(data) % 2)


def image(mode, axis=2, size=1.0, center=0.0, wrap=1, channel=b"COLR", repeat=None):
    """Return an image of a surface, center is along the X axis."""
    head = b"\x80\0" + chunk(b"CHAN", channel, ">H")
    place = chunk(b"CNTR", struct.pack(">fffH", center, 0, 0, 0), ">H")
    place += chunk(b"SIZE", struct.pack(">fffH", size, size, size, 0), ">H")
    data = chunk(b"IMAP", head, ">H") + chunk(b"TMAP", place, ">H")
    data += chunk(b"PROJ", struct.pack(">H", mode), ">H")
    data += chunk(b"AXIS", struct.pack(">H", axis), ">H")
    data += chunk(b"IMAG", struct.pack(">H", 1), ">H")
    data += chunk(b"WRAP", struct.pack(">HH", wrap, wrap), ">H")
    for name, value in zip((b"WRPW", b"WRPH"), repeat or (), strict=False):
        data += chunk(name, struct.pack(">fH", value, 0), ">H")
    return chunk(b"BLOK", data, ">H")


@pytest.fixture
def load(tmp_path):
    delete_everything()

    def run(points, polygons, *surfaces, maps=(), pivots=((0, 0, 0),), **options):
        """Import a file with these layers, the polygons take turns with surfaces."""
        names = [b"S%d\0\0" % i for i in range(len(surfaces))]
        body = chunk(b"TAGS", b"".join(names))
        for i, pivot in enumerate(pivots):
            layer = struct.pack(">HHfff", i, 0, *pivot) + b"L%d\0\0" % i
            body += chunk(b"LAYR", layer)
            body += chunk(b"PNTS", b"".join(struct.pack(">fff", *p) for p in points))
            for name in maps:
                text = name + b"\0" * (2 - len(name) % 2)
                value = struct.pack(">Hff", 0, 1, 1)
                body += chunk(b"VMAP", b"TXUV\0\2" + text + value)
            data = b"".join(struct.pack(f">H{len(p)}H", len(p), *p) for p in polygons)
            body += chunk(b"POLS", b"FACE" + data)
            tags = [
                struct.pack(">HH", j, j % len(surfaces)) for j in range(len(polygons))
            ]
            body += chunk(b"PTAG", b"SURF" + b"".join(tags))
        still = chunk(b"STIL", os.fsencode(IMAGE) + b"\0", ">H")
        body += chunk(b"CLIP", struct.pack(">I", 1) + still)
        for name, images in zip(names, surfaces, strict=True):
            body += chunk(b"SURF", name + b"\0\0" + b"".join(images))
        path = tmp_path / "test.lwo"
        path.write_bytes(chunk(b"FORM", b"LWO2" + body))
        options.setdefault("PROJECTIONS_TO_UV", True)
        bpy.ops.import_scene.lwo(filepath=str(path), **options)
        return [ob.data for ob in bpy.data.objects if ob.type == "MESH"]

    yield run
    delete_everything()


def textures(material):
    return [n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"]


def source(node):
    (link,) = node.inputs["Vector"].links
    return link.from_node


def get_uvs(mesh, polygon, name="Projection 1"):
    data = mesh.uv_layers[name].data
    return [tuple(data[i].uv) for i in mesh.polygons[polygon].loop_indices]


def test_off(load):
    (mesh,) = load(SQUARE, [range(4)], [image(PLANAR)], PROJECTIONS_TO_UV=False)
    assert not mesh.uv_layers
    (texture,) = textures(mesh.materials[0])
    assert source(texture).type == "MAPPING"


def test_planar(load):
    (mesh,) = load(SQUARE, [range(4)], [image(PLANAR, size=2.0, center=1.0)])
    uvs = get_uvs(mesh, 0)
    for index, (u, v) in zip(mesh.polygons[0].vertices, uvs, strict=True):
        x, _, z = mesh.vertices[index].co
        assert (u, v) == pytest.approx(((x - 1) / 2 + 0.5, z / 2 + 0.5))
    material = mesh.materials[0]
    (texture,) = textures(material)
    assert source(texture).type == "UVMAP"
    assert source(texture).uv_map == "Projection 1"
    kinds = {node.type for node in material.node_tree.nodes}
    assert not kinds & {"MAPPING", "TEX_COORD"}


@pytest.mark.parametrize("mode", [CYLINDRICAL, SPHERICAL])
def test_seam(load, mode):
    (mesh,) = load(BOX, SIDES, [image(mode, axis=1)])
    widths = []
    for i in range(4):
        us = [u for u, _ in get_uvs(mesh, i)]
        widths.append(max(us) - min(us))
    # Each side has a quarter of the image, the one on the seam too.
    assert widths == pytest.approx([0.25] * 4, abs=1e-5)


def test_point_on_the_axis(load):
    points = [(0, 0.5, 0), (-1, -0.5, 1), (1, -0.5, 1)]
    (mesh,) = load(points, [range(3)], [image(CYLINDRICAL, axis=1)])
    uvs = dict(zip(mesh.polygons[0].vertices, get_uvs(mesh, 0), strict=True))
    assert uvs[0][0] == pytest.approx((uvs[1][0] + uvs[2][0]) / 2)


def test_cubic(load):
    points = [(x - 0.5, y - 0.5, z - 0.5) for x, y, z in SQUARE]
    points += [(x, y, 0.5) for x, y, _ in points]
    polygons = [(0, 1, 2, 3), (5, 4, 7, 6), (4, 0, 3, 7), (1, 5, 6, 2), (3, 2, 6, 7)]
    (mesh,) = load(points, polygons, [image(CUBIC)])
    for i in range(len(polygons)):
        corners = {(round(u), round(v)) for u, v in get_uvs(mesh, i)}
        assert corners == {(0, 0), (1, 0), (1, 1), (0, 1)}


def test_surfaces_share_a_uv_map(load):
    surfaces = [image(PLANAR)], [image(PLANAR, size=2.0), image(CUBIC, channel=b"DIFF")]
    points = [*SQUARE, *((x, y, 1) for x, y, _ in SQUARE)]
    (mesh,) = load(points, [range(4), range(4, 8)], *surfaces)
    assert mesh.uv_layers.keys() == ["Projection 1", "Projection 2"]


def test_same_projection_twice(load):
    images = [image(PLANAR), image(PLANAR, channel=b"BUMP")]
    (mesh,) = load(SQUARE, [range(4)], images)
    assert len(textures(mesh.materials[0])) == 2
    assert mesh.uv_layers.keys() == ["Projection 1"]


def test_layers_with_pivots(load):
    meshes = load(SQUARE, [range(4)], [image(PLANAR)], pivots=[(0, 0, 0), (1, 2, 3)])
    assert len(meshes) == 2
    a, b = (sorted(get_uvs(mesh, 0)) for mesh in meshes)
    for first, second in zip(a, b, strict=True):
        assert first == pytest.approx(second)


def test_name_that_is_used(load):
    (mesh,) = load(SQUARE, [range(4)], [image(PLANAR)], maps=[b"Projection 1"])
    assert (1, 1) in get_uvs(mesh, 0, "Projection 1")
    (texture,) = textures(mesh.materials[0])
    assert source(texture).uv_map == "LightWave Projection 1"
    assert "LightWave Projection 1" in mesh.uv_layers


def test_too_many_uv_maps(load, capfd):
    maps = [b"Map%d" % i for i in range(7)]
    images = [image(PLANAR), image(PLANAR, size=2.0, channel=b"DIFF")]
    (mesh,) = load(SQUARE, [range(4)], images, maps=maps)
    assert len(mesh.uv_layers) == 8
    kinds = sorted(source(x).type for x in textures(mesh.materials[0]))
    assert kinds == ["MAPPING", "UVMAP"]
    assert "too many UV maps" in capfd.readouterr().out


@pytest.mark.parametrize("size, kind", [(1.0, "UVMAP"), (0.5, "MAPPING")])
def test_image_that_is_not_repeated(load, size, kind):
    """The polygon on the seam needs the start of the image after its end."""
    (mesh,) = load(BOX, SIDES, [image(CYLINDRICAL, axis=1, size=size, wrap=0)])
    (texture,) = textures(mesh.materials[0])
    assert source(texture).type == kind
    assert texture.extension == ("REPEAT" if kind == "UVMAP" else "CLIP")


def test_existing_material_does_not_change(load):
    load(SQUARE, [range(4)], [image(PLANAR)], PROJECTIONS_TO_UV=False)
    (material,) = [m for m in bpy.data.materials if textures(m)]
    load(SQUARE, [range(4)], [image(PLANAR)], USE_EXISTING_MATERIALS=True)
    (texture,) = textures(material)
    assert source(texture).type == "MAPPING"


@pytest.mark.parametrize("name", ["cylindrical_y", "spherical_z"])
def test_whole_sphere(name):
    delete_everything()
    path = f"{MODES}earth_{name}.lwo"
    bpy.ops.import_scene.lwo(filepath=path, PROJECTIONS_TO_UV=True)
    (mesh,) = [m for m in bpy.data.meshes if m.uv_layers]
    wide = 0
    for i in range(len(mesh.polygons)):
        us = [u for u, _ in get_uvs(mesh, i)]
        wide += max(us) - min(us) > 0.5
    # Only polygons that the axis goes through can be, there is one at each end.
    assert wide <= 2
    delete_everything()


def test_scene(tmp_path):
    delete_everything()
    path = tmp_path / "test.lws"
    item = os.path.abspath(f"{MODES}earth_planar_x.lwo")
    path.write_text(f"LWSC\n3\n\nLoadObjectLayer 1 {item}\n")
    bpy.ops.import_scene.lws(filepath=str(path), PROJECTIONS_TO_UV=True)
    assert any("Projection 1" in mesh.uv_layers for mesh in bpy.data.meshes)
    delete_everything()


# Images that are repeated around an axis
REPEAT = (3.5, 2.0)
POINTS = [(0.5, 0.2, 0.3), (-0.4, 0.3, 0.1), (0.2, -0.3, -0.5), (-0.3, -0.1, -0.2)]


def expected(mode, axis, point):
    """Return the place in the image, as LightWave calculates it.

    This is what the sample of NewTek's SDK for reading objects does. The height
    starts at the top there.
    """
    x, y, z = point
    x, y, z = [(z, x, -y), (-x, y, z), (-x, z, -y)][axis]
    heading = -math.atan2(x, z) % math.tau
    u = (1 - heading / math.tau) * REPEAT[0] % 1
    if mode == CYLINDRICAL:
        return u, (y + 0.5) % 1
    down = 0.5 - math.atan2(y, math.hypot(x, z)) / math.pi
    return u, 1 - down * REPEAT[1] % 1


def is_same(a, b):
    """Return whether two places are the same in an image that is repeated."""
    return all(abs((x - y + 0.5) % 1 - 0.5) < 2e-3 for x, y in zip(a, b, strict=True))


def around(point):
    """Return the corners of a small square, that is seen from above."""
    x, y, z = point
    d = 1e-4
    return [(x - d, y, z - d), (x - d, y, z + d), (x + d, y, z + d), (x + d, y, z - d)]


def render_vector(mesh, point, path):
    """Return the vector that the image of the material has at a point."""
    scene = bpy.context.scene
    tree = mesh.materials[0].node_tree
    (texture,) = textures(mesh.materials[0])
    emission = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(
        texture.inputs["Vector"].links[0].from_socket, emission.inputs["Color"]
    )
    output = next(x for x in tree.nodes if x.type == "OUTPUT_MATERIAL")
    tree.links.new(emission.outputs[0], output.inputs["Surface"])
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 1e-4
    camera.location = (point[0], point[2], point[1] + 1)
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 4
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    result = bpy.data.images.load(str(path))
    pixels = tuple(result.pixels[:2])
    bpy.data.images.remove(result)
    return pixels


@pytest.mark.parametrize("axis", range(3))
@pytest.mark.parametrize("mode", [CYLINDRICAL, SPHERICAL])
def test_place(load, tmp_path, mode, axis):
    """The nodes and the UV maps have to give the same as LightWave."""
    surface = [image(mode, axis=axis, repeat=REPEAT)]
    engine = bpy.context.scene.render.engine
    for point in POINTS:
        wanted = expected(mode, axis, point)
        for uv_maps in (False, True):
            delete_everything()
            (mesh,) = load(
                around(point), [range(4)], surface, PROJECTIONS_TO_UV=uv_maps
            )
            if uv_maps:
                assert is_same(get_uvs(mesh, 0)[0], wanted)
            else:
                assert is_same(render_vector(mesh, point, tmp_path / "a.exr"), wanted)
    bpy.context.scene.render.engine = engine


def test_no_repeats(load):
    """Blender's own projection is used if it can be."""
    surface = [image(CYLINDRICAL, axis=1, repeat=(1.0, 1.0))]
    points = around(POINTS[0])
    (mesh,) = load(points, [range(4)], surface, PROJECTIONS_TO_UV=False)
    (texture,) = textures(mesh.materials[0])
    assert texture.projection == "TUBE"
    assert source(texture).type == "MAPPING"


def test_one_group(load):
    """All of the images share the nodes."""
    images = [image(SPHERICAL, repeat=(2, 1)), image(SPHERICAL, repeat=(3, 1))]
    points = around(POINTS[0])
    (mesh,) = load(points, [range(4)], images, PROJECTIONS_TO_UV=False)
    groups = [source(x) for x in textures(mesh.materials[0])]
    assert len({x.node_tree for x in groups}) == 1
    widths = sorted(x.inputs["Width"].default_value for x in groups)
    assert widths == [2, 3]
