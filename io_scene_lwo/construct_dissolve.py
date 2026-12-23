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
Objects that are partly dissolved in a LightWave scene.

Objects can share their materials, so the materials get the value from the object. A
fully dissolved object is hidden as well, see construct_scene.py.
"""

from .construct_animation import is_moving

DISSOLVE = "Dissolve"
PATH = f'["{DISSOLVE}"]'


def get_envelope(item):
    for keyword in ("ObjectDissolve", "ObjDissolve"):
        for envelope in item.envelopes.get(keyword, []):
            if envelope.keys:
                return envelope
    return None


def add_to_material(material):
    """Mix the shader of a material with a transparent one."""
    tree = material.node_tree
    output = tree.get_output_node("ALL") if tree else None
    if output is None or not output.inputs["Surface"].links:
        return
    surface = output.inputs["Surface"].links[0].from_socket
    x, y = output.location
    amount = tree.nodes.new("ShaderNodeAttribute")
    amount.attribute_type = "OBJECT"
    amount.attribute_name = DISSOLVE
    amount.location = (x, y + 200)
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    clear.location = (x, y - 160)
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.location = (x + 200, y)
    output.location.x += 400
    tree.links.new(amount.outputs["Fac"], mix.inputs[0])
    tree.links.new(surface, mix.inputs[1])
    tree.links.new(clear.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], output.inputs["Surface"])


def add_dissolves(animator, built, materials, use_animation):
    """Dissolve the objects, the materials that are given are left as they are.

    This has to come after everything else that changes the shaders.
    """
    done = set(materials)
    for ob, item in built.values():
        if "MESH" != ob.type:
            continue
        envelope = get_envelope(item)
        if envelope:
            value = animator.evaluate(envelope)
        else:
            value = item.number("ObjectDissolve", "ObjDissolve") or 0.0
        animated = use_animation and animator.is_animated(envelope)
        # Something that is only shown or hidden doesn't need this.
        if animated and is_moving(envelope):
            steps = {key[2] for key in envelope.keys[1:]} == {"STEP"}
            if steps and {key[1] for key in envelope.keys} <= {0.0, 1.0}:
                continue
        if not animated and not 0 < value < 1:
            continue
        ob[DISSOLVE] = min(max(value, 0.0), 1.0)
        ob.id_properties_ui(DISSOLVE).update(min=0.0, max=1.0)
        if animated:
            animator.animate(ob, PATH, 0, envelope)
        for material in ob.data.materials:
            if material and material not in done:
                done.add(material)
                add_to_material(material)
