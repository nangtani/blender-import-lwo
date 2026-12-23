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
Turn the expressions of a LightWave scene into Blender drivers.

LightWave scenes often have sliders, that expressions use to move other items. The
sliders are custom properties of an empty here, so they can still be moved.
"""

import math

import bpy

from .construct_animation import (
    add_curve,
    add_samples,
    get_frames,
    is_moving,
    set_curve,
)
from .construct_follow import LEADER
from .lwo_strut.lwsExpression import ExpressionError, replace
from .lwo_strut.lwsScene import CHANNEL_NAMES

# Blender doesn't keep more characters of the expression of a driver.
MAX_LENGTH = 255

SLIDERS = "Sliders"

# The plugin that runs an envelope with a channel of another item, instead of the time
CYCLER = "LW_Cycler"

OPERATORS = {"&&": "and", "||": "or"}

# The property of an object for each channel
PLACES = {
    0: ("location", 0),
    1: ("location", 2),
    2: ("location", 1),
    3: ("rotation_euler", 2),
    4: ("rotation_euler", 0),
    5: ("rotation_euler", 1),
    6: ("scale", 0),
    7: ("scale", 2),
    8: ("scale", 1),
}


def number(value):
    return ("number", float(value))


def scale_tree(tree, scale, offset=0.0):
    if scale != 1.0:
        tree = ("*", tree, number(scale))
    return ("+", tree, number(offset)) if offset else tree


def to_python(tree):
    """Write a tree in the way that Blender has it for drivers.

    This only uses what Blender can work out without running Python, so that it also
    works in files that aren't trusted.
    """
    kind = tree[0]
    if "number" == kind:
        text = f"{tree[1]:.8g}"
        return f"({text})" if tree[1] < 0 else text
    if "variable" == kind:
        return tree[1]
    if "neg" == kind:
        return f"(-{to_python(tree[1])})"
    if "if" == kind:
        condition, yes, no = (to_python(x) for x in tree[1:])
        return f"({yes} if {condition} else {no})"
    if "call" == kind:
        return f"{tree[1]}({','.join(to_python(x) for x in tree[2])})"
    a, b = (to_python(x) for x in tree[1:])
    if "^" == kind:
        return f"pow({a},{b})"
    if "%" == kind:
        return f"fmod({a},{b})"
    if kind in OPERATORS:
        return f"({a} {OPERATORS[kind]} {b})"
    return f"({a}{kind}{b})"


def read_cycler(lws, envelope):
    """Return the item and the channel that an envelope is run with, and how.

    That is by a scale and what to add, to turn the channel into a frame. None if there
    is no such plugin, or if it can't be used.
    """
    for name, _, lines in envelope.plugins:
        if CYCLER != name:
            continue
        # A number, the range of the channel and its frames, the names of the item and
        # the channel, a number, and the ID of the item
        try:
            low, high, start, end = (float(x) for x in lines[1:5])
            item = lws.find(int(lines[8], 16))
            channel = CHANNEL_NAMES[lines[6].strip('"').lower()]
        except (IndexError, KeyError, ValueError):
            return None
        if item is None or low == high:
            return None
        scale = (end - start) / (high - low)
        return item, channel, scale, start - low * scale
    return None


class _animator:
    """Animate properties with the envelopes of a scene, and their expressions."""

    def __init__(self, lws, frame, solved, collection):
        self.lws = lws
        self.frame = frame  # The one that the scene is at
        self.solved = solved  # The channels that IK sets, and some that follow it
        self.collection = collection
        self.built = {}
        self.rigs = {}
        self.strengths = {}  # Of the lights, for an intensity of 1
        self.sliders = None
        self.failed = 0  # Expressions that can't be used

    def get_slider(self, name, envelope):
        """Return the property for a slider, and add it if it's the first time."""
        if self.sliders is None:
            self.sliders = bpy.data.objects.new(SLIDERS, None)
            self.collection.objects.link(self.sliders)
        # The group is MC for all of them, unless somebody has changed that.
        key = name.removeprefix("MC.").strip()
        path = f'["{bpy.utils.escape_identifier(key)}"]'
        if key not in self.sliders:
            self.sliders[key] = float(envelope.evaluate(0.0))
            low, high = self.lws.slider_ranges.get(name, (0.0, 0.0))
            if low < high:
                ui = self.sliders.id_properties_ui(key)
                ui.update(soft_min=low, soft_max=high)
            if is_moving(envelope):
                add_curve(self.sliders, path, 0, envelope, self.lws.fps)
        return self.sliders, path

    def find_property(self, item, key):
        """Return the property that has a channel, and how to turn it into the value.

        That is by a scale and what to add. None if there isn't one that is the same.
        """
        rig = self.rigs.get(item.owner) if "bone" == item.kind else None
        if rig:
            position, angles = rig.rests[item.id]
            path, index = PLACES[key]
            path = f"{rig.get_path(item.id, path)}[{index}]"
            if key < 3:
                return rig.ob, path, 1.0, position[key]
            if key > 5:
                return rig.ob, path, 1.0, 0.0
            if not rig.is_simple(item, self):
                return None
            return rig.ob, path, -180 / math.pi, math.degrees(angles[key - 3])
        ob = self.built[item.id][0] if item.id in self.built else None
        if ob is None:
            return None
        if key in ("LightIntensity", "LgtIntensity"):
            strength = self.strengths[item.id]
            return (ob.data, "energy", 1 / strength, 0.0) if strength else None
        if ob.type in ("CAMERA", "LIGHT") and key > 2:
            return None
        path, index = PLACES[key]
        return ob, f"{path}[{index}]", -180 / math.pi if 3 <= key <= 5 else 1.0, 0.0

    def resolve(self, tree, envelope, is_angle, variables, using):
        """Return the tree with variables for the channels, and add those.

        Raise an ExpressionError if that isn't possible.
        """

        def get_static(envelope, is_angle):
            value = envelope.evaluate(0.0)
            return number(math.degrees(value) if is_angle else value)

        def lookup(part):
            if "name" == part[0]:
                if "value" != part[1]:
                    fps = self.lws.fps if "time" == part[1] else 1.0
                    return scale_tree(("variable", "frame"), 1 / fps)
                if is_moving(envelope):
                    raise ExpressionError("The keys are used as well")
                return get_static(envelope, is_angle)

            item, other, key = self.lws.find_channel(part[1])
            if key is None:
                raise ExpressionError(f"No channel {part[1]!r}")
            if item is None:
                source = (*self.get_slider(key, other), 1.0, 0.0)
            else:
                angle = key in (3, 4, 5)
                inner = self.lws.get_expression(other) if other else None
                if inner is not None:
                    if any(other is x for x in using):
                        raise ExpressionError("It depends on itself")
                    return self.resolve(inner, other, angle, variables, (*using, other))
                # Nulls are moved to change something else, the others usually aren't.
                moving = is_moving(other) or (item.id, key) in self.solved
                moving = moving or part[1].startswith(LEADER)
                if other and item.kind in ("bone", "object") and not moving:
                    return get_static(other, angle)
                source = self.find_property(item, key)
                if source is None:
                    raise ExpressionError(f"No property for {part[1]!r}")
            data, path, scale, offset = source
            name = variables.setdefault((data, path), f"v{len(variables)}")
            return scale_tree(("variable", name), scale, offset)

        return replace(tree, lookup)

    def add_driver(self, data, path, index, tree, variables):
        """Return the curve of the new driver."""
        text = to_python(tree)
        if text.startswith("(") and "number" != tree[0] and "neg" != tree[0]:
            text = text[1:-1]
        if len(text) > MAX_LENGTH:
            raise ExpressionError("Too long for a driver")
        # Only a property with more than one value has an index.
        is_array = hasattr(data.path_resolve(path), "__len__")
        curve = data.driver_add(path, *([index] if is_array else []))
        driver = curve.driver
        driver.type = "SCRIPTED"
        for (source, source_path), name in variables.items():
            variable = driver.variables.new()
            variable.name = name
            target = variable.targets[0]
            if not isinstance(source, bpy.types.Object):
                target.id_type = source.id_type
            target.id = source
            target.data_path = source_path
        driver.expression = text
        return curve

    def evaluate(self, envelope):
        """Return the value of an envelope at the frame that the scene is at."""
        time = self.frame / self.lws.fps
        cycler = read_cycler(self.lws, envelope)
        if cycler:
            item, channel, scale, offset = cycler
            value = [x for part in self.motion(item, self.frame) for x in part][channel]
            if 3 <= channel <= 5:
                value = math.degrees(value)
            return envelope.evaluate((value * scale + offset) / self.lws.fps)
        return self.lws.evaluate(envelope, time)

    def cycle(self, data, path, index, envelope, cycler, scale, offset):
        """Run an envelope with a channel of another item."""
        item, channel, speed, start = cycler
        source = self.find_property(item, channel)
        if source is None:
            raise ExpressionError("No property for a cycler")
        target, target_path, factor, extra = source
        tree = scale_tree(("variable", "v0"), factor, extra)
        tree = scale_tree(tree, speed, start)
        curve = self.add_driver(data, path, index, tree, {(target, target_path): "v0"})
        # A driver can have a curve as well, that turns its value into another one.
        for modifier in list(curve.modifiers):
            curve.modifiers.remove(modifier)
        curve.keyframe_points.clear()
        set_curve(curve, envelope, self.lws.fps, scale, offset)

    def motion(self, item, frame):
        """The position, angles and scale of an item, with expressions and IK."""
        motion = self.lws.motion(item, frame / self.lws.fps)
        channels = [x for part in motion for x in part]
        for i in range(len(channels)):
            values = self.solved.get((item.id, i))
            if values:
                # The first or the last one is used outside of the animation.
                nearest = min(max(frame, min(values)), max(values))
                channels[i] = values.get(nearest, channels[i])
        return tuple(channels[:3]), tuple(channels[3:6]), tuple(channels[6:])

    def is_channel_animated(self, item, channel):
        values = self.solved.get((item.id, channel))
        if values:
            return len(values) > 1
        return self.is_animated(item.channels.get(channel))

    def get_channel_frames(self, item, channels):
        """Return the frames in which any of these channels can change."""
        for channel in channels:
            values = self.solved.get((item.id, channel), {})
            if len(values) > 1:
                return sorted(values)
        return self.get_frames([item.channels.get(x) for x in channels])

    def animate_channel(self, data, path, index, item, channel, scale=1.0, offset=0.0):
        """Animate a property with a channel of an item, or with what IK makes of it."""
        values = self.solved.get((item.id, channel))
        if values is None:
            envelope = item.channels.get(channel)
            angle = 3 <= channel <= 5
            self.animate(data, path, index, envelope, scale, offset, angle)
        elif len(values) > 1:
            samples = [(x, y * scale + offset) for x, y in sorted(values.items())]
            if max(x[1] for x in samples) - min(x[1] for x in samples) > 1e-6:
                add_samples(data, path, index, samples)

    def animate(self, data, path, index, envelope, scale=1.0, offset=0.0, angle=False):
        """Animate a property with an envelope, its values are scaled and moved.

        With angle the envelope is in radians.
        """
        if envelope is None:
            return
        try:
            cycler = read_cycler(self.lws, envelope)
            if cycler:
                self.cycle(data, path, index, envelope, cycler, scale, offset)
                return
            tree = self.lws.get_expression(envelope)
            if tree is not None:
                self.drive(data, path, index, envelope, tree, scale, offset, angle)
                return
        except ExpressionError as err:
            print(f"WARNING: {data.name}: an expression isn't used: {err}")
            self.failed += 1
        if is_moving(envelope):
            add_curve(data, path, index, envelope, self.lws.fps, scale, offset)

    def drive(self, data, path, index, envelope, tree, scale, offset, angle):
        # This raises an error if the expression has something that isn't there.
        self.lws.evaluate(envelope, 0.0, angle, strict=True)
        variables: dict[tuple, str] = {}
        try:
            new = self.resolve(tree, envelope, angle, variables, (envelope,))
            if "number" == new[0]:
                return
            factor = math.radians(scale) if angle else scale
            self.add_driver(
                data, path, index, scale_tree(new, factor, offset), variables
            )
        except ExpressionError as err:
            print(f"{data.name}: an expression has a key for each frame: {err}")
            samples = [
                (
                    frame,
                    self.lws.evaluate(envelope, frame / self.lws.fps, angle) * scale
                    + offset,
                )
                for frame in self.get_frames([envelope])
            ]
            if any(abs(x[1] - samples[0][1]) > 1e-6 for x in samples):
                add_samples(data, path, index, samples)

    def has_expression(self, envelope):
        try:
            return self.lws.get_expression(envelope) is not None
        except ExpressionError:
            return False

    def is_animated(self, envelope):
        return is_moving(envelope) or (
            envelope is not None and self.has_expression(envelope)
        )

    def get_frames(self, envelopes):
        """Return the frames in which these envelopes can change."""
        envelopes = [x for x in envelopes if x]
        if any(self.has_expression(x) for x in envelopes):
            first = self.lws.first_frame or 0
            return range(first, max(self.lws.last_frame or 0, first) + 1)
        return get_frames(self.lws, envelopes)
