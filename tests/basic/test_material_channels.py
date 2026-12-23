"""Check the images and values of the channels other than the color."""

import importlib
import itertools
import os
import shutil
import struct

import bpy
import pytest
from blend_helper import delete_everything

SOURCE = os.path.abspath("tests/assimp/src/LWO/LWO2/boxuv.png")
BLANK = b"    "


def addon_module(name):
    # The name of the addon's package depends on how it was installed.
    package = type(bpy.types.Scene.ch).__module__
    return importlib.import_module(f"{package}.{name}")


class Writer:
    """Write the nested blocks of a surface, for LWO2 or LWO3 files."""

    def __init__(self, version):
        self.version = version
        self.size = ">I" if version == b"LWO3" else ">H"

    def block(self, name, data):
        size = struct.pack(self.size, len(data))
        return name + size + data + b"\0" * (len(data) % 2)

    def form(self, name, *blocks):
        """Return a block that holds others, only LWO3 has a form for that."""
        data = b"".join(blocks)
        if self.version == b"LWO3":
            return self.block(b"FORM", name + data)
        return self.block(name, data)

    def text(self, name, value):
        value = value.encode() + b"\0"
        return self.block(name, value + b"\0" * (len(value) % 2))

    def number(self, name, value):
        return self.block(name, struct.pack(">I", value))

    def setting(self, name, *values):
        """Return a setting of an image node."""
        data = struct.pack(f">{len(values)}fH", *values, 0)
        start = struct.pack(">2I", 3, 0)
        if self.version == b"LWO3":
            value = self.form(b"VPVL", self.block(BLANK, data))
            return self.form(name, self.form(b"VPRM", self.block(BLANK, start), value))
        value = self.block(b"VPRM", start + self.block(b"VPVL", data))
        return self.block(name, value)

    def image(self, path, *settings, uvname="Texture"):
        path = path.encode() + b"\0"
        path += b"\0" * (len(path) % 2)
        if self.version == b"LWO3":
            path = self.block(BLANK, path)
        still = self.form(b"STIL", path)
        return b"".join(
            [
                self.setting(b"IBGC", 0, 0, 0),
                self.form(b"IIMG", self.form(b"CLIP", still)),
                self.number(b"IMAP", 5),
                self.text(b"IUVI", uvname),
                *settings,
            ]
        )

    def entry(self, name, *values):
        """Return a value of a material node."""
        data = struct.pack(f">I{len(values)}d", len(values), *values)
        value = self.form(b"VALU", self.block(BLANK, data))
        return self.form(
            b"ENTR",
            self.text(b"NAME", name),
            self.form(b"VALU", self.text(BLANK, "vparam"), value),
        )

    def node(self, server, name, data=b""):
        tag = self.form(b"NTAG", self.text(b"NNME", name), self.form(b"NDTA", data))
        return self.text(b"NSRV", server) + tag

    def link(self, source, output, target, name):
        return (
            self.text(b"INME", target)
            + self.text(b"IINM", name)
            + self.text(b"IINN", source)
            + self.text(b"IONM", output)
        )

    def write(self, path, nodes, links, enabled=1):
        """Write a file with one surface, and no layers."""
        nods = self.form(
            b"NODS",
            self.form(b"NROT", self.block(b"NSTA", struct.pack(">H", enabled))),
            self.form(b"NNDS", self.node("Surface", "Surface"), *nodes),
            self.form(b"NCON", *links),
        )
        if self.version == b"LWO3":
            surf = self.form(b"SURF", self.block(BLANK, b"paint\0\0\0"), nods)
        else:
            surf = b"paint\0\0\0" + nods
            surf = b"SURF" + struct.pack(">I", len(surf)) + surf
        data = self.version + surf
        path.write_bytes(b"FORM" + struct.pack(">I", len(data)) + data)


@pytest.fixture
def folder(tmp_path):
    """A folder with images that have the names the tests use."""
    delete_everything()
    for name in ("color", "shared", "normal", "glow"):
        shutil.copy(SOURCE, tmp_path / f"{name}.png")
    yield tmp_path
    delete_everything()


def import_shader(path):
    """Import a file, and return the shader of its surface."""
    assert bpy.ops.import_scene.lwo(filepath=str(path)) == {"FINISHED"}
    nodes = bpy.data.materials["paint"].node_tree.nodes
    (shader,) = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
    return shader


def source(socket):
    """Return the node that is connected to an input."""
    (link,) = socket.links
    return link.from_node


# The sizes that Blender 4.5 draws these at, they aren't known without a window.
SIZES = {"MAPPING": (140, 415), "TEX_IMAGE": (240, 271), "BSDF_PRINCIPLED": (240, 345)}


def check_layout(nodes):
    """Check that none of the nodes are on top of each other."""
    boxes = []
    for node in nodes:
        width, height = SIZES.get(node.type, (150, 236))
        x, y = node.location
        boxes.append((node.name, x, x + width, y - height, y))
    for a, b in itertools.combinations(boxes, 2):
        apart = a[2] <= b[1] or b[2] <= a[1] or a[4] <= b[3] or b[4] <= a[3]
        assert apart, f"{a[0]} is on top of {b[0]}"


def write_principled(path, entries=(), images=(), links=()):
    """Write a Principled BSDF with image nodes, connected as links says."""
    w = Writer(b"LWO3")
    nodes = [
        w.node(
            "Principled BSDF",
            "Mat",
            b"".join(w.entry(k, *v) for k, v in dict(entries).items()),
        )
    ]
    for name, (server, image, *settings) in dict(images).items():
        settings = [w.setting(k, v) for k, v in settings]
        # Only a NormalMap node has this one.
        if server == "NormalMap":
            settings.append(w.number(b"IINX", 0))
        nodes.append(w.node(server, name, w.image(image, *settings)))
    connections = [w.link("Mat", "Material", "Surface", "Material")]
    connections += [w.link(*x) for x in links]
    w.write(path, nodes, connections)


def test_principled_values(folder):
    entries = {
        "Color": (0.1, 0.2, 0.3),
        "Roughness": (0.0,),
        "Metallic": (0.75,),
        "Specular": (0.25,),
        "Luminous": (1.5,),
        "Luminous Color": (0.5, 0.25, 1.0),
    }
    write_principled(folder / "values.lwo", entries)
    shader = import_shader(folder / "values.lwo")
    assert shader.inputs["Roughness"].default_value == 0.0
    assert shader.inputs["Metallic"].default_value == 0.75
    assert shader.inputs["Specular IOR Level"].default_value == 0.25
    assert shader.inputs["Emission Strength"].default_value == 1.5
    emission = shader.inputs["Emission Color"].default_value
    assert tuple(emission) == (0.5, 0.25, 1.0, 1.0)


def test_principled_images(folder):
    images = {
        "A": ("Image", "color.png"),
        "B": ("Image", "shared.png"),
        "C": ("NormalMap", "normal.png", (b"IBMP", 0.25)),
        "D": ("Image", "glow.png"),
    }
    links = [
        ("A", "Color", "Mat", "Color"),
        ("B", "Red", "Mat", "Roughness"),
        ("B", "Color", "Mat", "Metallic"),
        ("B", "Luma", "Mat", "Specular"),
        ("B", "Alpha", "Mat", "Luminous"),
        ("C", "Normal", "Surface", "Normal"),
        ("D", "Color", "Mat", "Luminous Color"),
    ]
    write_principled(folder / "images.lwo", {}, images, links)
    shader = import_shader(folder / "images.lwo")

    color = source(shader.inputs["Base Color"])
    assert color.image.name == "color.png"
    assert not color.image.colorspace_settings.is_data
    assert source(color.inputs["Vector"]).uv_map == "Texture"
    glow = source(shader.inputs["Emission Color"])
    assert glow.image.name == "glow.png"
    assert not glow.image.colorspace_settings.is_data

    separate = source(shader.inputs["Roughness"])
    assert separate.type == "SEPARATE_COLOR"
    assert shader.inputs["Roughness"].links[0].from_socket.name == "Red"
    luma = source(shader.inputs["Specular IOR Level"])
    assert luma.type == "RGBTOBW"
    assert shader.inputs["Emission Strength"].links[0].from_socket.name == "Alpha"
    values = [
        source(separate.inputs["Color"]),
        source(shader.inputs["Metallic"]),
        source(luma.inputs["Color"]),
        source(shader.inputs["Emission Strength"]),
    ]
    assert {n.image.name for n in values} == {"shared.png"}
    assert values[0].image.colorspace_settings.is_data

    normal_map = source(shader.inputs["Normal"])
    assert normal_map.type == "NORMAL_MAP"
    assert normal_map.uv_map == "Texture"
    assert normal_map.inputs["Strength"].default_value == 0.25
    normal = source(normal_map.inputs["Color"])
    assert normal.image.name == "normal.png"
    assert normal.image.colorspace_settings.is_data

    check_layout(shader.id_data.nodes)


def test_image_for_colors_and_values(folder):
    images = {"A": ("Image", "shared.png")}
    links = [("A", "Color", "Mat", "Color"), ("A", "Color", "Mat", "Roughness")]
    write_principled(folder / "both.lwo", {}, images, links)
    for _ in range(2):
        shader = import_shader(folder / "both.lwo")
    color = source(shader.inputs["Base Color"]).image
    values = source(shader.inputs["Roughness"]).image
    assert not color.colorspace_settings.is_data
    assert values.colorspace_settings.is_data
    assert color.filepath == values.filepath
    # The second import uses the same ones.
    assert len([i for i in bpy.data.images if i.source == "FILE"]) == 2


def test_opacity_of_an_image_node(folder):
    # The rest is the background color of the node, not the value of the surface.
    images = {"A": ("Image", "shared.png", (b"IOPC", 0.25))}
    links = [("A", "Color", "Mat", "Metallic")]
    write_principled(folder / "opacity.lwo", {"Metallic": (1.0,)}, images, links)
    shader = import_shader(folder / "opacity.lwo")
    mix = source(shader.inputs["Metallic"])
    assert mix.type == "MIX"
    assert mix.inputs[0].default_value == 0.25
    below = next(i for i in mix.inputs if i.type == "RGBA")
    assert tuple(below.default_value) == (0.0, 0.0, 0.0, 1.0)


def test_normal_that_is_made_from_bumps(folder, capfd):
    images = {"A": ("Image", "shared.png")}
    links = [("A", "Normal", "Surface", "Normal")]
    write_principled(folder / "bumps.lwo", {}, images, links)
    shader = import_shader(folder / "bumps.lwo")
    assert not shader.inputs["Normal"].is_linked
    assert "shared.png is not connected" in capfd.readouterr().out


def test_missing_normal_map(folder, capfd):
    images = {"A": ("NormalMap", "C:a/lost.png")}
    links = [("A", "Normal", "Mat", "Normal")]
    write_principled(folder / "missing.lwo", {}, images, links)
    shader = import_shader(folder / "missing.lwo")
    assert "Images not found: lost.png." in capfd.readouterr().out
    assert not shader.inputs["Normal"].is_linked
    # Only the last node has to be connected if the image is found later.
    (normal_map,) = [n for n in shader.id_data.nodes if n.type == "NORMAL_MAP"]
    image = source(normal_map.inputs["Color"]).image
    assert image.colorspace_settings.is_data


@pytest.mark.parametrize("enabled", [True, False])
def test_nodes_in_lwo2(folder, enabled):
    w = Writer(b"LWO2")
    nodes = [
        w.node("Image", "A", w.image("color.png")),
        w.node("NormalMap", "B", w.image("normal.png", w.number(b"IINX", 0))),
        w.node("Image", "C", w.image("glow.png")),
    ]
    links = [
        w.link("A", "Color", "Surface", "Color"),
        w.link("B", "Normal", "Surface", "Normal"),
    ]
    w.write(folder / "nodes.lwo", nodes, links, enabled)
    shader = import_shader(folder / "nodes.lwo")
    assert shader.inputs["Base Color"].is_linked == enabled
    assert shader.inputs["Normal"].is_linked == enabled
    if enabled:
        color = source(shader.inputs["Base Color"])
        assert color.image.name == "color.png"
        assert source(color.inputs["Vector"]).uv_map == "Texture"
        normal_map = source(shader.inputs["Normal"])
        assert source(normal_map.inputs["Color"]).image.name == "normal.png"
    assert "glow.png" not in bpy.data.images


def test_other_materials_keep_the_defaults():
    delete_everything()
    lwo3 = addon_module("lwo_strut.LWO3")
    surf = lwo3._obj_surf3()
    surf.material = "Standard"
    surf.spec, surf.lumi = 0.9, 2.0
    texture = addon_module("lwo_strut.lwoBase")._surf_texture()
    texture.channel, texture.image = "SPEC", SOURCE
    surf.textures = {"SPEC": [texture]}
    nodes = addon_module("gen_material").lwo2cycles(surf).mat.node_tree.nodes
    (shader,) = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
    assert shader.inputs["Specular IOR Level"].default_value == 0.5
    assert shader.inputs["Emission Strength"].default_value == 0.0
    assert not [n for n in nodes if n.type == "TEX_IMAGE"]


def test_layout():
    """Projected images have the tallest nodes, and some aren't connected."""
    delete_everything()
    surf = addon_module("lwo_strut.LWO3")._obj_surf3()
    surf.material = "Principled BSDF"
    for channel in ("COLR", "Roughness", "NORM"):
        surf.textures[channel] = []
        for projection, wrap in ((0, 1), (3, 0), (4, 1), (4, 1)):
            texture = addon_module("lwo_strut.lwoBase")._surf_texture()
            texture.channel, texture.image = channel, SOURCE
            texture.projection, texture.wrap = projection, (wrap, wrap)
            surf.textures[channel].append(texture)
    nodes = addon_module("gen_material").lwo2cycles(surf).mat.node_tree.nodes
    images = [n for n in nodes if n.type == "TEX_IMAGE"]
    assert len([n for n in images if not n.outputs["Color"].is_linked]) == 6
    (normal_map,) = [n for n in nodes if n.type == "NORMAL_MAP"]
    assert source(normal_map.inputs["Color"]).type == "MIX"
    check_layout(nodes)
