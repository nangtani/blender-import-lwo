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

"""
UV maps for the images that LightWave projects on an object.

Blender can project images as well, so this isn't needed to render them. Other programs
and file formats only know UV maps. Here only the corners of the polygons get their
place in the image, Blender's projection does that for each pixel. So flat projections
are the same, but the ones around an axis can be off in the middle of large polygons.
"""

import numpy as np
from mathutils import Euler

from .gen_material import POSITION, WRAPS

# Blender doesn't have more in a mesh.
MAX_UV_MAPS = 8

NAME = "Projection"


class _projection:
    """A way that images of a material are projected."""

    def __init__(self, kind, steps, has_attribute, repeat):
        self.kind = kind
        self.repeat = repeat  # Only for those around an axis
        self.has_attribute = has_attribute  # The position isn't that of the points
        self.steps = []  # What the Mapping nodes do
        for step in steps:
            location, rotation, scale = (
                np.array(step.inputs[name].default_value)
                for name in ("Location", "Rotation", "Scale")
            )
            matrix = np.array(Euler(rotation, "XYZ").to_matrix())
            is_texture = step.vector_type == "TEXTURE"
            self.steps.append((is_texture, location, matrix, scale))
        self.textures = []

    def place(self, points):
        for is_texture, location, matrix, scale in self.steps:
            if is_texture:
                points = (points - location) @ matrix / scale
            else:
                points = points * scale @ matrix.T + location
        return points


def get_source(node, kinds):
    """Return the node that gives another one its vector, if it is one of these."""
    links = node.inputs["Vector"].links if node else ()
    return links[0].from_node if links and links[0].from_node.type in kinds else None


def get_wrap(texture):
    """Return the node that repeats an image around an axis, or None."""
    node = get_source(texture, ("GROUP",))
    names = WRAPS.values()
    return node if node and node.node_tree and node.node_tree.name in names else None


def get_chain(texture):
    """Return the nodes that project an image, or None if it isn't projected."""
    center = get_source(get_wrap(texture) or texture, ("MAPPING",))
    place = get_source(center, ("MAPPING",))
    start = get_source(place, ("TEX_COORD", "ATTRIBUTE"))
    return (start, place, center) if start else None


def find_projections(material):
    """Return the projections in the nodes that gen_material has made."""
    found: dict[tuple, _projection] = {}
    for texture in material.node_tree.nodes:
        chain = get_chain(texture) if texture.type == "TEX_IMAGE" else None
        if not chain:
            continue
        start, *steps = chain
        values = (
            round(value, 6)
            for step in steps
            for name in ("Location", "Rotation", "Scale")
            for value in step.inputs[name].default_value
        )
        kind, repeat = texture.projection, (1.0, 1.0)
        wrap = get_wrap(texture)
        if wrap:
            kind = "TUBE" if wrap.node_tree.name == WRAPS[1] else "SPHERE"
            repeat = tuple(wrap.inputs[x].default_value for x in ("Width", "Height"))
        key = (kind, repeat, *values)
        if key not in found:
            has_attribute = start.type == "ATTRIBUTE"
            found[key] = _projection(kind, steps, has_attribute, repeat)
        found[key].textures.append(texture)
    return list(found.values())


class _mesh:
    """The data of a mesh, as reading it for each surface takes long."""

    def __init__(self, mesh):
        self.mesh = mesh
        self.count = len(mesh.uv_layers)
        self.uvs = {}  # {name: UVs}, for the new UV maps
        count = len(mesh.polygons)
        self.slots = np.empty(count, np.int32)
        mesh.polygons.foreach_get("material_index", self.slots)
        self.counts = np.empty(count, np.int32)
        mesh.polygons.foreach_get("loop_total", self.counts)
        normals = np.empty(3 * count, np.float32)
        mesh.polygons.foreach_get("normal", normals)
        self.normals = normals.reshape(-1, 3)
        self.vertices = np.empty(len(mesh.loops), np.int32)
        mesh.loops.foreach_get("vertex_index", self.vertices)
        self.points = self.read(mesh.vertices, "co")
        attribute = mesh.attributes.get(POSITION)
        self.positions = self.read(attribute.data, "vector") if attribute else None

    def read(self, data, name):
        points = np.empty(3 * len(data), np.float32)
        data.foreach_get(name, points)
        return points.reshape(-1, 3).astype(float)

    def set_uvs(self, name, corners, uvs):
        if name not in self.uvs:
            self.uvs[name] = np.zeros((len(self.vertices), 2), np.float32)
        self.uvs[name][corners] = uvs

    def write(self):
        for name, uvs in sorted(self.uvs.items()):
            layer = self.mesh.uv_layers.new(name=name)
            layer.data.foreach_set("uv", uvs.ravel())


class _corners:
    """The corners of the polygons of a mesh that have a material."""

    def __init__(self, data, slot):
        self.data = data
        used = data.slots == slot
        self.indices = np.flatnonzero(np.repeat(used, data.counts))
        self.vertices = data.vertices[self.indices]
        self.normals = data.normals[used]
        self.counts = data.counts[used]
        # Where each polygon starts, in the corners that are used.
        self.starts = np.cumsum(self.counts) - self.counts

    def get_uvs(self, projection):
        """Return the UVs, and whether some polygons go over the end of the image."""
        data = self.data
        points = data.positions if projection.has_attribute else data.points
        points = projection.place(points[self.vertices])
        if projection.kind == "FLAT":
            return points[:, :2], False
        if projection.kind == "BOX":
            return self.project_box(points), False

        points = 2.0 * points - 1.0
        u, has_seam = self.wrap(points[:, 0], points[:, 1])
        if projection.kind == "TUBE":
            v = (points[:, 2] + 1.0) / 2.0
        else:
            length = np.linalg.norm(points, axis=1)
            height = points[:, 2] / np.where(length > 0.0, length, 1.0)
            v = 1.0 - np.arccos(np.clip(height, -1.0, 1.0)) / np.pi
        width, height = projection.repeat
        # It starts at the top.
        uvs = np.stack((u * width, 1.0 - (1.0 - v) * height), axis=1)
        return uvs, has_seam or projection.repeat != (1.0, 1.0)

    def project_box(self, points):
        """Each polygon has the image of the side that it is turned to the most."""
        side = np.repeat(np.abs(self.normals).argmax(axis=1), self.counts)
        normals = np.repeat(self.normals, self.counts, axis=0)
        x, y, z = points.T
        u = np.select(
            [side == 0, side == 1],
            [
                np.where(normals[:, 0] < 0.0, 1.0 - y, y),
                np.where(normals[:, 1] > 0.0, 1.0 - x, x),
            ],
            np.where(normals[:, 2] > 0.0, 1.0 - y, y),
        )
        return np.stack((u, np.where(side == 2, x, z)), axis=1)

    def wrap(self, x, y):
        """Return how far around the axis the corners are, and if there is a seam.

        A polygon on the seam goes on after the end of the image. It would have
        nearly the whole image in reverse otherwise.
        """
        u = (1.0 - np.arctan2(x, y) / np.pi) / 2.0
        polygons = np.repeat(np.arange(len(self.counts)), self.counts)
        on_axis = np.hypot(x, y) < 1e-6
        highest = np.maximum.reduceat(np.where(on_axis, -np.inf, u), self.starts)
        lowest = np.minimum.reduceat(np.where(on_axis, np.inf, u), self.starts)
        on_seam = highest - lowest > 0.5
        u = np.where(on_seam[polygons] & (u < 0.5), u + 1.0, u)
        # A point on the axis is on every side, so it gets the middle of the others.
        count = np.add.reduceat(np.where(on_axis, 0.0, 1.0), self.starts)
        total = np.add.reduceat(np.where(on_axis, 0.0, u), self.starts)
        middle = total / np.maximum(count, 1.0)
        return np.where(on_axis, middle[polygons], u), bool(on_seam.any())


def is_repeatable(projection, results):
    """Return whether the polygons on the seam show the start of the image again.

    An image that isn't repeated ends there. If it is as high as the object it only
    has to be repeated around the axis, so then it can be.
    """
    others = [x for x in projection.textures if x.extension != "REPEAT"]
    if not others or not any(has_seam for _, has_seam in results):
        return True
    heights = np.concatenate([uvs[:, 1] for uvs, _ in results])
    if heights.min() < -1e-5 or heights.max() > 1.0 + 1e-5:
        return False
    for texture in others:
        texture.extension = "REPEAT"
    return True


def find_normal_maps(node):
    """Return the Normal Map nodes that an image goes to."""
    found = set()
    nodes = [node]
    while nodes:
        for output in nodes.pop().outputs:
            for link in output.links:
                if link.to_node.type == "NORMAL_MAP":
                    found.add(link.to_node)
                elif link.to_node.type != "BSDF_PRINCIPLED":
                    nodes.append(link.to_node)
    return found


def use_uv_map(tree, texture, name):
    """Replace the nodes that project an image."""
    chain = get_chain(texture)
    wrap = get_wrap(texture)
    if wrap:
        chain = (*chain, wrap)
    node = tree.nodes.new("ShaderNodeUVMap")
    node.uv_map = name
    node.location = chain[-1].location
    for old in chain:
        tree.nodes.remove(old)
    tree.links.new(node.outputs["UV"], texture.inputs["Vector"])
    texture.projection = "FLAT"
    for normal_map in find_normal_maps(texture):
        if not normal_map.uv_map:
            normal_map.uv_map = name


def get_name(meshes):
    """Return a name for the UV maps that none of the meshes has yet."""
    used = [layer.name for mesh in meshes for layer in mesh.uv_layers]
    name = NAME
    while any(x.startswith(name) for x in used):
        name = f"LightWave {name}"
    return name


def add_uv_maps(meshes, materials):
    """Turn the projected images of new materials into UV maps of the meshes.

    The surfaces share the UV maps, as each polygon only has one of them. A UV map has
    the same name in all of the meshes, because those can share a material.
    """
    base = get_name(meshes)
    slots: dict = {}  # {material: [(mesh, slot)]}
    for mesh in meshes:
        data = _mesh(mesh)
        for slot, material in enumerate(mesh.materials):
            slots.setdefault(material, []).append((data, slot))

    for material in materials:
        projections = find_projections(material)
        users = [_corners(*x) for x in slots.get(material, []) if projections]
        users = [corners for corners in users if len(corners.indices)]
        if not users:
            continue
        free = MAX_UV_MAPS - max(corners.data.count for corners in users)
        number = 0
        for projection in projections:
            results = [corners.get_uvs(projection) for corners in users]
            if number == free or not is_repeatable(projection, results):
                reason = "too many UV maps" if number == free else "it isn't repeated"
                for texture in projection.textures:
                    name = texture.image.name if texture.image else ""
                    print(f"WARNING: {material.name}: {name} has no UV map, {reason}")
                continue
            number += 1
            name = f"{base} {number}"
            for corners, (uvs, _) in zip(users, results, strict=True):
                corners.data.set_uvs(name, corners.indices, uvs)
            for texture in projection.textures:
                use_uv_map(material.node_tree, texture, name)

    for data in {id(x): x for users in slots.values() for x, _ in users}.values():
        data.write()
