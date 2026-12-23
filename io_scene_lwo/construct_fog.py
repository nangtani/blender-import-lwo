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
The fog of a LightWave scene.

LightWave mixes the color of a surface with the one of the fog, by how far away it is.
Blender's own fog is a volume or an effect for the finished picture. Neither of those can
fade into a background that isn't the same everywhere, so this is part of the materials.
"""

import bpy

from .construct_world import _backdrop, get_color, place_nodes

LINEAR = 1

# The property of the objects that have no fog
UNAFFECTED = "Unaffected by Fog"


def get_number(lws, default, *keywords):
    value = lws.number(*keywords)
    return default if value is None else value


def build_group(lws, finder):
    """Return a node group with the color of the fog, and how much of it there is."""
    tree = bpy.data.node_groups.new("Fog", "ShaderNodeTree")
    tree.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    tree.interface.new_socket("Amount", in_out="OUTPUT", socket_type="NodeSocketFloat")
    output = tree.nodes.new("NodeGroupOutput")
    backdrop = _backdrop(lws, tree, finder)

    color = None
    rgb = get_color(lws, "FogColor")
    if lws.integer("BackdropFog"):
        backdrop.build()
        color, rgb = backdrop.output, backdrop.color
    if color is None:
        output.inputs["Color"].default_value = (*rgb, 1.0)
    else:
        tree.links.new(color, output.inputs["Color"])
        # In a world the coordinates are the direction that is looked in.
        geometry = tree.nodes.new("ShaderNodeNewGeometry")
        turn = tree.nodes.new("ShaderNodeVectorMath")
        turn.operation = "SCALE"
        turn.inputs["Scale"].default_value = -1.0
        tree.links.new(geometry.outputs["Incoming"], turn.inputs[0])
        for link in list(tree.links):
            if "TEX_COORD" == link.from_node.type:
                tree.links.new(turn.outputs[0], link.to_socket)
        for node in list(tree.nodes):
            if "TEX_COORD" == node.type:
                tree.nodes.remove(node)

    start = get_number(lws, 0.0, "FogMinDistance", "FogMinDist")
    end = get_number(lws, 1.0, "FogMaxDistance", "FogMaxDist")
    camera = tree.nodes.new("ShaderNodeCameraData")
    fade = tree.nodes.new("ShaderNodeMapRange")
    tree.links.new(camera.outputs["View Distance"], fade.inputs["Value"])
    fade.inputs["From Min"].default_value = start
    fade.inputs["From Max"].default_value = max(end, start + 1e-4)
    fade.inputs["To Min"].default_value = get_number(lws, 0.0, "FogMinAmount")
    fade.inputs["To Max"].default_value = get_number(lws, 1.0, "FogMaxAmount")

    # Only what the camera sees directly is that far away from it.
    paths = tree.nodes.new("ShaderNodeLightPath")
    amount = backdrop.math("MULTIPLY", fade.outputs[0], paths.outputs["Is Camera Ray"])
    attribute = tree.nodes.new("ShaderNodeAttribute")
    attribute.attribute_type = "OBJECT"
    attribute.attribute_name = UNAFFECTED
    affected = backdrop.math("SUBTRACT", 1.0, attribute.outputs["Fac"])
    amount = backdrop.math("MULTIPLY", amount, affected)
    tree.links.new(amount, output.inputs["Amount"])
    place_nodes(tree)
    return tree


def add_to_material(material, group):
    """Mix the shader of a material with the fog."""
    tree = material.node_tree
    output = tree.get_output_node("ALL") if tree else None
    if output is None or not output.inputs["Surface"].links:
        return
    surface = output.inputs["Surface"].links[0].from_socket

    def add(kind, column, row):
        node = tree.nodes.new(kind)
        x, y = output.location
        node.location = (x + 200 * column, y - 160 * row)
        return node

    fog = add("ShaderNodeGroup", 0, 2)
    fog.node_tree = group
    light = add("ShaderNodeEmission", 1, 2)
    tree.links.new(fog.outputs["Color"], light.inputs["Color"])
    shader = light.outputs[0]

    # What can be seen through a surface already has its own fog.
    shaded = surface.node
    if shaded.type == "ADD_SHADER" and shaded.inputs[0].links:
        shaded = shaded.inputs[0].links[0].from_node  # The other one is a reflection
    alpha = shaded.inputs.get("Alpha")
    if alpha and (alpha.links or alpha.default_value < 1):
        clear = add("ShaderNodeBsdfTransparent", 1, 3)
        cover = add("ShaderNodeMixShader", 2, 2)
        cover.inputs[0].default_value = alpha.default_value
        if alpha.links:
            tree.links.new(alpha.links[0].from_socket, cover.inputs[0])
        tree.links.new(clear.outputs[0], cover.inputs[1])
        tree.links.new(shader, cover.inputs[2])
        shader = cover.outputs[0]

    mix = add("ShaderNodeMixShader", 3, 0)
    tree.links.new(fog.outputs["Amount"], mix.inputs[0])
    tree.links.new(surface, mix.inputs[1])
    tree.links.new(shader, mix.inputs[2])
    tree.links.new(mix.outputs[0], output.inputs["Surface"])
    output.location.x += 800


def add_fog(lws, built, finder, materials):
    """Add the fog to the materials of the objects, except for the given ones.

    Return what isn't imported in the same way as it is in LightWave.
    """
    kind = lws.integer("FogType")
    if not kind:
        return []
    group = None
    done = set(materials)
    for ob, item in built.values():
        if "MESH" != ob.type:
            continue
        if item.integer("UnaffectedByFog"):
            ob[UNAFFECTED] = 1.0
        for material in ob.data.materials:
            if material is None or material in done:
                continue
            done.add(material)
            group = group or build_group(lws, finder)
            add_to_material(material, group)
    return [] if LINEAR == kind else ["Nonlinear fog, it is linear now"]
