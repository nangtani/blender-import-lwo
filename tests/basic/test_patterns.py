"""Check the nodes that are made for procedural textures."""

import importlib
import os
import struct
from types import SimpleNamespace

import bpy
import pytest
from blend_helper import delete_everything

NOISE = struct.pack(">Iff", 4, 1.0, 0.6)


def addon_module(name):
    # The name of the addon's package depends on how it was installed.
    package = type(bpy.types.Scene.ch).__module__
    return importlib.import_module(f"{package}.{name}")


def source(socket):
    """Return the node that is connected to an input."""
    (link,) = socket.links
    return link.from_node


def procedural(channel, func, data=b"", value=(0.8,), **details):
    texture = addon_module("lwo_strut.lwoBase")._surf_texture()
    texture.type, texture.func, texture.func_data = "PROC", func, data
    texture.channel, texture.valu = channel, value
    texture.opac, texture.opactype = 1.0, 0
    for name, detail in details.items():
        setattr(texture, name, detail)
    return texture


def old_procedural(channel, name, **details):
    texture = addon_module("lwo_strut.LWO1")._surf_texture_5()
    texture.channel, texture.name = channel, name
    texture.size, texture.cntr = (1.0, 1.0, 1.0), (0.0, 0.0, 0.0)
    for key, detail in details.items():
        setattr(texture, key, detail)
    return texture


def make(*textures, old=False, **values):
    delete_everything()
    surf = addon_module("lwo_strut.lwoBase")._obj_surf()
    surf.name = "Surface"
    for name, value in values.items():
        setattr(surf, name, value)
    if old:
        surf.texture_blocks = list(textures)
    else:
        for index, texture in enumerate(textures):
            texture.ordinal = bytes([0x80 + index])
            surf.textures.setdefault(texture.channel, []).append(texture)
    tree = addon_module("gen_material").lwo2cycles(surf).mat.node_tree
    (shader,) = [n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"]
    return tree, shader


def colors(mix):
    return [tuple(i.default_value)[:3] for i in mix.inputs if i.type == "RGBA"]


def test_noise_on_the_color():
    texture = procedural("COLR", "Fractal Noise", NOISE, (0.25, 0.5, 0.75))
    texture.opac = 0.5
    tree, shader = make(texture, diff=1.0, colr=(1.0, 0.0, 0.0))
    mix = source(shader.inputs["Base Color"])
    below, above = colors(mix)
    assert below == pytest.approx((1.0, 0.0, 0.0))
    assert above == pytest.approx((0.25, 0.5, 0.75))
    opacity = source(mix.inputs[0])
    assert opacity.inputs[1].default_value == 0.5
    (noise,) = [n for n in tree.nodes if n.type == "TEX_NOISE"]
    assert noise.inputs["Detail"].default_value == 3.0
    assert noise.inputs["Roughness"].default_value == pytest.approx(0.6)
    assert noise.inputs["Vector"].is_linked


def test_noise_on_a_value():
    _, shader = make(procedural("SPEC", "Turbulence", NOISE, (0.3,)), spec=0.1)
    below, above = colors(source(shader.inputs["Specular IOR Level"]))
    assert below == pytest.approx((0.1, 0.1, 0.1))
    assert above == pytest.approx((0.3, 0.3, 0.3))


def test_grid_and_negative():
    data = struct.pack(">ff", 0.2, 0.0)
    tree, _ = make(procedural("COLR", "Grid", data, (1.0, 1.0, 1.0), nega=1))
    operations = [n.operation for n in tree.nodes if n.type == "MATH"]
    assert "MULTIPLY_ADD" in operations
    (above,) = [
        n for n in tree.nodes if n.type == "MATH" and n.operation == "GREATER_THAN"
    ]
    assert above.inputs[1].default_value == pytest.approx(0.4)


def test_value_has_no_pattern():
    tree, shader = make(procedural("COLR", "Value", b"", (0.0, 1.0, 0.0)))
    mix = source(shader.inputs["Base Color"])
    assert colors(mix)[1] == (0.0, 1.0, 0.0)
    assert not mix.inputs[0].is_linked
    assert not [n for n in tree.nodes if n.type in ("TEX_NOISE", "MAPPING")]


def test_each_pattern_has_its_own_bumps():
    first = procedural("BUMP", "Fractal Noise", NOISE, (0.5,))
    second = procedural("BUMP", "Crumple", struct.pack(">If", 4, 0.75), (-1.0,))
    for texture, size in ((first, 1.0), (second, 4.0)):
        texture.position.size = (size, size, size)
    _, shader = make(first, second, bump=1.0)
    top = source(shader.inputs["Normal"])
    below = source(top.inputs["Normal"])
    assert top.inputs["Distance"].default_value == pytest.approx(0.4)
    assert top.invert
    assert below.inputs["Distance"].default_value == pytest.approx(0.05)
    assert not below.invert


@pytest.mark.parametrize("disabled", [True, False])
def test_unused(disabled, capfd):
    texture = procedural("COLR", "Marble", b"", (1.0, 1.0, 1.0))
    if disabled:
        texture.enab = 0
    _, shader = make(texture)
    assert not shader.inputs["Base Color"].is_linked
    assert ("a Marble texture is not used" in capfd.readouterr().out) != disabled


def test_crust():
    data = struct.pack(">fff", 0.4, 0.5, 0.3)
    tree, _ = make(procedural("COLR", "Crust", data, (1.0, 1.0, 1.0)))
    (edge,) = [n for n in tree.nodes if n.type == "MAP_RANGE"]
    assert edge.inputs["From Min"].default_value == pytest.approx(0.4)
    assert edge.inputs["From Max"].default_value == pytest.approx(0.7)
    assert source(edge.inputs["Value"]).type == "TEX_VORONOI"


@pytest.mark.parametrize("old", [True, False])
def test_wood(old):
    size = (0.3, 0.9, 0.5)
    if old:
        texture = old_procedural("DIFF", "Wood", tip0=4, tfp0=2.0, tfp1=0.02)
        texture.tfp2, texture.flags, texture.size, texture.valu = 4.0, 2, size, 128
    else:
        data = struct.pack(">Ifff", 4, 2.0, 0.02, 4.0)
        texture = procedural("DIFF", "Wood", data, (0.5,), axis=1)
        texture.position.size = size
    tree, _ = make(texture, old=old, diff=1.0)
    (edge,) = [n for n in tree.nodes if n.type == "MAP_RANGE"]
    assert edge.inputs["From Max"].default_value == pytest.approx(0.5)
    rings = source(source(edge.inputs["Value"]).inputs[0])
    assert rings.inputs[1].default_value == pytest.approx(0.02)
    (scale,) = [
        n for n in tree.nodes if n.type == "VECT_MATH" and n.operation == "MULTIPLY"
    ]
    # Around LightWave's Y, that is Z in Blender.
    assert tuple(scale.inputs[1].default_value) == pytest.approx((0.3, 0.5, 0.0))
    (noise,) = [n for n in tree.nodes if n.type == "TEX_NOISE"]
    assert noise.inputs["Detail"].default_value == 3.0


def reflection(tree, shader):
    (link,) = shader.outputs[0].links
    both = link.to_node
    assert both.type == "ADD_SHADER"
    (out,) = both.outputs[0].links
    assert out.to_node.type == "OUTPUT_MATERIAL"
    return source(both.inputs[1])


def test_reflection():
    tree, shader = make(refl=0.25, rblr=0.1)
    glossy = reflection(tree, shader)
    assert tuple(glossy.inputs["Color"].default_value)[:3] == (0.25, 0.25, 0.25)
    assert glossy.inputs["Roughness"].default_value == pytest.approx(0.1)


def test_no_reflection():
    tree, _ = make(refl=0.0)
    assert not [n for n in tree.nodes if n.type == "ADD_SHADER"]


def test_reflection_with_a_pattern_and_an_image():
    texture = procedural("REFL", "Fractal Noise", NOISE, (0.5,))
    image = os.path.abspath("tests/assimp/src/LWO/LWO2/boxuv.png")
    tree, shader = make(texture, refl=0.0, rimg=image, rfop=2)
    light = reflection(tree, shader)
    assert light.type == "EMISSION"
    assert source(light.inputs["Color"]).type == "TEX_ENVIRONMENT"
    assert colors(source(light.inputs["Strength"]))[1] == (0.5, 0.5, 0.5)


@pytest.mark.parametrize("option", [1, 2, 3])
def test_images_of_reflections(option):
    module = addon_module("gen_material")
    surf = addon_module("lwo_strut.lwoBase")._obj_surf()
    surf.refl, surf.rimg, surf.rfop = 0.5, "Images\\Chrome.tga", option
    lwo = SimpleNamespace(surfs={"a": surf}, clips={})
    module.add_reflection_clips(lwo)
    assert list(lwo.clips.values()) == ["Images\\Chrome.tga"]
    names = module.use_reflection_images(lwo, {surf.rimg: None})
    assert names == (set() if option == 1 else {"Chrome.tga"})
    assert surf.rimg is None


def test_too_little_data():
    read_pattern = addon_module("patterns").read_pattern
    assert read_pattern(procedural("COLR", "Fractal Noise", b"\0" * 8)) is None


def test_lwob():
    low = old_procedural("DIFF", "Fractal Noise", tip0=3, tfp0=1.0, tfp1=0.5, valu=192)
    high = old_procedural("DIFF", "Grid", tfp0=0.1, valu=64)
    _, shader = make(low, high, old=True, diff=1.0)
    names = []
    todo = [shader.inputs["Base Color"]]
    while todo:
        socket = todo.pop(0)
        for link in socket.links:
            node = link.from_node
            if node.type == "MIX":
                names.append(colors(node)[1][0])
            todo += list(node.inputs)
    values = [value for value in names if value in (0.25, 0.75)]
    assert values == [0.25, 0.75]  # The last one in the file is on top


def test_nodes_for_other_places():
    """A pattern only needs an output with the place."""
    patterns = addon_module("patterns")
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    place = world.node_tree.nodes.new("ShaderNodeTexCoord")
    pattern = patterns.Pattern("Turbulence", 3, 0.0, 0.5)
    output, nodes = patterns.add_pattern(
        world.node_tree, pattern, place.outputs["Generated"]
    )
    assert output.node in nodes
    bpy.data.worlds.remove(world)
