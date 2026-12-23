"""Check that the images on the color of a surface are connected and placed."""

import importlib
import os
import struct

import bpy
import pytest
from blend_helper import delete_everything
from lwo_helper import ImportFile
from mathutils import Euler, Matrix, Vector

LWO2 = "tests/assimp/src/LWO/LWO2/"
IMAGE = os.path.abspath(LWO2 + "boxuv.png")


def addon_module(name):
    # The name of the addon's package depends on how it was installed.
    package = type(bpy.types.Scene.ch).__module__
    return importlib.import_module(f"{package}.{name}")


def load_material(infile):
    delete_everything()
    importfile = ImportFile(infile, delimit="no blend")
    importfile.check_file()
    importfile.import_objects()
    return [m for m in bpy.data.materials if images_of(m)][0]


def images_of(material):
    return [n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"]


def base_color(material):
    nodes = material.node_tree.nodes
    (shader,) = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
    return shader.inputs["Base Color"]


def source(socket):
    """Return the node that is connected to an input."""
    (link,) = socket.links
    return link.from_node


def make_texture(**kwargs):
    texture = addon_module("lwo_strut.lwoBase")._surf_texture()
    texture.image = IMAGE
    texture.wrap = (1, 1)
    for k, v in kwargs.items():
        setattr(texture, k, v)
    return texture


def make_material(*textures):
    delete_everything()
    surf = addon_module("lwo_strut.lwoBase")._obj_surf()
    surf.name = "Test"
    surf.colr = (1.0, 0.0, 0.0)
    surf.textures = {"COLR": list(textures)}
    return addon_module("gen_material").lwo2cycles(surf).mat


def place(node, point):
    """Return the coordinates that a point of the object has in the image."""
    center = source(node.inputs["Vector"])
    mapping = source(center.inputs["Vector"])
    assert source(mapping.inputs["Vector"]).type == "TEX_COORD"

    def value(n, name):
        return n.inputs[name].default_value

    assert mapping.vector_type == "TEXTURE"
    v = Vector(point) - Vector(value(mapping, "Location"))
    v = Euler(value(mapping, "Rotation")).to_matrix().inverted() @ v
    v = Vector(a / b for a, b in zip(v, value(mapping, "Scale"), strict=True))
    v = Euler(value(center, "Rotation")).to_matrix() @ v
    return tuple(v + Vector(value(center, "Location")))


@pytest.mark.parametrize(
    "infile, uvname",
    [
        (LWO2 + "boxuv.lwo", None),
        (LWO2 + "MappingModes/earth_uv_cylindrical_y.lwo", "TextureUVMap"),
        ("tests/basic/src/LWO3/box/box1-uv.lwo", "Texture"),
    ],
)
def test_uv_image(infile, uvname):
    material = load_material(infile)
    image = source(base_color(material))
    assert image.type == "TEX_IMAGE"
    assert image.image.size[0] > 0
    uv_map = source(image.inputs["Vector"])
    assert uv_map.type == "UVMAP"
    names = {m.name for mesh in bpy.data.meshes for m in mesh.uv_layers}
    assert uv_map.uv_map in names
    if uvname:
        assert uv_map.uv_map == uvname


# The center is (-0.55, 0.2, 0) in LightWave, and the size (5.7, 5.3, 5.7).
@pytest.mark.parametrize(
    "axis, right, up",
    [
        ("x", (0, 2.85, 0), (0, 0, 2.65)),
        ("y", (2.85, 0, 0), (0, 2.85, 0)),
        ("z", (2.85, 0, 0), (0, 0, 2.65)),
    ],
)
def test_planar_image(axis, right, up):
    material = load_material(f"{LWO2}MappingModes/earth_planar_{axis}.lwo")
    image = source(base_color(material))
    assert image.projection == "FLAT"
    center = Vector((-0.55, 0, 0.2))
    assert place(image, center)[:2] == pytest.approx((0.5, 0.5), abs=1e-5)
    corner = center + Vector(right) + Vector(up)
    assert place(image, corner)[:2] == pytest.approx((1, 1), abs=1e-5)


@pytest.mark.parametrize("mode, name", [(1, "TUBE"), (2, "SPHERE")])
@pytest.mark.parametrize("axis, up", [(0, (1, 0, 0)), (1, (0, 0, 1)), (2, (0, 1, 0))])
def test_wrapped_image(mode, name, axis, up):
    texture = make_texture(projection=mode, axis=axis)
    texture.position.size = (1.0, 1.0, 1.0, 0)
    image = source(base_color(make_material(texture)))
    assert image.projection == name
    # Blender wraps the image around Z.
    assert place(image, up) == pytest.approx((0.5, 0.5, 1.5), abs=1e-5)
    # The image would be mirrored if it isn't only turned.
    axes = [Vector(place(image, p)) for p in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    half = Vector((0.5, 0.5, 0.5))
    assert Matrix([a - half for a in axes]).determinant() == pytest.approx(1)


def test_rotated_image():
    # A heading of 90 degrees turns LightWave's Z, Blender's Y, to X.
    texture = make_texture(projection=0, axis=2)
    texture.position.size = (1.0, 1.0, 1.0, 0)
    texture.position.rota = (1.5707963, 0.0, 0.0, 0)
    image = source(base_color(make_material(texture)))
    assert place(image, (0, -0.5, 0.25))[:2] == pytest.approx((1, 0.75), abs=1e-5)


def test_layers():
    material = make_material(
        make_texture(ordinal=b"\x90", opac=0.25, opactype=7),
        make_texture(ordinal=b"\x80", nega=1),
        make_texture(enab=0),
        make_texture(channel="TRNL"),
        make_texture(type="PROC"),
    )
    assert len(images_of(material)) == 2
    top = source(base_color(material))
    assert top.type == "MIX"
    assert top.blend_type == "ADD"
    assert top.inputs[0].default_value == 0.25
    below, above = (i for i in top.inputs if i.type == "RGBA")
    assert source(below).type == "INVERT"
    assert source(above).type == "TEX_IMAGE"


@pytest.mark.parametrize("wrap", [(0, 0), (1, 1)])
def test_alpha_layer(wrap):
    """It only cuts out the layer that is just below it."""
    material = make_material(
        make_texture(ordinal=b"\x80"),
        make_texture(ordinal=b"\x90", opac=0.5, wrap=wrap),
        make_texture(ordinal=b"\xa0", opactype=5, nega=1),
    )
    assert len(images_of(material)) == 3
    mix = source(base_color(material))
    below, above = (i for i in mix.inputs if i.type == "RGBA")
    assert source(below).type == source(above).type == "TEX_IMAGE"
    factor = source(mix.inputs[0])
    mask = source(factor.inputs[0])
    assert mask.type == "INVERT"
    assert source(mask.inputs["Color"]).image.colorspace_settings.is_data
    if wrap == (0, 0):
        factor = source(factor.inputs[1])
        assert source(factor.inputs[0]) == source(above)
    assert factor.inputs[1].default_value == 0.5


def test_image_that_is_not_repeated():
    material = make_material(make_texture(wrap=(0, 0), opac=0.5))
    mix = source(base_color(material))
    below, above = (i for i in mix.inputs if i.type == "RGBA")
    assert tuple(below.default_value)[:3] == (1.0, 0.0, 0.0)
    assert source(above).extension == "CLIP"
    factor = source(mix.inputs[0])
    assert factor.inputs[1].default_value == 0.5
    assert source(factor.inputs[0]) == source(above)


@pytest.mark.parametrize("kwargs", [{"projection": 4}, {"opactype": 5}, {"image": ""}])
def test_image_that_is_not_supported(kwargs, tmp_path):
    if "image" in kwargs:
        path = tmp_path / "broken.png"
        path.write_text("not an image")
        kwargs = {"image": str(path)}
    material = make_material(make_texture(**kwargs))
    assert len(images_of(material)) == 1
    assert not base_color(material).is_linked


def test_lwob_image():
    texture = addon_module("lwo_strut.LWO1")._surf_texture_5()
    texture.channel = "COLR"
    texture.name = "Planar Image Map"
    texture.image = IMAGE
    texture.flags = 2
    texture.size = (2.0, 1.0, 4.0)
    texture.cntr = (1.0, 0.0, 0.0)
    image = source(base_color(make_material(texture)))
    assert place(image, (2, 2, 0))[:2] == pytest.approx((1, 1), abs=1e-5)


def chunk(name, data, size=">I"):
    return name + struct.pack(size, len(data)) + data + b"\0" * (len(data) % 2)


def write_layers(path, *pivots):
    """Write a layer for each pivot, with a triangle and the same planar image."""
    points = ((3, 4, 5), (4, 4, 5), (4, 5, 5))  # The same place in all layers.
    body = chunk(b"TAGS", b"Default\0")
    for i, pivot in enumerate(pivots):
        body += chunk(b"LAYR", struct.pack(">HHfff", i, 0, *pivot) + b"%d\0" % i)
        body += chunk(b"PNTS", b"".join(struct.pack(">fff", *p) for p in points))
        body += chunk(b"POLS", b"FACE" + struct.pack(">4H", 3, 0, 1, 2))
        body += chunk(b"PTAG", b"SURF" + struct.pack(">HH", 0, 0))
    still = chunk(b"STIL", os.fsencode(IMAGE) + b"\0", ">H")
    body += chunk(b"CLIP", struct.pack(">I", 1) + still)
    header = b"\x80\0" + chunk(b"CHAN", b"COLR", ">H")
    center = chunk(b"CNTR", struct.pack(">fffH", 3, 4, 5, 0), ">H")
    blok = chunk(b"IMAP", header, ">H") + chunk(b"TMAP", center, ">H")
    blok += chunk(b"PROJ", struct.pack(">H", 0), ">H")
    blok += chunk(b"AXIS", struct.pack(">H", 2), ">H")
    blok += chunk(b"IMAG", struct.pack(">H", 1), ">H")
    surf = b"Default\0\0\0" + chunk(b"BLOK", blok, ">H")
    path.write_bytes(chunk(b"FORM", b"LWO2" + body + chunk(b"SURF", surf)))


@pytest.mark.parametrize(
    "pivots", [[(1, 2, 3)], [(0, 0, 0), (1, 2, 3)], [(1, 2, 3), (7, 8, 9)]]
)
def test_projected_image_ignores_the_pivot(tmp_path, pivots):
    path = tmp_path / "pivots.lwo"
    write_layers(path, *pivots)
    material = load_material(str(path))
    center = source(source(base_color(material)).inputs["Vector"])
    mapping = source(center.inputs["Vector"])
    (link,) = mapping.inputs["Vector"].links
    assert link.from_node.type == "ATTRIBUTE"
    assert link.from_socket.name == "Vector"
    # The first point is at the center of the image. Y and Z are swapped.
    assert tuple(mapping.inputs["Location"].default_value) == (3, 5, 4)
    meshes = [ob.data for ob in bpy.data.objects if ob.type == "MESH"]
    assert len(meshes) == len(pivots)
    for mesh in meshes:
        positions = mesh.attributes[link.from_node.attribute_name]
        assert tuple(positions.data[0].vector) == (3, 5, 4)


def test_projected_image_without_a_pivot(tmp_path):
    path = tmp_path / "no_pivot.lwo"
    write_layers(path, (0, 0, 0))
    image = source(base_color(load_material(str(path))))
    assert place(image, (3, 5, 4))[:2] == pytest.approx((0.5, 0.5))
    assert not any("lwo_position" in mesh.attributes for mesh in bpy.data.meshes)
