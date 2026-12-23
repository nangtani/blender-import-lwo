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

"""Build a LightWave scene, at the frame that it was saved on, and animate it."""

import math
import os
from functools import partial

import bpy
from mathutils import Euler, Matrix, Vector

from .construct_animation import animate_hidden, animate_item, animate_setting
from .construct_bones import build_rigs
from .construct_color import set_colors
from .construct_dissolve import add_dissolves
from .construct_driver import _animator
from .construct_fog import add_fog
from .construct_follow import FOLLOWER, add_followers, solve_followers
from .construct_ik import get_parent, rotation, solve, swap
from .construct_mesh import build_layers
from .construct_morph import animate_morphs, build_morphs
from .construct_stars import set_stars
from .construct_world import build_world
from .read_object import read_object

# Cameras and lights look along -Z in Blender, and along Z in LightWave. That is Y
# once the axes are swapped.
TURN = Matrix.Rotation(math.pi / 2, 4, "X")

POINT, SPOT = 1, 2
LIGHT_TYPES = {0: "SUN", POINT: "POINT", SPOT: "SPOT", 3: "AREA", 4: "AREA"}
# These are plugins, the others are made into point lights.
LIGHT_PLUGINS = {
    "DistantLight": 0,
    "DomeLight": 0,
    "DP_Infinite_Light": 0,
    "SpotLight": SPOT,
    "LinearLight": 3,
    "DP_Tube_Light": 3,
    "AreaLight": 4,
}

# Before this version an intensity of 1 lit a white surface fully. Since then it is
# the irradiance, which has to be pi for that.
PHYSICAL_VERSION = 8

# Before version 3 the size of the image is a number, for how much larger it is than
# the one of a video format.
SIZES = {-1: 0.25, 0: 0.5, 1: 1.0, 2: 2.0, 3: 4.0}
# The width, height and shape of a pixel of these formats, by their number. That isn't
# documented, only 2 is known from old scenes. The others are what lws2blend has.
FORMATS = {
    0: (752, 480, 0.86),
    1: (720, 486, 0.9),
    2: (640, 480, 1.0),
    3: (720, 576, 1.0667),
    4: (768, 576, 1.0),
}

# How many frames are used to find out how far a camera sees
SAMPLES = 9


class _result:
    """What couldn't be imported."""

    def __init__(self):
        self.objects = []  # Paths of files, or layers, that aren't found
        self.failed = []  # Files that can't be read
        self.images = []
        self.plugins = 0  # Items that are moved by a plugin
        self.expressions = 0  # Ones with something that isn't imported
        self.backdrops = []  # Plugins and textures of the background


def get_values(item, keyword, time):
    """Return the values of a setting at this time, or None."""
    envelopes = [e for e in item.envelopes.get(keyword, []) if e.keys]
    if envelopes:
        return [e.evaluate(time) for e in envelopes]
    return item.numbers(keyword)


def get_value(item, time, default, *keywords):
    for keyword in keywords:
        values = get_values(item, keyword, time)
        if values:
            return values[0]
    return default


def get_angle(item, version, time, default, *keywords):
    """Return an angle in radians, in the file only envelopes have those."""
    value = get_value(item, time, default, *keywords)
    if version >= 3 and any(item.envelopes.get(keyword) for keyword in keywords):
        return value
    return math.radians(value)


class _objects:
    """The objects of the LWO files, each file is only read once."""

    def __init__(self, lws, ch, finder, result):
        self.ch = ch
        self.finder = finder
        self.result = result
        self.items: dict[str, list] = {}  # The items that use each file
        self.files: dict[str, dict | None] = {}
        self.meshes: dict[tuple, bpy.types.Mesh] = {}
        for item in lws.objects:
            path = finder.find(item.path) if item.path else None
            if path:
                self.items.setdefault(path, []).append(item)

    def add_missing(self, names, name):
        if name not in names:
            names.append(name)

    def read(self, path):
        """Return {layer index: (object, pivot, name)} for a file."""
        # The images are looked for by the finder, it only lists the files once.
        self.ch.recursive = False
        lwo, missing = read_object(path, self.ch, self.finder.find)
        for name in missing:
            self.add_missing(self.result.images, name)

        # LWOB files have no layers, the index is -1.
        pivots = {max(x.index, 0): tuple(x.pivot) for x in lwo.layers}
        names = {max(x.index, 0): x.name for x in lwo.layers}
        wanted = {(x.layer or 1) - 1: x for x in self.items[path]}
        moved = any(
            (swap(x.pivot) - Vector(pivots.get((x.layer or 1) - 1, (0, 0, 0)))).length
            > 1e-5
            for x in self.items[path]
        )
        lwo.layers[:] = [x for x in lwo.layers if max(x.index, 0) in wanted]
        layers = {}
        for index, (ob, _) in build_layers(lwo, self.ch, moved).items():
            index = max(index, 0)
            name = lwo.name
            if len(pivots) > 1:
                name += f":{names[index] or index + 1}"
            layers[index] = (ob, pivots[index], name)
        return layers

    def build(self, item):
        """Return a new object for an item and its name, or None."""
        path = self.finder.find(item.path)
        if path is None:
            self.add_missing(self.result.objects, item.path)
            return None
        if path not in self.files:
            try:
                self.files[path] = self.read(path)
            except Exception as err:
                print(f"WARNING: {path} can't be imported: {err}")
                self.files[path] = None
                self.result.failed.append(os.path.basename(path))
        layers = self.files[path]
        if layers is None:
            return None
        layer = layers.get((item.layer or 1) - 1)
        if layer is None:
            name = f"{os.path.basename(path)} layer {item.layer or 1}"
            self.add_missing(self.result.objects, name)
            return None

        source, pivot, name = layer
        ob = source.copy()
        # The scene has its own pivot, it can be different from the one of the layer.
        offset = Vector(pivot) - swap(item.pivot)
        if offset.length > 1e-5:
            key = (source.data.name, tuple(round(x, 5) for x in offset))
            if key not in self.meshes:
                mesh = source.data.copy()
                mesh.transform(Matrix.Translation(offset), shape_keys=True)
                self.meshes[key] = mesh
            ob.data = self.meshes[key]
        return ob, name

    def clear(self):
        """Remove the objects that were only made to copy them."""
        for layers in self.files.values():
            for ob, _, _ in (layers or {}).values():
                mesh = ob.data
                bpy.data.objects.remove(ob)
                if not mesh.users:
                    bpy.data.meshes.remove(mesh)


def build_light(item):
    kind = item.type
    for plugin in item.plugins:
        if "LightHandler" == plugin.type:
            kind = LIGHT_PLUGINS.get(plugin.name, kind)
    light = bpy.data.lights.new(item.name or "Light", LIGHT_TYPES.get(kind, "POINT"))
    if "AREA" == light.type:
        light.shape = "RECTANGLE"
        light.size = 1.0
        # A linear light has no height.
        light.size_y = 0.01 if 3 == kind else 1.0
    elif "SUN" != light.type:
        light.shadow_soft_size = 0.0
    if any("DomeLight" == x.name for x in item.plugins):
        light.angle = math.pi
    return light


def set_light(light, item, version, time, distance):
    """Set the color and the strength, and the cone of a spot light.

    distance is how far the light is from the middle of the scene. Return the
    strength in Blender for an intensity of 1.
    """
    if item.color:
        light.color = item.color
        colors = get_values(item, "LightColor", time)
        if item.envelopes.get("LightColor") and 3 == len(colors):
            scale = 255 if version < 3 else 1
            light.color = [x / scale for x in colors]

    intensity = get_value(item, time, 1.0, "LightIntensity", "LgtIntensity")
    # The radiance of a white surface that faces the light
    strength = 1 / math.pi if version >= PHYSICAL_VERSION else 1.0

    if "SUN" == light.type:
        light.energy = intensity * strength * math.pi
        return strength * math.pi

    # Blender's lights always get weaker with the square of the distance. Use the
    # power that gives the same light as LightWave does at one distance. That is
    # the middle of the scene, or a closer one if the light doesn't get that far.
    size = get_value(item, time, 0.0, "LightRange")
    if size > 0 and 1 == item.falloff:
        distance = min(distance, size / 2)
        strength *= 1 - distance / size
    elif size > 0 and 2 == item.falloff:
        distance = min(distance, size)
        strength *= size / distance
    elif size > 0 and item.falloff:
        distance = size
    area = math.pi if "AREA" == light.type else 4 * math.pi
    strength *= math.pi * area * distance**2
    light.energy = intensity * strength

    if "SPOT" == light.type:
        cone = get_angle(item, version, time, 30.0, "LightConeAngle", "ConeAngle")
        edge = get_angle(item, version, time, 5.0, "LightEdgeAngle", "EdgeAngle")
        # LightWave has the angle from the middle to the edge.
        light.spot_size = min(max(2 * cone, math.radians(1)), math.pi)
        light.spot_blend = min(max(edge / cone, 0.0), 1.0) if cone else 0.0
    return strength


def add_falloff(light, item, time, distance):
    """Let a light get weaker with the distance as it does in LightWave.

    Only Cycles uses this. At the distance that set_light has used for the strength it
    doesn't change anything, so the light is about the same in EEVEE.
    """
    size = get_value(item, time, 0.0, "LightRange")
    if "SUN" == light.type or (item.falloff and (size <= 0 or item.falloff > 2)):
        return
    if 1 == item.falloff:
        distance = min(distance, size / 2)
    elif 2 == item.falloff:
        distance = min(distance, size)
    if distance <= 0:
        return
    light.use_nodes = True
    tree = light.node_tree
    tree.nodes.clear()

    def math_node(operation, a, b, x):
        node = tree.nodes.new("ShaderNodeMath")
        node.operation = operation
        node.location = (x, 0)
        for socket, value in zip(node.inputs, (a, b), strict=False):
            if isinstance(value, bpy.types.NodeSocket):
                tree.links.new(value, socket)
            else:
                socket.default_value = value
        return node.outputs[0]

    paths = tree.nodes.new("ShaderNodeLightPath")
    # Blender divides by the square of the distance, so that is multiplied by it here.
    ray = math_node("DIVIDE", paths.outputs["Ray Length"], distance, 200)
    value = ray
    if 2 != item.falloff:
        value = math_node("MULTIPLY", ray, ray, 400)
    if 1 == item.falloff:
        # What is left at each distance, it is 1 at the one that the strength is for.
        slope = distance / (size - distance)
        rest = math_node(
            "SUBTRACT", 1 + slope, math_node("MULTIPLY", ray, slope, 600), 800
        )
        value = math_node(
            "MULTIPLY", value, math_node("MAXIMUM", rest, 0.0, 1000), 1200
        )
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.location = (1400, 0)
    output = tree.nodes.new("ShaderNodeOutputLight")
    output.location = (1600, 0)
    tree.links.new(value, emission.inputs["Strength"])
    tree.links.new(emission.outputs[0], output.inputs["Surface"])


def read_falloff(light):
    """Return the type of the nodes that add_falloff has made, or None for others.

    The second value is the distance that the strength is for, the third one is the
    range for the first type.
    """
    nodes = list(light.node_tree.nodes)
    math_nodes = {x.operation: x for x in nodes if "MATH" == x.type}
    kinds = sorted(x.type for x in nodes if "MATH" != x.type)
    divide = math_nodes.get("DIVIDE")
    if divide is None or kinds != ["EMISSION", "LIGHT_PATH", "OUTPUT_LIGHT"]:
        return None
    distance = divide.inputs[1].default_value
    count = len(nodes) - len(kinds)
    if 1 == count:
        return 2, distance, None
    if 2 == count and "MULTIPLY" in math_nodes:
        return 0, distance, None
    subtract = math_nodes.get("SUBTRACT")
    if 6 == count and subtract and "MAXIMUM" in math_nodes:
        slope = subtract.inputs[0].default_value - 1
        if slope > 0:
            return 1, distance, distance * (1 + 1 / slope)
    return None


def animate_light(animator, light, item, strength):
    """strength is the one in Blender for an intensity of 1."""
    keywords = ("LightIntensity", "LgtIntensity")
    animate_setting(animator, light, "energy", item, strength, *keywords)
    version = animator.lws.version
    scale = 1 / 255 if version < 3 else 1.0
    animate_setting(animator, light, "color", item, scale, "LightColor")
    if "SPOT" == light.type:
        scale = math.radians(2) if version < 3 else 2.0
        keywords = ("LightConeAngle", "ConeAngle")
        animate_setting(animator, light, "spot_size", item, scale, *keywords)


def build_camera(item, time):
    camera = bpy.data.cameras.new(item.name or "Camera")
    height = item.aperture_height or 0.015
    zoom = get_value(item, time, 3.2, "ZoomFactor")
    camera.sensor_fit = "VERTICAL"
    # Blender has a limit for how small the film is.
    camera.sensor_height = height * 1000
    # The zoom is the focal length, relative to half of the height of the film.
    camera.lens = zoom * camera.sensor_height / 2
    return camera


def get_euler(ob, angles, previous=None):
    """Turn heading, pitch and bank into the rotation of an object.

    The angles are close to the ones of the previous rotation if that is given.
    """
    heading, pitch, bank = angles
    if ob.type not in ("CAMERA", "LIGHT"):
        return Euler((-pitch, -bank, -heading), ob.rotation_mode)
    if not bank:
        return Euler((math.pi / 2 - pitch, 0.0, -heading), ob.rotation_mode)
    matrix = rotation(angles) @ TURN
    if previous is None:
        return matrix.to_euler(ob.rotation_mode)
    return matrix.to_euler(ob.rotation_mode, previous)


def place(ob, item, motion):
    """Set where an object is, relative to its parent."""
    position, angles, scale = motion
    if ob.type in ("CAMERA", "LIGHT"):
        ob.rotation_mode = "XYZ"
        # Only area lights have a size. X and Y are across the light.
        scale = scale if "LIGHT" == ob.type else (1.0, 1.0, 1.0)
        ob.scale = scale
    else:
        ob.rotation_mode = "YXZ"
        ob.scale = swap(scale)
    ob.location = swap(position)
    ob.rotation_euler = get_euler(ob, angles)
    # This turns around the axes of the parent, after the rotation.
    pivot = rotation(item.pivot_rotation)
    ob.delta_rotation_euler = pivot.to_euler(ob.rotation_mode)


def set_parent(ob, parent, pivot):
    """Parent an object, pivot is the one of the parent.

    Positions are relative to the origin of the parent's layer, not to its pivot.
    """
    ob.parent = parent
    inverse = Matrix.Translation(-swap(pivot))
    if parent.type in ("CAMERA", "LIGHT"):
        inverse = TURN.inverted() @ inverse
    ob.matrix_parent_inverse = inverse


def add_target(ob, target, bone=""):
    """Let an object, or a bone, look at another object. bone is one of the target."""
    constraint = ob.constraints.new("TRACK_TO")
    constraint.target = target
    if bone:
        constraint.subtarget = bone
    if isinstance(ob, bpy.types.Object) and ob.type in ("CAMERA", "LIGHT"):
        constraint.track_axis = "TRACK_NEGATIVE_Z"
        constraint.up_axis = "UP_Y"
    else:
        constraint.track_axis = "TRACK_Y"
        constraint.up_axis = "UP_Z"


def is_hidden(item, time):
    """Return whether LightWave doesn't render an item at all."""
    if 0 == item.integer("ItemActive"):
        return True
    return get_value(item, time, 0.0, "ObjectDissolve", "ObjDissolve") >= 1


def get_bounds(objects):
    """Return the middle of the objects, and the distance from there to a corner."""
    points = [
        ob.matrix_world @ Vector(corner) for ob in objects for corner in ob.bound_box
    ]
    if not points:
        return Vector(), 1.0
    low = Vector([min(p[i] for p in points) for i in range(3)])
    high = Vector([max(p[i] for p in points) for i in range(3)])
    return (low + high) / 2, (high - low).length / 2


def get_frame_size(lws, item):
    """Return the size of the image and the shape of a pixel, or None for each."""
    size, aspect = item.frame_size, item.pixel_aspect

    def find(keyword):
        number = item.number(keyword)
        return lws.number(keyword) if number is None else number

    resolution, kind = find("Resolution"), find("PixelAspectRatio")
    if lws.version >= 3 or resolution is None:
        return size, aspect
    # A kind of -1 is one with its own shape.
    width, height, shape = FORMATS.get(kind, FORMATS[2])
    if -1 == kind:
        shape = find("CustomPixelRatio") or 1.0
    scale = SIZES.get(resolution, 1.0)
    return size or (round(width * scale), round(height * scale)), aspect or shape


def set_scene(scene, lws, frame, camera):
    """Use the settings of the file for the Blender scene."""
    # Blender only has whole numbers, with a number to divide them by.
    scene.render.fps = max(round(lws.fps), 1)
    scene.render.fps_base = scene.render.fps / lws.fps
    if lws.first_frame is not None and lws.last_frame is not None:
        scene.frame_start = max(lws.first_frame, 0)
        scene.frame_end = max(lws.last_frame, scene.frame_start)
    scene.frame_set(frame)
    if camera is None:
        return
    ob, item = camera
    scene.camera = ob
    size, aspect = get_frame_size(lws, item)
    if size and min(size) > 0:
        scene.render.resolution_x, scene.render.resolution_y = size
        scene.render.resolution_percentage = 100
    if aspect and aspect > 0:
        # Neither of them can be less than 1.
        scene.render.pixel_aspect_x = max(aspect, 1.0)
        scene.render.pixel_aspect_y = max(1 / aspect, 1.0)


def add_items(lws, objects, collection, animator):
    """Create the objects, return {ID: (object, item)}."""
    time = animator.frame / lws.fps
    built = {}
    names = []
    for item in lws.items:
        if "bone" == item.kind:
            continue
        name = item.name
        ob = None
        if "object" == item.kind:
            made = objects.build(item)
            if made:
                ob, name = made
        elif "light" == item.kind:
            ob = bpy.data.objects.new(name or "Light", build_light(item))
        elif "camera" == item.kind:
            ob = bpy.data.objects.new(name or "Camera", build_camera(item, time))
        if ob is None:
            # Objects that aren't found get one too, others can be parented to them.
            ob = bpy.data.objects.new(name or "Null", None)
        collection.objects.link(ob)
        place(ob, item, animator.motion(item, animator.frame))
        built[item.id] = (ob, item)
        names.append((ob, name or item.kind.capitalize()))

    objects.clear()
    # The names were still in use by the objects that are removed now.
    for ob, name in names:
        ob.name = name
    return built


def animate(animator):
    """Add the animation, with keys or drivers."""
    lws = animator.lws
    for ob, item in animator.built.values():
        animate_item(animator, ob, item, partial(get_euler, ob))
        if animate_hidden(ob, item, lws, is_hidden):
            ob.hide_set(False)
        if "LIGHT" == ob.type:
            animate_light(animator, ob.data, item, animator.strengths[item.id])
        elif "CAMERA" == ob.type:
            # The lens is this much longer for each step of the zoom.
            scale = ob.data.sensor_height / 2
            animate_setting(animator, ob.data, "lens", item, scale, "ZoomFactor")


def set_clip_end(built, meshes):
    """Let the cameras see everything, ships are often larger than Blender expects."""
    # The stars around a scene are points.
    middle, radius = get_bounds([ob for ob in meshes if len(ob.data.vertices)])
    for ob, _ in built.values():
        if "CAMERA" == ob.type:
            distance = (ob.matrix_world.translation - middle).length
            ob.data.clip_end = max(ob.data.clip_end, 2 * (distance + radius))
            # EEVEE doesn't show what is too far away compared to the start.
            ob.data.clip_start = max(ob.data.clip_start, ob.data.clip_end / 4e7)


def build_scene(context, lws, ch, finder, use_settings=True, use_animation=True):
    """Add a scene to a new collection, return what couldn't be imported."""
    result = _result()
    frame = lws.current_frame
    if frame is None:
        frame = lws.first_frame or 0
    time = frame / lws.fps

    if bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode="OBJECT")
    for ob in context.selected_objects:
        ob.select_set(False)

    materials = set(bpy.data.materials)
    # The objects of LWO files are added to the active collection.
    collection = bpy.data.collections.new(lws.name)
    context.scene.collection.children.link(collection)
    view_layer = context.view_layer
    active = view_layer.active_layer_collection
    view_layer.active_layer_collection = view_layer.layer_collection.children[
        collection.name
    ]
    try:
        objects = _objects(lws, ch, finder, result)
        followers, failed = add_followers(lws)
        solved = solve(lws, frame, use_animation)
        animator = _animator(lws, frame, solved, collection)
        solve_followers(followers, animator, use_animation)
        built = add_items(lws, objects, collection, animator)
        morphs = build_morphs(animator, built)
        rigs = build_rigs(lws, built, collection)
    finally:
        view_layer.active_layer_collection = active

    animator.built, animator.rigs = built, rigs
    result.plugins = sum(
        any(
            "ItemMotionHandler" == p.type
            and p.enabled
            and (FOLLOWER != p.name or p in failed)
            for p in x.plugins
        )
        for x in lws.items
    )
    # The bones that something can be parented to, or can look at
    bones = {id: rig for rig in rigs.values() for id in rig.bones}
    for ob, item in built.values():
        parent = built.get(get_parent(item))
        if parent and parent[0] != ob:
            set_parent(ob, parent[0], parent[1].pivot)
        elif item.parent in bones:
            bones[item.parent].set_parent(ob, item.parent)
        rig = rigs.get(item.bones_from or item.id) if "object" == item.kind else None
        if rig:
            rig.bind(ob)
    for item in lws.items:
        if item.id in bones:
            rig = bones[item.id]
            ob = rig.ob.pose.bones[rig.names[item.id]]
        elif item.id in built:
            ob = built[item.id][0]
        else:
            continue
        if item.target in bones:
            rig = bones[item.target]
            add_target(ob, rig.ob, rig.names[item.target])
        elif item.target in built and item.target != item.id:
            add_target(ob, built[item.target][0])
    for rig in rigs.values():
        rig.place(animator)
    for ob, item in built.values():
        if is_hidden(item, time):
            ob.hide_render = True
            ob.hide_set(True)
        if item.integer("UnseenByCamera"):
            ob.visible_camera = False
    view_layer.update()

    meshes = [ob for ob, _ in built.values() if "MESH" == ob.type]
    # The stars around a scene are points. The lights aren't for those.
    middle, radius = get_bounds([ob for ob in meshes if len(ob.data.polygons)])
    for ob, item in built.values():
        if "LIGHT" == ob.type:
            distance = (ob.matrix_world.translation - middle).length
            distance = max(distance, radius / 10)
            strength = set_light(ob.data, item, lws.version, time, distance)
            add_falloff(ob.data, item, time, distance)
            animator.strengths[item.id] = strength
    set_clip_end(built, meshes)

    camera = None
    if use_settings:
        cameras = [x for x in built.values() if "camera" == x[1].kind]
        number = lws.current_camera or 0
        camera = (
            cameras[number if 0 <= number < len(cameras) else 0] if cameras else None
        )
        set_scene(context.scene, lws, frame, camera)
        context.scene.world, missing, result.backdrops = build_world(lws, finder)
        result.backdrops += add_fog(lws, built, finder, materials)
        for name in missing:
            if name not in result.images:
                result.images.append(name)
        set_colors(context.scene, lws, set(bpy.data.materials) - materials)
    set_stars(built, context.scene, camera[0] if camera else None)
    add_dissolves(animator, built, materials, use_animation)
    if use_animation:
        scene = context.scene
        before = scene.frame_current
        animate(animator)
        animate_morphs(animator, morphs)
        for rig in rigs.values():
            rig.animate(animator)
        result.expressions = animator.failed
        start, end = lws.first_frame or 0, lws.last_frame or 0
        if any(ob.animation_data for ob in collection.objects) and end > start:
            for i in range(SAMPLES):
                scene.frame_set(start + (end - start) * i // (SAMPLES - 1))
                set_clip_end(built, meshes)
        scene.frame_set(before)
    view_layer.update()
    return result
