# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

import copy
import math
import os
import re
import struct
from collections.abc import Callable
from types import SimpleNamespace

import bpy
from mathutils import Euler, Matrix

from .gradients import ALPHA, add_gradient_layer, read_gradient
from .ilbm import is_ilbm, read_ilbm
from .lwo_strut.LWO1 import _surf_texture_5
from .lwo_strut.lwoBase import _surf_texture
from .patterns import add_math, add_pattern, read_pattern

# from .NodeArrange import nodemargin, ArrangeNodesOp, values


class _material:
    __slots__ = (
        "name",
        "mat",
        "smooth",
        "bumps",
    )

    def __init__(self, name=None):
        self.name = name
        self.mat = None
        self.smooth = False
        self.bumps = []  # The Bump nodes that scale_bumps still has to set


def get_existing(surf, use_existing_materials):
    m = None
    if not use_existing_materials:
        return m
    x = bpy.data.materials.get(surf.name)
    if x is not None:
        m = _material(surf.name)
        m.mat = x
        m.smooth = surf.smooth
    return m


# How each axis of the texture is made from the X, Y and Z of the object, by the
# major axis of the texture. Blender's Y is LightWave's Z, and the reverse. The
# first two are across and up the image. All of them only turn the texture, it
# would be mirrored otherwise.
PLANAR = (
    ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
    ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
)
# Here the last one is the major axis, which the image is wrapped around.
WRAPPED = (
    ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
    ((-1, 0, 0), (0, -1, 0), (0, 0, 1)),
    ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
)
UNCHANGED = ((1, 0, 0), (0, 1, 0), (0, 0, 1))

# LightWave's projection modes: Blender's name, and how to turn the texture.
# Front projection isn't here, it depends on the camera.
PROJECTIONS = {
    0: ("FLAT", PLANAR),
    1: ("TUBE", WRAPPED),
    2: ("SPHERE", WRAPPED),
    3: ("BOX", (UNCHANGED,) * 3),
}
UV_PROJECTION = 5
# The node groups for images that are repeated around an axis, Blender can't do that.
WRAPS = {1: "LightWave Cylinder", 2: "LightWave Sphere"}

# The mesh attribute with where the points are without the pivot of the layer.
POSITION = "lwo_position"

# LWOB files have the projection as text.
PROJECTION_NAMES = {
    "Planar Image Map": 0,
    "Cylindrical Image Map": 1,
    "Spherical Image Map": 2,
    "Cubic Image Map": 3,
}

EXTENSIONS = {0: "CLIP", 1: "REPEAT", 2: "MIRROR", 3: "EXTEND"}

# LightWave's opacity types. The others don't change the color by themselves.
BLEND_TYPES = {
    0: "MIX",
    1: "SUBTRACT",
    2: "DIFFERENCE",
    3: "MULTIPLY",
    4: "DIVIDE",
    7: "ADD",
}

# The channels with images that are used: the input of Blender's Principled BSDF,
# and if the image has colors. The others have values, which aren't converted.
CHANNELS = {
    "COLR": ("Base Color", True),
    "Metallic": ("Metallic", False),
    "Roughness": ("Roughness", False),
    "NORM": ("Normal", False),
}
# These have another meaning in LightWave's older materials.
PRINCIPLED_CHANNELS = {
    "SPEC": ("Specular IOR Level", False),
    "Luminous Color": ("Emission Color", True),
    "LUMI": ("Emission Strength", False),
}

# The channels of the older materials, in LWOB and LWO2 files. Those without an input
# are values that need another node, add_surface_images has them.
SURFACE_CHANNELS: dict[str, tuple[str | None, bool]] = {
    "SPEC": ("Specular IOR Level", False),
    "LUMI": ("Emission Strength", False),
    "GLOS": (None, False),
    "TRAN": (None, False),
    "BUMP": (None, False),
    "DIFF": (None, False),
    "REFL": (None, False),
}

# The attributes of a surface with the values of these channels. They are None if
# something is connected instead.
SURFACE_VALUES = {
    "SPEC": "spec",
    "LUMI": "lumi",
    "GLOS": "glos",
    "TRAN": "tran",
    "DIFF": "diff",
    "REFL": "refl",
}

# The reflection options of a surface that use an image around the scene
SPHERICAL_MAPS = (2, 3)

# How high the bumps of an image are, as a part of its size on the object. That
# isn't known for LightWave, this is what looks right.
BUMP_HEIGHT = 0.002
# The same for a procedural texture, as a part of the size of its largest parts.
PATTERN_BUMP_HEIGHT = 0.1

# The color of a normal map where it doesn't change the normal.
FLAT_NORMAL: tuple[float, ...] = (0.5, 0.5, 1.0, 1.0)

# The space for a node, across and down. Blender only knows the size of a node once
# it is drawn. A Mapping node is much taller than the others.
NODE_WIDTH = 300
NODE_HEIGHT = 300
NODE_HEIGHTS = {"MAPPING": 450, "TEX_NOISE": 400, "TEX_VORONOI": 450, "MAP_RANGE": 350}

# The inputs of the Surface node in LWO2 files.
SURFACE_INPUTS = {
    "Color": "COLR",
    "Normal": "NORM",
    "Specular": "SPEC",
    "Luminosity": "LUMI",
    "Glossiness": "GLOS",
    "Transparency": "TRAN",
    "Bump": "BUMP",
    "Diffuse": "DIFF",
    "Reflection": "REFL",
}

# The values of a Standard material node that a surface has as well.
STANDARD_VALUES = {
    "Luminosity": "lumi",
    "Diffuse": "diff",
    "Specular": "spec",
    "Glossiness": "glos",
    "Reflection": "refl",
    "Transparency": "tran",
    "Refraction Index": "rind",
    "Refraction Blur": "rblr",
}

# The values of a Dielectric node in an LWO2 file: the name of its setting in the
# files of older versions, and its name in those of newer ones.
DIELECTRIC_VALUES = {
    "colr": ("COLR", "Color"),
    "roughness": ("ROUG", "Roughness"),
    "rind": ("RRET", "Refraction Index"),
}
# Its inputs that are used
DIELECTRIC_INPUTS = {"Color": "COLR", "Roughness": "Roughness", "Normal": "NORM"}

# The noise nodes: the names of their settings for the contrast between the small
# and the large parts, and for the number of sizes.
NOISES = {"Turbulence2D": ("TSML", "TFRQ"), "Turbulence": ("TSML", "TFRE")}

# LightWave's blending modes for nodes, the others aren't used.
NOISE_BLEND_TYPES = {0: "MIX", 1: "ADD"}
ADDITIVE = 1


def get_value(texture):
    """Return the color, or the value as one, that a procedural texture has."""
    if isinstance(texture, _surf_texture_5):
        color = getattr(texture, "colr", None)
        if color:
            return tuple(value / 255.0 for value in color[:3])
        return ((getattr(texture, "valu", None) or 0) / 256.0,) * 3
    values = tuple(texture.valu or (0.0,))
    return values[:3] if len(values) >= 3 else values[:1] * 3


class _layer:
    """An image, a pattern or a gradient on a channel of a surface, for all LWO formats.

    A gradient that gets its input from an image node is a part of the image, ramp is
    a layer of its own.
    """

    def __init__(self, texture):
        self.image = texture.image
        self.pattern = read_pattern(texture)
        self.ramp = read_gradient(texture)
        self.value = get_value(texture) if self.pattern else (0.0, 0.0, 0.0)
        self.wrap = texture.wrap[0] if texture.wrap else 1
        self.opacity = 1.0 if texture.opac is None else texture.opac
        # These are only for images that are in a node.
        settings = getattr(texture, "settings", None) or {}
        self.output = getattr(texture, "output", None)
        self.background = settings.get("IBGC")
        self.strength = settings.get("IBMP", (1.0,))[0]
        # How high the bumps are, textures of the surface have their own setting.
        amplitude = getattr(texture, "tamp", None)
        self.amplitude = self.strength if amplitude is None else amplitude
        if self.pattern and amplitude is None:
            self.amplitude = self.value[0]
        self.gradient = settings.get("gradient")  # Only from find_mixed_image
        self.alpha_image = None
        self.inverted = any(settings.get(k) for k in ("IINX", "IINY", "IINZ"))
        # The normal of an Image node is made from its bumps, only a NormalMap
        # node has an image with normals.
        self.has_normals = not settings or "IINX" in settings
        if isinstance(texture, _surf_texture_5):
            flags = texture.flags or 0
            self.projection = PROJECTION_NAMES.get(texture.name or "")
            self.axis = 0 if flags & 1 else 1 if flags & 2 else 2
            self.negative = flags & 16
            self.blend_type: str | None = "MIX"
            self.is_alpha = False
            if not self.pattern:
                # It is still bytes if use_texture_alpha hasn't been called.
                alpha = getattr(texture, "alpha", None)
                self.alpha_image = alpha if isinstance(alpha, str) else None
            self.uvname = ""
            self.center = getattr(texture, "cntr", None) or (0.0, 0.0, 0.0)
            self.size = getattr(texture, "size", None) or (1.0, 1.0, 1.0)
            self.rotation = (0.0, 0.0, 0.0)
            repeat = (getattr(texture, "tfp0", None), getattr(texture, "tfp1", None))
        else:
            position = texture.position
            self.projection = texture.projection
            self.axis = texture.axis
            self.negative = texture.nega
            self.blend_type = BLEND_TYPES.get(texture.opactype)
            self.is_alpha = texture.opactype == ALPHA
            # Without a name it is the default of lwo_strut, not a map.
            self.uvname = texture.uvname if texture.uvname != "UVMap" else ""
            self.center = position.cntr[:3]
            self.size = position.size[:3]
            self.rotation = position.rota[:3]
            repeat = (getattr(texture, "wrpw", None), getattr(texture, "wrph", None))
        # How often the image goes around the axis, and from pole to pole of a sphere
        self.repeat = (1.0, 1.0)
        if self.projection in WRAPS and not self.pattern:
            width, height = (x or 1.0 for x in repeat)
            self.repeat = (width, height if self.projection == 2 else 1.0)
        if self.pattern:
            # Y and Z are swapped in Blender. A size of zero is one that isn't set.
            x, y, z = (size or 1.0 for size in self.size)
            self.pattern.size = (x, z, y)
            self.pattern.axis = {0: 0, 1: 2, 2: 1}.get(self.axis, 2)


def get_kind(surf):
    """Return the kind of material that a surface has, the key in TRANSLATIONS."""
    if hasattr(surf, "material"):  # Only in LWO3 files
        if surf.material == "Standard":  # The same as the older surfaces
            return "Surface"
        names = {"Principled BSDF": "Principled", "Dielectric": "Dielectric"}
        return names.get(surf.material, "Material")
    nodes = getattr(surf, "nodes", None)
    if nodes is None or (nodes.root and nodes.root.disabled):
        return "Surface"
    if nodes.material is not None and nodes.material.name == "Dielectric":
        return "Dielectric"
    if any(link.name == "Surface" for link in nodes.connections):
        return "Nodes"
    return "Surface"


def get_channels(surf):
    """Return the channels of a surface that are connected to the shader."""
    return TRANSLATIONS[get_kind(surf)][0]


def is_normal_map(texture):
    """Return whether an image is from a NormalMap node, only those have IINX."""
    return "IINX" in (getattr(texture, "settings", None) or {})


def is_used(texture):
    """Return whether a texture has an image, or is one that is known without it."""
    if getattr(texture, "type", "IMAP") != "IMAP" or not texture.image:
        # A procedural texture has the number of a clip too, but doesn't use it.
        return read_pattern(texture) is not None or read_gradient(texture) is not None
    return True


def has_image(layer):
    """Return whether a layer needs an image, patterns and gradients don't."""
    return not (layer.pattern or layer.ramp)


def get_textures(surf, channel):
    """Return the textures on a channel of a surface that aren't disabled."""
    textures = [texture for found in surf.textures.values() for texture in found]
    # Those without an image aren't in textures for LWOB files.
    blocks = getattr(surf, "texture_blocks", None) or ()
    old = [texture for texture in blocks if isinstance(texture, _surf_texture_5)]
    textures += [texture for texture in old if not texture.image]
    # LWOB files have no ordinals, there it is the order in the file.
    order = {id(texture): index for index, texture in enumerate(old)}
    textures.sort(key=lambda texture: order.get(id(texture), 0))
    return [
        texture
        for texture in textures
        if texture.channel == channel and getattr(texture, "enab", True)
    ]


def get_layers(surf, channel):
    """Return the textures on a channel that are used, the lowest one first.

    An Alpha layer on top of one that isn't used is left out as well, or it would cut
    out the layer below that.
    """
    textures = [
        texture
        for texture in get_textures(surf, channel)
        if not (channel == "BUMP" and is_normal_map(texture))
    ]
    textures.sort(key=lambda texture: getattr(texture, "ordinal", None) or b"")
    layers = []
    has_below = True
    for texture in textures:
        if getattr(texture, "opactype", None) != ALPHA:
            has_below = is_used(texture)
        if has_below and is_used(texture):
            layers.append(_layer(texture))
    return layers


def get_noise(surf, channel):
    """Return the noise on a channel of a surface, or None."""
    for texture in surf.textures.get(channel, ()):
        if getattr(texture, "func", None) in NOISES and texture.settings:
            return texture
    return None


def is_projected(surf):
    """Return whether a texture is placed on the object, without a UV map."""
    if any(get_noise(surf, channel) for channel in get_channels(surf)):
        return True
    return any(
        layer.pattern or layer.projection in PROJECTIONS
        for channel in get_channels(surf)
        for layer in get_layers(surf, channel)
    )


def use_node_layers(surf, textures, clips, images):
    """Use the layers of a Color Layer node as the color and images of a surface.

    A layer with one color is a procedural texture that is called Value. It hides
    what is below it, unless it is transparent.
    """
    color = tuple(surf.colr)
    shown = []
    for layer in sorted(textures, key=lambda texture: texture.ordinal or b""):
        if not layer.enab:
            continue
        if layer.type == "IMAP":
            if layer.clipid in clips:  # Often there is a layer without an image.
                texture = copy.copy(layer)
                texture.channel = "COLR"
                texture.image = images.get(layer.clipid)
                shown.append(texture)
            continue
        plain = layer.func == "Value" and len(layer.valu or ()) == 3
        if not plain and read_pattern(layer):
            texture = copy.copy(layer)
            texture.channel = "COLR"
            shown.append(texture)
            continue
        opaque = layer.opac >= 1.0
        if not plain or layer.opactype or layer.nega or (shown and not opaque):
            print(
                f"WARNING: {surf.name}: a {layer.func or layer.type} layer is not used"
            )
            continue
        if opaque:
            color, shown = layer.valu, []
        else:
            pairs = zip(color, layer.valu, strict=True)
            color = tuple(a + (b - a) * layer.opac for a, b in pairs)
    surf.colr = color
    surf.textures["COLR"] = shown


def find_mixed_image(surf, mixer):
    """Return the image that a Mixer node puts on its background, or None.

    This is only for an image with a Gradient node, which makes the colors from the
    brightness of the image. Both nodes have to use the normal blending mode.
    """

    def follow(node, name):
        """Return the node on an input, if nothing else is connected."""
        links = [link for link in surf.nodes.connections if link.name == node.tag.name]
        if [(link.inputname, link.inputoutputname) for link in links] == [
            (name, "Color")
        ]:
            return surf.nodes.find(links[0].inputnodename)
        return None

    def is_plain(node, *names):
        return not any(any(node.settings.get(name) or b"") for name in names)

    gradient = follow(mixer, "Fg Color")
    if gradient is None or gradient.name != "Gradient" or not gradient.gradient:
        return None
    image = follow(gradient, "Input")
    if image is None or image.image is None or image.image.opac != 1.0:
        return None
    if not (is_plain(mixer, "MMOD", "MINV") and is_plain(gradient, "CGMD")):
        return None
    if any("CKPS" not in key or "CKCL" not in key for key in gradient.gradient):
        return None
    background = mixer.settings.get("MBGC")
    opacity = mixer.settings.get("MOPC")
    if background is None or opacity is None:
        return None
    texture = copy.copy(image.image)
    texture.opac = opacity[0]
    texture.settings = {
        **texture.settings,
        "IBGC": background,
        "gradient": (gradient.gradient, gradient.settings.get("CKBG", (0, 0, 0))),
    }
    return texture


def find_noise(node):
    """Return a texture with the settings of a noise node, or None.

    Its colors have to be plain, and blended in a way that Blender has as well.
    """
    if node.name not in NOISES:
        return None
    settings = node.settings
    numbers = {
        name: int.from_bytes(settings.get(name) or b"", "big")
        for name in ("TMOD", "TINV")
    }
    if numbers["TINV"] or numbers["TMOD"] not in NOISE_BLEND_TYPES:
        return None
    if any(
        name not in settings for name in ("TBGC", "TFGC", "TOPC", *NOISES[node.name])
    ):
        return None
    texture = _surf_texture()
    texture.type, texture.func = "PROC", node.name
    texture.settings = {**settings, **numbers}
    return texture


def skip_invert(surf, node, output):
    """Return the node that is connected to an Invert node, instead of that one.

    With it are the name of its output, and whether there was an Invert node.
    """
    links = [k for k in surf.nodes.connections if k.name == node.tag.name]
    if node.name != "Invert" or [link.inputname for link in links] != ["In"]:
        return node, output, False
    below = surf.nodes.find(links[0].inputnodename)
    if below is None:
        return node, output, False
    return below, links[0].inputoutputname, True


def split_chunks(data):
    """Return the name and the data of each chunk, their sizes have two bytes."""
    chunks = []
    while len(data) >= 6:
        size = int.from_bytes(data[4:6], "big")
        chunks.append((data[:4], data[6 : 6 + size]))
        data = data[6 + size + size % 2 :]
    return chunks


def read_attributes(data):
    """Return the values of a material node in an LWO2 file, by their name."""
    values = {}
    for name, block in split_chunks(data):
        if name == b"META":
            values.update(read_attributes(block))
        elif name == b"ADAT":
            for _, entry in split_chunks(block):
                chunks = dict(split_chunks(entry))
                # The type is a name, followed by a chunk with a count and doubles.
                kind, _, rest = chunks.get(b"VALU", b"").partition(b"\0")
                if not kind.startswith(b"vparam"):
                    continue
                numbers = dict(split_chunks(rest[1 - len(kind) % 2 :]))
                found = numbers.get(b"VALU", b"")
                count = int.from_bytes(found[:4], "big")
                if count and len(found) >= 4 + 8 * count:
                    key = chunks.get(b"NAME", b"").rstrip(b"\0").decode("latin-1")
                    values[key] = struct.unpack_from(f">{count}d", found, 4)
    return values


def use_standard_material(surf, node):
    """Give a surface the values of the Standard node that is its material.

    This node has the same settings as a surface.
    """
    values = read_attributes(node.settings.get("SATR") or b"")
    if len(values.get("Color", ())) == 3:
        surf.colr = values["Color"]
    for name, attribute in STANDARD_VALUES.items():
        if name in values:
            setattr(surf, attribute, values[name][0])


def use_dielectric(surf, node, images):
    """Give a surface the values and images of the Dielectric node that it has."""
    values = read_attributes(node.settings.get("ATTR") or b"")
    for attribute, (old, name) in DIELECTRIC_VALUES.items():
        value = node.settings.get(old) or values.get(name)
        if value:
            setattr(surf, attribute, value if attribute == "colr" else value[0])
    surf.textures = {}
    for link in surf.nodes.connections:
        channel = DIELECTRIC_INPUTS.get(link.inputname)
        # The normal can be connected to the surface instead.
        own = link.name == node.tag.name
        if not channel or not (own or (link.name, channel) == ("Surface", "NORM")):
            continue
        source = surf.nodes.find(link.inputnodename)
        if source is None:
            continue
        source, output, inverted = skip_invert(surf, source, link.inputoutputname)
        if source.image is None:
            print(f"WARNING: {surf.name}: a {source.name} node is not used")
            continue
        texture = copy.copy(source.image)
        texture.channel = channel
        texture.output = output
        texture.nega = bool(texture.nega) != inverted
        texture.image = images.get(texture.clipid)
        surf.textures[channel] = [texture]


def get_connections(surf):
    """Return the connections that set the channels of a surface."""
    material = surf.nodes.material
    if material is None or material.name != "Standard":
        return [link for link in surf.nodes.connections if link.name == "Surface"]
    # The other inputs of the surface are replaced by the material.
    return [
        link
        for link in surf.nodes.connections
        if link.name == material.tag.name
        or (link.name == "Surface" and link.inputname in ("Normal", "Bump"))
    ]


def find_background(surf, node):
    """Return the image that an Image node is put on top of, or None."""
    for link in surf.nodes.connections:
        if (link.name, link.inputname) == (node.tag.name, "Bg Color"):
            below = surf.nodes.find(link.inputnodename)
            if below and below.image and link.inputoutputname == "Color":
                return below
    return None


def add_background(surf, node, texture, images):
    """Return the texture of an Image node, with the image that is below it first."""
    below = find_background(surf, node)
    mode = int.from_bytes(node.settings.get("IMOD") or b"", "big")
    if below is None or (mode == 0 and texture.opac == 1.0):
        return [texture]
    background = copy.copy(below.image)
    background.channel = texture.channel
    background.image = images.get(background.clipid)
    if mode not in NOISE_BLEND_TYPES:
        # The image below has the color, the other one changes it.
        print(f"WARNING: {surf.name}: blending mode {mode} of an image is not used")
        return [background]
    if mode == ADDITIVE:
        texture.opactype = next(k for k, v in BLEND_TYPES.items() if v == "ADD")
    return [background, texture]


def use_nodes(lwo, images):
    """Use the nodes that are connected to a surface in LWO2 files.

    In LWO3 files lwo_strut has already added them to the surface. A node is used
    instead of the textures of the same channel. images has the path that was
    found for each clip.
    """
    for surf in lwo.surfs.values():
        if get_kind(surf) == "Dielectric" and not hasattr(surf, "material"):
            use_dielectric(surf, surf.nodes.material, images)
        if get_kind(surf) != "Nodes":
            continue
        material = surf.nodes.material
        if material is not None:
            # The material is used instead of the values of the surface.
            for name in SURFACE_VALUES.values():
                setattr(surf, name, None)
            if material.name == "Standard":
                use_standard_material(surf, material)
        for link in get_connections(surf):
            channel = SURFACE_INPUTS.get(link.inputname)
            node = surf.nodes.find(link.inputnodename)
            if not channel or not node:
                continue
            output, inverted = link.inputoutputname, False
            if channel in SURFACE_CHANNELS:
                # The node replaces the images, also when it can't be used.
                surf.textures[channel] = []
                if channel in SURFACE_VALUES:
                    setattr(surf, SURFACE_VALUES[channel], None)
                node, output, inverted = skip_invert(surf, node, output)
            if node.image and not (channel == "BUMP" and is_normal_map(node.image)):
                texture = copy.copy(node.image)
                texture.channel = channel
                texture.output = output
                texture.nega = bool(texture.nega) != inverted
                texture.image = images.get(texture.clipid)
                surf.textures[channel] = [texture]
                if channel == "COLR" and output == "Color":
                    layers = add_background(surf, node, texture, images)
                    surf.textures[channel] = layers
            elif channel in SURFACE_CHANNELS and channel != "DIFF":
                print(f"WARNING: {surf.name}: a {node.name} node is not used")
            elif channel == "DIFF":
                links = [k for k in surf.nodes.connections if k.name == node.tag.name]
                noise = None if links or inverted else find_noise(node)
                if noise and output == "Color":
                    noise.channel = channel
                    surf.textures[channel] = [noise]
                else:
                    print(f"WARNING: {surf.name}: a {node.name} node is not used")
            elif channel == "COLR" and link.inputoutputname == "Color":
                texture = find_mixed_image(surf, node) if node.name == "Mixer" else None
                if node.name == "Color Layer" and node.textures.get("CTEX"):
                    use_node_layers(surf, node.textures["CTEX"], lwo.clips, images)
                elif texture:
                    texture.channel = channel
                    texture.image = images.get(texture.clipid)
                    surf.colr = texture.settings["IBGC"]
                    surf.textures[channel] = [texture]
                else:
                    print(f"WARNING: {surf.name}: a {node.name} node is not used")


def use_metallic(lwo):
    """Find the surfaces that are metals, and give them a metallic value.

    A surface in an LWO2 file has no value for that. The export makes one that only
    reflects, in its own color: the reflection and the color highlights are the
    metallic value, and the diffuse value is what is left.
    """

    def is_near(a, b):
        return abs(a - b) < 1e-4

    for surf in lwo.surfs.values():
        tint = getattr(surf, "clrh", None)
        if not tint or get_kind(surf) not in ("Surface", "Nodes"):
            continue
        used = {name: get_textures(surf, name) for name in ("REFL", "DIFF")}
        if not any(used.values()):
            if None in (surf.refl, surf.diff):
                continue
            if is_near(surf.refl, tint) and is_near(surf.diff, 1.0 - tint):
                surf.metallic, surf.refl, surf.diff = tint, 0.0, 1.0
            continue
        if tint != 1.0 or any(len(textures) != 1 for textures in used.values()):
            continue
        (metal,), (diffuse,) = used.values()
        same = all(
            getattr(metal, name, None) == getattr(diffuse, name, None)
            for name in ("type", "clipid", "uvname", "projection", "opac", "opactype")
        )
        if same and metal.type == "IMAP" and bool(metal.nega) != bool(diffuse.nega):
            metal.channel = "Metallic"
            surf.textures["Metallic"] = [metal]
            surf.textures["REFL"], surf.textures["DIFF"] = [], []
            surf.refl, surf.diff = 0.0, 1.0


def use_old_glossiness(lwo):
    """Give the surfaces of LWOB files the glossiness that LWO2 files have.

    The old one is the exponent of the highlight: 16 is low, 64 is medium, 256 is
    high and 1024 is the maximum. lwo_strut divides it by 256, like the others.
    """
    if lwo.lwo.file_type not in (b"LWOB", b"LWLO"):
        return
    for surf in lwo.surfs.values():
        if any(block.name == b"GLOS" for block in surf.raw):
            exponent = max(surf.glos * 256.0, 1.0)
            surf.glos = (math.log2(exponent) - 2.0) / 10.0


def add_reflection_clips(lwo):
    """Give the reflection images of LWOB files a clip, so that they are found."""
    for surf in lwo.surfs.values():
        if isinstance(surf.rimg, str):
            path, surf.rimg = surf.rimg, None
            if path and path != "(none)":
                surf.rimg = id(surf)
                lwo.clips[surf.rimg] = path


def use_reflection_images(lwo, images):
    """Set rimg to the path of the reflection image of each surface, or to None.

    Return the names of those that aren't found. images has the path of each clip.
    """
    names = set()
    for surf in lwo.surfs.values():
        clip, surf.rimg = surf.rimg, None
        used = surf.refl or surf.textures.get("REFL")
        if not clip or not used or surf.rfop not in SPHERICAL_MAPS:
            continue
        surf.rimg = images.get(clip)
        if surf.rimg is None and lwo.clips.get(clip):
            names.add(os.path.basename(lwo.clips[clip].replace("\\", "/")))
    return names


def get_alpha_textures(lwo):
    """Return the textures of LWOB files that have an image that cuts them out."""
    return [
        texture
        for surf in lwo.surfs.values()
        for texture in getattr(surf, "texture_blocks", None) or ()
        if isinstance(texture, _surf_texture_5) and getattr(texture, "alpha", None)
    ]


def add_alpha_clips(lwo):
    """Give the alpha images of LWOB files a clip, so that they are found."""
    for texture in get_alpha_textures(lwo):
        path = texture.alpha.split(b"\0")[0].decode("latin-1")
        texture.alpha = None
        if path and path != "(none)":
            texture.alpha = ("alpha", id(texture))
            lwo.clips[texture.alpha] = path


def use_texture_alpha(lwo, images):
    """Set alpha to the path of the alpha image of each texture, or to None.

    Return the names of those that aren't found. images has the path of each clip.
    """
    names = set()
    for texture in get_alpha_textures(lwo):
        clip, texture.alpha = texture.alpha, None
        if getattr(texture, "path", None):  # Without an image there is nothing to cut
            texture.alpha = images.get(clip)
            if texture.alpha is None:
                names.add(os.path.basename(lwo.clips[clip].replace("\\", "/")))
    return names


def use_stored_paths(lwo):
    """Give images that aren't found the path in the file, and return their names."""
    names = set()
    for surf in lwo.surfs.values():
        channels = get_channels(surf)
        for textures in surf.textures.values():
            for texture in textures:
                path = lwo.clips.get(texture.clipid)
                is_image = getattr(texture, "type", "IMAP") == "IMAP"
                used = is_image and texture.channel in channels
                if used and texture.image is None and path:
                    texture.image = path.replace("\\", "/")
                    names.add(os.path.basename(texture.image))
    return sorted(names)


def load_ilbm(image_path):
    """Return a new image from an Amiga ILBM file, or None if it is something else.

    Blender can't open those, so the image is saved in the .blend file.
    """
    with open(image_path, "rb") as f:
        if not is_ilbm(f.read(12)):
            return None
        f.seek(0)
        data = f.read()
    try:
        pixels = read_ilbm(data)
    except ValueError as err:
        print(f"WARNING: {image_path} can't be read: {err}")
        return None
    height, width = pixels.shape[:2]
    image = bpy.data.images.new(os.path.basename(image_path), width, height, alpha=True)
    # LightWave doesn't use the transparent color of these.
    image.alpha_mode = "CHANNEL_PACKED"
    # The first row is at the top, in Blender it is at the bottom.
    image.pixels.foreach_set((pixels[::-1] / 255.0).astype("float32").ravel())
    image.filepath_raw = image_path
    image.pack()
    return image


def load_image(image_path, has_colors=True):
    """Return the image at a path, it is only loaded once.

    One that is used for both colors and values is loaded for each of them, as
    the color space is a setting of the image.
    """
    basename = os.path.basename(image_path)
    for image in bpy.data.images:
        # Blender adds a number to a name that is already used.
        if basename in (image.name, re.sub(r"\.\d{3}$", "", image.name)):
            if image.colorspace_settings.is_data != has_colors:
                return image
    if os.path.isfile(image_path):
        image = load_ilbm(image_path) or bpy.data.images.load(image_path)
    else:
        # Blender can look for it later, with Find Missing Files.
        image = bpy.data.images.new(basename, 1, 1)
        image.source = "FILE"
        image.filepath = image_path
    if not has_colors:
        image.colorspace_settings.name = "Non-Color"
    return image


def add_place(tree, layer, has_pivot):
    """Add the nodes that place a texture on the object.

    The origin of an object is the pivot of its layer, but the place of an image
    doesn't depend on it. With has_pivot the meshes have the attribute POSITION.
    """
    x, y, z = layer.center
    heading, pitch, bank = layer.rotation
    if has_pivot:
        coordinates = tree.nodes.new("ShaderNodeAttribute")
        coordinates.attribute_name = POSITION
        position = coordinates.outputs["Vector"]
    else:
        coordinates = tree.nodes.new("ShaderNodeTexCoord")
        position = coordinates.outputs["Object"]
    place = tree.nodes.new("ShaderNodeMapping")
    place.vector_type = "TEXTURE"
    place.inputs["Location"].default_value = (x, z, y)
    place.inputs["Rotation"].default_value = (
        Euler((-pitch, bank, -heading), "YXZ").to_matrix().to_euler("XYZ")
    )
    # A size of zero is one that isn't set.
    x, y, z = (size or 1.0 for size in layer.size)
    place.inputs["Scale"].default_value = (x, z, y)
    tree.links.new(position, place.inputs["Vector"])
    return [coordinates, place]


def add_mapping(tree, layer, turn, has_pivot):
    """Add the nodes that place an image on the object, without a UV map."""
    coordinates, place = add_place(tree, layer, has_pivot)
    center = tree.nodes.new("ShaderNodeMapping")
    center.inputs["Location"].default_value = (0.5, 0.5, 0.5)
    center.inputs["Rotation"].default_value = Matrix(turn).to_euler("XYZ")

    tree.links.new(place.outputs["Vector"], center.inputs["Vector"])
    return [coordinates, place, center]


def add_gradient(tree, gradient, output):
    """Add the nodes that turn the brightness of an image into colors.

    The keys have an opacity, the background of the gradient shows through them.
    """
    keys, background = gradient
    ramp = tree.nodes.new("ShaderNodeValToRGB")
    elements = ramp.color_ramp.elements
    # Blender has one interpolation for all of the keys, and at most 32 of them.
    keys = sorted(keys, key=lambda key: key["CKPS"][0])[:32]
    while len(elements) > 1:
        elements.remove(elements[-1])
    for i, key in enumerate(keys):
        position = min(max(key["CKPS"][0], 0.0), 1.0)
        element = elements.new(position) if i else elements[0]
        element.position = position
        element.color = (*key["CKCL"], key.get("CKAL", (1.0,))[0])
    tree.links.new(output, ramp.inputs["Fac"])

    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    a, b = (i for i in mix.inputs if i.type == "RGBA")
    a.default_value = (*background, 1.0)
    tree.links.new(ramp.outputs["Alpha"], mix.inputs[0])
    tree.links.new(ramp.outputs["Color"], b)
    (output,) = (o for o in mix.outputs if o.type == "RGBA")
    return output, [ramp, mix]


def get_wrap(projection):
    """Return the node group that wraps an image around the Z axis, with repeats.

    It does the same as Blender's own Tube and Sphere projections. The place in the
    image is multiplied by how often it is repeated.
    """
    name = WRAPS[projection]
    tree = bpy.data.node_groups.get(name)
    if tree:
        return tree
    tree = bpy.data.node_groups.new(name, "ShaderNodeTree")
    tree.interface.new_socket("Vector", in_out="INPUT", socket_type="NodeSocketVector")
    for socket in ("Width", "Height"):
        tree.interface.new_socket(
            socket, in_out="INPUT", socket_type="NodeSocketFloat"
        ).default_value = 1.0
    tree.interface.new_socket("Vector", in_out="OUTPUT", socket_type="NodeSocketVector")
    inputs = tree.nodes.new("NodeGroupInput")
    outputs = tree.nodes.new("NodeGroupOutput")
    row = [inputs]

    def math_node(operation, a, b=0.0, c=0.0):
        node = tree.nodes.new("ShaderNodeMath")
        node.operation = operation
        for socket, value in zip(node.inputs, (a, b, c), strict=True):
            if isinstance(value, float):
                socket.default_value = value
            else:
                tree.links.new(value, socket)
        row.append(node)
        return node.outputs[0]

    separate = tree.nodes.new("ShaderNodeSeparateXYZ")
    row.append(separate)
    tree.links.new(inputs.outputs["Vector"], separate.inputs[0])
    # The middle of the image is at 0.5.
    x, y = (math_node("SUBTRACT", separate.outputs[i], 0.5) for i in range(2))
    z = separate.outputs[2]
    angle = math_node("ARCTAN2", x, y)
    u = math_node("MULTIPLY_ADD", angle, -0.5 / math.pi, 0.5)
    u = math_node("MULTIPLY", u, inputs.outputs["Width"])
    # Around the axis it is always repeated, also if the image has an end.
    u = math_node("FRACT", u)
    v = z
    if projection == 2:
        square = math_node("MULTIPLY_ADD", x, x, math_node("MULTIPLY", y, y))
        height = math_node("SUBTRACT", z, 0.5)
        pitch = math_node("ARCTAN2", height, math_node("SQRT", square))
        # LightWave starts at the top.
        down = math_node("MULTIPLY_ADD", pitch, -1.0 / math.pi, 0.5)
        down = math_node("MULTIPLY", down, inputs.outputs["Height"])
        v = math_node("SUBTRACT", 1.0, math_node("FRACT", down))
    combine = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(u, combine.inputs["X"])
    tree.links.new(v, combine.inputs["Y"])
    tree.links.new(combine.outputs[0], outputs.inputs["Vector"])
    for i, node in enumerate((*row, combine, outputs)):
        node.location = (200 * i, 0)
    return tree


def add_wrap(tree, layer, output):
    """Add the node that repeats an image around an axis."""
    wrap = tree.nodes.new("ShaderNodeGroup")
    wrap.node_tree = get_wrap(layer.projection)
    wrap.inputs["Width"].default_value, wrap.inputs["Height"].default_value = (
        layer.repeat
    )
    tree.links.new(output, wrap.inputs["Vector"])
    return wrap


def is_placed(layer):
    """Return whether Blender can place a texture like LightWave does."""
    if not has_image(layer):
        return True
    return layer.projection in PROJECTIONS or layer.projection == UV_PROJECTION


def add_image(tree, layer, image, has_pivot):
    """Add the nodes of an image, and return the image node and the output."""
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = EXTENSIONS.get(layer.wrap, "REPEAT")
    row = [texture]
    if layer.projection in PROJECTIONS:
        texture.projection, turns = PROJECTIONS[layer.projection]
        row = add_mapping(tree, layer, turns[layer.axis], has_pivot) + row
        if layer.repeat != (1.0, 1.0):
            texture.projection = "FLAT"
            row.insert(-1, add_wrap(tree, layer, row[-2].outputs["Vector"]))
        tree.links.new(row[-2].outputs["Vector"], texture.inputs["Vector"])
    elif layer.uvname:
        uv_map = tree.nodes.new("ShaderNodeUVMap")
        uv_map.uv_map = layer.uvname
        row.insert(0, uv_map)
        tree.links.new(uv_map.outputs["UV"], texture.inputs["Vector"])
    output = texture.outputs["Color"]

    if layer.output == "Alpha":
        output = texture.outputs["Alpha"]
    elif layer.output in ("Red", "Green", "Blue"):
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(output, separate.inputs["Color"])
        output = separate.outputs[layer.output]
        row.append(separate)
    elif layer.output == "Luma":
        luma = tree.nodes.new("ShaderNodeRGBToBW")
        tree.links.new(output, luma.inputs["Color"])
        output = luma.outputs["Val"]
        row.append(luma)

    if layer.negative:
        invert = tree.nodes.new("ShaderNodeInvert")
        tree.links.new(output, invert.inputs["Color"])
        output = invert.outputs["Color"]
        row.append(invert)

    return texture, output, row


def add_ramp(tree, layer, below, color):
    """Add the nodes of a gradient, and return the outputs with its color and opacity."""
    output, opacity, row = add_gradient_layer(tree, layer.ramp, below, color)
    if layer.negative:
        invert = tree.nodes.new("ShaderNodeInvert")
        tree.links.new(output, invert.inputs["Color"])
        output = invert.outputs["Color"]
        row.append(invert)
    return output, opacity, row


def add_shown(tree, layer, has_pivot):
    """Add the nodes of a pattern, and return the output with how much it shows."""
    row = []
    if layer.pattern.name != "Value":
        row = add_place(tree, layer, has_pivot)
    position = row[-1].outputs["Vector"] if row else None
    output, nodes = add_pattern(tree, layer.pattern, position)
    row += nodes
    if layer.negative and output is not None:
        invert = add_math(tree, "MULTIPLY_ADD", output, -1.0)
        invert.inputs[2].default_value = 1.0
        output = invert.outputs[0]
        row.append(invert)
    return output, row


def add_mask(tree, layer, has_pivot):
    """Add the nodes of an Alpha layer, and return the output with its value."""
    if layer.pattern:
        return add_shown(tree, layer, has_pivot)
    if layer.ramp:
        output, _, row = add_ramp(tree, layer, None, (0.0, 0.0, 0.0, 1.0))
        return output, row
    image = load_image(layer.image, False)
    if not image.size[0]:
        return None, []
    _, output, row = add_image(tree, layer, image, has_pivot)
    return output, row


def add_layer(tree, layer, image, below, color, has_pivot, mask=None):
    """Add the nodes of a texture, and return the output with the color.

    below is the output of the layer under this one. If there isn't one, the
    image goes on top of the color. mask is an output that is 0 where the image
    is cut out.
    """
    clip = False
    if layer.pattern:
        output = None
        pattern, row = add_shown(tree, layer, has_pivot)
    elif layer.ramp:
        # What is below shows through the keys that aren't opaque.
        output, pattern, row = add_ramp(tree, layer, below, color)
    else:
        texture, output, row = add_image(tree, layer, image, has_pivot)
        pattern = None
        # What is below shows around an image that isn't repeated.
        clip = texture.extension == "CLIP"
    if layer.gradient:
        output, nodes = add_gradient(tree, layer.gradient, output)
        row += nodes

    opaque = layer.blend_type == "MIX" and layer.opacity == 1.0
    if layer.pattern or pattern is not None or not opaque or clip or mask:
        mix = tree.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = layer.blend_type
        # A value can be more than 100%, luminosity often is.
        mix.clamp_factor = layer.opacity <= 1.0
        factor = mix.inputs[0]
        factor.default_value = layer.opacity
        opacity = None
        for shown in (texture.outputs["Alpha"] if clip else pattern, mask):
            if shown is None:
                continue
            value = layer.opacity if opacity is None else opacity
            alpha = add_math(tree, "MULTIPLY", shown, value)
            opacity = alpha.outputs[0]
            row.append(alpha)
        if opacity is not None:
            tree.links.new(opacity, factor)
        a, b = (i for i in mix.inputs if i.type == "RGBA")
        a.default_value = color
        if below is not None:
            tree.links.new(below, a)
        if output is None:
            b.default_value = (*layer.value, 1.0)
        else:
            tree.links.new(output, b)
        (output,) = (o for o in mix.outputs if o.type == "RGBA")
        row.append(mix)
    return output, row


def add_normal_map(tree, layer, output):
    """Add the node that turns the color of an image into a normal."""
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    normal_map.inputs["Strength"].default_value = layer.strength
    if layer.projection == UV_PROJECTION:
        normal_map.uv_map = layer.uvname
    tree.links.new(output, normal_map.inputs["Color"])
    return normal_map


def add_channel_images(
    tree, surf, channel, socket, has_colors, has_pivot, value=None, layers=None
):
    """Connect the textures on a channel of a surface to an input of the shader.

    They go on top of the value, or of what the input already has. layers has the
    textures if it isn't for all of them. Return a list with the nodes of each one,
    the lowest one first.
    """
    output = None
    rows = []
    top = None
    if layers is None:
        layers = get_layers(surf, channel)
    masks = {}  # The Alpha layer that is on top of a layer
    for layer, above in zip(layers, layers[1:], strict=False):
        if above.is_alpha and layer.blend_type and is_placed(above):
            if not has_image(above) or load_image(above.image, False).size[0]:
                masks[layer] = above
    for layer in layers:
        # An LWOB file has it with the image itself, at the same place.
        if layer.alpha_image and load_image(layer.alpha_image, False).size[0]:
            masks[layer] = mask = copy.copy(layer)
            mask.image, mask.negative = layer.alpha_image, False
    for layer in layers:
        if layer in masks.values():
            continue
        if has_colors:
            layer.opacity = min(layer.opacity, 1.0)
        supported = is_placed(layer)
        if not has_image(layer) and (channel == "NORM" or not layer.blend_type):
            name = layer.pattern.name if layer.pattern else layer.ramp.name
            print(f"WARNING: {surf.name}: a {name} texture is not used")
            continue
        # The brightness of an image with a gradient is a value, not a color.
        data = has_colors and not layer.gradient
        image = load_image(layer.image, data) if has_image(layer) else None
        if channel == "NORM":
            supported = supported and layer.has_normals
        # Images that are missing, or that Blender can't open, would make the surface
        # pink. Their nodes are only left to be connected to the shader.
        broken = image is not None and not image.size[0]
        name = image.name if image else ""
        if broken or not (supported and layer.blend_type):
            print(f"WARNING: {surf.name}: {name} is not connected")
        if not (supported and layer.blend_type):
            texture = tree.nodes.new("ShaderNodeTexImage")
            texture.image = image
            rows.append([texture])
            continue
        if channel == "NORM":
            color = FLAT_NORMAL
            if layer.inverted:
                print(f"WARNING: {surf.name}: {name} is not inverted")
        elif layer.background:
            color = (*layer.background, 1.0)
        elif value is not None:
            color = (value, value, value, 1.0)
        elif socket.type == "VALUE":
            color = (*[socket.default_value] * 3, 1.0)
        else:
            color = socket.default_value
        mask = None
        if layer in masks:
            mask, row = add_mask(tree, masks[layer], has_pivot)
            rows.append(row)
        result, row = add_layer(tree, layer, image, output, color, has_pivot, mask)
        rows.append(row)
        if broken:
            if channel == "NORM":
                row.append(add_normal_map(tree, layer, result))
            continue
        output = result
        top = layer, row
    if top is not None:
        if channel == "NORM":
            layer, row = top
            normal_map = add_normal_map(tree, layer, output)
            output = normal_map.outputs["Normal"]
            row.append(normal_map)
        tree.links.new(output, socket)
    return rows


def add_noise(tree, texture, socket, has_pivot):
    """Connect the noise of a node to an input, and return its nodes.

    Blender's noise has another pattern, only the size and the colors are the same.
    """
    settings = texture.settings
    roughness, count = (settings[name][0] for name in NOISES[texture.func])
    place = SimpleNamespace(
        center=settings.get("TPOS", (0.0, 0.0, 0.0)),
        size=settings.get("TSCL", (1.0, 1.0, 1.0)),
        rotation=settings.get("TROT", (0.0, 0.0, 0.0)),
    )
    row = add_place(tree, place, has_pivot)

    noise = tree.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 1.0
    noise.inputs["Detail"].default_value = max(count - 1.0, 0.0)
    noise.inputs["Roughness"].default_value = roughness
    tree.links.new(row[-1].outputs["Vector"], noise.inputs["Vector"])

    opacity = tree.nodes.new("ShaderNodeMath")
    opacity.operation = "MULTIPLY"
    opacity.inputs[1].default_value = settings["TOPC"][0]
    tree.links.new(noise.outputs[0], opacity.inputs[0])

    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = NOISE_BLEND_TYPES[settings["TMOD"]]
    a, b = (i for i in mix.inputs if i.type == "RGBA")
    a.default_value = (*settings["TBGC"], 1.0)
    b.default_value = (*settings["TFGC"], 1.0)
    tree.links.new(opacity.outputs[0], mix.inputs[0])
    (output,) = (o for o in mix.outputs if o.type == "RGBA")
    tree.links.new(output, socket)
    return [*row, noise, opacity, mix]


def get_roughness(glossiness):
    """Return the roughness for a glossiness.

    LightWave's highlight has the exponent 2 ** (10 * glossiness + 2), a roughness
    of (2 / (exponent + 2)) ** (1 / 4) has about the same size. Without that + 2,
    which only matters for the lowest values, it is 2 ** (-(10 * glossiness + 1) / 4).
    """
    return min(2 ** (-(10 * glossiness + 1) / 4), 1.0)


def add_glossiness(tree, surf, shader, has_pivot):
    """Use the images on the glossiness of a surface, as get_roughness does."""
    power = tree.nodes.new("ShaderNodeMath")
    power.operation = "POWER"
    power.inputs[0].default_value = 2**-2.5
    socket = power.inputs[1]
    rows = add_channel_images(tree, surf, "GLOS", socket, False, has_pivot, surf.glos)
    if not socket.is_linked:
        tree.nodes.remove(power)
        return rows
    scale = tree.nodes.new("ShaderNodeMath")
    scale.operation = "MULTIPLY"
    scale.inputs[1].default_value = 2**-0.25
    tree.links.new(power.outputs[0], scale.inputs[0])
    tree.links.new(scale.outputs[0], shader.inputs["Roughness"])
    rows[-1] += [power, scale]
    return rows


def add_transparency(tree, surf, shader, has_pivot):
    """Use the images on the transparency of a surface, the opposite of alpha."""
    alpha = tree.nodes.new("ShaderNodeMath")
    alpha.operation = "SUBTRACT"
    alpha.use_clamp = True
    alpha.inputs[0].default_value = 1.0
    socket = alpha.inputs[1]
    rows = add_channel_images(tree, surf, "TRAN", socket, False, has_pivot, surf.tran)
    if not socket.is_linked:
        tree.nodes.remove(alpha)
        return rows
    tree.links.new(alpha.outputs[0], shader.inputs["Alpha"])
    rows[-1].append(alpha)
    return rows


def split_bumps(layers):
    """Return the images on the bump channel, and a list for each pattern.

    An Alpha layer stays with the one below it, and so does a gradient, as it has no
    size that the height can depend on.
    """
    images: list[_layer] = []
    patterns: list[list[_layer]] = []
    last = images
    for layer in layers:
        if layer.pattern and not layer.is_alpha:
            last = []
            patterns.append(last)
        elif not layer.is_alpha and not layer.ramp:
            last = images
        last.append(layer)
    return images, patterns


def add_bumps(tree, surf, shader, has_pivot):
    """Use the textures on the bump channel of a surface, on top of a normal map.

    The images share a Bump node, a pattern has its own as the size is different.
    Return the nodes of each texture, and a list with the Bump node and the name of
    its UV map if scale_bumps has to set how high the bumps are.
    """
    all_rows, unknown = [], []
    normal = shader.inputs["Normal"]
    images, patterns = split_bumps(get_layers(surf, "BUMP"))
    for layers in (images, *patterns):
        if not layers:
            continue
        if all(layer.ramp for layer in layers):
            for layer in layers:
                print(f"WARNING: {surf.name}: a {layer.ramp.name} texture is not used")
            continue
        bump = tree.nodes.new("ShaderNodeBump")
        socket = bump.inputs["Height"]
        for layer in layers:
            if layer.pattern:
                layer.value = (1.0, 1.0, 1.0)
        rows = add_channel_images(
            tree, surf, "BUMP", socket, False, has_pivot, 0.0, layers
        )
        all_rows += rows
        sized = [x for x in layers if x.blend_type and is_placed(x) and not x.ramp]
        if not (socket.is_linked and sized):
            tree.nodes.remove(bump)
            continue
        layer = sized[-1]
        height = layer.amplitude * (1.0 if surf.bump is None else surf.bump)
        height *= PATTERN_BUMP_HEIGHT if layer.pattern else BUMP_HEIGHT
        if layer.pattern or layer.projection in PROJECTIONS:
            height *= max(abs(size) for size in layer.size) or 1.0
        else:
            unknown.append((bump, layer.uvname))
        bump.invert = height < 0.0
        bump.inputs["Strength"].default_value = 1.0
        bump.inputs["Distance"].default_value = abs(height)
        if normal.is_linked:
            tree.links.new(normal.links[0].from_socket, bump.inputs["Normal"])
        tree.links.new(bump.outputs["Normal"], normal)
        rows[-1].append(bump)
    return all_rows, unknown


def scale_bumps(material, me, index):
    """Set how high the bumps are of images that a UV map places on a mesh.

    That depends on the size of the images on the object. index is the slot of the
    material. The first mesh that has the material and the UV map is used.
    """
    unknown = []
    for bump, uvname in material.bumps:
        uvs = me.uv_layers.get(uvname) if uvname else me.uv_layers.active
        area = uv_area = 0.0
        for polygon in me.polygons if uvs else ():
            if polygon.material_index != index:
                continue
            points = [uvs.data[i].uv for i in polygon.loop_indices]
            pairs = zip(points, points[1:] + points[:1], strict=True)
            uv_area += abs(sum(a.cross(b) for a, b in pairs)) / 2
            area += polygon.area
        if uv_area and area:
            bump.inputs["Distance"].default_value *= math.sqrt(area / uv_area)
        else:
            unknown.append((bump, uvname))
    material.bumps = unknown


def add_surface_images(tree, surf, shader, has_pivot):
    """Connect the images that only the older materials have.

    Return the nodes of each image, and the bumps as add_bumps does.
    """
    rows = []
    for channel, value in (("SPEC", surf.spec), ("LUMI", surf.lumi)):
        socket = shader.inputs[SURFACE_CHANNELS[channel][0]]
        rows += reversed(
            add_channel_images(tree, surf, channel, socket, False, has_pivot, value)
        )
    # The light has the color of the surface, without the diffuse value.
    strength = shader.inputs["Emission Strength"]
    if strength.is_linked or strength.default_value:
        base, emission = shader.inputs["Base Color"], shader.inputs["Emission Color"]
        emission.default_value = (*tuple(base.default_value)[:3], 1.0)
        if base.is_linked:
            tree.links.new(base.links[0].from_socket, emission)
    rows += reversed(add_glossiness(tree, surf, shader, has_pivot))
    rows += reversed(add_transparency(tree, surf, shader, has_pivot))
    bump_rows, bumps = add_bumps(tree, surf, shader, has_pivot)
    rows += reversed(bump_rows)
    rows += reversed(add_diffuse(tree, surf, shader, has_pivot))
    rows += reversed(add_reflection(tree, surf, shader, has_pivot))
    return rows, bumps


def add_reflection(tree, surf, shader, has_pivot):
    """Add the reflection of a surface to its shader.

    In LightWave it is the same from every side, isn't colored by the surface and
    comes on top of the diffuse part. That is why it isn't an input of the shader.
    An image that is around the scene is reflected instead of the other objects.
    """
    if not surf.refl and not get_layers(surf, "REFL"):
        return []
    image = load_image(surf.rimg) if surf.rimg else None
    if image and image.size[0]:
        around = tree.nodes.new("ShaderNodeTexCoord")
        texture = tree.nodes.new("ShaderNodeTexEnvironment")
        texture.image = image
        reflection = tree.nodes.new("ShaderNodeEmission")
        tree.links.new(around.outputs["Reflection"], texture.inputs["Vector"])
        tree.links.new(texture.outputs["Color"], reflection.inputs["Color"])
        socket = reflection.inputs["Strength"]
        row = [around, texture, reflection]
    else:
        reflection = tree.nodes.new("ShaderNodeBsdfAnisotropic")
        reflection.inputs["Roughness"].default_value = min(surf.rblr or 0.0, 1.0)
        normal = shader.inputs["Normal"]
        if normal.is_linked:
            tree.links.new(normal.links[0].from_socket, reflection.inputs["Normal"])
        socket = reflection.inputs["Color"]
        row = [reflection]
    value = min(max(surf.refl or 0.0, 0.0), 1.0)
    if socket.type == "VALUE":
        socket.default_value = value
    else:
        socket.default_value = (value, value, value, 1.0)
    rows = add_channel_images(tree, surf, "REFL", socket, False, has_pivot, value)

    (link,) = shader.outputs[0].links
    output, surface = link.to_node, link.to_socket
    both = tree.nodes.new("ShaderNodeAddShader")
    both.location = output.location
    output.location.x += NODE_WIDTH
    tree.links.new(shader.outputs[0], both.inputs[0])
    tree.links.new(reflection.outputs[0], both.inputs[1])
    tree.links.new(both.outputs[0], surface)
    return [*rows, row]


def add_diffuse(tree, surf, shader, has_pivot):
    """Multiply the color by the diffuse value of a surface.

    That is an image, noise or a plain value, the Principled BSDF doesn't have it.
    Return a list with the nodes of each image, as add_channel_images does.
    """
    base = shader.inputs["Base Color"]
    value = tree.nodes.new("ShaderNodeRGBToBW")
    socket = value.inputs["Color"]
    noise = get_noise(surf, "DIFF")
    if noise:
        rows = [add_noise(tree, noise, socket, has_pivot)]
    else:
        rows = add_channel_images(
            tree, surf, "DIFF", socket, False, has_pivot, surf.diff
        )
    plain = not socket.is_linked
    if plain:
        tree.nodes.remove(value)
        if surf.diff is None or surf.diff == 1.0:
            return rows
        if not base.is_linked:
            color = tuple(base.default_value)
            values = (min(max(x * surf.diff, 0.0), 1.0) for x in color[:3])
            base.default_value = (*values, color[3])
            return rows

    multiply = tree.nodes.new("ShaderNodeMix")
    multiply.data_type = "RGBA"
    multiply.blend_type = "MULTIPLY"
    multiply.clamp_result = True
    multiply.inputs[0].default_value = 1.0
    a, b = (i for i in multiply.inputs if i.type == "RGBA")
    a.default_value = base.default_value
    if base.is_linked:
        tree.links.new(base.links[0].from_socket, a)
    (output,) = (o for o in multiply.outputs if o.type == "RGBA")
    tree.links.new(output, base)
    if plain:
        b.default_value = (surf.diff, surf.diff, surf.diff, 1.0)
        rows.append([multiply])
    else:
        tree.links.new(value.outputs["Val"], b)
        rows[-1] += [value, multiply]
    return rows


def set_values(shader, values):
    for name, value in values.items():
        if value is not None:
            shader.inputs[name].default_value = value


def set_surface(surf, shader):
    """Set the values of the older materials, besides the diffuse value."""
    values = {
        "Specular IOR Level": None if surf.spec is None else min(surf.spec, 1.0),
        "Emission Strength": surf.lumi,
        "Metallic": getattr(surf, "metallic", None),  # From use_metallic
        "Roughness": None if surf.glos is None else get_roughness(surf.glos),
        "Alpha": None if surf.tran is None else min(max(1.0 - surf.tran, 0.0), 1.0),
    }
    set_values(shader, values)


def set_material(surf, shader):
    """Set the values that all of the materials in LWO3 files can have."""
    set_values(shader, {"Roughness": surf.roughness, "Metallic": surf.metallic})


def set_dielectric(surf, shader):
    """Set the values of LightWave's glass.

    The color that light gets on its way through it isn't used, Blender only has
    that for a volume.
    """
    values = {
        "Roughness": getattr(surf, "roughness", None),
        "IOR": surf.rind,
        "Transmission Weight": 1.0,
    }
    set_values(shader, values)


def set_principled(surf, shader):
    """Set the values of LightWave's own Principled BSDF."""
    set_material(surf, shader)
    color = surf.lumi_colr
    values = {
        "Specular IOR Level": surf.spec,
        "Emission Strength": surf.lumi,
        "Emission Color": None if color is None else (*color, 1.0),
    }
    if surf.tran:
        # Something that doesn't bend the light still has highlights in LightWave.
        if surf.rind and surf.rind > 1.0:
            values |= {"Transmission Weight": surf.tran, "IOR": surf.rind}
        else:
            values["Alpha"] = min(max(1.0 - surf.tran, 0.0), 1.0)
    set_values(shader, values)


# How each kind of material is translated: its channels that are used, and what
# sets the values that aren't images, besides the color. To add another kind, such
# as that of another renderer, get_kind has to return it.
TRANSLATIONS: dict[str, tuple[dict, Callable | None]] = {
    "Surface": (CHANNELS | SURFACE_CHANNELS, set_surface),
    "Nodes": (CHANNELS | SURFACE_CHANNELS, set_surface),  # After use_nodes
    "Material": (CHANNELS, set_material),
    "Dielectric": (CHANNELS, set_dielectric),
    "Principled": (CHANNELS | PRINCIPLED_CHANNELS, set_principled),
}


def warn_unused(surf):
    """Print which procedural textures and gradients of a surface aren't used."""
    names = set()
    for channel in get_channels(surf):
        for texture in get_textures(surf, channel):
            if getattr(texture, "type", None) in ("PROC", "GRAD"):
                name = texture.func or f"{texture.pnam or ''} Gradient".strip()
            elif isinstance(texture, _surf_texture_5) and not texture.image:
                name = texture.name or ""
                if name in PROJECTION_NAMES:
                    continue
            else:
                continue
            if name and not is_used(texture):
                names.add(name)
    for name in sorted(names):
        print(f"WARNING: {surf.name}: a {name} texture is not used")


def place_nodes(shader, rows):
    """Place each row of nodes to the left of the shader, below the one before it.

    They are all at the same place otherwise.
    """
    x, y = shader.location
    for row in rows:
        for i, node in enumerate(reversed(row)):
            node.location = (x - NODE_WIDTH * (i + 1), y)
        y -= max(NODE_HEIGHTS.get(node.type, NODE_HEIGHT) for node in row)


def lwo2cycles(surf_data, has_pivot=False):
    m = _material(surf_data.name)
    mat_name = surf_data.name

    m.smooth = surf_data.smooth
    m.mat = bpy.data.materials.new(mat_name)
    m.mat.use_nodes = True
    tree = m.mat.node_tree

    color = (*surf_data.colr[:3], 1.0)
    # Node names are translated when Blender runs in another language, types are not.
    d = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    d.inputs[0].default_value = color
    channels, set_other_values = TRANSLATIONS[get_kind(surf_data)]
    if set_other_values:
        set_other_values(surf_data, d)

    rows = []
    older = SURFACE_CHANNELS.keys() <= channels.keys()
    for channel, (name, has_colors) in channels.items():
        if older and channel in SURFACE_CHANNELS:
            continue
        socket = d.inputs[name]
        rows += reversed(
            add_channel_images(tree, surf_data, channel, socket, has_colors, has_pivot)
        )
    if older:  # These need the color and the normal
        warn_unused(surf_data)
        surface_rows, m.bumps = add_surface_images(tree, surf_data, d, has_pivot)
        rows += surface_rows

    place_nodes(d, rows)

    return m
