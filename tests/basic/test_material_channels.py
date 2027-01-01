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
        if self.version == b"LWO2":
            kind = b"vparam3\0" if len(values) == 3 else b"vparam\0\0"
            value = self.block(b"VALU", kind + self.block(b"VALU", data))
            return self.block(b"ENTR", self.text(b"NAME", name) + value)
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


def color_layer(w, kind, ordinal, opacity, *blocks, enabled=1, opacity_type=0):
    """Return a layer of a Color Layer node."""
    header = b"".join(
        [
            ordinal + b"\0\0",
            w.block(b"CHAN", b"txtr"),
            w.block(b"OPAC", struct.pack(">HfH", opacity_type, opacity, 0)),
            w.block(b"ENAB", struct.pack(">H", enabled)),
        ]
    )
    return w.block(b"BLOK", w.block(kind, header) + b"".join(blocks))


def import_color_layers(path, *layers, enabled=1):
    """Import a surface with a Color Layer node on its color."""
    w = Writer(b"LWO2")
    data = w.block(b"IWAT", w.block(b"TBLK", b"".join(layers)))
    nodes = [w.node("Color Layer", "A", w.block(b"CTEX", data))]
    w.write(path, nodes, [w.link("A", "Color", "Surface", "Color")], enabled)
    return import_shader(path).inputs["Base Color"]


def plain_color(ordinal, opacity, color, func="Value", **options):
    w = Writer(b"LWO2")
    value = w.block(b"VALU", struct.pack(">3f", *color))
    blocks = (value, w.text(b"FUNC", func))
    return color_layer(w, b"PROC", ordinal, opacity, *blocks, **options)


# The one that LightWave adds to each Color Layer node.
NO_IMAGE = color_layer(Writer(b"LWO2"), b"IMAP", b"*\x80", 1.0, b"IMAG\0\2\0\0")
RED = plain_color(b"*\x90", 1.0, (0.75, 0.25, 0.0))
WHITE = (1.0, 1.0, 1.0)  # Without a color in the file


@pytest.mark.parametrize(
    "layers, color",
    [
        ([NO_IMAGE, RED], (0.75, 0.25, 0.0)),
        # The order in the file doesn't matter, only the ordinals do.
        ([plain_color(b"*\xa0", 0.5, (0.25, 0.75, 1.0)), RED], (0.5, 0.5, 0.5)),
        ([RED, plain_color(b"*\xa0", 1.0, (0, 0, 1), enabled=0)], (0.75, 0.25, 0.0)),
        ([RED, plain_color(b"*\xa0", 1.0, (0, 0, 1), "Grid")], (0.75, 0.25, 0.0)),
        ([RED, plain_color(b"*\xa0", 1, (0, 0, 1), opacity_type=7)], (0.75, 0.25, 0)),
        ([NO_IMAGE], WHITE),
    ],
)
def test_color_layer_node(folder, layers, color):
    socket = import_color_layers(folder / "layers.lwo", *layers)
    assert not socket.is_linked
    assert tuple(socket.default_value)[:3] == color


def test_color_layer_node_that_is_disabled(folder):
    socket = import_color_layers(folder / "layers.lwo", RED, enabled=0)
    assert tuple(socket.default_value)[:3] == WHITE


def standard_node(w, *entries):
    """Return a Standard material node of an LWO2 file."""
    values = w.block(b"META", w.number(b"VERS", 1) + w.form(b"ADAT", *entries))
    return w.node("Standard", "S", w.block(b"SATR", values))


def test_standard_node_in_lwo2(folder):
    w = Writer(b"LWO2")
    nodes = [
        standard_node(
            w,
            w.entry("Color", 0.25, 0.5, 0.75),
            w.entry("Diffuse", 1.0),
            w.entry("Luminosity", 2.0),
            w.entry("Transparency", 0.25),
        ),
        w.node("Image", "A", w.image("color.png")),
        w.node("NormalMap", "B", w.image("normal.png", w.number(b"IINX", 0))),
        w.node("Image", "C", w.image("glow.png")),
    ]
    links = [
        w.link("S", "Material", "Surface", "Material"),
        w.link("B", "Normal", "Surface", "Normal"),
        # The material is used instead of this one.
        w.link("C", "Color", "Surface", "Color"),
    ]
    w.write(folder / "values.lwo", nodes, links)
    shader = import_shader(folder / "values.lwo")
    assert tuple(shader.inputs["Base Color"].default_value)[:3] == (0.25, 0.5, 0.75)
    assert shader.inputs["Emission Strength"].default_value == 2.0
    assert shader.inputs["Alpha"].default_value == 0.75
    normal_map = source(shader.inputs["Normal"])
    assert source(normal_map.inputs["Color"]).image.name == "normal.png"

    delete_everything()
    links += [
        w.link("A", "Color", "S", "Color"),
        w.link("C", "Color", "S", "Luminosity"),
    ]
    w.write(folder / "images.lwo", nodes, links)
    shader = import_shader(folder / "images.lwo")
    assert source(shader.inputs["Base Color"]).image.name == "color.png"
    assert source(shader.inputs["Emission Strength"]).image.name == "glow.png"
    check_layout(shader.id_data.nodes)


@pytest.mark.parametrize("data", [b"", b"META", b"META\0\x40ADAT\0\x20ENTR"])
def test_standard_node_without_values(folder, data):
    w = Writer(b"LWO2")
    links = [w.link("S", "Material", "Surface", "Material")]
    w.write(folder / "s.lwo", [w.node("Standard", "S", w.block(b"SATR", data))], links)
    assert import_shader(folder / "s.lwo")


@pytest.mark.parametrize("mode", [0, 1, 3])
def test_image_on_top_of_an_image(folder, capfd, mode):
    """The mode is that of the upper one: normal, additive, or another one."""
    w = Writer(b"LWO2")
    nodes = [
        w.node("Image", "A", w.image("color.png")),
        w.node("Image", "C", w.image("glow.png", w.number(b"IMOD", mode))),
    ]
    links = [
        w.link("A", "Color", "C", "Bg Color"),
        w.link("C", "Color", "Surface", "Color"),
    ]
    w.write(folder / "both.lwo", nodes, links)
    color = source(import_shader(folder / "both.lwo").inputs["Base Color"])
    warned = "blending mode 3 of an image is not used" in capfd.readouterr().out
    assert warned == (mode == 3)
    if mode == 1:
        assert color.blend_type == "ADD"
        a, b = (source(i) for i in color.inputs if i.type == "RGBA")
        assert (a.image.name, b.image.name) == ("color.png", "glow.png")
        check_layout(color.id_data.nodes)
    else:
        assert color.image.name == ("glow.png" if mode == 0 else "color.png")


def test_node_that_is_not_used(folder, capfd):
    w = Writer(b"LWO2")
    links = [w.link("A", "Color", "Surface", "Color")]
    w.write(folder / "mixer.lwo", [w.node("Mixer", "A")], links)
    socket = import_shader(folder / "mixer.lwo").inputs["Base Color"]
    assert tuple(socket.default_value)[:3] == WHITE
    assert "paint: a Mixer node is not used" in capfd.readouterr().out


def import_mixer(path, mode=0, output="Color"):
    """Import a Mixer node with an image, that has a Gradient node."""
    w = Writer(b"LWO2")
    keys = b"".join(
        w.number(b"CINP", 0)
        + w.setting(b"CKPS", position)
        + w.setting(b"CKCL", *color)
        + w.setting(b"CKAL", alpha)
        for position, color, alpha in (
            (0.75, (0.0, 0.5, 1.0), 0.25),
            (0.25, (1.0, 0.5, 0.0), 1.0),
        )
    )
    gradient = w.setting(b"CKBG", 0.5, 0.25, 0.0) + w.block(b"CKEY", keys)
    mixer = [
        w.setting(b"MBGC", 0.25, 0.5, 0.75),
        w.setting(b"MOPC", 0.5),
        w.number(b"MMOD", mode),
    ]
    nodes = [
        w.node("Image", "A", w.image("color.png")),
        w.node("Gradient", "B", gradient),
        w.node("Mixer", "C", b"".join(mixer)),
    ]
    links = [
        w.link("A", output, "B", "Input"),
        w.link("B", "Color", "C", "Fg Color"),
        w.link("C", "Color", "Surface", "Color"),
    ]
    w.write(path, nodes, links)
    return import_shader(path)


def test_image_with_gradient_in_mixer_node(folder):
    shader = import_mixer(folder / "mixer.lwo")
    mix = source(shader.inputs["Base Color"])
    below, above = (i for i in mix.inputs if i.type == "RGBA")
    assert mix.inputs[0].default_value == 0.5
    assert tuple(below.default_value) == (0.25, 0.5, 0.75, 1.0)

    # The keys are not opaque, the background of the gradient is below them.
    colors = source(above)
    below, above = (i for i in colors.inputs if i.type == "RGBA")
    assert tuple(below.default_value) == (0.5, 0.25, 0.0, 1.0)
    ramp = source(above)
    assert source(colors.inputs[0]) == ramp
    assert colors.inputs[0].links[0].from_socket.name == "Alpha"
    first, second = ramp.color_ramp.elements
    assert (first.position, tuple(first.color)) == (0.25, (1.0, 0.5, 0.0, 1.0))
    assert (second.position, tuple(second.color)) == (0.75, (0.0, 0.5, 1.0, 0.25))

    texture = source(ramp.inputs["Fac"])
    assert texture.image.name == "color.png"
    assert texture.image.colorspace_settings.is_data
    assert source(texture.inputs["Vector"]).uv_map == "Texture"
    check_layout(shader.id_data.nodes)


@pytest.mark.parametrize("options", [{"mode": 1}, {"output": "Red"}])
def test_mixer_node_that_is_not_supported(folder, capfd, options):
    shader = import_mixer(folder / "mixer.lwo", **options)
    assert not shader.inputs["Base Color"].is_linked
    assert "paint: a Mixer node is not used" in capfd.readouterr().out


def diffuse_nodes(shader):
    """Return the color, and the node on the diffuse value, of a shader."""
    multiply = source(shader.inputs["Base Color"])
    assert (multiply.blend_type, multiply.inputs[0].default_value) == ("MULTIPLY", 1.0)
    color, value = (i for i in multiply.inputs if i.type == "RGBA")
    return color, source(source(value).inputs["Color"])


def import_noise(path, server="Turbulence2D", mode=1, inverted=0):
    w = Writer(b"LWO2")
    settings = [
        w.setting(b"TBGC", 0.5, 0.5, 0.5),
        w.setting(b"TFGC", 0.75, 0.75, 0.75),
        w.setting(b"TOPC", 0.25),
        w.number(b"TMOD", mode),
        w.number(b"TINV", inverted),
        w.setting(b"TSML", 0.75),
        w.setting(b"TFRQ" if server == "Turbulence2D" else b"TFRE", 3.0),
        w.setting(b"TSCL", 5.0, 6.0, 7.0),
    ]
    nodes = [w.node(server, "A", b"".join(settings))]
    w.write(path, nodes, [w.link("A", "Color", "Surface", "Diffuse")])
    return import_shader(path)


@pytest.mark.parametrize(
    "server, mode, blend_type", [("Turbulence2D", 1, "ADD"), ("Turbulence", 0, "MIX")]
)
def test_noise_on_diffuse(folder, server, mode, blend_type):
    shader = import_noise(folder / "noise.lwo", server, mode)
    color, mix = diffuse_nodes(shader)
    assert tuple(color.default_value)[:3] == WHITE
    assert mix.blend_type == blend_type
    colors = [i.default_value[0] for i in mix.inputs if i.type == "RGBA"]
    assert colors == [0.5, 0.75]
    opacity = source(mix.inputs[0])
    assert opacity.inputs[1].default_value == 0.25
    noise = source(opacity.inputs[0])
    assert noise.inputs["Detail"].default_value == 2.0
    assert noise.inputs["Roughness"].default_value == 0.75
    place = source(noise.inputs["Vector"])
    assert tuple(place.inputs["Scale"].default_value) == (5.0, 7.0, 6.0)
    check_layout(shader.id_data.nodes)


@pytest.mark.parametrize("options", [{"mode": 2}, {"inverted": 1}, {"server": "Dots"}])
def test_noise_that_is_not_supported(folder, capfd, options):
    shader = import_noise(folder / "noise.lwo", **options)
    assert not shader.inputs["Base Color"].is_linked
    assert "node is not used" in capfd.readouterr().out


@pytest.mark.parametrize("has_color", [True, False])
def test_image_on_diffuse(folder, has_color):
    w = Writer(b"LWO2")
    background = w.setting(b"IBGC", 0.5, 0.5, 0.5)
    nodes = [
        w.node(
            "Image", "A", w.image("shared.png", background, w.setting(b"IOPC", 0.25))
        ),
        w.node("Image", "B", w.image("color.png")),
    ]
    links = [w.link("A", "Color", "Surface", "Diffuse")]
    if has_color:
        links.append(w.link("B", "Color", "Surface", "Color"))
    w.write(folder / "diffuse.lwo", nodes, links)
    shader = import_shader(folder / "diffuse.lwo")
    color, mix = diffuse_nodes(shader)
    assert color.is_linked == has_color
    if has_color:
        assert source(color).image.name == "color.png"
    below, above = (i for i in mix.inputs if i.type == "RGBA")
    assert mix.inputs[0].default_value == 0.25
    assert tuple(below.default_value)[:3] == (0.5, 0.5, 0.5)
    assert source(above).image.name == "shared.png"
    assert source(above).image.colorspace_settings.is_data
    check_layout(shader.id_data.nodes)


def surface_shader(**textures):
    """Return the shader of a surface with an image on some of its channels."""
    delete_everything()
    base = addon_module("lwo_strut.lwoBase")
    surf = base._obj_surf()
    surf.diff, surf.spec, surf.lumi, surf.glos = 0.75, 0.25, 0.5, 0.125
    surf.tran = 0.125
    for channel, options in textures.items():
        texture = base._surf_texture()
        texture.channel, texture.image = channel, SOURCE
        for name, value in options.items():
            setattr(texture, name, value)
        surf.textures[channel] = [texture]
    material = addon_module("gen_material").lwo2cycles(surf)
    nodes = material.mat.node_tree.nodes
    (shader,) = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
    check_layout(nodes)
    return shader, material


def mix_values(mix):
    """Return the factor of a Mix node, and the value of what is below."""
    below = next(i for i in mix.inputs if i.type == "RGBA")
    return mix.inputs[0].default_value, below.default_value[0]


def test_images_on_the_values_of_a_surface():
    shader, _ = surface_shader(
        SPEC={"opac": 0.5}, LUMI={"opac": 2.0}, DIFF={"opac": 0.25}, GLOS={"opac": 0.5}
    )
    specular = source(shader.inputs["Specular IOR Level"])
    assert mix_values(specular) == (0.5, 0.25)
    glow = source(shader.inputs["Emission Strength"])
    assert mix_values(glow) == (2.0, 0.5)
    assert not glow.clamp_factor
    assert tuple(shader.inputs["Emission Color"].default_value) == WHITE + (1.0,)
    color, diffuse = diffuse_nodes(shader)
    assert mix_values(diffuse) == (0.25, 0.75)
    scale = source(shader.inputs["Roughness"])
    power = source(scale.inputs[0])
    assert mix_values(source(power.inputs[1])) == (0.5, 0.125)
    # The default glossiness of 40% has about the default roughness of Blender.
    roughness = scale.inputs[1].default_value * power.inputs[0].default_value ** 0.4
    assert roughness == pytest.approx(0.42, abs=0.01)


def test_values_without_an_image():
    shader, _ = surface_shader()
    color = shader.inputs["Base Color"].default_value
    assert tuple(color)[:3] == (0.75, 0.75, 0.75)
    assert shader.inputs["Specular IOR Level"].default_value == 0.25
    assert shader.inputs["Emission Strength"].default_value == 0.5
    assert tuple(shader.inputs["Emission Color"].default_value) == WHITE + (1.0,)
    assert shader.inputs["Alpha"].default_value == 0.875
    roughness = addon_module("gen_material").get_roughness(0.125)
    assert shader.inputs["Roughness"].default_value == pytest.approx(roughness)
    assert not shader.inputs["Normal"].is_linked


def test_plain_diffuse_value_with_an_image_on_the_color():
    shader, _ = surface_shader(COLR={})
    multiply = source(shader.inputs["Base Color"])
    assert multiply.blend_type == "MULTIPLY"
    color, value = (i for i in multiply.inputs if i.type == "RGBA")
    assert tuple(value.default_value)[:3] == (0.75, 0.75, 0.75)
    assert source(color) == source(shader.inputs["Emission Color"])


@pytest.mark.parametrize("exponent, glossiness", [(16, 0.2), (64, 0.4), (1024, 0.8)])
def test_glossiness_in_lwob(tmp_path, exponent, glossiness):
    """It is the exponent of the highlight there, 64 is the default of LWO2."""
    delete_everything()
    surf = b"paint\0" + b"GLOS" + struct.pack(">Hh", 2, exponent)
    data = b"LWOB" + b"SURF" + struct.pack(">I", len(surf)) + surf
    path = tmp_path / "old.lwo"
    path.write_bytes(b"FORM" + struct.pack(">I", len(data)) + data)
    roughness = addon_module("gen_material").get_roughness(glossiness)
    shader = import_shader(path)
    assert shader.inputs["Roughness"].default_value == pytest.approx(roughness)


@pytest.mark.parametrize("value", [None, 128])
def test_diffuse_in_lwob(tmp_path, value):
    """A surface that only glows has no diffuse value in the file, that is 0."""
    delete_everything()
    w = Writer(b"LWOB")
    surf = b"paint\0" + w.block(b"COLR", bytes((255, 0, 0, 0)))
    surf += w.block(b"LUMI", struct.pack(">h", 256))
    if value:
        surf += w.block(b"DIFF", struct.pack(">h", value))
    data = b"LWOB" + b"SURF" + struct.pack(">I", len(surf)) + surf
    path = tmp_path / "old.lwo"
    path.write_bytes(b"FORM" + struct.pack(">I", len(data)) + data)
    shader = import_shader(path)
    color = ((value or 0) / 256, 0, 0, 1)
    assert tuple(shader.inputs["Base Color"].default_value) == pytest.approx(color)
    assert tuple(shader.inputs["Emission Color"].default_value) == (1, 0, 0, 1)
    assert shader.inputs["Emission Strength"].default_value == 1


def write_old_image(path, alpha, image=b"boxuv.png"):
    """Write an LWOB file with an image on the color, and one that cuts it out."""

    def block(name, data):
        return name + struct.pack(">H", len(data)) + data + b"\0" * (len(data) % 2)

    surf = b"paint\0" + block(b"COLR", bytes((255, 0, 0, 0)))
    surf += block(b"DIFF", struct.pack(">h", 256))
    surf += block(b"CTEX", b"Planar Image Map\0\0")
    surf += block(b"TIMG", image + b"\0") + block(b"TFLG", struct.pack(">H", 4 | 16))
    surf += block(b"TALP", alpha + b"\0")
    data = b"LWOB" + b"SURF" + struct.pack(">I", len(surf)) + surf
    path.write_bytes(b"FORM" + struct.pack(">I", len(data)) + data)


def test_alpha_image_in_lwob(tmp_path):
    """It cuts out the image, what is below shows where it is black."""
    delete_everything()
    shutil.copy(SOURCE, tmp_path / "boxuv.png")
    shutil.copy(SOURCE, tmp_path / "cut.png")
    write_old_image(tmp_path / "old.lwo", b"C:\\images\\cut.png")
    shader = import_shader(tmp_path / "old.lwo")
    mix = source(shader.inputs["Base Color"])
    below, above = (i for i in mix.inputs if i.type == "RGBA")
    assert tuple(below.default_value) == (1, 0, 0, 1)
    assert source(above).type == "INVERT"  # Only the image itself is negative
    amount = source(mix.inputs[0])
    assert amount.operation == "MULTIPLY"
    texture = source(amount.inputs[0])
    assert texture.image.name.startswith("cut")
    assert texture.image.colorspace_settings.is_data
    assert source(texture.inputs["Vector"]).type == "MAPPING"


@pytest.mark.parametrize("alpha", [b"(none)", b"C:\\images\\gone.png"])
def test_without_alpha_image_in_lwob(tmp_path, capfd, alpha):
    delete_everything()
    shutil.copy(SOURCE, tmp_path / "boxuv.png")
    write_old_image(tmp_path / "old.lwo", alpha)
    shader = import_shader(tmp_path / "old.lwo")
    assert source(shader.inputs["Base Color"]).type == "INVERT"
    assert ("gone.png" in capfd.readouterr().out) == (b"gone" in alpha)


def test_material_node_in_lwo2(folder):
    """It is used instead of the values of the surface."""
    w = Writer(b"LWO2")
    links = [w.link("A", "Material", "Surface", "Material")]
    w.write(folder / "material.lwo", [w.node("Dielectric", "A")], links)
    shader = import_shader(folder / "material.lwo")
    assert shader.inputs["Specular IOR Level"].default_value == 0.5
    assert shader.inputs["Roughness"].default_value == 0.5
    assert shader.inputs["Alpha"].default_value == 1.0


def is_glass(shader, color, roughness, ior):
    values = [shader.inputs[k].default_value for k in ("Roughness", "IOR")]
    assert values == [pytest.approx(roughness), pytest.approx(ior)]
    assert shader.inputs["Transmission Weight"].default_value == 1.0
    assert shader.inputs["Alpha"].default_value == 1.0
    base = tuple(shader.inputs["Base Color"].default_value)[:3]
    return base == pytest.approx(color)


@pytest.mark.parametrize("old", [True, False])
def test_dielectric_in_lwo2(folder, old):
    """The settings have another layout since LightWave 2018."""
    w = Writer(b"LWO2")
    if old:
        data = (
            w.setting(b"COLR", 0.25, 0.5, 0.75)
            + w.setting(b"ROUG", 0.25)
            + w.setting(b"RRET", 1.25)
        )
    else:
        entries = [
            w.entry("Color", 0.25, 0.5, 0.75),
            w.entry("Transmittance", 0.0, 0.0, 0.0),
            w.entry("Roughness", 0.25),
            w.entry("Refraction Index", 1.25),
        ]
        data = w.block(b"ATTR", w.block(b"META", w.form(b"ADAT", *entries)))
    nodes = [w.node("Dielectric", "G", data)]
    links = [w.link("G", "Material", "Surface", "Material")]
    w.write(folder / "glass.lwo", nodes, links)
    assert is_glass(import_shader(folder / "glass.lwo"), (0.25, 0.5, 0.75), 0.25, 1.25)

    delete_everything()
    w.write(folder / "off.lwo", nodes, links, enabled=0)
    shader = import_shader(folder / "off.lwo")
    assert shader.inputs["Transmission Weight"].default_value == 0.0


def test_images_of_dielectric_in_lwo2(folder, capfd):
    w = Writer(b"LWO2")
    nodes = [
        w.node("Dielectric", "G", w.setting(b"RRET", 1.5)),
        w.node("Image", "A", w.image("color.png")),
        w.node("Image", "C", w.image("shared.png")),
        w.node("Invert", "I"),
        w.node("NormalMap", "B", w.image("normal.png", w.number(b"IINX", 0))),
        w.node("Turbulence", "T"),
    ]
    links = [
        w.link("G", "Material", "Surface", "Material"),
        w.link("A", "Color", "G", "Color"),
        w.link("C", "Color", "I", "In"),
        w.link("I", "Out", "G", "Roughness"),
        w.link("B", "Normal", "G", "Normal"),
        w.link("T", "Color", "G", "Refraction Index"),
    ]
    w.write(folder / "glass.lwo", nodes, links)
    shader = import_shader(folder / "glass.lwo")
    assert source(shader.inputs["Base Color"]).image.name == "color.png"
    invert = source(shader.inputs["Roughness"])
    assert invert.type == "INVERT"
    assert source(invert.inputs["Color"]).image.name == "shared.png"
    normal_map = source(shader.inputs["Normal"])
    assert source(normal_map.inputs["Color"]).image.name == "normal.png"
    assert shader.inputs["Transmission Weight"].default_value == 1.0
    check_layout(shader.id_data.nodes)

    delete_everything()
    links[1] = w.link("T", "Color", "G", "Color")
    w.write(folder / "noise.lwo", nodes, links)
    assert import_shader(folder / "noise.lwo")
    assert "paint: a Turbulence node is not used" in capfd.readouterr().out


@pytest.mark.parametrize("index", [1.0, 1.5])
def test_transparent_principled_in_lwo3(folder, index):
    w = Writer(b"LWO3")
    entries = (w.entry("Transparency", 0.75), w.entry("Refraction Index", index))
    nodes = [w.node("Principled BSDF", "P", w.form(b"ADAT", *entries))]
    links = [w.link("P", "Material", "Surface", "Material")]
    w.write(folder / "p.lwo", nodes, links)
    shader = import_shader(folder / "p.lwo")
    alpha, transmission = (1.0, 0.75) if index > 1.0 else (0.25, 0.0)
    assert shader.inputs["Alpha"].default_value == alpha
    assert shader.inputs["Transmission Weight"].default_value == transmission
    assert shader.inputs["IOR"].default_value == 1.5


def test_images_on_transparency():
    shader, _ = surface_shader(TRAN={"opac": 0.5, "nega": 1})
    alpha = source(shader.inputs["Alpha"])
    assert alpha.operation == "SUBTRACT"
    assert alpha.inputs[0].default_value == 1.0
    mix = source(alpha.inputs[1])
    assert mix_values(mix) == (0.5, 0.125)
    above = [i for i in mix.inputs if i.type == "RGBA"][1]
    assert source(above).type == "INVERT"


def test_light_has_the_color_without_the_diffuse_value():
    shader, _ = surface_shader(COLR={}, LUMI={}, DIFF={})
    color, _ = diffuse_nodes(shader)
    assert source(color) == source(shader.inputs["Emission Color"])


@pytest.mark.parametrize("amplitude", [0.5, -0.5])
def test_projected_bumps(amplitude):
    """How high they are depends on the size of the image."""
    gen_material = addon_module("gen_material")
    position = addon_module("lwo_strut.lwoBase")._surf_position()
    position.size = (4.0, 2.0, 1.0, 0)
    options = {"projection": 0, "tamp": amplitude, "position": position}
    shader, material = surface_shader(BUMP=options)
    bump = source(shader.inputs["Normal"])
    distance = gen_material.BUMP_HEIGHT * 0.5 * 4.0
    assert bump.inputs["Distance"].default_value == pytest.approx(distance)
    assert bump.invert == (amplitude < 0)
    assert not material.bumps


def test_bumps_with_uv_map():
    """The mesh has the size of the image, here it is repeated twice on 6 m."""
    gen_material = addon_module("gen_material")
    shader, material = surface_shader(BUMP={"tamp": 1.0})
    bump = source(shader.inputs["Normal"])
    me = bpy.data.meshes.new("plane")
    me.from_pydata([(0, 0, 0), (6, 0, 0), (6, 6, 0), (0, 6, 0)], [], [(0, 1, 2, 3)])
    gen_material.scale_bumps(material, me, 0)
    assert material.bumps  # Without a UV map it has to wait for another mesh
    uvs = me.uv_layers.new().data
    for uv, value in zip(uvs, [(0, 0), (2, 0), (2, 2), (0, 2)], strict=True):
        uv.uv = value
    for _ in range(2):  # The second one doesn't change it
        gen_material.scale_bumps(material, me, 0)
        distance = bump.inputs["Distance"].default_value
        assert distance == pytest.approx(gen_material.BUMP_HEIGHT * 3)
    assert not material.bumps


def test_values_in_nodes(folder):
    """An Invert node can be between the image and the surface."""
    w = Writer(b"LWO2")
    nodes = [
        w.node("Image", "A", w.image("shared.png")),
        w.node("Image", "B", w.image("glow.png", w.setting(b"IBMP", 0.5))),
        w.node("NormalMap", "C", w.image("normal.png", w.number(b"IINX", 0))),
        w.node("Invert", "D"),
    ]
    links = [
        w.link("A", "Color", "D", "In"),
        w.link("D", "Out", "Surface", "Glossiness"),
        w.link("A", "Color", "Surface", "Specular"),
        w.link("A", "Luma", "Surface", "Luminosity"),
        w.link("A", "Alpha", "Surface", "Transparency"),
        w.link("B", "Bump", "Surface", "Bump"),
        w.link("C", "Normal", "Surface", "Normal"),
    ]
    w.write(folder / "values.lwo", nodes, links)
    shader = import_shader(folder / "values.lwo")
    power = source(source(shader.inputs["Roughness"]).inputs[0])
    invert = source(power.inputs[1])
    assert invert.type == "INVERT"
    assert source(invert.inputs["Color"]).image.name == "shared.png"
    assert source(shader.inputs["Specular IOR Level"]).type == "TEX_IMAGE"
    assert source(shader.inputs["Emission Strength"]).type == "RGBTOBW"
    alpha = source(shader.inputs["Alpha"])
    assert alpha.inputs[1].links[0].from_socket.name == "Alpha"
    bump = source(shader.inputs["Normal"])
    assert source(bump.inputs["Height"]).image.name == "glow.png"
    assert source(bump.inputs["Normal"]).type == "NORMAL_MAP"
    distance = addon_module("gen_material").BUMP_HEIGHT * 0.5
    assert bump.inputs["Distance"].default_value == pytest.approx(distance)
    check_layout(shader.id_data.nodes)


def test_value_node_that_is_not_supported(folder, capfd):
    w = Writer(b"LWO2")
    links = [w.link("A", "Color", "Surface", "Specular")]
    w.write(folder / "blinn.lwo", [w.node("Blinn", "A")], links)
    shader = import_shader(folder / "blinn.lwo")
    assert not shader.inputs["Specular IOR Level"].is_linked
    assert "a Blinn node is not used" in capfd.readouterr().out


def test_noise_needs_the_position():
    """It is placed on the object, so the pivot of a layer matters."""
    delete_everything()
    surf = addon_module("lwo_strut.lwoBase")._obj_surf()
    base = addon_module("lwo_strut.lwoBase")
    gen_material = addon_module("gen_material")
    surf.nodes = base._obj_node()
    surf.nodes.root = base._obj_nodeRoot()
    link = base._obj_nodeName()
    link.name = "Surface"
    surf.nodes.connections = [link]
    assert not gen_material.is_projected(surf)
    noise = base._surf_texture()
    noise.func, noise.settings = "Turbulence", {"TSML": (0.5,)}
    surf.textures["DIFF"] = [noise]
    assert gen_material.is_projected(surf)


def test_images_in_color_layer_node():
    """An image shows on top of a plain color, and is hidden below it."""
    delete_everything()
    gen_material = addon_module("gen_material")
    base = addon_module("lwo_strut.lwoBase")

    def layer(ordinal, **values):
        texture = base._surf_texture()
        texture.ordinal = ordinal
        for name, value in values.items():
            setattr(texture, name, value)
        return texture

    images = {1: SOURCE, 2: SOURCE}
    below = layer(b"\x80", clipid=1)
    value = layer(b"\x90", type="PROC", func="Value", valu=(0.75, 0.25, 0.0))
    above = layer(b"\xa0", clipid=2, opac=0.5)
    surf = base._obj_surf()
    gen_material.use_node_layers(surf, [above, value, below], images, images)
    assert surf.colr == (0.75, 0.25, 0.0)
    assert [texture.clipid for texture in surf.textures["COLR"]] == [2]
    nodes = gen_material.lwo2cycles(surf).mat.node_tree.nodes
    (shader,) = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
    mix = source(shader.inputs["Base Color"])
    assert mix.inputs[0].default_value == 0.5
    below_image = [i for i in mix.inputs if i.type == "RGBA"][0]
    assert tuple(below_image.default_value)[:3] == (0.75, 0.25, 0.0)


def test_other_materials_keep_the_defaults():
    delete_everything()
    lwo3 = addon_module("lwo_strut.LWO3")
    surf = lwo3._obj_surf3()
    surf.material = "Dielectric"
    surf.spec, surf.lumi = 0.9, 2.0
    texture = addon_module("lwo_strut.lwoBase")._surf_texture()
    texture.channel, texture.image = "SPEC", SOURCE
    surf.textures = {"SPEC": [texture]}
    nodes = addon_module("gen_material").lwo2cycles(surf).mat.node_tree.nodes
    (shader,) = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
    assert shader.inputs["Specular IOR Level"].default_value == 0.5
    assert shader.inputs["Emission Strength"].default_value == 0.0
    assert shader.inputs["Transmission Weight"].default_value == 1.0
    assert not [n for n in nodes if n.type == "TEX_IMAGE"]


def test_standard_material_is_like_the_older_surfaces():
    delete_everything()
    surf = addon_module("lwo_strut.LWO3")._obj_surf3()
    surf.material = "Standard"
    surf.spec, surf.lumi, surf.diff, surf.tran = 0.75, 2.0, 0.5, 0.25
    for channel, settings in (("SPEC", {}), ("BUMP", {"IINX": 0})):
        texture = addon_module("lwo_strut.lwoBase")._surf_texture()
        texture.channel, texture.image = channel, SOURCE
        texture.settings = settings
        surf.textures[channel] = [texture]
    nodes = addon_module("gen_material").lwo2cycles(surf).mat.node_tree.nodes
    (shader,) = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
    assert source(shader.inputs["Specular IOR Level"]).type == "TEX_IMAGE"
    assert shader.inputs["Emission Strength"].default_value == 2.0
    assert shader.inputs["Alpha"].default_value == 0.75
    assert tuple(shader.inputs["Base Color"].default_value)[:3] == (0.5, 0.5, 0.5)
    assert not shader.inputs["Normal"].is_linked  # A normal map isn't a height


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
