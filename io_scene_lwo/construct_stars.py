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
Points that LightWave renders, such as the stars of a star field.

A polygon with a single point is a dot in LightWave, that is as many pixels wide at any
distance. Blender doesn't render points that aren't in a polygon. So they get balls
here, that are as large as those pixels are for the camera.
"""

import bpy

STARS = "Stars"

# The attribute of the points, with the number of the surface. It starts at 1.
ATTRIBUTE = "Star"

# The width of a pixel at a distance of 1. This is the one of Blender's default camera,
# it is only used if there is no other.
PIXEL = 36 / 50 / 1920


def find_stars(layer_data, tags):
    """Return {point: number of the surface}, call this before the polygons change.

    tags has the polygons of each surface, in the order of the material slots. Models
    can have a few points that were left behind, so those are only stars if at least
    half of the polygons are.
    """
    polygons = layer_data.pols
    stars = {
        polygons[i][0]: slot + 1
        for slot, indices in enumerate(tags.values())
        for i in indices
        if 1 == len(polygons[i])
    }
    return stars if 2 * len(stars) >= len(polygons) else {}


def add_attribute(mesh, stars):
    values = [0] * len(mesh.vertices)
    for point, number in stars.items():
        values[point] = number
    attribute = mesh.attributes.new(ATTRIBUTE, "INT", "POINT")
    attribute.data.foreach_set("value", values)


def build_group(materials, size):
    """Return the nodes that turn the points into balls.

    materials has the one for each number, size is in pixels.
    """
    tree = bpy.data.node_groups.new(STARS, "GeometryNodeTree")
    tree.interface.new_socket(
        "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
    )
    socket = tree.interface.new_socket(
        "Size", in_out="INPUT", socket_type="NodeSocketFloat"
    )
    socket.default_value = size
    socket.min_value = 0.0
    socket.description = "How many pixels a star is wide"
    tree.interface.new_socket(
        "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
    )

    def add(kind, column, row, **settings):
        node = tree.nodes.new(kind)
        node.location = (220 * column, -180 * row)
        for name, value in settings.items():
            setattr(node, name, value)
        return node

    start = add("NodeGroupInput", 0, 0)
    camera = add("GeometryNodeInputActiveCamera", 0, 2)
    place = add("GeometryNodeObjectInfo", 1, 2, transform_space="RELATIVE")
    position = add("GeometryNodeInputPosition", 1, 1)
    distance = add("ShaderNodeVectorMath", 2, 1, operation="DISTANCE")
    pixel = add("ShaderNodeValue", 2, 3, name="Pixel", label="Width of a Pixel")
    pixel.outputs[0].default_value = PIXEL
    width = add("ShaderNodeMath", 3, 2, operation="MULTIPLY")
    half = add("ShaderNodeMath", 3, 1, operation="MULTIPLY")
    half.inputs[1].default_value = 0.5
    radius = add("ShaderNodeMath", 4, 1, operation="MULTIPLY")
    number = add("GeometryNodeInputNamedAttribute", 4, 2, data_type="INT")
    number.inputs["Name"].default_value = ATTRIBUTE
    join = add("GeometryNodeJoinGeometry", 9, 0)
    end = add("NodeGroupOutput", 10, 0)

    link = tree.links.new
    link(camera.outputs[0], place.inputs["Object"])
    link(position.outputs[0], distance.inputs[0])
    link(place.outputs["Location"], distance.inputs[1])
    link(start.outputs["Size"], half.inputs[0])
    link(half.outputs[0], width.inputs[0])
    link(pixel.outputs[0], width.inputs[1])
    link(distance.outputs["Value"], radius.inputs[0])
    link(width.outputs[0], radius.inputs[1])
    link(start.outputs["Geometry"], join.inputs[0])
    for row, (value, material) in enumerate(materials.items()):
        same = add("FunctionNodeCompare", 5, row, data_type="INT", operation="EQUAL")
        sockets = [x for x in same.inputs if "INT" == x.type]
        link(next(x for x in number.outputs if x.enabled), sockets[0])
        sockets[1].default_value = value
        points = add("GeometryNodeMeshToPoints", 6, row)
        link(start.outputs["Geometry"], points.inputs["Mesh"])
        link(same.outputs[0], points.inputs["Selection"])
        link(radius.outputs[0], points.inputs["Radius"])
        surface = add("GeometryNodeSetMaterial", 7, row)
        surface.inputs["Material"].default_value = material
        link(points.outputs[0], surface.inputs["Geometry"])
        # Points that are joined can only have one material.
        instance = add("GeometryNodeGeometryToInstance", 8, row)
        link(surface.outputs[0], instance.inputs[0])
        link(instance.outputs[0], join.inputs[0])
    link(join.outputs[0], end.inputs[0])
    return tree


def add_modifier(ob, size=1.0):
    """Show the stars of an object, the mesh has to have the attribute."""
    mesh = ob.data
    numbers = [0] * len(mesh.vertices)
    mesh.attributes[ATTRIBUTE].data.foreach_get("value", numbers)
    materials = {
        x: mesh.materials[x - 1]
        for x in sorted(set(numbers))
        if 0 < x <= len(mesh.materials)
    }
    modifier = ob.modifiers.new(STARS, "NODES")
    modifier.node_group = build_group(materials, size)
    return modifier


def set_stars(built, scene, camera):
    """Use the size that the scene has for the stars, for the camera."""
    for ob, item in built.values():
        modifier = ob.modifiers.get(STARS) if "MESH" == ob.type else None
        if modifier is None:
            continue
        size = item.number("ParticleThickness", "ParticleSize")
        # The copies of an object have the same nodes. A new modifier has the size
        # that is the default of its nodes.
        old = modifier.node_group
        ob.modifiers.remove(modifier)
        if not old.users:
            bpy.data.node_groups.remove(old)
        modifier = add_modifier(ob, 1.0 if size is None else size)
        if camera is None:
            continue
        pixel = modifier.node_group.nodes["Pixel"].outputs[0]
        driver = pixel.driver_add("default_value").driver
        for name, id_type, source, path in (
            ("film", "CAMERA", camera.data, "sensor_height"),
            ("lens", "CAMERA", camera.data, "lens"),
            ("height", "SCENE", scene, "render.resolution_y"),
            ("scale", "SCENE", scene, "render.resolution_percentage"),
        ):
            variable = driver.variables.new()
            variable.name = name
            variable.targets[0].id_type = id_type
            variable.targets[0].id = source
            variable.targets[0].data_path = path
        driver.expression = "film/lens/(height*scale/100)"
