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
Read a LightWave scene file, LWS. The writing is in lwsWriter.py.

A scene is a text file. It places objects, lights, cameras and bones, and says
how they move. The objects themselves are in LWO files, a scene only has the
paths of those.
"""

import logging
import math
import os
import re
from itertools import takewhile

from .lwoBase import _lwo_base, _obj_envelope
from .lwoExceptions import lwoUnsupportedFileException
from .lwoLogger import LWOLogger
from .lwsExpression import ExpressionError, evaluate, parse
from .lwsWriter import LWSWriter, constant

# The type of an item is the first digit of its ID
OBJECT = 1
LIGHT = 2
CAMERA = 3
BONE = 4

# The names are the ones that LWO files have for them
SHAPES = {0: "TCB", 1: "HERM", 2: "BEZI", 3: "LINE", 4: "STEP", 5: "BEZ2"}
# Version 2 was never released, only this one is known
SHAPES2 = {2: "TCB"}

ENVELOPE = "(envelope)"

# The plugin of an envelope that has an expression, and the names in expressions
EXPRESSION_LINK = ".EnvExprLink"
CHANNEL_NAMES = {
    "position.x": 0,
    "position.y": 1,
    "position.z": 2,
    "rotation.h": 3,
    "rotation.p": 4,
    "rotation.b": 5,
    "scale.x": 6,
    "scale.y": 7,
    "scale.z": 8,
}
INTENSITY = ("LightIntensity", "LgtIntensity")

# Every type of item can have these
ITEM_KEYWORDS = {
    "BController",
    "BJointStiffness",
    "BLimits",
    "Channel",
    "CtrlPosItemBlend",
    "CtrlRotItemBlend",
    "CtrlScaleItemBlend",
    "EndBehavior",
    "FullTimeIK",
    "GoalItem",
    "GoalObject",
    "GoalStrength",
    "Group",
    "HController",
    "HJointStiffness",
    "HLimits",
    "IKAnchor",
    "IKFKBlending",
    "IKInitCustomFrame",
    "IKInitialState",
    "IKSoftMax",
    "IKSoftMin",
    "ItemActive",
    "ItemExpand",
    "ItemLock",
    "KeepGoalWithinReach",
    "KeyableChannels",
    "LockedChannels",
    "MatchGoalOrientation",
    "NumChannels",
    "PController",
    "PJointStiffness",
    "PLimits",
    "ParentItem",
    "ParentObject",
    "PathAlignLookAhead",
    "PathAlignMaxLookSteps",
    "PathAlignReliableDist",
    "PivotPoint",
    "PivotPosition",
    "PivotRotation",
    "RotationOrder",
    "SchematicPosition",
    "SplineFit",
    "SplineFlags",
    "TargetItem",
    "TargetObject",
    "UseIKChainValues",
    "XLimits",
    "YLimits",
    "ZLimits",
}

# The settings of the scene follow the last camera, without anything between
# them. So for a camera these are the only ones that belong to it.
CAMERA_KEYWORDS = ITEM_KEYWORDS | {
    "AASamples",
    "AdaptiveThreshold",
    "AnaglyphOpenGL",
    "ApertureHeight",
    "BlurLength",
    "CameraMotion",
    "CameraName",
    "ConvergencePoint",
    "ConvergenceToeIn",
    "CustomPixelRatio",
    "CustomSize",
    "DepthOfField",
    "DiaphragmRotation",
    "DiaphragmSides",
    "EyeSeparation",
    "FieldRendering",
    "FilmSize",
    "FocalDistance",
    "FrameSize",
    "LensFStop",
    "MaskPosition",
    "MaximumSamples",
    "MinimumSamples",
    "MotionBlur",
    "MotionBlurPasses",
    "Oversampling",
    "OverscanMode",
    "OverscanSize",
    "PixelAspect",
    "PixelAspectRatio",
    "Resolution",
    "ResolutionMultiplier",
    "RollingShutter",
    "Sampler",
    "ShowCamera",
    "ShutterEfficiency",
    "ShutterOpen",
    "StereoOpenGL",
    "StereoTrackedEye",
    "UndockPreview",
    "UseConvergence",
    "ZoomFactor",
    "ZoomType",
}

# The start of the settings that can follow the last object. All of those after
# the first one belong to the scene as well, until the next item.
SCENE_STARTS = (
    "Amb",
    "BlurRadiosity",
    "Diffuse",
    "Enable",
    "ExternalRenderer",
    "Global",
    "Radiosity",
    "ReflectionLimit",
    "RefractionLimit",
)

# All other plugins belong to the scene
ITEM_PLUGINS = {
    "CameraHandler",
    "CustomObjHandler",
    "DisplacementHandler",
    "ItemMotionHandler",
    "LightHandler",
    "MeshDeformerHandler",
    "MeshModifierHandler",
    "PrimitiveHandler",
}


def item_id(kind, index, owner=0):
    """The ID of an item, for a scene that doesn't have them.

    The index starts at 0. For a bone, owner is the index of its object.
    """
    if BONE == kind:
        return kind << 28 | index << 16 | owner
    return kind << 28 | index


def is_id(text):
    return 8 == len(text) and all(c in "0123456789abcdefABCDEF" for c in text)


def to_float(text):
    """Return the number, or None if it isn't one."""
    try:
        # Some scenes have been saved with a decimal comma.
        return float(text.replace(",", "."))
    except ValueError:
        return None


class _scene_block(list):
    """The lines between { and }, name is what is behind the {.

    The name is None for the data of an animation saver, that isn't between those.
    """

    def __init__(self, lines=(), name=""):
        super().__init__(lines)
        self.name = name


class _scene_plugin(_lwo_base):
    """A plugin, its data is kept as the lines of the file."""

    __slots__ = ("type", "name", "number", "enabled", "lines")

    def __init__(self, type="", name=""):
        self.type = type
        self.name = name
        self.number = None  # The position in the list, types can share one
        self.enabled = True
        self.lines = []


class _scene_settings(_lwo_base):
    """
    Everything that isn't understood, as it is in the file.

    settings has a list for each keyword, with the text of every line that
    starts with it. blocks is the same, for the text between { and }, each of them
    has the word after the { as its name.
    """

    __slots__ = ("settings", "envelopes", "blocks", "plugins")

    def __init__(self):
        self.settings = {}
        self.envelopes = {}  # Keyword: [envelope], for values that change
        self.blocks = {}  # Keyword: [[line]]
        self.plugins = []

    def text(self, keyword):
        """The text of the last line with this keyword, or None."""
        return self.settings[keyword][-1] if keyword in self.settings else None

    def numbers(self, keyword):
        """The numbers of a setting, or None if the file doesn't have it.

        If the setting changes over time, these are the values of the first keys.
        """
        text = self.text(keyword)
        if text is None:
            return None
        if ENVELOPE in text:
            return [e.keys[0][1] for e in self.envelopes.get(keyword, []) if e.keys]
        values = [to_float(x) for x in text.split()]
        return [x for x in values if x is not None]

    def number(self, *keywords):
        """The first number, of the first of the keywords that is there."""
        for keyword in keywords:
            values = self.numbers(keyword)
            if values:
                return values[0]
        return None

    def integer(self, *keywords):
        value = self.number(*keywords)
        return None if value is None or not math.isfinite(value) else int(value)


class _scene_item(_scene_settings):
    """
    An object, null, bone, light or camera.

    The axes are the ones of the file. All rotations are in radians, in the
    order heading, pitch and bank.
    """

    __slots__ = (
        "kind",
        "id",
        "name",
        "parent",
        "target",
        "goal",
        "pivot",
        "pivot_rotation",
        "channels",
        *_scene_settings.__slots__,
    )

    def __init__(self, kind="", id=0, name=""):
        super().__init__()
        self.kind = kind
        self.id = id
        self.name = name
        self.parent = None  # These three are the ID of another item
        self.target = None
        self.goal = None
        self.pivot = (0.0, 0.0, 0.0)
        self.pivot_rotation = (0.0, 0.0, 0.0)
        # Envelopes, 0 to 2 are the position, 3 to 5 the rotation, 6 to 8 the scale
        self.channels = {}

    def place(self, position=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1)):
        """Set the position, rotation and scale, without animation."""
        values = [*position, *rotation]
        if "camera" != self.kind:
            values += [*scale]
        self.channels = {i: constant(float(x)) for i, x in enumerate(values)}
        for i, envelope in self.channels.items():
            envelope.index = i

    def motion(self, time):
        """The position, rotation and scale at this time, in seconds."""
        values = [1.0 if i > 5 else 0.0 for i in range(9)]
        for i, envelope in self.channels.items():
            if i < 9 and envelope.keys:
                values[i] = envelope.evaluate(time)
        return tuple(values[:3]), tuple(values[3:6]), tuple(values[6:])


class _scene_object(_scene_item):
    """An object, or a null if the path is None."""

    __slots__ = ("path", "layer", "bones_from", *_scene_item.__slots__)

    def __init__(self, id=0, name="", path=None, layer=None):
        super().__init__("null" if path is None else "object", id, name)
        self.path = path  # As it is in the file
        self.layer = layer  # Starts at 1, the index in the LWO file at 0
        self.bones_from = None  # The ID of the object that has the bones for this one


class _scene_bone(_scene_item):
    __slots__ = ("owner", *_scene_item.__slots__)

    def __init__(self, id=0, owner=None):
        super().__init__("bone", id)
        self.owner = owner  # The ID of the object that it is in


class _scene_light(_scene_item):
    """
    A light, the values are None if the file doesn't have them.

    If a value changes over time this is the one of the first key, all of them
    are in the envelopes.
    """

    __slots__ = (
        "type",
        "color",
        "intensity",
        "falloff",
        "range",
        "cone_angle",
        "edge_angle",
        *_scene_item.__slots__,
    )

    def __init__(self, id=0):
        super().__init__("light", id)
        self.type = None  # 0 distant, 1 point, 2 spot, 3 linear, 4 area, 100 plugin
        self.color = None  # From 0 to 1
        self.intensity = None
        self.falloff = None  # 0 off, 1 linear, 2 inverse, 3 inverse squared
        self.range = None
        self.cone_angle = None  # In radians, like the edge
        self.edge_angle = None


class _scene_camera(_scene_item):
    """A camera, the values are the same as for a light."""

    __slots__ = (
        "zoom_factor",
        "aperture_height",
        "frame_size",
        "pixel_aspect",
        *_scene_item.__slots__,
    )

    def __init__(self, id=0):
        super().__init__("camera", id)
        self.zoom_factor = None
        self.aperture_height = None  # In meters
        self.frame_size = None  # Width and height, in pixels
        self.pixel_aspect = None


class lwsScene(_scene_settings):
    """
    A LightWave scene.

    settings, envelopes, blocks and plugins have what doesn't belong to an
    item.

    expressions has the text of each expression, by its name. sliders has the
    envelopes of the channels that don't belong to an item, they are only made to
    be used in expressions. LightWave calls them master channels.
    """

    __slots__ = (
        "version",
        "items",
        "fps",
        "first_frame",
        "last_frame",
        "current_frame",
        "current_camera",
        "expressions",
        "sliders",
        "slider_ranges",
        *_scene_settings.__slots__,
    )

    def __init__(self, filename, loglevel=logging.INFO):
        super().__init__()
        self.name = os.path.splitext(os.path.basename(filename))[0]
        self.filename = os.path.abspath(filename)
        self.l = LWOLogger("LWS", loglevel)
        self.clear()

    def clear(self):
        super().__init__()
        self.version = 0
        self.items = []  # In file order
        self.fps = 30.0
        self.first_frame = None
        self.last_frame = None
        self.current_frame = None  # The frame it was saved at, from version 3
        self.current_camera = None  # Index into the cameras
        self.expressions = {}
        self.sliders = {}
        self.slider_ranges = {}  # Name: (lowest, highest), not every slider has it
        self.sections = {}  # Which part of the file a setting of the scene is in
        self.trees = {}  # The expressions that have been parsed
        self.names = {}  # The items by the names that expressions have for them

        self.lines = []
        self.pos = 0
        self.item = None  # The item that is being read, None for the scene
        self.last_object = None
        self.ids = {}

    @property
    def objects(self):
        """The objects and the nulls, they are numbered together."""
        return [x for x in self.items if x.kind in ("object", "null")]

    @property
    def bones(self):
        return [x for x in self.items if "bone" == x.kind]

    @property
    def lights(self):
        return [x for x in self.items if "light" == x.kind]

    @property
    def cameras(self):
        return [x for x in self.items if "camera" == x.kind]

    def find(self, id):
        """Return the item with this ID, or None."""
        return self.ids.get(id)

    def find_item(self, id):
        """The same, but also for items that weren't read from a file."""
        return next((x for x in self.items if x.id == id), None)

    def write(self, filename=None):
        """
        Write the scene.

        This works for a new one, and for one from LightWave 6 or later that was
        read. For a new one the filename can be left out.

        The expressions and sliders are written as they were read, changes to those
        attributes aren't used.
        """
        if filename is None:
            if self.version:
                raise ValueError("Writing over the file that was read needs its name")
            filename = self.filename
        # Nothing is written if this raises an error.
        data = LWSWriter(self).write()
        with open(filename, "wb") as f:
            f.write(data)

    def read(self):
        self.clear()
        with open(self.filename, "rb") as f:
            data = f.read()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        # Only split at the ends of lines, plugins can have control characters
        # that splitlines uses as well.
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        # LightWave leaves out the end of the line after a stiffness.
        text = re.sub(
            r"(?m)^([ \t]*[HPB]JointStiffness [-+.\de]+)(?=[A-Z])", r"\1\n", text
        )
        self.lines = [x.strip() for x in text.split("\n")]

        if "LWSC" != self.lines[0]:
            raise lwoUnsupportedFileException(f"Invalid LWS File: {self.filename}")
        version = self.lines[1] if len(self.lines) > 1 else ""
        if not version.isdecimal():
            raise lwoUnsupportedFileException(f"No LWS version: {self.filename}")
        self.version = int(version)
        self.l.info(f"Reading LWS, version {self.version}: {self.filename}")

        self.pos = 2
        while self.pos < len(self.lines):
            line = self.next_line()
            if line:
                self.read_line(line)
        self.finish()
        self.lines = []
        self.l.info(f"    {len(self.items):<6} items")

    def next_line(self):
        self.pos += 1
        return self.lines[self.pos - 1]

    def peek(self):
        """The next line, without going past it. Empty at the end of the file."""
        return self.lines[self.pos] if self.pos < len(self.lines) else ""

    def skip_to(self, start):
        """Go past the next line if it starts with this, and say if it did."""
        pos = self.pos
        while pos < len(self.lines) and not self.lines[pos]:
            pos += 1
        if pos < len(self.lines) and self.lines[pos].startswith(start):
            self.pos = pos + 1
            return True
        return False

    def read_line(self, line):
        """Read what starts at this line."""
        keyword, _, text = line.partition(" ")
        text = text.strip()

        if "Plugin" == keyword:
            self.read_plugin(text)
        elif keyword in ("LoadObject", "LoadObjectLayer", "AddNullObject"):
            self.add_object(keyword, text)
        elif "AddBone" == keyword:
            self.add_bone(text)
        elif "AddLight" == keyword:
            lights = len(self.lights)
            self.add_item(_scene_light(self.read_id(text, LIGHT, lights)))
        elif "AddCamera" == keyword:
            self.add_camera(text)
        elif line.startswith("{") or not keyword[0].isalpha():
            self.l.debug(f"Line without a keyword: {line}")
            if line.startswith("//"):
                # Plugins keep what they need in the comments of an item.
                owner = self if self.item is None else self.item
                owner.settings.setdefault("//", []).append(line[2:].strip())
            if line.startswith("{"):
                self.read_block()
        else:
            self.read_setting(keyword, text)

    def add_item(self, item):
        if item.id in self.ids:
            self.l.warning(f"More than one item with ID {item.id:08x}")
        self.items.append(item)
        self.ids.setdefault(item.id, item)
        self.item = item

    def read_id(self, text, kind, index, owner=0):
        """The ID in the file if there is one, it isn't there before version 4."""
        if self.version >= 4 and is_id(text[:8]) and text[8:9] in ("", " "):
            return int(text[:8], 16)
        return item_id(kind, index, owner)

    def add_object(self, keyword, text):
        layer = None
        if "LoadObjectLayer" == keyword:
            number, _, text = text.partition(" ")
            layer = int(number) if number.isdecimal() else 1
        elif "LoadObject" == keyword:
            layer = 1
        id = self.read_id(text, OBJECT, len(self.objects))
        if self.version >= 4 and is_id(text[:8]) and text[8:9] in ("", " "):
            text = text[9:]

        if "AddNullObject" == keyword:
            item = _scene_object(id, text)
        else:
            name = os.path.splitext(text.replace("\\", "/").split("/")[-1])[0]
            item = _scene_object(id, name, text, layer)
        self.add_item(item)
        self.last_object = item

    def add_bone(self, text):
        owner = self.last_object
        if owner is None:
            self.l.warning("Bone without an object")
            number, bones = 0, len(self.bones)
        else:
            number = len(self.objects) - 1
            bones = sum(owner.id == x.owner for x in self.bones)
        id = self.read_id(text, BONE, bones, number)
        self.add_item(_scene_bone(id, owner.id if owner else None))

    def add_camera(self, text=""):
        self.add_item(_scene_camera(self.read_id(text, CAMERA, len(self.cameras))))

    def choose_owner(self, keyword):
        """Set the item that a setting belongs to.

        The file has no end of an item, so it depends on the keyword.
        """
        item = self.item
        if item is None or item.kind not in ("camera", "bone"):
            if keyword in ("ShowCamera", "CameraMotion"):
                # Not every scene has an AddCamera in front of these.
                self.add_camera()
            elif keyword.startswith(SCENE_STARTS):
                self.item = None
        elif "camera" == item.kind:
            per_camera = keyword in CAMERA_KEYWORDS
            if "ApertureHeight" == keyword and self.version < 4:
                per_camera = False  # There is only one, for all of the cameras
            if not per_camera:
                return self
        elif keyword.startswith(SCENE_STARTS):
            self.item = None
        elif not (
            keyword in ITEM_KEYWORDS
            or keyword.startswith("Bone")
            and keyword not in ("BoneFalloffType", "BoneMode")
            or keyword in ("ShowBone", "ScaleBoneStrength")
        ):
            # Settings of the object can follow those of its last bone.
            self.item = self.last_object
        return self if self.item is None else self.item

    def read_setting(self, keyword, text):
        owner = self.choose_owner(keyword)
        if keyword.endswith("Motion") and self.version < 3:
            for i, envelope in enumerate(self.read_old_envelopes()):
                if 3 <= i <= 5:
                    turn_to_radians(envelope)
                owner.channels[i] = envelope
            return
        if "Channel" == keyword and self.skip_to("{ Envelope"):
            envelope = self.read_envelope()
            if text.isdecimal() and isinstance(owner, _scene_item):
                envelope.index = int(text)
                owner.channels[envelope.index] = envelope
            return

        if owner is self:
            part = bool(self.items) + bool(self.cameras)
            self.sections.setdefault(keyword, part)
        owner.settings.setdefault(keyword, []).append(text)
        if ENVELOPE in text:
            owner.envelopes[keyword] = self.read_envelopes()
        elif keyword in ("AnimationSaver", "AnimationType"):
            self.read_saver(owner, keyword)
        while self.skip_to("{"):
            name = self.lines[self.pos - 1][1:].strip()
            block = _scene_block(self.read_block(), name)
            owner.blocks.setdefault(keyword, []).append(block)

    def read_saver(self, owner, keyword):
        """Read the data of an animation saver, it ends like a plugin does."""
        end = self.pos
        while end < len(self.lines) and "EndPlugin" != self.lines[end]:
            if self.lines[end].startswith(("Plugin ", "SaveRGB ")):
                return  # It doesn't have any
            end += 1
        if end < len(self.lines):
            lines = _scene_block(self.lines[self.pos : end], None)
            owner.blocks.setdefault(keyword, []).append(lines)
            self.pos = end + 1

    def read_block(self):
        """Return the lines up to the } that ends the block."""
        lines: list[str] = []
        depth = 1
        while self.pos < len(self.lines):
            line = self.next_line()
            if line.startswith("{"):
                depth += 1
            elif line.startswith("}"):
                depth -= 1
                if 0 == depth:
                    return lines
            lines.append(line)
        self.l.warning("Block is cut short")
        return lines

    def read_plugin(self, text):
        plugin_type, _, text = text.partition(" ")
        number, _, name = text.partition(" ")
        plugin = _scene_plugin(plugin_type, name)
        plugin.number = int(number) if number.isdecimal() else None
        while self.pos < len(self.lines):
            line = self.next_line()
            if "EndPlugin" == line:
                break
            plugin.lines.append(line)
        else:
            self.l.warning(f"Plugin is cut short: {plugin.name}")
        if self.peek().startswith("PluginEnabled "):
            plugin.enabled = "0" != self.next_line().split()[1]

        owner = self.item
        if owner is None or plugin_type not in ITEM_PLUGINS:
            owner = self
        elif "bone" == owner.kind and "ItemMotionHandler" != plugin_type:
            owner = self.item = self.last_object or owner
        owner.plugins.append(plugin)

    def read_envelopes(self):
        """Read the envelopes that follow a setting, a color has three."""
        if self.version < 3:
            return self.read_old_envelopes()
        envelopes: list[_obj_envelope] = []
        while self.skip_to("{ Envelope"):
            envelope = self.read_envelope()
            envelope.index = len(envelopes)
            envelopes.append(envelope)
        return envelopes

    def read_envelope(self):
        """Read an envelope, from the line after the {."""
        return self.parse_envelope(self.read_block())

    def parse_envelope(self, lines):
        envelope = _obj_envelope()
        depth = 0
        for i, line in enumerate(lines):
            if line.startswith("{"):
                depth += 1
                if 1 == depth and line.startswith("{ ChannelHandler"):
                    name = lines[i + 1].strip('"') if i + 1 < len(lines) else ""
                    data = list(
                        takewhile(lambda x: not x.startswith("}"), lines[i + 2 :])
                    )
                    envelope.plugins.append((name, 0, data))
            elif line.startswith("}"):
                depth -= 1
            if depth or line.startswith(("{", "}")):
                envelope.raw.append(line)
                continue
            words = line.split()
            if not words:
                continue
            values = [to_float(x) for x in words[1:]]
            if "Key" == words[0] and len(values) >= 3 and None not in values:
                value, time, shape, *parameters = values
                name = SHAPES.get(int(shape))
                envelope.keys.append((time, value, name, tuple(parameters)))
            elif "Behaviors" == words[0] and len(values) >= 2 and None not in values:
                envelope.pre, envelope.post = (int(x) for x in values[:2])
            elif not line.isdecimal():  # The number of keys
                envelope.raw.append(line)
        return envelope

    def read_numbers(self):
        """Return the numbers in the next line, None if it has anything else."""
        values = [to_float(x) for x in self.peek().split()]
        if not values or None in values:
            return None
        self.pos += 1
        return values

    def read_old_envelopes(self):
        """
        Read the envelopes of a scene from before version 3.

        Version 1 has the values of all of the channels in each key, with the
        time as a frame. Version 2 has the keys of each channel.
        """
        count = self.read_numbers()
        if count is None:
            return []
        envelopes = [_obj_envelope() for _ in range(min(int(count[0]), 100))]
        for i, envelope in enumerate(envelopes):
            envelope.index = i

        if 1 == self.version:
            for _ in range(self.read_count()):
                values = self.read_numbers()
                timing = self.read_numbers()
                if not values or not timing:
                    self.l.warning("Envelope is cut short")
                    break
                # The first number is a frame until finish() has the fps.
                frame, linear, *parameters = (*timing, 0.0, 0.0)[: max(len(timing), 2)]
                shape = "LINE" if linear else "TCB"
                for envelope, value in zip(envelopes, values, strict=False):
                    envelope.keys.append((frame, value, shape, tuple(parameters)))
        else:
            for envelope in envelopes:
                for _ in range(self.read_count()):
                    values = self.read_numbers()
                    if not values or len(values) < 3:
                        self.l.warning("Envelope is cut short")
                        break
                    value, time, shape, *parameters = values
                    name = SHAPES2.get(int(shape))
                    envelope.keys.append((time, value, name, tuple(parameters)))

        keyword, _, text = self.peek().partition(" ")
        if "EndBehavior" == keyword and text.strip().isdecimal():
            self.pos += 1
            for envelope in envelopes:
                envelope.post = int(text)
        elif "Pre/PostBehavior" == keyword:
            self.pos += 1
            values = [int(x) for x in text.split() if x.isdecimal()]
            for envelope, pre, post in zip(
                envelopes, values[::2], values[1::2], strict=False
            ):
                envelope.pre, envelope.post = pre, post
        return envelopes

    def read_count(self):
        values = self.read_numbers()
        return int(values[0]) if values else 0

    def finish(self):
        """Set the attributes, from the settings that were read."""
        fps = self.number("FramesPerSecond")
        if fps and fps > 0:
            self.fps = fps
        self.first_frame = self.integer("FirstFrame")
        self.last_frame = self.integer("LastFrame")
        self.current_frame = self.integer("CurrentFrame")
        self.current_camera = self.integer("CurrentCamera")

        self.finish_expressions()
        for item in (self, *self.items):
            if 1 == self.version:
                envelopes = [e for x in item.envelopes.values() for e in x]
                envelopes.extend(getattr(item, "channels", {}).values())
                for envelope in envelopes:
                    envelope.keys = [(k[0] / self.fps, *k[1:]) for k in envelope.keys]
            if isinstance(item, _scene_item):
                self.finish_item(item)

    def finish_item(self, item):
        name = item.text(f"{item.kind.capitalize()}Name")
        if name is not None:
            item.name = name
        item.parent = self.reference(item, "Parent")
        item.target = self.reference(item, "Target")
        item.goal = self.reference(item, "Goal")
        if item.kind in ("null", "object"):
            item.bones_from = self.reference(item, "UseBonesFrom")

        pivot = item.numbers("PivotPosition") or item.numbers("PivotPoint")
        if pivot and 3 == len(pivot):
            item.pivot = tuple(pivot)
        rotation = item.numbers("PivotRotation")
        if rotation and 3 == len(rotation):
            item.pivot_rotation = tuple(math.radians(x) for x in rotation)

        if isinstance(item, _scene_light):
            self.finish_light(item)
        elif isinstance(item, _scene_camera):
            item.zoom_factor = item.number("ZoomFactor")
            item.aperture_height = item.number("ApertureHeight")
            if item.aperture_height is None:
                item.aperture_height = self.number("ApertureHeight")
            size = item.numbers("FrameSize") or item.numbers("CustomSize")
            if size and 2 == len(size):
                item.frame_size = (int(size[0]), int(size[1]))
            item.pixel_aspect = item.number("PixelAspect")

    def finish_light(self, light):
        light.type = light.integer("LightType")
        light.intensity = light.number("LightIntensity", "LgtIntensity")
        light.falloff = light.integer("LightFalloffType", "LightFalloff")
        if light.falloff and self.version >= 8:
            # LightWave 2019 and later only have off and on, which is squared.
            light.falloff = 3
        light.range = light.number("LightRange")
        cone = light.number("LightConeAngle", "ConeAngle")
        edge = light.number("LightEdgeAngle", "EdgeAngle")
        light.cone_angle = self.to_radians(light, cone, "LightConeAngle", "ConeAngle")
        light.edge_angle = self.to_radians(light, edge, "LightEdgeAngle", "EdgeAngle")
        color = light.numbers("LightColor")
        if color and 3 == len(color):
            scale = 255 if self.version < 3 else 1
            light.color = tuple(x / scale for x in color)

    def to_radians(self, item, value, *keywords):
        """Since version 3 a setting is in degrees, but its envelope in radians."""
        if value is None:
            return None
        if self.version >= 3 and any(item.envelopes.get(x) for x in keywords):
            return value
        return math.radians(value)

    def finish_expressions(self):
        """Find the expressions, the sliders, and the names of the items."""
        for item in (self, *self.items):
            for block in item.blocks.get("GraphEditorData", []):
                for line in block:
                    match = re.match(r'Expression "(.*?)" "(.*)" \d+$', line)
                    if match:
                        self.expressions.setdefault(match[1], match[2])
            for plugin in item.plugins:
                if "LW_MasterChannel" == plugin.name:
                    self.finish_slider(plugin.lines)
                elif "Sliders" == plugin.name:
                    self.finish_ranges(plugin.lines)

        found: dict[str, list] = {}
        for item in self.items:
            if "bone" == item.kind:
                continue
            for name in self.item_names(item):
                found.setdefault(name, []).append(item)
        self.add_names(found)
        # The name of a bone starts with the one of its object.
        found = {}
        for name, item in self.names.items():
            for bone in self.bones:
                if bone.owner == item.id:
                    bone_name = bone.text("BoneName") or "Bone"
                    found.setdefault(f"{name}.{bone_name.lower()}", []).append(bone)
        self.add_names(found)

    def item_names(self, item):
        name = (item.text(f"{item.kind.capitalize()}Name") or item.name).lower()
        if "object" == item.kind:
            # An object with a single layer doesn't have the layer in its name.
            layered = f"{name}:layer{item.layer or 1}"
            return [name, layered] if 1 == (item.layer or 1) else [layered]
        if item.kind in ("light", "camera"):
            return [name or item.kind, f"{item.kind}s.{name or item.kind}"]
        return [name]

    def add_names(self, found):
        """Items with the same name have a number, in the order of the file."""
        for name, items in found.items():
            for i, item in enumerate(items):
                self.names[f"{name} ({i + 1})" if len(items) > 1 else name] = item

    def finish_slider(self, lines):
        names = [x.strip('"') for x in lines if x.startswith('"')][:2]
        starts = [i for i, x in enumerate(lines) if x.startswith("{ Envelope")]
        if 2 == len(names) and starts:
            # Some scenes have the same one more than once.
            name = f"{names[1]}.{names[0]}"
            envelope = self.parse_envelope(lines[starts[0] + 1 : -1])
            self.sliders.setdefault(name, envelope)

    def finish_ranges(self, lines):
        """Read the lowest and highest value that sliders can be moved to."""
        for group, name, limits in zip(lines, lines[1:], lines[3:], strict=False):
            values = [to_float(x) for x in limits.split()]
            if group.startswith('"') and name.startswith('"') and 2 == len(values):
                if None not in values:
                    key = f"{group.strip(chr(34))}.{name.strip(chr(34))}"
                    self.slider_ranges.setdefault(key, tuple(values))

    def get_expression(self, envelope):
        """Return the tree of the expression of an envelope, None if it has none.

        Raise an ExpressionError if it can't be read. See lwsExpression.py.
        """
        for name, _, data in envelope.plugins:
            if EXPRESSION_LINK == name and data:
                name = data[-1].strip('"')
                text = self.expressions.get(name, "").strip()
                # This is the value of the envelope itself.
                if not text or "value" == text.lower():
                    return None
                if name not in self.trees:
                    self.trees[name] = parse(text)
                return self.trees[name]
        return None

    def find_channel(self, name):
        """Return the item and the envelope for the name of a channel in an expression.

        The item is None for a slider. The third value is the number of the channel, or
        a keyword. All of them are None if the scene doesn't have it.
        """
        # LightWave adds these if it can't find a channel.
        name = name.removeprefix(">>>").removesuffix("<<<")
        for slider, envelope in self.sliders.items():
            if slider.lower() == name.lower():
                return None, envelope, slider
        parts = name.lower().rsplit(".", 2)
        if 3 == len(parts) and ".".join(parts[1:]) in CHANNEL_NAMES:
            item = self.names.get(parts[0])
            index = CHANNEL_NAMES[".".join(parts[1:])]
            if item and index in item.channels:
                return item, item.channels[index], index
        head, _, last = name.lower().rpartition(".")
        item = self.names.get(head)
        if item and "light" == item.kind and "intensity" == last:
            for keyword in INTENSITY:
                if keyword in item.settings:
                    return item, (item.envelopes.get(keyword) or [None])[0], keyword
        return None, None, None

    def evaluate(self, envelope, time, is_angle=False, strict=False, using=()):
        """Return the value of an envelope at this time, with its expression.

        An envelope with an angle is in radians, but expressions have degrees. The keys
        are used if an expression has something that isn't in the scene, or with strict
        there is an ExpressionError.
        """
        value = envelope.evaluate(time)
        if any(envelope is x for x in using):
            return value  # It depends on itself

        def lookup(part):
            if "name" == part[0]:
                own = math.degrees(value) if is_angle else value
                return {"value": own, "time": time, "frame": time * self.fps}[part[1]]
            item, other, key = self.find_channel(part[1])
            if key is None:
                raise ExpressionError(f"No channel {part[1]!r}")
            if other is None:
                return item.number(key)
            angle = key in (3, 4, 5)
            result = self.evaluate(other, time, angle, using=(*using, envelope))
            return math.degrees(result) if angle else result

        try:
            tree = self.get_expression(envelope)
            if tree is None:
                return value
            result = evaluate(tree, lookup)
        except ExpressionError as err:
            if strict:
                raise
            self.l.debug(f"Expression isn't used: {err}")
            return value
        return math.radians(result) if is_angle else result

    def motion(self, item, time):
        """The position, rotation and scale of an item, with its expressions."""
        values = [x for part in item.motion(time) for x in part]
        for i, envelope in item.channels.items():
            if i < 9 and envelope.keys and envelope.plugins:
                values[i] = self.evaluate(envelope, time, 3 <= i <= 5)
        return tuple(values[:3]), tuple(values[3:6]), tuple(values[6:])

    def reference(self, item, name):
        """Return the ID of the parent, target or goal of an item, or None."""
        text = item.text(f"{name}Item")
        if text is None and is_id(item.text(name) or ""):
            text = item.text(name)
        if text is not None:
            if not is_id(text):
                self.l.warning(f"{item.name}: {name}Item isn't an ID: {text}")
                return None
            id = int(text, 16)
        else:
            # The number of an object, starting at 1
            number = item.integer(f"{name}Object") or item.integer(name)
            if not number:
                return None
            objects = self.objects
            if not 1 <= number <= len(objects):
                self.l.warning(f"{item.name}: {name}Object {number} doesn't exist")
                return None
            id = objects[number - 1].id
        if id not in self.ids and not self.find_item(id):
            self.l.warning(f"{item.name}: {name}Item {id:08x} doesn't exist")
        return id


def turn_to_radians(envelope):
    envelope.keys = [(k[0], math.radians(k[1]), *k[2:]) for k in envelope.keys]
