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

import os

import bpy
from mathutils import Euler, Matrix

from .lwo_strut.LWO1 import _surf_texture_5

# from .NodeArrange import nodemargin, ArrangeNodesOp, values


class _material:
    __slots__ = (
        "name",
        "mat",
        "smooth",
    )

    def __init__(self, name=None):
        self.name = name
        self.mat = None
        self.smooth = False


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
    ((1, 0, 0), (0, 0, -1), (0, 1, 0)),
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


class _layer:
    """An image on the color of a surface, the same for all LWO formats."""

    def __init__(self, texture):
        self.image = texture.image
        self.wrap = texture.wrap[0] if texture.wrap else 1
        self.opacity = 1.0 if texture.opac is None else texture.opac
        if isinstance(texture, _surf_texture_5):
            flags = texture.flags or 0
            self.projection = PROJECTION_NAMES.get(texture.name or "")
            self.axis = 0 if flags & 1 else 1 if flags & 2 else 2
            self.negative = flags & 16
            self.blend_type: str | None = "MIX"
            self.uvname = ""
            self.center = getattr(texture, "cntr", None) or (0.0, 0.0, 0.0)
            self.size = getattr(texture, "size", None) or (1.0, 1.0, 1.0)
            self.rotation = (0.0, 0.0, 0.0)
        else:
            position = texture.position
            self.projection = texture.projection
            self.axis = texture.axis
            self.negative = texture.nega
            self.blend_type = BLEND_TYPES.get(texture.opactype)
            # Without a name it is the default of lwo_strut, not a map.
            self.uvname = texture.uvname if texture.uvname != "UVMap" else ""
            self.center = position.cntr[:3]
            self.size = position.size[:3]
            self.rotation = position.rota[:3]


def get_color_layers(surf):
    """Return the images on the color of a surface, the lowest one first."""
    textures = [
        texture
        for textures in surf.textures.values()
        for texture in textures
        if texture.channel == "COLR"
        and texture.image is not None
        and getattr(texture, "enab", True)
    ]
    textures.sort(key=lambda texture: getattr(texture, "ordinal", None) or b"")
    return [_layer(texture) for texture in textures]


def is_projected(surf):
    """Return whether an image is placed on the object, without a UV map."""
    return any(layer.projection in PROJECTIONS for layer in get_color_layers(surf))


def use_stored_paths(lwo):
    """Give images that aren't found the path in the file, and return their names."""
    names = set()
    for surf in lwo.surfs.values():
        for textures in surf.textures.values():
            for texture in textures:
                path = lwo.clips.get(texture.clipid)
                if "COLR" == texture.channel and texture.image is None and path:
                    texture.image = path.replace("\\", "/")
                    names.add(os.path.basename(texture.image))
    return sorted(names)


def load_image(image_path):
    basename = os.path.basename(image_path)
    image = bpy.data.images.get(basename)
    if image is None and os.path.isfile(image_path):
        image = bpy.data.images.load(image_path)
    elif image is None:
        # Blender can look for it later, with Find Missing Files.
        image = bpy.data.images.new(basename, 1, 1)
        image.source = "FILE"
        image.filepath = image_path
    return image


def add_mapping(tree, layer, turn, has_pivot):
    """Add the nodes that place an image on the object, without a UV map.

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

    center = tree.nodes.new("ShaderNodeMapping")
    center.inputs["Location"].default_value = (0.5, 0.5, 0.5)
    center.inputs["Rotation"].default_value = Matrix(turn).to_euler("XYZ")

    tree.links.new(position, place.inputs["Vector"])
    tree.links.new(place.outputs["Vector"], center.inputs["Vector"])
    return [coordinates, place, center]


def add_layer(tree, layer, image, below, color, has_pivot):
    """Add the nodes of an image, and return the output with the color.

    below is the output of the layer under this one. If there isn't one, the
    image goes on top of the color.
    """
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = EXTENSIONS.get(layer.wrap, "REPEAT")
    row = [texture]
    if layer.projection in PROJECTIONS:
        texture.projection, turns = PROJECTIONS[layer.projection]
        row = add_mapping(tree, layer, turns[layer.axis], has_pivot) + row
        tree.links.new(row[-2].outputs["Vector"], texture.inputs["Vector"])
    elif layer.uvname:
        uv_map = tree.nodes.new("ShaderNodeUVMap")
        uv_map.uv_map = layer.uvname
        row.insert(0, uv_map)
        tree.links.new(uv_map.outputs["UV"], texture.inputs["Vector"])
    output = texture.outputs["Color"]

    if layer.negative:
        invert = tree.nodes.new("ShaderNodeInvert")
        tree.links.new(output, invert.inputs["Color"])
        output = invert.outputs["Color"]
        row.append(invert)

    # What is below shows around an image that isn't repeated.
    clip = texture.extension == "CLIP"
    if layer.blend_type != "MIX" or layer.opacity < 1.0 or clip:
        mix = tree.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = layer.blend_type
        factor = mix.inputs[0]
        factor.default_value = layer.opacity
        if clip:
            alpha = tree.nodes.new("ShaderNodeMath")
            alpha.operation = "MULTIPLY"
            alpha.inputs[1].default_value = layer.opacity
            tree.links.new(texture.outputs["Alpha"], alpha.inputs[0])
            tree.links.new(alpha.outputs[0], factor)
            row.append(alpha)
        a, b = (i for i in mix.inputs if i.type == "RGBA")
        a.default_value = color
        if below is not None:
            tree.links.new(below, a)
        tree.links.new(output, b)
        (output,) = (o for o in mix.outputs if o.type == "RGBA")
        row.append(mix)
    return output, row


def add_color_images(tree, surf, socket, has_pivot):
    """Connect the images on the color of a surface to the shader."""
    output = None
    rows = []
    for layer in get_color_layers(surf):
        image = load_image(layer.image)
        supported = layer.projection in PROJECTIONS or layer.projection == UV_PROJECTION
        # Blender can't open some formats, those would make the surface pink. So do
        # missing images, but they are connected for when they are found.
        broken = os.path.isfile(layer.image) and not image.size[0]
        if broken or not (supported and layer.blend_type):
            print(f"WARNING: {surf.name}: {image.name} is not connected")
            tree.nodes.new("ShaderNodeTexImage").image = image
            continue
        color = socket.default_value
        output, row = add_layer(tree, layer, image, output, color, has_pivot)
        rows.append(row)
    if output is not None:
        tree.links.new(output, socket)

    # The nodes are all at the same place otherwise.
    x, y = socket.node.location
    for i, row in enumerate(rows):
        for j, node in enumerate(reversed(row)):
            node.location = (x - 300 * (j + 1), y - 350 * (len(rows) - 1 - i))


def lwo2cycles(surf_data, has_pivot=False):
    m = _material(surf_data.name)
    mat_name = surf_data.name

    m.smooth = surf_data.smooth
    m.mat = bpy.data.materials.new(mat_name)
    m.mat.use_nodes = True
    nodes = m.mat.node_tree.nodes

    color = (surf_data.colr[0], surf_data.colr[1], surf_data.colr[2], surf_data.diff)
    # Node names are translated when Blender runs in another language, types are not.
    d = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    d.inputs[0].default_value = color

    add_color_images(m.mat.node_tree, surf_data, d.inputs[0], has_pivot)

    return m
