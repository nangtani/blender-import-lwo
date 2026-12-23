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
Write a LightWave scene file, LWS.

The attributes of the items are used if they have been changed. Everything else is
written as it was read.
"""

import math

from .lwoBase import _obj_envelope
from .lwoExceptions import lwoUnsupportedFileException

VERSION = 5  # For new scenes. It is the one of LightWave 9 to 2015, newer ones read it
FIRST_VERSION = 3  # The older ones have another layout

SHAPE_NUMBERS = {"TCB": 0, "HERM": 1, "BEZI": 2, "LINE": 3, "STEP": 4, "BEZ2": 5}
KEY_PARAMETERS = 6
CONSTANT = 1  # What happens before the first key and after the last one

# Where the settings of the scene are
START, MIDDLE, END = range(3)  # MIDDLE is after the objects, END after the cameras
START_KEYWORDS = (
    "ChangeScene",
    "ColorSpace",
    "CurrentFrame",
    "FirstFrame",
    "FrameStep",
    "FramesPerSecond",
    "LastFrame",
    "Preview",
    "RenderRange",
)
MIDDLE_KEYWORDS = ("Ambient", "EnableRadiosity", "Radiosity")
START_PLUGINS = ("MasterHandler", "ViewportObjectHandler")

# How new items are shown
SHOW = {"Object": "7 7", "Bone": "8 6", "Light": "1 5", "Camera": "1 2"}


def to_text(value):
    """Return a number as text, without a point if it is a whole number."""
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"Can't write the number {value}")
    if value.is_integer() and abs(value) < 1e15:
        return f"{value:.0f}"
    return repr(value)


def number(value):
    return to_text(value)


def numbers(values):
    return " ".join(to_text(x) for x in values)


def angle(value):
    return to_text(math.degrees(value))


def angles(values):
    return numbers(math.degrees(x) for x in values)


def one_line(text):
    return " ".join(str(text).split())


def hexadecimal(value):
    return f"{value:08x}"


# The attributes with the keywords that they are read from, and how to write them. The
# first keyword is used for a new one.
SCENE = {
    "first_frame": (("FirstFrame",), number),
    "last_frame": (("LastFrame",), number),
    "current_frame": (("CurrentFrame",), number),
    "fps": (("FramesPerSecond",), number),
    "current_camera": (("CurrentCamera",), number),
}
ITEM = {
    "pivot": (("PivotPosition", "PivotPoint"), numbers),
    "pivot_rotation": (("PivotRotation",), angles),
    "parent": (("ParentItem", "ParentObject", "Parent"), hexadecimal),
    "target": (("TargetItem", "TargetObject", "Target"), hexadecimal),
    "goal": (("GoalItem", "GoalObject", "Goal"), hexadecimal),
}
LIGHT = {
    "name": (("LightName",), one_line),
    "color": (("LightColor",), numbers),
    "intensity": (("LightIntensity", "LgtIntensity"), number),
    "type": (("LightType",), number),
    "falloff": (("LightFalloffType", "LightFalloff"), number),
    "range": (("LightRange",), number),
    "cone_angle": (("LightConeAngle", "ConeAngle"), angle),
    "edge_angle": (("LightEdgeAngle", "EdgeAngle"), angle),
}
CAMERA = {
    "name": (("CameraName",), one_line),
    "zoom_factor": (("ZoomFactor",), number),
    "frame_size": (("FrameSize", "CustomSize"), numbers),
    "pixel_aspect": (("PixelAspect",), number),
    "aperture_height": (("ApertureHeight",), number),
}
KINDS = {
    "object": ITEM,
    "null": ITEM,
    "bone": {"name": (("BoneName",), one_line)} | ITEM,
    "light": ITEM | LIGHT,
    "camera": ITEM | CAMERA,
}


class LWSWriter:
    def __init__(self, scene):
        self.scene = scene
        self.version = scene.version or VERSION
        self.lines = []

    def write(self):
        """Return the contents of the file."""
        if self.version < FIRST_VERSION:
            raise lwoUnsupportedFileException(
                f"LWS version {self.version} can't be written"
            )
        before = self.scene.version
        # The references and angles are read as in a scene with this version.
        self.scene.version = self.version
        try:
            self.write_scene(is_new=not before)
        finally:
            self.scene.version = before
        return ("\n".join(self.indent()) + "\n").encode("utf-8")

    def indent(self):
        depth = 0
        for line in self.lines:
            if line.startswith("}"):
                depth = max(depth - 1, 0)
            yield "  " * depth + line
            if line.startswith("{"):
                depth += 1

    def write_scene(self, is_new):
        scene = self.scene
        objects = [x for item in scene.objects for x in (item, *self.get_bones(item))]
        items = [*objects, *scene.lights, *scene.cameras]
        self.check_ids(items)

        settings = self.get_settings(scene, SCENE, self.read_scene())
        if is_new:
            settings.setdefault("FrameStep", ["1"])
        self.lines += ["LWSC", str(self.version), ""]
        self.write_section(settings, START)
        if not scene.cameras:
            # They would be settings of the last light otherwise.
            self.write_section(settings, END)
        for item in objects:
            self.write_item(item)
        self.write_section(settings, MIDDLE)
        for item in items[len(objects) :]:
            self.write_item(item)
        if scene.cameras:
            self.write_section(settings, END)

    def get_bones(self, item):
        return [x for x in self.scene.bones if x.owner == item.id]

    def check_ids(self, items):
        """Raise an error if the IDs are wrong, everything would get mixed up."""
        ids = [x.id for x in items]
        if len(set(ids)) != len(ids) or len(items) != len(self.scene.items):
            raise ValueError("Every item needs its own ID, and a bone its owner")
        if self.version < 4 and ids != [self.get_id(x) for x in items]:
            raise ValueError("The IDs have to be in order before version 4")

    def get_id(self, item):
        """Return the ID that a scene without them gives to an item."""
        from .lwsScene import BONE, CAMERA, LIGHT, OBJECT, item_id

        scene = self.scene
        if "bone" == item.kind:
            owner = scene.find_item(item.owner)
            index = self.get_bones(owner).index(item)
            return item_id(BONE, index, scene.objects.index(owner))
        for kind, others in (
            (OBJECT, scene.objects),
            (LIGHT, scene.lights),
            (CAMERA, scene.cameras),
        ):
            for i, other in enumerate(others):
                if other is item:
                    return item_id(kind, i)
        raise ValueError(f"Unknown kind of item: {item.kind}")

    def read_scene(self):
        """Return what the attributes of the scene are in its settings."""
        scene = self.scene
        found = {
            name: scene.integer(keywords[0])
            for name, (keywords, _) in SCENE.items()
            if "fps" != name
        }
        # It has a default if the file doesn't have it.
        fps = scene.number("FramesPerSecond")
        if scene.settings and not fps:
            fps = 30.0
        return found | {"fps": fps}

    def read_item(self, item):
        """Return what the attributes of an item are in its settings."""
        copy = type(item)()
        copy.kind = item.kind
        copy.settings = item.settings
        copy.envelopes = item.envelopes
        self.scene.finish_item(copy)
        return {name: getattr(copy, name) for name in KINDS[item.kind]}

    def get_settings(self, owner, attributes, found):
        """Return the settings, with the attributes that are different from those."""
        settings = {key: list(texts) for key, texts in owner.settings.items()}
        for keyword, envelopes in owner.envelopes.items():
            if envelopes and keyword not in settings:
                settings[keyword] = [" ".join(["(envelope)"] * len(envelopes))]
        for name, (keywords, convert) in attributes.items():
            value = getattr(owner, name)
            if isinstance(value, list):
                value = tuple(value)
            if value == found[name] or any(owner.envelopes.get(x) for x in keywords):
                continue
            used = next((x for x in keywords if x in settings), keywords[0])
            for keyword in keywords:
                if keyword != used:
                    settings.pop(keyword, None)
            if name in ("parent", "target", "goal"):
                # The others can have the number of an object instead of an ID.
                settings.pop(used, None)
                used = keywords[0]
            if value is None:
                settings.pop(used, None)
            else:
                settings[used] = [convert(value)]
        return settings

    def write_section(self, settings, section):
        """Write the settings and plugins that belong in this part of the file."""
        scene = self.scene
        for keyword, texts in settings.items():
            default = END
            if keyword.startswith(START_KEYWORDS):
                default = START
            elif keyword.startswith(MIDDLE_KEYWORDS):
                default = MIDDLE
            if section == scene.sections.get(keyword, default):
                self.write_setting(scene, keyword, texts)
        self.write_plugins(
            [
                x
                for x in scene.plugins
                if section == (START if x.type in START_PLUGINS else END)
            ]
        )
        self.lines.append("")

    def write_item(self, item):
        kind = "Object" if item.kind in ("object", "null") else item.kind.capitalize()
        id = f" {item.id:08x}" if self.version >= 4 else ""
        if "object" == item.kind:
            start = f"LoadObjectLayer {item.layer or 1}{id} {item.path}"
        elif "null" == item.kind:
            start = f"AddNullObject{id} {one_line(item.name)}"
        else:
            start = f"Add{kind}{id}"
        self.lines.append(start)

        settings = self.get_settings(item, KINDS[item.kind], self.read_item(item))
        if "Object" == kind:
            self.set_bones_from(item, settings)
        channels = dict(sorted(item.channels.items()))
        if f"{kind}Motion" not in settings:
            for i in range(6 if "camera" == item.kind else 9):
                channels.setdefault(i, constant(1.0 if i > 5 else 0.0))
            channels = dict(sorted(channels.items()))
            first = {}
            for keyword, text in (
                (f"{kind}Name", None),
                (f"Show{kind}", SHOW[kind]),
                (f"{kind}Motion", ""),
            ):
                texts = settings.pop(keyword, None if text is None else [text])
                if texts is not None:
                    first[keyword] = texts
            settings = first | settings
        settings.pop("NumChannels", None)
        for keyword, texts in settings.items():
            self.write_setting(item, keyword, texts)
            if f"{kind}Motion" == keyword and channels:
                self.lines.append(f"NumChannels {len(channels)}")
                for i, envelope in channels.items():
                    self.lines.append(f"Channel {i}")
                    self.write_envelope(envelope)
        self.write_plugins(item.plugins)
        self.lines.append("")

    def set_bones_from(self, item, settings):
        if item.bones_from == self.scene.reference(item, "UseBonesFrom"):
            return
        settings.pop("UseBonesFrom", None)
        if item.bones_from is not None:
            ids = [x.id for x in self.scene.objects]
            settings["UseBonesFrom"] = [str(ids.index(item.bones_from) + 1)]

    def write_setting(self, owner, keyword, texts):
        blocks = owner.blocks.get(keyword, [])
        for i, text in enumerate(texts):
            self.lines.append(f"{keyword} {text}".rstrip())
            is_last = i + 1 == len(texts)
            if is_last:
                for envelope in owner.envelopes.get(keyword, []):
                    self.write_envelope(envelope)
            if len(blocks) == len(texts):
                self.write_block(blocks[i])
            elif is_last:
                for block in blocks:
                    self.write_block(block)

    def write_block(self, block):
        name = getattr(block, "name", "")
        if name is None:  # The data of an animation saver
            self.lines += [*block, "EndPlugin"]
        else:
            self.lines += [f"{{ {name}".rstrip(), *block, "}"]

    def write_envelope(self, envelope):
        self.lines += ["{ Envelope", str(len(envelope.keys))]
        for time, value, shape, parameters in envelope.keys:
            if shape not in SHAPE_NUMBERS:
                raise ValueError(f"Unknown shape of a key: {shape}")
            rest = (*parameters, *(0.0,) * KEY_PARAMETERS)
            rest = rest[: max(KEY_PARAMETERS, len(parameters))]
            values = (value, time, SHAPE_NUMBERS[shape], *rest)
            self.lines.append(f"Key {numbers(values)}")
        ends = [CONSTANT if x is None else x for x in (envelope.pre, envelope.post)]
        self.lines += [f"Behaviors {numbers(ends)}", *envelope.raw, "}"]

    def write_plugins(self, plugins):
        counts: dict[str, int] = {}
        for plugin in plugins:
            count = counts[plugin.type] = counts.get(plugin.type, 0) + 1
            number = plugin.number or count
            self.lines.append(f"Plugin {plugin.type} {number} {plugin.name}".rstrip())
            self.lines += [*plugin.lines, "EndPlugin"]
            if not plugin.enabled:
                self.lines.append("PluginEnabled 0")


def constant(value):
    """Return an envelope with a value that doesn't change."""
    envelope = _obj_envelope()
    envelope.keys = [(0.0, value, "TCB", (0.0,) * KEY_PARAMETERS)]
    envelope.pre = envelope.post = CONSTANT
    return envelope
