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

"""Turn the values of each frame into the envelopes of a LightWave scene."""

import math

from .lwo_strut.lwoBase import _obj_envelope
from .lwo_strut.lwsScene import _scene_plugin
from .lwo_strut.lwsWriter import CONSTANT, LWSWriter

# How far a value between two keys can be off, and the same relative to the largest one.
# Blender's own values aren't more exact than this.
CLOSE = 1e-5
CLOSE_PART = 2e-6

MIXER = "LW_MorphMixer"


def is_changing(values):
    size = max(map(abs, values))
    return max(values) - min(values) > max(CLOSE, CLOSE_PART * size)


def find_keys(times, values):
    """Return the indices of the values that are needed for straight lines."""
    limit = max(CLOSE, CLOSE_PART * max(map(abs, values)))
    keys = [0]
    # The slopes of the lines from the last key that are close to all of the values
    low, high = -math.inf, math.inf
    for i in range(1, len(values)):
        start = keys[-1]
        slope = (values[i] - values[start]) / (times[i] - times[start])
        if not low <= slope <= high:
            start = i - 1
            keys.append(start)
            low, high = -math.inf, math.inf
            slope = (values[i] - values[start]) / (times[i] - times[start])
        margin = limit / (times[i] - times[start])
        low, high = max(low, slope - margin), min(high, slope + margin)
    if len(values) > 1:
        keys.append(len(values) - 1)
    return keys


def build_envelope(times, values, is_stepped=False):
    """Return an envelope with only the keys that it needs."""
    envelope = _obj_envelope()
    envelope.pre = envelope.post = CONSTANT
    if is_stepped:
        keys = [i for i, x in enumerate(values) if not i or x != values[i - 1]]
    elif is_changing(values):
        keys = find_keys(times, values)
    else:
        keys = [0]
    shape = "STEP" if is_stepped else "LINE"
    envelope.keys = [(times[i], float(values[i]), shape, (0.0,) * 6) for i in keys]
    return envelope


def build_mixer(lws, name, morphs):
    """Return the plugin that sets the morphs of an object, as {name: envelope}.

    This has the layout that LightWave 7 and later save, with all of the morphs in one
    group with the name of the object.
    """
    plugin = _scene_plugin("DisplacementHandler", MIXER)

    def quote(text):
        return f'"{text}"'  # There is no way to have a quote in it

    # The lowest and highest value of the sliders, in percent
    plugin.lines = [quote("NEW"), "-100", "100", "100", "1", quote(name), "-1"]
    plugin.lines.append(str(len(morphs)))
    for morph in morphs:
        plugin.lines += [quote(morph), quote(morph), "0"]
    plugin.lines.append(str(len(morphs)))
    for morph, envelope in morphs.items():
        writer = LWSWriter(lws)
        writer.write_envelope(envelope)
        plugin.lines += ["{ KeyedMorph", quote(morph), *writer.lines, "}"]
    return plugin
