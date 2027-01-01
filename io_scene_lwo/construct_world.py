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

"""Build the background of a LightWave scene, and its ambient light."""

import math
import os
from types import SimpleNamespace

import bpy
from mathutils import Matrix

from .construct_ik import rotation
from .gen_material import BLEND_TYPES, PROJECTIONS, add_gradient, add_layer, load_image

BLACK = (0.0, 0.0, 0.0)

# LightWave's default for how fast the colors of a gradient change at the horizon
SQUEEZE = 6.0

# Plugins that only repeat the settings of the scene
SETTINGS_PLUGINS = {"Backdrop"}


class _block:
    """The text between { and } in the data of a plugin.

    lines has the ones that aren't in a block inside of this one, with the first
    one after the name.
    """

    def __init__(self, name=""):
        self.name = name
        self.lines: list[str] = []
        self.blocks: list[_block] = []

    def find(self, *names):
        """Return the first block with this name, inside the first with the previous."""
        block: _block | None = self
        for name in names:
            if block is None:
                return None
            block = next((x for x in block.blocks if x.name == name), None)
        return block

    def text(self, keyword):
        for line in self.lines:
            if line.partition(" ")[0] == keyword:
                return line.partition(" ")[2].strip().strip('"')
        return ""

    def numbers(self, keyword):
        return to_numbers(self.text(keyword))


def to_numbers(text):
    try:
        return [float(x) for x in text.split()]
    except ValueError:
        return []


def read_blocks(lines):
    """Return the lines of a plugin as a block."""
    stack = [_block()]
    for line in lines:
        if line.startswith("{"):
            block = _block(line[1:].strip())
            stack[-1].blocks.append(block)
            stack.append(block)
        elif line.startswith("}"):
            if len(stack) > 1:
                stack.pop()
        elif line:
            stack[-1].lines.append(line)
    return stack[0]


def get_color(lws, keyword, default=BLACK):
    """Return a color of the scene, older files have it from 0 to 255."""
    color = lws.numbers(keyword)
    if not color or len(color) != 3:
        return default
    return tuple(x / (255 if lws.version < 3 else 1) for x in color)


def get_ambient(lws):
    """Return the light that comes from everywhere."""
    intensity = lws.number("AmbientIntensity", "AmbIntensity") or 0.0
    return tuple(x * intensity for x in get_color(lws, "AmbientColor", (1.0,) * 3))


class _backdrop:
    """What is behind a scene. output has the color, or is None if it is only color."""

    def __init__(self, lws, tree, finder):
        self.lws = lws
        self.tree = tree
        self.finder = finder
        self.color = get_color(lws, "BackdropColor")
        self.output: bpy.types.NodeSocket | None = None
        self.missing = []  # Names of images
        self.failed = []  # What isn't imported

    def build(self):
        if 0 == self.lws.integer("SolidBackdrop"):
            self.add_sky()
        for plugin in self.lws.plugins:
            if "EnvironmentHandler" != plugin.type or not plugin.enabled:
                continue
            if "LW_ImageWorld" == plugin.name:
                self.add_image_world(read_blocks(plugin.lines))
            elif "LW_TextureEnvironment" == plugin.name:
                self.add_textures(read_blocks(plugin.lines))
            elif plugin.name not in SETTINGS_PLUGINS:
                self.add_failed(plugin.name)

    def add_failed(self, name):
        if name not in self.failed:
            self.failed.append(name)

    def math(self, operation, a, b=None):
        """Add a calculation, a and b are numbers or outputs."""
        node = self.tree.nodes.new("ShaderNodeMath")
        node.operation = operation
        for socket, value in zip(node.inputs, (a, b), strict=False):
            if isinstance(value, bpy.types.NodeSocket):
                self.tree.links.new(value, socket)
            elif value is not None:
                socket.default_value = value
        return node.outputs[0]

    def mix(self, factor, a, b):
        """Mix two colors or outputs with colors."""
        node = self.tree.nodes.new("ShaderNodeMix")
        node.data_type = "RGBA"
        sockets = [node.inputs[0], *(x for x in node.inputs if "RGBA" == x.type)]
        for socket, value in zip(sockets, (factor, a, b), strict=True):
            if isinstance(value, bpy.types.NodeSocket):
                self.tree.links.new(value, socket)
            else:
                socket.default_value = value if socket == sockets[0] else (*value, 1.0)
        return next(x for x in node.outputs if "RGBA" == x.type)

    def add_sky(self):
        """Add the colors from the top of the sky to the bottom.

        The SDK says that a squeeze of 1 is linear between the horizon and the pole,
        and that the color changes faster near the horizon if it is higher. How it
        does that isn't documented.
        """
        coordinates = self.tree.nodes.new("ShaderNodeTexCoord")
        separate = self.tree.nodes.new("ShaderNodeSeparateXYZ")
        self.tree.links.new(coordinates.outputs["Object"], separate.inputs[0])
        height = separate.outputs["Z"]
        rest = self.math("SUBTRACT", 1.0, self.math("ABSOLUTE", height))
        halves = []
        for name, horizon, pole in (
            ("GroundSqueezeAmount", "GroundColor", "NadirColor"),
            ("SkySqueezeAmount", "SkyColor", "ZenithColor"),
        ):
            squeeze = self.lws.number(name) or SQUEEZE
            factor = self.math("POWER", rest, squeeze)
            colors = [get_color(self.lws, x) for x in (pole, horizon)]
            halves.append(self.mix(factor, *colors))
        above = self.math("GREATER_THAN", height, 0.0)
        self.output = self.mix(above, *halves)

    def load(self, path):
        """Return the image with this path, or None."""
        found = self.finder.find(path)
        image = load_image(found) if found else None
        if image is None or not image.size[0]:
            name = os.path.basename(path.replace("\\", "/"))
            if name not in self.missing:
                self.missing.append(name)
            return None
        return image

    def add_image_world(self, data):
        """Add an image that is wrapped around the scene, seen from the inside.

        The middle of the image is in front, along LightWave's Z, if it isn't turned.
        """
        clip = data.find("Clip", "Still")
        values = [to_numbers(x) for x in data.lines]
        if clip is None or not clip.lines or len(values) < 5 or not all(values):
            self.add_failed("LW_ImageWorld")
            return
        heading, pitch, brightness = (x[0] for x in values[2:5])
        image = self.load(clip.lines[0].strip('"'))
        if image is None:
            return
        coordinates = self.tree.nodes.new("ShaderNodeTexCoord")
        place = self.tree.nodes.new("ShaderNodeMapping")
        # Blender has the middle of the image along X.
        turn = Matrix.Rotation(-math.pi / 2, 4, "Z")
        turn = turn @ rotation((heading, pitch, 0.0)).inverted()
        place.inputs["Rotation"].default_value = turn.to_euler("XYZ")
        self.tree.links.new(coordinates.outputs["Object"], place.inputs["Vector"])
        texture = self.tree.nodes.new("ShaderNodeTexEnvironment")
        texture.image = image
        self.tree.links.new(place.outputs[0], texture.inputs["Vector"])
        self.output = texture.outputs["Color"]
        if brightness != 1:
            scale = self.tree.nodes.new("ShaderNodeVectorMath")
            scale.operation = "SCALE"
            scale.inputs["Scale"].default_value = brightness
            self.tree.links.new(self.output, scale.inputs[0])
            self.output = scale.outputs[0]

    def add_textures(self, data):
        """Add the layers of a texture that is around the scene."""
        textures = data.find("TextureBlock")
        # The images are placed on a ball with this size.
        scale = (to_numbers(data.lines[0]) or [1.0])[0] if data.lines else 1.0
        for texture in textures.blocks if textures else ():
            for kind in ("ImageMap", "Gradient", "Procedural"):
                block = texture.find(kind)
                if block is None or block.numbers("Enable") == [0]:
                    continue
                settings = block.find("Opacity")
                numbers = [to_numbers(x) for x in settings.lines] if settings else []
                values = [x[0] for x in numbers if x]
                kind_of_blend, opacity = values[:2] if len(values) > 1 else (0, 1.0)
                blend_type = BLEND_TYPES.get(int(kind_of_blend))
                if "ImageMap" == kind and blend_type:
                    self.add_texture(texture, block, blend_type, opacity, scale)
                elif "Gradient" == kind and "MIX" == blend_type:
                    self.add_colors(texture, opacity)
                else:
                    func = texture.find("Func")
                    name = func.lines[0].strip('"') if func and func.lines else kind
                    self.add_failed(name)

    def add_texture(self, texture, block, blend_type, opacity, scale):
        still = texture.find("Image", "Clip", "Still")
        projection = int((texture.numbers("Projection") or [-1])[0])
        if still is None or not still.lines or projection not in PROJECTIONS:
            self.add_failed("ImageMap")
            return
        place = texture.find("TextureMap")
        values = {}
        for name in ("Center", "Size", "Rotation"):
            found = place.find(name) if place else None
            numbers = to_numbers(found.lines[0]) if found and found.lines else []
            if 3 == len(numbers):
                values[name.lower()] = numbers
        size = [x / (scale or 1.0) for x in values.get("size", (1.0,) * 3)]
        center = [x / (scale or 1.0) for x in values.get("center", BLACK)]
        layer = SimpleNamespace(
            projection=projection,
            axis=int((texture.numbers("Axis") or [1])[0]),
            wrap=int((texture.numbers("WrapOptions") or [1])[0]),
            negative=block.numbers("Negative") == [1],
            blend_type=blend_type,
            opacity=opacity,
            output=None,
            gradient=None,
            pattern=None,
            ramp=None,
            uvname="",
            center=center,
            size=size,
            repeat=(1.0, 1.0),
            rotation=values.get("rotation", BLACK),
        )
        image = self.load(still.lines[0].strip('"'))
        if image:
            color = (*self.color, 1.0)
            below = self.output
            self.output, _ = add_layer(self.tree, layer, image, below, color, False)

    def add_colors(self, texture, opacity):
        """Add a gradient, that gives other colors to the layers below it."""
        floats = texture.numbers("KeyFloats")
        start = texture.numbers("GradStart") or [0.0]
        end = texture.numbers("GradEnd") or [1.0]
        if "Previous Layer" != texture.text("ParamName") or [0.0, 1.0] != start + end:
            self.add_failed("Gradient")
            return
        if self.output is None or len(floats) < 5:
            return
        keys = [
            {"CKPS": floats[i : i + 1], "CKCL": floats[i + 1 : i + 4]}
            | {"CKAL": floats[i + 4 : i + 5]}
            for i in range(0, len(floats) - 4, 5)
        ]
        colors, _ = add_gradient(self.tree, (keys, BLACK), self.output)
        self.output = self.mix(opacity, self.output, colors)


def add_background(tree, value, strength=1.0):
    """Add a shader with a color, or with the output of a node."""
    node = tree.nodes.new("ShaderNodeBackground")
    node.inputs["Strength"].default_value = strength
    if isinstance(value, bpy.types.NodeSocket):
        tree.links.new(value, node.inputs["Color"])
    else:
        node.inputs["Color"].default_value = (*value, 1.0)
    return node.outputs[0]


def add_output(tree, target, rays, light, backdrop):
    """Use the backdrop for the light paths with these names, and light for others."""
    paths = tree.nodes.new("ShaderNodeLightPath")
    output = tree.nodes.new("ShaderNodeOutputWorld")
    output.target = target
    factor = paths.outputs[rays[0]]
    for name in rays[1:]:
        add = tree.nodes.new("ShaderNodeMath")
        add.operation = "MAXIMUM"
        tree.links.new(factor, add.inputs[0])
        tree.links.new(paths.outputs[name], add.inputs[1])
        factor = add.outputs[0]
    mix = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(factor, mix.inputs[0])
    tree.links.new(light, mix.inputs[1])
    tree.links.new(backdrop, mix.inputs[2])
    tree.links.new(mix.outputs[0], output.inputs["Surface"])


def place_nodes(tree):
    """Put each node to the left of the ones that use it."""
    columns: dict[str, int] = {}

    def visit(node, column):
        if column <= columns.get(node.name, -1):
            return
        columns[node.name] = column
        for socket in node.inputs:
            for link in socket.links:
                visit(link.from_node, column + 1)

    for node in tree.nodes:
        if node.type in ("OUTPUT_WORLD", "GROUP_OUTPUT"):
            visit(node, 0)
    rows: dict[int, int] = {}
    for node in tree.nodes:
        column = columns.get(node.name, 0)
        row = rows.get(column, 0)
        rows[column] = row + 1
        node.location = (-300 * column, -350 * row)


def build_world(lws, finder):
    """Return a world, and the names of images and of what couldn't be imported.

    Surfaces aren't lit by the backdrop in LightWave, unless radiosity is used. It
    is only seen, also in reflections.
    """
    world = bpy.data.worlds.new(lws.name)
    world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()
    backdrop = _backdrop(lws, tree, finder)
    backdrop.build()
    color = backdrop.output or backdrop.color
    ambient = get_ambient(lws)
    # This is for the 3D View.
    world.color = backdrop.color

    shader = add_background(tree, color)
    light = add_background(tree, ambient)
    if lws.integer("EnableRadiosity"):
        intensity = lws.number("RadiosityIntensity")
        intensity = 1.0 if intensity is None else intensity
        add = tree.nodes.new("ShaderNodeAddShader")
        tree.links.new(light, add.inputs[0])
        tree.links.new(add_background(tree, color, intensity), add.inputs[1])
        light = add.outputs[0]
    # EEVEE has one light for reflections and for everything else, so there the
    # reflections have to be of the ambient light.
    rays = ("Is Camera Ray", "Is Glossy Ray", "Is Transmission Ray")
    add_output(tree, "CYCLES", rays, light, shader)
    add_output(tree, "EEVEE", rays[:1], light, shader)
    place_nodes(tree)
    return world, backdrop.missing, backdrop.failed
