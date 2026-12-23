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
Morphs of a scene, they become shape keys.

The morphs of an object file already are shape keys. LightWave's plugin LW_MorphMixer
sets how much each of them is used. Older scenes can also morph an object into another
one, that is a new shape key here.
"""

import numpy as np

from .construct_animation import is_moving
from .construct_ik import swap

MIXER = "LW_MorphMixer"

# How far an object morphs into another one, the second is what old scenes have
AMOUNTS = ("MorphAmount", "Metamorph")

# Blender doesn't keep more of the name of a shape key, in bytes.
MAX_NAME = 63

# Blender doesn't have shape keys that go further than this.
LIMIT = 10.0


class _morph:
    """How much a shape key of an object is used."""

    def __init__(self, ob, name, envelope, value):
        self.ob = ob
        self.name = name
        self.envelope = envelope  # None if it never changes
        self.value = value


def get_block(lines, start):
    """Return the lines between the { of this line and its }."""
    depth = 0
    for i in range(start, len(lines)):
        if lines[i].startswith("{"):
            depth += 1
        elif lines[i].startswith("}"):
            depth -= 1
            if 0 == depth:
                return lines[start + 1 : i]
    return lines[start + 1 :]


def read_mixer(lws, lines):
    """Return [(names, envelope, value)] for the lines of a MorphMixer.

    The names are the ones that the morph can have in the object. Until LightWave 7 the
    plugin has the group and the name of each morph, after that the full name.
    """
    found = []
    group = ""
    for i, line in enumerate(lines):
        if line.startswith("{ Group"):
            block = get_block(lines, i)
            group = block[-1].strip('"') if block else ""
        if not line.startswith(("{ MorfForm", "{ KeyedMorph")):
            continue
        block = get_block(lines, i)
        if not block:
            continue
        name = block[0].strip('"')
        names = [name]
        if line.startswith("{ MorfForm") and group:
            names.insert(0, f"{group}.{name}")
        envelope, value = None, 0.0
        for j, text in enumerate(block[1:], 1):
            if text.startswith("{ Envelope"):
                envelope = lws.parse_envelope(get_block(block, j))
                break
            try:
                value = float(text)
            except ValueError:
                pass
        if envelope and not envelope.keys:
            envelope = None
        found.append((names, envelope, value))
    return found


def shorten(name):
    return name.encode()[:MAX_NAME].decode(errors="ignore")


def make_single(ob):
    """Give an object a mesh of its own, the shape keys belong to the mesh."""
    if ob.data.users > 1:
        ob.data = ob.data.copy()


def add_target(lws, ob, item, built):
    """Add a shape key for the object that an item morphs into, and return the morph."""
    number = item.integer("MorphTarget") or 0
    objects = lws.objects
    if not 0 < number <= len(objects):
        return None
    target, target_item = built.get(objects[number - 1].id, (None, None))
    if target is None or "MESH" != target.type or target == ob:
        return None
    envelopes = [e for x in AMOUNTS for e in item.envelopes.get(x, []) if e.keys]
    envelope = envelopes[0] if envelopes else None
    value = item.number(*AMOUNTS) or 0.0
    if not value and not is_moving(envelope):
        return None

    make_single(ob)
    mesh = ob.data
    if mesh.shape_keys is None:
        ob.shape_key_add(name="Basis", from_mix=False)
    key = ob.shape_key_add(name=target.name, from_mix=False)
    # Each point goes to the one with the same number. The place of the objects
    # doesn't matter, but the points are relative to the pivots.
    points = np.empty(3 * len(mesh.vertices), np.float32)
    key.data.foreach_get("co", points)
    others = np.empty(3 * len(target.data.vertices), np.float32)
    target.data.vertices.foreach_get("co", others)
    count = min(len(points), len(others))
    offset = np.array(swap(target_item.pivot) - swap(item.pivot), np.float32)
    points[:count] = (others[:count].reshape(-1, 3) + offset).ravel()
    key.data.foreach_set("co", points)
    return _morph(ob, key.name, envelope, value)


def add_mixer(lws, ob, plugin):
    """Return the morphs of a MorphMixer that the object has."""
    keys = ob.data.shape_keys
    names = set(keys.key_blocks.keys()) if keys else set()
    morphs = []
    for choices, envelope, value in read_mixer(lws, plugin.lines):
        name = next((x for x in map(shorten, choices) if x in names), None)
        if name is None:
            print(f"WARNING: {ob.name}: there is no morph {choices[0]!r}")
            continue
        morphs.append(_morph(ob, name, envelope, value))
    if morphs:
        make_single(ob)
    return morphs


def set_range(animator, key, morph):
    """Let a shape key have all of the values that the scene uses."""
    values = [morph.value]
    if morph.envelope:
        values += [x[1] for x in morph.envelope.keys]
        if is_moving(morph.envelope):
            fps = animator.lws.fps
            frames = animator.get_frames([morph.envelope])
            values += [morph.envelope.evaluate(x / fps) for x in frames]
        if animator.has_expression(morph.envelope):
            values += [-LIMIT, LIMIT]
    key.slider_min = max(min(0.0, *values), -LIMIT)
    key.slider_max = min(max(1.0, *values), LIMIT)


def build_morphs(animator, built):
    """Set the shape keys of the objects to the frame of the scene."""
    lws = animator.lws
    morphs = []
    for ob, item in built.values():
        if "MESH" != ob.type:
            continue
        for plugin in item.plugins:
            if MIXER == plugin.name and plugin.enabled:
                morphs += add_mixer(lws, ob, plugin)
        morph = add_target(lws, ob, item, built)
        if morph:
            morphs.append(morph)
    for morph in morphs:
        key = morph.ob.data.shape_keys.key_blocks[morph.name]
        if morph.envelope:
            morph.value = animator.evaluate(morph.envelope)
        set_range(animator, key, morph)
        key.value = morph.value
    return morphs


def animate_morphs(animator, morphs):
    for morph in morphs:
        keys = morph.ob.data.shape_keys
        path = f"{keys.key_blocks[morph.name].path_from_id()}.value"
        animator.animate(keys, path, 0, morph.envelope)
