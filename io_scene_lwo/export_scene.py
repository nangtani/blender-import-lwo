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

"""Write a Blender scene to a LightWave scene file, LWS, as it is at this frame.

The objects are in one LWO file next to it, with a layer for each mesh. This is the
opposite of construct_scene, and uses the same units for the lights. The writing itself
is done by lwo_strut.
"""

import math
import os

from mathutils import Matrix, Vector

from .construct_ik import rotation, swap
from .construct_scene import POINT, SPOT, TURN, read_falloff
from .export_object import TYPES, Exporter
from .lwo_strut.lwsScene import (
    CAMERA,
    LIGHT,
    OBJECT,
    _scene_camera,
    _scene_light,
    _scene_object,
    _scene_plugin,
    item_id,
    lwsScene,
)

# These are exported as a null, for the objects that are parented to them.
NULLS = {"EMPTY", "ARMATURE"}

DISTANT, AREA = 0, 4
# The number and the plugin of each type of light, newer versions use the plugin.
LIGHTS = {
    "SUN": (DISTANT, "DistantLight"),
    "POINT": (POINT, "PointLight"),
    "SPOT": (SPOT, "SpotLight"),
    "AREA": (AREA, "AreaLight"),
}
INVERSE_SQUARE = 3

COLOR_SPACES = {
    "ColorSpaceViewer": True,
    "ColorSpaceSurfaceColor": False,
    "ColorSpaceLightColor": False,
    "ColorSpacePaletteFiles": False,
    "ColorSpace8BitFiles": True,
    "ColorSpaceFloatFiles": False,
    "ColorSpaceAlpha": False,
    "ColorSpaceOutput": True,
    "ColorSpaceOutputAlpha": False,
}


def is_turned(ob):
    """Return whether an object looks in another direction than in LightWave."""
    return ob.type in ("CAMERA", "LIGHT")


def get_angles(matrix):
    """Return the heading, pitch and bank of a rotation, see get_euler."""
    pitch, bank, heading = matrix.to_euler("YXZ")
    return -heading, -pitch, -bank


def split_matrix(matrix):
    """Return the position, angles and scale in LightWave, and the matrix of those.

    LightWave has no skewed objects, for those the matrix is another one.
    """
    position, turn, scale = matrix.decompose()
    angles = get_angles(turn.to_matrix())
    new = Matrix.LocRotScale(position, rotation(angles).to_3x3(), scale)
    return swap(position), angles, swap(scale), new


def differs(a, b):
    size = max(1.0, *(abs(x) for row in a.to_3x3() for x in row))
    return any(
        abs(x - y) > 1e-4 * size
        for row, other in zip(a.to_3x3(), b.to_3x3(), strict=True)
        for x, y in zip(row, other, strict=True)
    )


def get_radiance(socket):
    """Return the light and the backdrop that a shader gives, or None.

    These are different for a world that was imported, see add_output.
    """
    if not socket.links:
        return Vector(), Vector()
    node = socket.links[0].from_node
    if "BACKGROUND" == node.type and not any(x.links for x in node.inputs):
        color = Vector(node.inputs["Color"].default_value[:3])
        color *= node.inputs["Strength"].default_value
        return color, color
    if node.type not in ("ADD_SHADER", "MIX_SHADER"):
        return None
    a, b = (get_radiance(x) for x in node.inputs[-2:])
    if a is None or b is None:
        return None
    if "ADD_SHADER" == node.type:
        return a[0] + b[0], a[1] + b[1]
    factor = node.inputs[0]
    if not factor.links:
        part = factor.default_value
        return a[0].lerp(b[0], part), a[1].lerp(b[1], part)
    source = factor.links[0]
    while "MATH" == source.from_node.type and source.from_node.inputs[0].links:
        source = source.from_node.inputs[0].links[0]
    if (
        "LIGHT_PATH" == source.from_node.type
        and "Is Camera Ray" == source.from_socket.name
    ):
        return a[0], b[1]
    return None


def get_world(world):
    """Return the ambient light and the color of the backdrop, or None."""
    if world is None:
        return Vector(), Vector()
    if not world.use_nodes:
        color = Vector(world.color)
        return color, color
    output = world.node_tree.get_output_node("CYCLES")
    if output is None:
        return Vector(), Vector()
    if output.inputs["Volume"].links:
        return None
    return get_radiance(output.inputs["Surface"])


class SceneExporter:
    def __init__(self, context, apply_modifiers=True, subpatches=True):
        self.context = context
        self.scene = context.scene
        self.objects = Exporter(context, apply_modifiers, subpatches, False)
        self.problems = self.objects.problems
        self.items = {}  # {object: its item}
        self.matrices = {}  # {object: where it is in Blender}
        self.placed = {}  # {object: where its item is in LightWave, in Blender's axes}

    def export(self, objects, path):
        """Write a scene with these objects, and return how many there were."""
        used = []
        for ob in objects:
            if ob.type in TYPES or ob.type in NULLS or is_turned(ob):
                used.append(ob)
            else:
                self.problems.add("other types of objects", ob.name)
        if not used:
            return 0
        self.read_matrices(used)

        file = os.path.splitext(path)[0] + "_objects.lwo"
        self.objects.export([ob for ob in used if ob.type in TYPES], file)
        lws = lwsScene(path)
        self.add_items(lws, used, file)
        for ob in used:
            self.place(ob)
        self.add_settings(lws)
        lws.write()
        return len(used)

    def read_matrices(self, objects):
        depsgraph = self.context.evaluated_depsgraph_get()
        for ob in objects:
            self.matrices[ob] = ob.evaluated_get(depsgraph).matrix_world.copy()
            if ob.animation_data and (
                ob.animation_data.action or ob.animation_data.nla_tracks
            ):
                self.problems.add("animation", ob.name)
            if "ARMATURE" == ob.type:
                self.problems.add("bones", ob.name)
            keys = getattr(ob.data, "shape_keys", None)
            if keys and any(x.value and not x.mute for x in keys.key_blocks[1:]):
                self.problems.add("values of shape keys", ob.name)
        for instance in depsgraph.object_instances:
            if instance.is_instance and instance.parent.original in self.matrices:
                self.problems.add("instances", instance.parent.original.name)

    def add_items(self, lws, objects, file):
        counts = {OBJECT: 0, LIGHT: 0, CAMERA: 0}
        for ob in objects:
            kind = {"LIGHT": LIGHT, "CAMERA": CAMERA}.get(ob.type, OBJECT)
            id = item_id(kind, counts[kind])
            counts[kind] += 1
            if LIGHT == kind:
                item = self.build_light(ob, id)
            elif CAMERA == kind:
                item = self.build_camera(ob, id)
                if ob == self.scene.camera:
                    lws.current_camera = counts[kind] - 1
            else:
                layer = self.objects.layers.get(ob)
                if layer is None:
                    item = _scene_object(id, ob.name)
                else:
                    # It is in the same folder, so they can be moved together.
                    name = os.path.basename(file)
                    item = _scene_object(id, ob.name, name, layer.index + 1)
                if ob.hide_render:
                    item.settings["ObjectDissolve"] = ["1"]
                if not ob.visible_camera:
                    item.settings["UnseenByCamera"] = ["1"]
            self.items[ob] = item
            lws.items.append(item)

    def place(self, ob):
        """Set where an item is, and return the matrix that it has in LightWave."""
        if ob in self.placed:
            return self.placed[ob]
        parent = ob.parent
        while parent and parent not in self.items:
            parent = parent.parent
        above = self.place(parent) if parent else Matrix()
        matrix = self.matrices[ob]
        if is_turned(ob):
            matrix = matrix @ TURN.inverted()
        local = above.inverted_safe() @ matrix
        position, angles, scale, new = split_matrix(local)
        if not is_turned(ob):
            if differs(local, new):
                self.problems.add("the skew of objects", ob.name)
        else:
            if "LIGHT" == ob.type and "AREA" == ob.data.type:
                # An area light is one meter wide, its scale has the size.
                size = self.get_size(ob.data)
                scale = Vector((size[0] * abs(scale.x), size[1] * abs(scale.y), 1.0))
            else:
                scale = Vector((1.0, 1.0, 1.0))
            new = Matrix.LocRotScale(
                swap(position), rotation(angles).to_3x3(), swap(scale)
            )
        item = self.items[ob]
        item.parent = self.items[parent].id if parent else None
        item.place(position, angles, scale)
        self.placed[ob] = above @ new
        return self.placed[ob]

    def get_size(self, light):
        is_even = light.shape in ("SQUARE", "DISK")
        return light.size, light.size if is_even else light.size_y

    def build_light(self, ob, id):
        """Return the item for a light, set_light has how the strength is used."""
        light = ob.data
        item = _scene_light(id)
        item.name = ob.name
        item.type, plugin = LIGHTS[light.type]
        item.plugins.append(_scene_plugin("LightHandler", plugin))
        color = Vector(light.color)
        if getattr(light, "use_temperature", False):
            tint = light.temperature_color
            color = Vector([x * y for x, y in zip(color, tint, strict=True)])
        item.color = tuple(color)
        energy = light.energy * 2 ** getattr(light, "exposure", 0.0)
        if "SUN" == light.type:
            item.intensity = energy / math.pi
        else:
            area = math.pi if "AREA" == light.type else 4 * math.pi
            self.set_strength(ob, item, energy / (math.pi * area))
        if "SPOT" == light.type:
            item.cone_angle = light.spot_size / 2
            item.edge_angle = light.spot_blend * item.cone_angle
        item.settings["ShadowType"] = ["1" if light.use_shadow else "0"]
        if ob.hide_render:
            item.settings["ItemActive"] = ["0"]
        if not getattr(light, "normalize", True):
            self.problems.add("lights that aren't normalized", ob.name)
        return item

    def set_strength(self, ob, item, strength):
        """Set the intensity and the falloff, from the intensity at one meter."""
        light = ob.data
        falloff = None
        if light.use_nodes and light.node_tree:
            falloff = read_falloff(light)
            nodes = {x.type for x in light.node_tree.nodes}
            if falloff is None and nodes - {"EMISSION", "OUTPUT_LIGHT"}:
                self.problems.add("nodes of lights", ob.name)
        if falloff:
            # It was imported from LightWave.
            item.falloff, distance, size = falloff
            item.intensity = strength / distance**2
            if 1 == item.falloff:
                item.intensity /= 1 - distance / size
                item.range = size
            elif 2 == item.falloff:
                item.range = distance
            return
        # This is the distance where the light has an intensity of 1.
        size = math.sqrt(abs(strength))
        item.intensity = math.copysign(1.0, strength) if size else 0.0
        item.falloff, item.range = INVERSE_SQUARE, size or 1.0

    def build_camera(self, ob, id):
        camera, render = ob.data, self.scene.render
        item = _scene_camera(id)
        item.name = ob.name
        width = render.resolution_x * render.pixel_aspect_x
        height = render.resolution_y * render.pixel_aspect_y
        # The film has another size in Blender than what is seen of it.
        if "VERTICAL" == camera.sensor_fit:
            film = camera.sensor_height
        elif "HORIZONTAL" == camera.sensor_fit or width >= height:
            film = camera.sensor_width * height / width
        else:
            film = camera.sensor_width
        item.aperture_height = film / 1000
        item.zoom_factor = 2 * camera.lens / film
        scale = render.resolution_percentage / 100
        item.frame_size = (
            max(int(render.resolution_x * scale), 1),
            max(int(render.resolution_y * scale), 1),
        )
        item.pixel_aspect = render.pixel_aspect_x / render.pixel_aspect_y
        item.settings["ZoomType"] = ["1"]
        item.settings["ResolutionMultiplier"] = ["1"]
        item.plugins.append(_scene_plugin("CameraHandler", "Perspective"))
        if "PERSP" != camera.type:
            self.problems.add("cameras without perspective", ob.name)
        if camera.shift_x or camera.shift_y:
            self.problems.add("the shift of cameras", ob.name)
        if camera.dof.use_dof:
            self.problems.add("depth of field", ob.name)
        return item

    def add_settings(self, lws):
        scene = self.scene
        lws.fps = scene.render.fps / scene.render.fps_base
        lws.first_frame, lws.last_frame = scene.frame_start, scene.frame_end
        lws.current_frame = scene.frame_current

        settings = lws.settings
        # Without a view transform the images are used as they are as well.
        is_linear = scene.view_settings.view_transform == "Raw"
        for keyword, can_convert in COLOR_SPACES.items():
            name = "sRGB" if can_convert and not is_linear else "Linear"
            settings[keyword] = [f'"{name}" "none"']
        settings["ColorSpaceAutoSense"] = ["0"]

        found = get_world(scene.world)
        if found is None:
            self.problems.add("the background", scene.world.name)
            found = Vector(), Vector()
        ambient, backdrop = found
        intensity = max(ambient)
        color = ambient / intensity if intensity > 0 else (1.0, 1.0, 1.0)

        def to_text(values):
            return " ".join(f"{x:.7g}" for x in values)

        settings["AmbientColor"] = [to_text(color)]
        settings["AmbientIntensity"] = [to_text([max(intensity, 0.0)])]
        settings["SolidBackdrop"] = ["1"]
        settings["BackdropColor"] = [to_text(backdrop)]
        settings["RenderMode"] = ["2"]
        settings["RayTraceEffects"] = ["15"]
