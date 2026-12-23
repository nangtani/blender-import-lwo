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
The value of an envelope at any time.

Between two keys the value is a cubic curve, from the value and the tangent of
each. The shape of the key at the end of a span is the shape of the span. This
follows the description of envelopes in the LightWave SDK.
"""

import math

# What happens before the first key and after the last one. Any other is constant.
RESET = 0
REPEAT = 2
OSCILLATE = 3
OFFSET_REPEAT = 4
LINEAR = 5


def parameters(key, count):
    """The first parameters of a key, 0 for those that it doesn't have."""
    return (*key[3], *(0.0,) * count)[:count]


def tangent(keys, i, outgoing):
    """The tangent of a key, for the span after it or the one before it.

    It is the change in value over the whole of the span.
    """
    time, value, shape, _ = keys[i]
    before = keys[i - 1] if i > 0 else None
    after = keys[i + 1] if i + 1 < len(keys) else None
    span = abs(keys[i + 1 if outgoing else i - 1][0] - time)
    # The part that the span has of the time between the keys on both sides
    part = span / (after[0] - before[0]) if before and after else 1.0

    if shape in ("HERM", "BEZI"):
        return parameters(key=keys[i], count=2)[outgoing] * part
    if "BEZ2" == shape:
        handle = parameters(keys[i], 4)[2 * outgoing :][:2]
        if abs(handle[0]) < 1e-5:
            return handle[1] * span * 1e5
        return handle[1] * span / handle[0]
    if "STEP" == shape:
        return 0.0

    # The weights of the change from the key before, and to the key after
    a = b = 1.0
    if "LINE" != shape:
        tension, continuity, bias = parameters(keys[i], 3)
        if not outgoing:
            continuity = -continuity
        a = (1 - tension) * (1 + continuity) * (1 + bias)
        b = (1 - tension) * (1 - continuity) * (1 - bias)
    change = 0.0
    if before:
        change += a * (value - before[1])
    if after:
        change += b * (after[1] - value)
    return part * change


def bezier(p0, p1, p2, p3, t):
    s = 1 - t
    return s * s * s * p0 + 3 * s * s * t * p1 + 3 * s * t * t * p2 + t * t * t * p3


def bezier_span(start, end, time):
    """The value in a span with handles that have a time as well."""
    t0, v0, shape, _ = start
    t3, v3 = end[:2]
    if "BEZ2" == shape:
        handle = parameters(start, 4)
        t1, v1 = t0 + handle[2], v0 + handle[3]
    else:
        t1, v1 = t0 + (t3 - t0) / 3, v0 + parameters(start, 2)[1] / 3
    handle = parameters(end, 2)
    t2, v2 = t3 + handle[0], v3 + handle[1]

    # Find where on the curve this time is.
    low, high = 0.0, 1.0
    for _ in range(50):
        middle = (low + high) / 2
        if bezier(t0, t1, t2, t3, middle) > time:
            high = middle
        else:
            low = middle
    return bezier(v0, v1, v2, v3, (low + high) / 2)


def evaluate(envelope, time):
    """Return the value at this time, in seconds."""
    keys = envelope.keys
    if not keys:
        return 0.0
    first, last = keys[0], keys[-1]
    length = last[0] - first[0]
    if len(keys) < 2 or length <= 0:
        return first[1]

    offset = 0.0
    if not first[0] <= time <= last[0]:
        early = time < first[0]
        behavior = envelope.pre if early else envelope.post
        if RESET == behavior:
            return 0.0
        if LINEAR == behavior:
            i, j = (0, 1) if early else (len(keys) - 1, len(keys) - 2)
            span = abs(keys[i][0] - keys[j][0])
            slope = tangent(keys, i, early) / span if span else 0.0
            return keys[i][1] + slope * (time - keys[i][0])
        if behavior not in (REPEAT, OSCILLATE, OFFSET_REPEAT):
            return first[1] if early else last[1]
        cycle = math.floor((time - first[0]) / length)
        time -= cycle * length
        if OSCILLATE == behavior and cycle % 2:
            time = first[0] + last[0] - time
        elif OFFSET_REPEAT == behavior:
            offset = cycle * (last[1] - first[1])

    # The rounding of the time above can put it just outside of the keys.
    time = min(max(time, first[0]), last[0])
    i = next(i for i in range(1, len(keys)) if time <= keys[i][0])
    start, end = keys[i - 1], keys[i]
    if time == end[0]:
        return end[1] + offset
    if "STEP" == end[2]:
        return start[1] + offset
    t = (time - start[0]) / (end[0] - start[0])
    if "LINE" == end[2]:
        return start[1] + t * (end[1] - start[1]) + offset
    if "BEZ2" == end[2]:
        return bezier_span(start, end, time) + offset

    out = tangent(keys, i - 1, True)
    into = tangent(keys, i, False)
    h = t * t * (3 - 2 * t)
    value = (1 - h) * start[1] + h * end[1]
    value += t * (1 - t) * ((1 - t) * out - t * into)
    return value + offset
