"""Check the nodes of gradient layers, and what they look like in a render."""

import importlib
import math
from types import SimpleNamespace

import bpy
import pytest
from blend_helper import delete_everything
from mathutils import Matrix

LINEAR, SPLINE, STEP = range(3)
ALPHA = 5
# A value that goes from 0 to 1, as the keys of a gradient
UP = [(0.0, 0.0), (1.0, 1.0)]


def addon_module(name):
    # The name of the addon's package depends on how it was installed.
    package = type(bpy.types.Scene.ch).__module__
    return importlib.import_module(f"{package}.{name}")


def layer(channel, kind, **details):
    texture = addon_module("lwo_strut.lwoBase")._surf_texture()
    texture.type, texture.channel = kind, channel
    for name, detail in details.items():
        setattr(texture, name, detail)
    return texture


def gradient(channel, parameter, keys, mode=LINEAR, **details):
    """Return a gradient layer, a key is (input, value) or (input, color, opacity)."""
    found = []
    for place, value, *opacity in keys:
        color = value if isinstance(value, tuple) else (value,) * 3
        found.append((place, (*color, *(opacity or [1.0]))))
    modes = mode if isinstance(mode, tuple) else (mode,) * len(keys)
    details = {"inam": "(none)"} | details
    return layer(channel, "GRAD", pnam=parameter, fkey=found, ikey=modes, **details)


def plain(channel, *value, **details):
    details = {"func": "Value", "func_data": b"", "valu": value} | details
    return layer(channel, "PROC", **details)


def make(*textures, **values):
    delete_everything()
    surf = addon_module("lwo_strut.lwoBase")._obj_surf()
    surf.name = "Surface"
    for name, value in values.items():
        setattr(surf, name, value)
    for index, texture in enumerate(textures):
        texture.ordinal = bytes([0x80 + index])
        surf.textures.setdefault(texture.channel, []).append(texture)
    return addon_module("gen_material").lwo2cycles(surf).mat


def find(material, kind):
    return [n for n in material.node_tree.nodes if n.type == kind]


def render(material, path, angle=0.0, weight=None):
    """Return the color of a square that is turned around X, seen from above."""
    scene = bpy.context.scene
    mesh = bpy.data.meshes.new("Floor")
    points = [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]
    mesh.from_pydata(points, [], [range(4)])
    mesh.materials.append(material)
    ob = bpy.data.objects.new("Floor", mesh)
    ob.matrix_world = Matrix.Rotation(math.radians(angle), 4, "X")
    if weight is not None:
        ob.vertex_groups.new(name="Dirt").add(range(4), weight, "REPLACE")
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 0.01
    camera.location = (0, 0, 3)
    for x in (ob, camera):
        scene.collection.objects.link(x)
    before = scene.render.engine, scene.world
    scene.camera, scene.world = camera, None
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 4
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    scene.render.engine, scene.world = before
    image = bpy.data.images.load(str(path))
    color = tuple(image.pixels[:3])
    bpy.data.images.remove(image)
    return color


# Without a light only the luminosity is seen.
GLOWING = {"diff": 0.0, "spec": 0.0, "lumi": 1.0}


@pytest.mark.parametrize(
    "parameter, keys, angle, expected",
    [
        ("Incidence Angle", [(0.0, 0.0), (90.0, 1.0)], 0, 1.0),
        ("Incidence Angle", [(0.0, 0.0), (90.0, 1.0)], 60, 1 / 3),
        ("Slope", UP, 0, 0.0),
        ("Slope", UP, 60, 0.5),
        ("Distance to Camera", [(1.0, 0.0), (5.0, 1.0)], 0, 0.5),
        # Past the last key it keeps that value, which can be more than 100%.
        ("Distance to Camera", [(0.0, 0.0), (2.0, 1.5)], 0, 1.5),
    ],
)
def test_input(tmp_path, parameter, keys, angle, expected):
    material = make(gradient("LUMI", parameter, keys), **GLOWING)
    color = render(material, tmp_path / "out.exr", angle)
    assert color == pytest.approx((expected,) * 3, abs=0.01)


@pytest.mark.parametrize("weight, expected", [(0.25, 0.625), (None, 0.5)])
def test_weight_map(tmp_path, weight, expected):
    """An object without the weight map has a weight of 0."""
    texture = gradient("LUMI", "Weight Map", [(-1.0, 0.0), (1.0, 1.0)], inam="Dirt")
    color = render(make(texture, **GLOWING), tmp_path / "out.exr", weight=weight)
    assert color == pytest.approx((expected,) * 3, abs=0.01)


@pytest.mark.parametrize("has_layer", [True, False])
def test_previous_layer(tmp_path, has_layer):
    """The brightness of the layer below, or of the surface, gets another color."""
    layers = [plain("COLR", 0.5, 0.5, 0.5)] if has_layer else []
    layers.append(
        gradient("COLR", "Previous Layer", [(0.0, (1, 0, 0)), (1.0, (0, 0, 1))])
    )
    below = (0.0, 0.0, 0.0) if has_layer else (0.5, 0.5, 0.5)
    color = render(make(*layers, colr=below, **GLOWING), tmp_path / "out.exr")
    assert color == pytest.approx((0.5, 0.0, 0.5), abs=0.01)


def test_opacity_of_keys(tmp_path):
    """What is below shows through a key that isn't opaque."""
    texture = gradient("COLR", "Slope", [(0.0, (1, 0, 0), 0.25)], opac=0.5)
    material = make(texture, colr=(0.0, 1.0, 0.0), **GLOWING)
    color = render(material, tmp_path / "out.exr")
    assert color == pytest.approx((0.125, 0.875, 0.0), abs=0.01)


@pytest.mark.parametrize("opacity, expected", [(1.0, 0.25), (0.5, 0.625)])
def test_alpha_layer(tmp_path, opacity, expected):
    """A gradient can cut out the layer below it."""
    below = plain("COLR", 1.0, 1.0, 1.0)
    above = gradient("COLR", "Slope", [(0.0, 0.25, opacity)], opactype=ALPHA)
    material = make(below, above, colr=(0.0, 0.0, 0.0), **GLOWING)
    color = render(material, tmp_path / "out.exr")
    assert color == pytest.approx((expected,) * 3, abs=0.01)


def test_alpha_layer_on_an_unused_one():
    """It doesn't cut out the layer below that."""
    below = plain("COLR", 1.0, 0.0, 0.0)
    unused = plain("COLR", 1.0, 1.0, 1.0, func="Marble")
    above = gradient("COLR", "Slope", UP, opactype=ALPHA)
    material = make(below, unused, above)
    (mix,) = find(material, "MIX")
    assert not mix.inputs[0].is_linked
    assert not find(material, "VALTORGB")


def test_negative(tmp_path):
    texture = gradient("LUMI", "Slope", [(0.0, 0.2)], nega=1)
    color = render(make(texture, **GLOWING), tmp_path / "out.exr")
    assert color == pytest.approx((0.8,) * 3, abs=0.01)


def test_value_is_only_the_first_number():
    """Files have anything for the other two, also infinity."""
    texture = gradient("SPEC", "Slope", [(0.0, (0.5, 0.0, math.inf)), (1.0, 1.0)])
    (ramp,) = find(make(texture), "VALTORGB")
    assert tuple(ramp.color_ramp.elements[0].color) == (0.5, 0.5, 0.5, 1.0)


@pytest.mark.parametrize(
    "mode, interpolation",
    [
        (LINEAR, "LINEAR"),
        (SPLINE, "EASE"),
        (STEP, "CONSTANT"),
        # The first one isn't used.
        ((SPLINE, LINEAR, LINEAR), "LINEAR"),
    ],
)
def test_interpolation(mode, interpolation):
    keys = [(0.0, 0.0), (20.0, 1.0), (80.0, 0.5)]
    material = make(gradient("SPEC", "Incidence Angle", keys, mode))
    (ramp,) = find(material, "VALTORGB")
    assert ramp.color_ramp.interpolation == interpolation
    assert [x.position for x in ramp.color_ramp.elements] == [0.0, 0.25, 1.0]


def test_mixed_interpolation():
    keys = [(0.0, 0.0), (1.0, 1.0), (2.0, 0.0), (4.0, 1.0)]
    modes = (LINEAR, LINEAR, STEP, SPLINE)
    material = make(gradient("SPEC", "Distance to Camera", keys, modes))
    (ramp,) = find(material, "VALTORGB")
    ramp = ramp.color_ramp
    assert ramp.interpolation == "LINEAR"
    values = [ramp.evaluate(x / 4)[0] for x in (0.5, 1.5, 1.99, 2.01, 2.5, 3, 3.5)]
    assert values == pytest.approx([0.5, 1, 1, 0, 0.15625, 0.5, 0.84375], abs=0.01)


@pytest.mark.parametrize("count", [1, 2, 32, 40])
def test_number_of_keys(count):
    """Blender has room for 32 colors."""
    keys = [(float(i), i / count) for i in range(count)]
    modes = tuple([LINEAR, SPLINE] * count)[:count]
    material = make(gradient("SPEC", "Distance to Camera", keys, modes))
    (ramp,) = find(material, "VALTORGB")
    assert min(count, 32) <= len(ramp.color_ramp.elements) <= 32


@pytest.mark.parametrize(
    "parameter, details",
    [
        ("Bump", {}),
        ("Light Incidence", {}),
        ("X Distance to Object", {}),
        ("Previous Layer", {"opactype": ALPHA}),
    ],
)
def test_not_used(capfd, parameter, details):
    material = make(gradient("SPEC", parameter, UP, **details))
    assert not find(material, "VALTORGB")
    message = f"a {parameter} Gradient texture is not used"
    assert message in capfd.readouterr().out


def test_bumps(capfd):
    """A gradient has no size for the height, so it needs another layer."""
    cut = gradient("BUMP", "Weight Map", UP, inam="Dirt", opactype=ALPHA)
    grid = plain("BUMP", 1.0, func="Grid", func_data=bytes(8))
    grid.position = SimpleNamespace(cntr=(0,) * 3, size=(2,) * 3, rota=(0,) * 3)
    material = make(grid, cut, bump=1.0)
    (bump,) = find(material, "BUMP")
    assert bump.inputs["Distance"].default_value == pytest.approx(0.2)
    assert find(material, "VALTORGB")
    assert "not used" not in capfd.readouterr().out

    material = make(gradient("BUMP", "Weight Map", UP, inam="Dirt"))
    assert not find(material, "BUMP")
    assert "a Weight Map Gradient texture is not used" in capfd.readouterr().out


def test_bumps_with_an_image_that_is_not_placed(tmp_path):
    """Front projection isn't used, so there is no size either."""
    image = layer("BUMP", "IMAP", image=str(tmp_path / "gone.png"), projection=4)
    above = gradient("BUMP", "Weight Map", UP, inam="Dirt")
    assert not find(make(image, above, bump=1.0), "BUMP")


def test_reflection_at_the_edge():
    keys = [(0.0, 1.0), (90.0, 0.1)]
    material = make(gradient("REFL", "Incidence Angle", keys, SPLINE))
    (reflection,) = find(material, "BSDF_GLOSSY")
    (link,) = reflection.inputs["Color"].links
    assert link.from_node.type == "VALTORGB"
