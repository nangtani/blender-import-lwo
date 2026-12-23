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
Animate what is built from a LightWave scene.

A span between two LightWave keys is a cubic curve, that is the same as a Blender
curve with its handles at a third of the span. So the keys stay as they are, and
nothing is baked if that isn't needed.
"""

import math
from typing import Any

import bpy

from .lwo_strut.lwoEnvelope import (
    LINEAR,
    OFFSET_REPEAT,
    OSCILLATE,
    REPEAT,
    RESET,
    parameters,
    tangent,
)

CYCLES = {REPEAT: "REPEAT", OSCILLATE: "MIRROR", OFFSET_REPEAT: "REPEAT_OFFSET"}

# Blender sees keys that are closer than this, in frames, as the same one.
CLOSE = 0.02


def is_moving(envelope):
    """Return whether the value of an envelope ever changes."""
    if envelope is None or len(envelope.keys) < 2:
        return False
    if RESET in (envelope.pre, envelope.post):
        return True
    if len({key[1] for key in envelope.keys}) > 1:
        return True
    # A curve can leave the value of its keys, and come back.
    return any(
        key[2] in ("HERM", "BEZI", "BEZ2") and any(key[3][:4]) for key in envelope.keys
    )


def add_fcurve(data, path, index=0):
    """Return a new curve for a property of an object, light or camera."""
    animation = data.animation_data or data.animation_data_create()
    if animation.action is None:
        animation.action = bpy.data.actions.new(data.name)
    action = animation.action
    if hasattr(action, "fcurve_ensure_for_datablock"):
        return action.fcurve_ensure_for_datablock(data, path, index=index)
    return action.fcurves.new(path, index=index)  # Before Blender 4.4


def get_span(keys, i):
    """Return the interpolation and the handles of the span that ends at a key.

    The handles are the time and value from the key at the start, and from the one
    at the end.
    """
    start, end = keys[i - 1], keys[i]
    span = end[0] - start[0]
    if "STEP" == end[2] or span <= 0:
        return "CONSTANT", (span / 3, 0.0), (-span / 3, 0.0)
    if "LINE" == end[2]:
        change = (end[1] - start[1]) / 3
        return "LINEAR", (span / 3, change), (-span / 3, -change)
    if "BEZ2" == end[2]:
        if "BEZ2" == start[2]:
            out = parameters(start, 4)[2:]
        else:
            out = (span / 3, parameters(start, 2)[1] / 3)
        return "BEZIER", out, parameters(end, 2)
    out = (span / 3, tangent(keys, i - 1, True) / 3)
    into = (-span / 3, -tangent(keys, i, False) / 3)
    return "BEZIER", out, into


def add_curve(data, path, index, envelope, fps, scale=1.0, offset=0.0):
    """Animate a property with an envelope, its values are scaled and moved."""
    keys = envelope.keys
    count = len(keys)
    first, last = keys[0], keys[-1]
    pre, post = envelope.pre, envelope.post

    modes = ["BEZIER"] * count
    # From the key, to the left and to the right
    handles = [[(-1 / fps, 0.0), (1 / fps, 0.0)] for _ in keys]
    for i in range(1, count):
        modes[i - 1], handles[i - 1][1], handles[i][0] = get_span(keys, i)

    if LINEAR in (pre, post):
        # Blender uses the handles for this, on both sides.
        if "LINEAR" == modes[0]:
            modes[0] = "BEZIER"
        for side, i, j in ((0, 0, 1), (1, count - 1, count - 2)):
            span = abs(keys[i][0] - keys[j][0])
            if LINEAR == (pre, post)[side] and span:
                slope = tangent(keys, i, 0 == side) / span
                step = handles[i][side][0]
                handles[i][side] = (step, step * slope)

    points: list[Any] = [
        (key[0] * fps, key[1], mode, *sides)
        for key, mode, sides in zip(keys, modes, handles, strict=True)
    ]
    # The value is 0 outside of the keys. Blender doesn't have that.
    flat = [(-1 / fps, 0.0), (1 / fps, 0.0)]
    if RESET == pre and post not in CYCLES:
        points.insert(0, (first[0] * fps - 1, 0.0, "CONSTANT", *flat))
    if RESET == post and pre not in CYCLES:
        points[-1] = (*points[-1][:2], "CONSTANT", *points[-1][3:])
        points.append((last[0] * fps + 1, 0.0, "CONSTANT", *flat))

    curve = add_fcurve(data, path, index)
    curve.keyframe_points.add(len(points))
    frame = -math.inf
    for point, (x, y, mode, left, right) in zip(
        curve.keyframe_points, points, strict=True
    ):
        # A few files have more than one key at the same time.
        frame = max(x, frame + CLOSE)
        value = y * scale + offset
        point.co = (frame, value)
        point.interpolation = mode
        point.handle_left_type = point.handle_right_type = "FREE"
        point.handle_left = (frame + left[0] * fps, value + left[1] * scale)
        point.handle_right = (frame + right[0] * fps, value + right[1] * scale)
    if LINEAR in (pre, post):
        curve.extrapolation = "LINEAR"
    if pre in CYCLES or post in CYCLES:
        modifier = curve.modifiers.new("CYCLES")
        modifier.mode_before = CYCLES.get(pre, "NONE")
        modifier.mode_after = CYCLES.get(post, "NONE")
    curve.update()


def add_samples(data, path, index, samples, mode="LINEAR"):
    """Animate a property with a value for each of the frames."""
    curve = add_fcurve(data, path, index)
    curve.keyframe_points.add(len(samples))
    for point, sample in zip(curve.keyframe_points, samples, strict=True):
        point.co = sample
        point.interpolation = mode
    curve.update()


def get_frames(lws, envelopes):
    """Return the frames in which these envelopes can change."""
    times = [key[0] * lws.fps for e in envelopes if is_moving(e) for key in e.keys]
    if any({e.pre, e.post} - {None, 1} for e in envelopes):
        times += [lws.first_frame or 0, lws.last_frame or 0]
    return range(math.floor(min(times)), math.ceil(max(times)) + 1)


def animate_rotation(ob, item, lws, get_euler):
    """get_euler is a function that returns the rotation for the angles."""
    curves = [item.channels.get(i) for i in range(3, 6)]
    heading, pitch, bank = curves
    if not any(is_moving(x) for x in curves):
        return
    if ob.type not in ("CAMERA", "LIGHT"):
        for index, envelope in enumerate((pitch, bank, heading)):
            if is_moving(envelope):
                add_curve(ob, "rotation_euler", index, envelope, lws.fps, -1.0)
        return
    if bank is None or not (is_moving(bank) or any(key[1] for key in bank.keys)):
        for index, envelope, start in ((0, pitch, math.pi / 2), (2, heading, 0.0)):
            if is_moving(envelope):
                add_curve(ob, "rotation_euler", index, envelope, lws.fps, -1.0, start)
        return

    # Cameras look in another direction in Blender. With a bank there are no angles
    # that change in the same way as the ones in LightWave.
    samples = []
    euler = None
    for frame in get_frames(lws, [x for x in curves if x]):
        euler = get_euler(item.motion(frame / lws.fps)[1], euler)
        samples.append((frame, tuple(euler)))
    for index in range(3):
        values = [(frame, angles[index]) for frame, angles in samples]
        add_samples(ob, "rotation_euler", index, values)


def animate_item(ob, item, lws, get_euler):
    """Animate the place of an object, relative to its parent."""
    # LightWave has Y up.
    for index, channel in enumerate((0, 2, 1)):
        envelope = item.channels.get(channel)
        if is_moving(envelope):
            add_curve(ob, "location", index, envelope, lws.fps)
    animate_rotation(ob, item, lws, get_euler)
    order = (0, 1, 2) if "LIGHT" == ob.type else (0, 2, 1)
    for index, channel in enumerate(order):
        envelope = item.channels.get(6 + channel)
        if is_moving(envelope) and "CAMERA" != ob.type:
            add_curve(ob, "scale", index, envelope, lws.fps)


def animate_setting(data, path, item, fps, scale, *keywords):
    """Animate a property with a setting of an item, a color has three envelopes."""
    for keyword in keywords:
        envelopes = item.envelopes.get(keyword, [])
        if envelopes:
            for index, envelope in enumerate(envelopes):
                if is_moving(envelope):
                    add_curve(data, path, index, envelope, fps, scale)
            return


def animate_hidden(ob, item, lws, is_hidden):
    """Hide an object in the frames that it is fully dissolved in."""
    envelopes = [
        e
        for keyword in ("ObjectDissolve", "ObjDissolve")
        for e in item.envelopes.get(keyword, [])
        if is_moving(e)
    ]
    if not envelopes or 0 == item.integer("ItemActive"):
        return False
    samples: list[tuple[int, float]] = []
    for frame in get_frames(lws, envelopes):
        hidden = float(is_hidden(item, frame / lws.fps))
        if not samples or samples[-1][1] != hidden:
            samples.append((frame, hidden))
    for path in ("hide_render", "hide_viewport"):
        add_samples(ob, path, 0, samples, "CONSTANT")
    return True
