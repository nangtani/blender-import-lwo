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

"""Write a Blender scene to a LightWave scene file, LWS.

The objects are in one LWO file next to it, with a layer for each mesh. This is the
opposite of construct_scene, and uses the same units for the lights. Everything that
moves is read in each frame, so it doesn't matter why it moves. The writing itself is
done by lwo_strut.
"""

import math
import os

from mathutils import Euler, Matrix, Vector

from .construct_ik import rotation, swap
from .construct_scene import POINT, SPOT, TURN, read_falloff
from .export_animation import build_envelope, build_mixer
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

# The points are only exported as they are at the current frame.
MOVING = {
    "ARMATURE",
    "CLOTH",
    "FLUID",
    "HOOK",
    "LATTICE",
    "MESH_CACHE",
    "MESH_SEQUENCE_CACHE",
    "OCEAN",
    "SOFT_BODY",
    "WAVE",
}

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


def to_text(values):
    return " ".join(f"{x:.8g}" for x in values)


def is_turned(ob):
    """Return whether an object looks in another direction than in LightWave."""
    return ob.type in ("CAMERA", "LIGHT")


def get_angles(matrix, previous=None):
    """Return the heading, pitch and bank of a rotation, see get_euler.

    The angles are close to the previous ones if those are given.
    """
    if previous is None:
        pitch, bank, heading = matrix.to_euler("YXZ")
    else:
        heading, pitch, bank = previous
        near = Euler((-pitch, -bank, -heading), "YXZ")
        pitch, bank, heading = matrix.to_euler("YXZ", near)
    return -heading, -pitch, -bank


def split_matrix(matrix, previous=None):
    """Return the position, angles and scale in LightWave, and the matrix of those.

    LightWave has no skewed objects, for those the matrix is another one.
    """
    position, turn, scale = matrix.decompose()
    if previous and min(map(abs, scale)) < 1e-6:
        angles = previous  # It has no rotation if it is flat
    else:
        angles = get_angles(turn.to_matrix(), previous)
    new = Matrix.LocRotScale(position, rotation(angles).to_3x3(), scale)
    return swap(position), angles, swap(scale), new


def differs(a, b):
    size = max(1.0, *(abs(x) for row in a.to_3x3() for x in row))
    return any(
        abs(x - y) > 1e-4 * size
        for row, other in zip(a.to_3x3(), b.to_3x3(), strict=True)
        for x, y in zip(row, other, strict=True)
    )


def get_size(light):
    is_even = light.shape in ("SQUARE", "DISK")
    return light.size, light.size if is_even else light.size_y


def get_light(light):
    """Return the values of a light that can change."""
    color = tuple(light.color)
    if getattr(light, "use_temperature", False):
        tint = light.temperature_color
        color = tuple(x * y for x, y in zip(color, tint, strict=True))
    values = {
        "color": color,
        "energy": light.energy * 2 ** getattr(light, "exposure", 0.0),
    }
    if "SPOT" == light.type:
        cone = light.spot_size / 2
        values |= {"cone": cone, "edge": light.spot_blend * cone}
    return values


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


class _values:
    """What an object has in each of the frames."""

    def __init__(self):
        self.motion = []  # Position, angles and scale, None if it isn't known
        self.hidden = []
        self.settings = []  # What a light or camera has
        self.morphs = []  # {name of a shape key: value}


class SceneExporter:
    def __init__(
        self, context, apply_modifiers=True, subpatches=True, use_animation=True
    ):
        self.context = context
        self.scene = context.scene
        self.use_animation = use_animation
        self.objects = Exporter(context, apply_modifiers, subpatches, False)
        self.problems = self.objects.problems
        self.values = {}  # {object: its values}
        self.ids = {}  # {object: the ID of its item}
        self.matrices = {}  # {object: where it is in Blender}
        self.placed = {}  # {object: where its item is in LightWave, in Blender's axes}
        self.times = []  # In seconds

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
        scene = self.scene
        frame, subframe = scene.frame_current, scene.frame_subframe
        off = [ob for ob in used if ob.hide_viewport]
        file = os.path.splitext(path)[0] + "_objects.lwo"
        try:
            for ob in off:
                # Blender doesn't calculate it otherwise.
                ob.hide_viewport = False
            self.context.view_layer.update()
            self.check(used)
            self.objects.export([ob for ob in used if ob.type in TYPES], file)
            for ob in off:
                ob.hide_viewport = True
            self.read_values(used)
        finally:
            for ob in off:
                ob.hide_viewport = True
            scene.frame_set(frame, subframe=subframe)
        lws = lwsScene(path)
        self.add_items(lws, used, file)
        self.add_settings(lws)
        lws.write()
        return len(used)

    def check(self, objects):
        """Look for things that LightWave would show in another way."""
        depsgraph = self.context.evaluated_depsgraph_get()
        for ob in objects:
            if "ARMATURE" == ob.type:
                self.problems.add("bones", ob.name)
            keys = getattr(ob.data, "shape_keys", None)
            if keys and not (ob.type == "MESH" and keys.use_relative):
                self.problems.add("values of shape keys", ob.name)
            if self.use_animation and any(
                x.show_viewport and x.type in MOVING for x in ob.modifiers
            ):
                self.problems.add("modifiers that move the points", ob.name)
        for instance in depsgraph.object_instances:
            if instance.is_instance and instance.parent.original in objects:
                self.problems.add("instances", instance.parent.original.name)
        cameras = {x.camera for x in self.scene.timeline_markers if x.camera}
        if self.use_animation and cameras - {self.scene.camera}:
            self.problems.add("switching to another camera", self.scene.name)

    def read_values(self, objects):
        """Read where everything is in each frame, and the values that can change."""
        scene = self.scene
        self.values = {ob: _values() for ob in objects}
        frames = [scene.frame_current]
        if self.use_animation and scene.frame_end > scene.frame_start:
            frames = list(range(scene.frame_start, scene.frame_end + 1))
        fps = scene.render.fps / scene.render.fps_base
        self.times = [frame / fps for frame in frames]
        for frame in frames:
            if len(frames) > 1:
                scene.frame_set(frame)
            depsgraph = self.context.evaluated_depsgraph_get()
            self.placed = {}
            self.matrices = {
                ob: ob.evaluated_get(depsgraph).matrix_world.copy() for ob in objects
            }
            for ob in objects:
                self.place(ob)
                self.read_settings(ob)

    def read_settings(self, ob):
        values = self.values[ob]
        values.hidden.append(ob.hide_render or ob.hide_viewport)
        if "LIGHT" == ob.type:
            values.settings.append(get_light(ob.data))
        elif "CAMERA" == ob.type:
            values.settings.append({"lens": ob.data.lens})
        elif ob in self.objects.layers and self.objects.layers[ob].morphs:
            keys = ob.data.shape_keys
            values.morphs.append(
                {
                    name: (
                        0.0
                        if keys.key_blocks[name].mute
                        else keys.key_blocks[name].value
                    )
                    for name in self.objects.layers[ob].morphs
                }
            )

    def build(self, values, is_stepped=False):
        return build_envelope(self.times, values, is_stepped)

    def set_value(self, item, keyword, name, *channels):
        """Set a setting that can change, a color has three channels.

        If it doesn't, the attribute with this name is used.
        """
        envelopes = [self.build(x) for x in channels]
        if any(len(x.keys) > 1 for x in envelopes):
            item.envelopes[keyword] = envelopes
        else:
            values = tuple(x.keys[0][1] for x in envelopes)
            setattr(item, name, values if len(values) > 1 else values[0])

    def add_items(self, lws, objects, file):
        counts = {OBJECT: 0, LIGHT: 0, CAMERA: 0}
        for ob in objects:
            kind = {"LIGHT": LIGHT, "CAMERA": CAMERA}.get(ob.type, OBJECT)
            self.ids[ob] = item_id(kind, counts[kind])
            counts[kind] += 1
            if ob == self.scene.camera:
                lws.current_camera = counts[kind] - 1
        for ob in objects:
            id = self.ids[ob]
            if "LIGHT" == ob.type:
                item = self.build_light(ob, id)
            elif "CAMERA" == ob.type:
                item = self.build_camera(ob, id)
            else:
                item = self.build_object(lws, ob, id, file)
            parent = self.get_parent(ob)
            item.parent = self.ids[parent] if parent else None
            self.set_motion(ob, item)
            lws.items.append(item)

    def build_object(self, lws, ob, id, file):
        values = self.values[ob]
        layer = self.objects.layers.get(ob)
        if layer is None:
            item = _scene_object(id, ob.name)
        else:
            # It is in the same folder, so they can be moved together.
            name = os.path.basename(file)
            item = _scene_object(id, ob.name, name, layer.index + 1)
        if any(values.hidden):
            hidden = self.build([float(x) for x in values.hidden], True)
            if len(hidden.keys) > 1:
                item.envelopes["ObjectDissolve"] = [hidden]
            else:
                item.settings["ObjectDissolve"] = ["1"]
        if not ob.visible_camera:
            item.settings["UnseenByCamera"] = ["1"]
        if any(x for morphs in values.morphs for x in morphs.values()):
            morphs = {
                name: self.build([x[name] for x in values.morphs])
                for name in values.morphs[0]
                if '"' not in name
            }
            if len(morphs) < len(values.morphs[0]):
                self.problems.add("shape keys with quotes in their name", ob.name)
            item.plugins.append(build_mixer(lws, ob.name, morphs))
        return item

    def get_parent(self, ob):
        """Return the first of the parents that is exported, or None."""
        parent = ob.parent
        while parent and parent not in self.values:
            parent = parent.parent
        return parent

    def place(self, ob):
        """Read where an item is, and return the matrix that it has in LightWave."""
        if ob in self.placed:
            return self.placed[ob]
        parent = self.get_parent(ob)
        above = self.place(parent) if parent else Matrix()
        motion = self.values[ob].motion
        matrix = self.matrices[ob]
        if is_turned(ob):
            matrix = matrix @ TURN.inverted()
        local = above.inverted_safe() @ matrix
        previous = next((x[1] for x in reversed(motion) if x), None)
        position, angles, scale, new = split_matrix(local, previous)
        if not is_turned(ob):
            if differs(local, new):
                self.problems.add("the skew of objects", ob.name)
        else:
            if "LIGHT" == ob.type and "AREA" == ob.data.type:
                # An area light is one meter wide, its scale has the size.
                size = get_size(ob.data)
                scale = Vector((size[0] * abs(scale.x), size[1] * abs(scale.y), 1.0))
            else:
                scale = Vector((1.0, 1.0, 1.0))
            new = Matrix.LocRotScale(
                swap(position), rotation(angles).to_3x3(), swap(scale)
            )
        # Blender doesn't calculate where hidden objects are.
        is_known = not ob.hide_viewport
        motion.append((position, angles, scale) if is_known else None)
        self.placed[ob] = above @ new
        return self.placed[ob]

    def set_motion(self, ob, item):
        """Set the channels of an item."""
        motion = self.values[ob].motion
        last = next((x for x in motion if x), None)
        if last is None:
            return
        rows = []
        for values in motion:
            last = values or last
            rows.append([x for part in last for x in part])
        for i, values in enumerate(zip(*rows, strict=True)):
            if "CAMERA" != ob.type or i < 6:
                item.channels[i] = self.build(values)
                item.channels[i].index = i

    def build_light(self, ob, id):
        """Return the item for a light, set_light has how the strength is used."""
        light, values = ob.data, self.values[ob]
        settings = values.settings
        item = _scene_light(id)
        item.name = ob.name
        item.type, plugin = LIGHTS[light.type]
        item.plugins.append(_scene_plugin("LightHandler", plugin))
        colors = zip(*(x["color"] for x in settings), strict=True)
        self.set_value(item, "LightColor", "color", *colors)

        strengths = [x["energy"] / math.pi for x in settings]
        if "SUN" != light.type:
            area = math.pi if "AREA" == light.type else 4 * math.pi
            strengths = [x / area for x in strengths]
        # LightWave can't turn a light off for a part of the scene.
        is_off = all(values.hidden)
        if any(values.hidden) and not is_off:
            strengths = [
                0.0 if x else y for x, y in zip(values.hidden, strengths, strict=True)
            ]
        scale = 1.0 if "SUN" == light.type else self.set_falloff(ob, item, strengths)
        strengths = [x * scale for x in strengths]
        self.set_value(item, "LightIntensity", "intensity", strengths)
        if "SPOT" == light.type:
            cones, edges = ([x[name] for x in settings] for name in ("cone", "edge"))
            self.set_value(item, "LightConeAngle", "cone_angle", cones)
            self.set_value(item, "LightEdgeAngle", "edge_angle", edges)
        item.settings["ShadowType"] = ["1" if light.use_shadow else "0"]
        if is_off:
            item.settings["ItemActive"] = ["0"]
        if not getattr(light, "normalize", True):
            self.problems.add("lights that aren't normalized", ob.name)
        return item

    def set_falloff(self, ob, item, strengths):
        """Set the falloff, and return what the strength at one meter is scaled with."""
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
            scale = 1 / distance**2
            if 1 == item.falloff:
                scale /= 1 - distance / size
                item.range = size
            elif 2 == item.falloff:
                item.range = distance
            return scale
        # This is the distance where the light has an intensity of 1.
        size = math.sqrt(max(map(abs, strengths)))
        item.falloff, item.range = INVERSE_SQUARE, size or 1.0
        return 1 / size**2 if size else 1.0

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
        zooms = [2 * x["lens"] / film for x in self.values[ob].settings]
        self.set_value(item, "ZoomFactor", "zoom_factor", zooms)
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

        settings["AmbientColor"] = [to_text(color)]
        settings["AmbientIntensity"] = [to_text([max(intensity, 0.0)])]
        settings["SolidBackdrop"] = ["1"]
        settings["BackdropColor"] = [to_text(backdrop)]
        settings["RenderMode"] = ["2"]
        settings["RayTraceEffects"] = ["15"]
