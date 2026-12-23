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

"""Turn a material into a LightWave surface, the reverse of gen_material.

A surface has one value or a stack of images for each channel, not a tree of nodes. So
this only uses the Principled BSDF, and the images that are connected to it. The only
nodes in the file are those of normal maps, there is no channel for these.
"""

import math
import os
from typing import Any

import bpy

from .gen_material import BUMP_HEIGHT, EXTENSIONS
from .lwo_strut.lwoBase import (
    _obj_clip,
    _obj_node,
    _obj_nodeName,
    _obj_nodeserver,
    _obj_nodeTag,
    _obj_surf,
    _surf_texture,
)

WRAPS = {name: number for number, name in EXTENSIONS.items()}

# Only one side of the polygons is visible, or both
FRONT, BOTH = 1, 3

# These only change how the image gets to the input, not what it looks like.
PASSED = {"REROUTE", "RGBTOBW"}

# Inputs that a surface has nothing for: the name for the message, and the value that
# they have if they aren't used.
IGNORED = {
    "Subsurface Weight": ("subsurface scattering", 0.0),
    "Coat Weight": ("coat", 0.0),
    "Sheen Weight": ("sheen", 0.0),
}


def get_glossiness(roughness):
    """Return the glossiness for a roughness, the reverse of get_roughness."""
    if roughness <= 0.0:
        return 1.0
    return min(max((-4.0 * math.log2(roughness) - 1.0) / 10.0, 0.0), 1.0)


def convert_path(path):
    """Return a path as LightWave stores it, there is no slash after the drive."""
    path = path.replace("\\", "/")
    if path[1:3] == ":/":
        path = path[:2] + path[3:].lstrip("/")
    return path


class Found:
    """An image that is connected to an input."""

    def __init__(self, node, output):
        self.node = node
        self.output = output
        self.inverted = False
        self.is_glossiness = False  # The nodes that the import adds for it
        self.is_exact = True


def find_image(socket, depth=0):
    """Return the image that is connected to an input, or None."""
    if not socket.is_linked or depth > 50:
        return None
    link = socket.links[0]
    node = link.from_node
    if node.type == "TEX_IMAGE":
        return Found(node, link.from_socket.name) if node.image else None

    # Look at the factor of a Mix node last, that can have the alpha of the image.
    inputs = [x for x in node.inputs if x.is_linked and x.enabled]
    inputs.sort(key=lambda x: x.name.startswith("Fac"))
    for x in inputs:
        found = find_image(x, depth + 1)
        if found:
            break
    else:
        return None
    first = node.inputs[0]
    if node.type == "INVERT":
        found.inverted = not found.inverted
    elif node.type == "MATH" and node.operation == "SUBTRACT":
        if not first.is_linked and first.default_value == 1.0:
            found.inverted = not found.inverted
        else:
            found.is_exact = False
    elif node.type == "MATH" and node.operation == "POWER":
        found.is_glossiness = (
            not first.is_linked and abs(first.default_value - 2**-2.5) < 1e-5
        )
        found.is_exact = found.is_exact and found.is_glossiness
    elif node.type not in PASSED and not found.is_glossiness:
        found.is_exact = False
    return found


def find_shader(tree):
    """Return the shader that the material shows, and the one that is added to it."""
    outputs = [node for node in tree.nodes if node.type == "OUTPUT_MATERIAL"]
    outputs.sort(key=lambda node: not node.is_active_output)
    nodes, seen = outputs[:1], []
    while nodes:
        node = nodes.pop(0)
        if node in seen:
            continue
        seen.append(node)
        for socket in node.inputs:
            if socket.is_linked and socket.type == "SHADER":
                nodes.append(socket.links[0].from_node)
    for kind in ("BSDF_PRINCIPLED", "BSDF_GLASS", "BSDF_DIFFUSE", "EMISSION"):
        for node in seen:
            if node.type == kind:
                others = [x for x in seen if x != node and x.type.startswith("BSDF")]
                return node, others
    return None, []


class SurfaceBuilder:
    def __init__(self, material, lwo, exporter):
        self.material = material
        self.lwo = lwo
        self.exporter = exporter
        self.surf: Any = _obj_surf()

    def warn(self, text):
        self.exporter.problems.add(text, self.material.name)

    def build(self):
        surf, material = self.surf, self.material
        surf.side = FRONT if material.use_backface_culling else BOTH
        surf.colr = tuple(material.diffuse_color[:3])
        tree = material.node_tree if material.use_nodes else None
        if tree is None:
            return surf
        shader, others = find_shader(tree)
        if shader is None:
            self.warn("materials without a Principled BSDF")
        elif shader.type == "BSDF_PRINCIPLED":
            self.add_principled(shader)
            self.add_reflection(others)
        elif shader.type == "BSDF_GLASS":
            self.add_color(shader.inputs["Color"])
            self.add_bumps(shader.inputs["Normal"])
            surf.tran, surf.rind = 1.0, shader.inputs["IOR"].default_value
            surf.glos = get_glossiness(shader.inputs["Roughness"].default_value)
        elif shader.type == "BSDF_DIFFUSE":
            self.add_color(shader.inputs["Color"])
            self.add_bumps(shader.inputs["Normal"])
        else:
            self.add_color(shader.inputs["Color"])
            surf.lumi, surf.diff = shader.inputs["Strength"].default_value, 0.0
        return surf

    def add_principled(self, shader):
        surf, inputs = self.surf, shader.inputs
        self.add_color(inputs["Base Color"])
        self.add_emission(shader)

        surf.spec = min(inputs["Specular IOR Level"].default_value, 1.0)
        self.add_image("SPEC", inputs["Specular IOR Level"])

        surf.glos = get_glossiness(inputs["Roughness"].default_value)
        found = find_image(inputs["Roughness"])
        # The roughness isn't quite the opposite of the glossiness.
        if found and not found.is_glossiness:
            found.inverted = not found.inverted
            found.is_exact = False
        self.add_image("GLOS", inputs["Roughness"], found)

        transmission = inputs["Transmission Weight"].default_value
        surf.tran = 1.0 - inputs["Alpha"].default_value * (1.0 - transmission)
        if transmission:
            surf.rind = inputs["IOR"].default_value
        if inputs["Transmission Weight"].is_linked:
            self.warn("transmission")
        found = find_image(inputs["Alpha"])
        if found:
            found.inverted = not found.inverted
        self.add_image("TRAN", inputs["Alpha"], found)

        self.add_metallic(shader)
        self.add_bumps(inputs["Normal"])
        for name, (text, value) in IGNORED.items():
            if inputs[name].is_linked or inputs[name].default_value != value:
                self.warn(text)

    def add_metallic(self, shader):
        """Make a metal of a surface, the way use_metallic in gen_material reads it.

        A surface has no value for that. A metal only reflects, in its own color, so
        it has no diffuse part.
        """
        surf, socket = self.surf, shader.inputs["Metallic"]
        if socket.is_linked:
            if self.add_image("REFL", socket) is None:
                return
            surf.clrh = 1.0
            if surf.diff:
                found = find_image(socket)
                found.inverted = not found.inverted
                self.add_image("DIFF", socket, found)
        elif socket.default_value:
            surf.refl = surf.clrh = socket.default_value
            surf.diff *= 1.0 - socket.default_value
        else:
            return
        surf.rblr = shader.inputs["Roughness"].default_value

    def add_color(self, socket):
        if not socket.is_linked:
            self.surf.colr = tuple(socket.default_value)[:3]
            return
        # The import keeps the color of the surface in the input.
        self.surf.colr = tuple(socket.default_value)[:3]
        node = socket.links[0].from_node
        if node.type == "RGB":
            self.surf.colr = tuple(node.outputs[0].default_value)[:3]
        else:
            self.add_image("COLR", socket)

    def add_emission(self, shader):
        """A surface gives light in its own color, there is no other one for that."""
        surf = self.surf
        base, color = shader.inputs["Base Color"], shader.inputs["Emission Color"]
        strength = shader.inputs["Emission Strength"]
        light = tuple(color.default_value)[:3]
        if not strength.is_linked and (
            not strength.default_value or not (color.is_linked or any(light))
        ):
            return
        surf.lumi = strength.default_value
        self.add_image("LUMI", strength)
        if not base.is_linked and not any(tuple(base.default_value)[:3]):
            self.add_color(color)
            surf.diff = 0.0
        elif color.is_linked:
            a, b = find_image(color), find_image(base)
            if a and b and a.node == b.node:
                return
            if (
                base.is_linked
                and color.links[0].from_socket == base.links[0].from_socket
            ):
                return
            self.warn("the color of emission")
            if strength.is_linked:
                return
            # The image says where the light is, without it everything would be lit.
            surf.lumi = 0.0
            texture = self.add_image("LUMI", color)
            if texture:
                texture.opac = strength.default_value
        elif base.is_linked:
            surf.lumi *= max(light)
            self.warn("the color of emission")
        else:
            # The diffuse value can make the color itself darker than the light.
            diffuse = max(surf.colr) / max(light)
            same = (
                abs(a - b * diffuse) < 1e-4
                for a, b in zip(surf.colr, light, strict=True)
            )
            if diffuse <= 1.0 + 1e-4 and all(same):
                surf.colr, surf.diff = light, min(diffuse, 1.0)
            else:
                self.warn("the color of emission")

    def add_reflection(self, others):
        for node in others:
            color = node.inputs.get("Color")
            if node.type in ("BSDF_GLOSSY", "BSDF_ANISOTROPIC") and not color.is_linked:
                reflection = max(tuple(color.default_value)[:3])
                self.surf.refl = min(self.surf.refl + reflection, 1.0)
                self.surf.rblr = node.inputs["Roughness"].default_value
            else:
                self.warn("mixed shaders")

    def add_bumps(self, socket):
        while socket.is_linked:
            node = socket.links[0].from_node
            if node.type == "REROUTE":
                socket = node.inputs[0]
                continue
            if node.type == "NORMAL_MAP":
                self.add_normal_map(node)
                return
            if node.type != "BUMP":
                self.warn("nodes that change the normal")
                return
            texture = self.add_image("BUMP", node.inputs["Height"])
            if texture:
                size = self.exporter.bump_sizes.get(
                    (self.material.name, texture.uvname), 1.0
                )
                height = node.inputs["Distance"].default_value
                height *= node.inputs["Strength"].default_value
                height *= -1.0 if node.invert else 1.0
                texture.tamp = height / (BUMP_HEIGHT * size)
            socket = node.inputs["Normal"]

    def add_normal_map(self, normal_map):
        """Connect a node with the image of a normal map to the surface."""
        color, strength = normal_map.inputs["Color"], normal_map.inputs["Strength"]
        if not color.is_linked:
            return  # It doesn't change anything
        if normal_map.space != "TANGENT":
            self.warn("normal maps that aren't in tangent space")
            return
        found = find_image(color)
        if found and found.inverted:
            found.is_exact = False
        texture = self.get_texture(color, found, normal_map.uv_map)
        if texture is None:
            return
        if strength.is_linked:
            self.warn("images on the strength of a normal map")
        texture.nega = 0
        texture.axis = 2
        texture.position.size = (1.0, 1.0, 1.0, 0)
        texture.settings = {"IBMP": (strength.default_value,)}

        node: Any = _obj_nodeserver()
        node.name = "NormalMap"
        node.tag = _obj_nodeTag()
        node.tag.name = "NormalMap (1)"
        node.tag.coords = (-300, 0)
        node.tag.preview = "Normal"
        node.image = texture
        link = _obj_nodeName()
        link.name, link.inputname = "Surface", "Normal"
        link.inputnodename, link.inputoutputname = node.tag.name, "Normal"
        self.surf.nodes = _obj_node()
        self.surf.nodes.servers = [node]
        self.surf.nodes.connections = [link]

    def add_image(self, channel, socket, found=None):
        """Put the image that is connected to an input on a channel."""
        texture = self.get_texture(socket, found)
        if texture is None:
            return None
        texture.channel = channel
        # The order of the textures on a channel
        count = sum(x.channel == channel for x in self.surf.texture_blocks)
        texture.ordinal = bytes([0x80 + min(count, 0x7F)])
        self.surf.texture_blocks.append(texture)
        return texture

    def get_texture(self, socket, found=None, uvname=""):
        """Return a texture with the image that is connected to an input, or None."""
        if not socket.is_linked:
            return None
        found = found or find_image(socket)
        if found is None:
            self.warn("textures that aren't images")
            return None
        if found.output == "Alpha":
            self.warn("the alpha of images")
            return None
        uvname = self.get_uv_map(found.node, uvname)
        if uvname is None:
            return None
        clip = self.get_clip(found.node.image)
        if clip is None:
            return None
        if not found.is_exact:
            self.warn("nodes between an image and the shader")
        texture: Any = _surf_texture()
        texture.clipid = clip
        texture.uvname = uvname
        texture.nega = int(found.inverted)
        wrap = WRAPS.get(found.node.extension, 1)
        texture.wrap = (wrap, wrap)
        return texture

    def get_uv_map(self, node, name=""):
        """Return the name of the UV map that places an image, or None.

        name is the one to use if the image itself doesn't have one.
        """
        name = name or self.exporter.uv_maps.get(self.material.name)
        socket = node.inputs["Vector"]
        while socket.is_linked:
            link = socket.links[0]
            if link.from_node.type == "REROUTE":
                socket = link.from_node.inputs[0]
            elif link.from_node.type == "MAPPING":
                if node.projection == "FLAT":
                    self.warn("the Mapping of images")
                socket = link.from_node.inputs["Vector"]
            elif link.from_node.type == "UVMAP":
                name = link.from_node.uv_map or name
                break
            elif link.from_node.type == "TEX_COORD" and link.from_socket.name == "UV":
                break
            else:
                self.warn("images without a UV map")
                return None
        if name is None or node.projection != "FLAT":
            self.warn("images without a UV map")
            return None
        if name not in self.exporter.uv_names.get(self.material.name, ()):
            # The import can't add more than 8 of them.
            self.warn("images with a UV map that the object doesn't have")
            return None
        return name

    def get_clip(self, image):
        """Return the number of an image in the file, or None if it has no file."""
        if image.source != "FILE" or not image.filepath:
            self.warn("images that aren't saved as a file")
            return None
        path = os.path.abspath(bpy.path.abspath(image.filepath, library=image.library))
        if not os.path.isfile(path):
            self.exporter.problems.add("images that aren't on disk", image.name)
        path = convert_path(path)
        clips = self.lwo.clip_info
        for number, clip in clips.items():
            if clip.path == path:
                return number
        clip = _obj_clip()
        clip.path = path
        clips[len(clips) + 1] = clip
        return len(clips)


def build_surface(material, lwo, exporter):
    """Return the surface for a material, and add its images to the file."""
    return SurfaceBuilder(material, lwo, exporter).build()
