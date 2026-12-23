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
Turn the bones of a LightWave scene into armatures.

Each object that has bones gets an armature, that is parented to it. A bone in
LightWave is along its Z axis, and that is Y in Blender, like the bones here. So the
axes of a bone are the same.
"""

import math

import bpy
import numpy as np
from mathutils import Euler, Matrix

from .construct_animation import add_samples
from .construct_ik import get_parent, rotation, swap

# Angles that are closer than this are the same, in radians. Rest directions have
# fewer digits than keys.
CLOSE = 1e-4

# A bone that doesn't move, for the points that bones only move in part
ANCHOR = "Anchor"


class _rig:
    """The armature for the bones of an object."""

    def __init__(self, owner, item, bones, lws, collection):
        self.item = item  # The object that has the bones
        self.lws = lws
        self.bones = {x.id: x for x in bones}
        self.names: dict[int, str] = {}
        self.rests: dict[int, tuple] = {}  # The position and the angles at rest
        self.matrices: dict[int, Matrix] = {}
        self.lengths: dict[int, float] = {}
        for bone in self.sort():
            self.set_rest(bone)

        name = f"{owner.name} Bones"
        armature = bpy.data.armatures.new(name)
        armature.display_type = "STICK"
        self.ob = bpy.data.objects.new(name, armature)
        self.ob.show_in_front = True
        collection.objects.link(self.ob)
        self.ob.parent = owner
        self.build()

    def sort(self):
        """Return the bones, each of them after its parent."""
        done: dict = {}
        for bone in self.bones.values():
            chain = []
            while bone and bone.id not in done and bone.id not in chain:
                chain.append(bone.id)
                bone = self.bones.get(get_parent(bone))
            for id in reversed(chain):
                done[id] = self.bones[id]
        return done.values()

    def set_rest(self, bone):
        start = bone.motion((self.lws.first_frame or 0) / self.lws.fps)
        position = bone.numbers("BoneRestPosition") or start[0]
        angles = bone.numbers("BoneRestDirection")
        angles = [math.radians(x) for x in angles] if angles else start[1]
        self.rests[bone.id] = (position, angles)
        self.lengths[bone.id] = max(bone.number("BoneRestLength") or 1.0, 1e-3)
        # Positions are relative to the origin of the layer, the mesh is to the pivot.
        base = Matrix.Translation(-swap(self.item.pivot))
        base = self.matrices.get(get_parent(bone), base)
        self.matrices[bone.id] = (
            base
            @ Matrix.Translation(swap(position))
            @ rotation(bone.pivot_rotation)
            @ rotation(angles)
        )

    def build(self):
        view_layer = bpy.context.view_layer
        before = view_layer.objects.active
        view_layer.objects.active = self.ob
        bpy.ops.object.mode_set(mode="EDIT")
        edit_bones = self.ob.data.edit_bones
        for id, matrix in self.matrices.items():
            bone = self.bones[id]
            new = edit_bones.new(bone.name or "Bone")
            new.head = (0, 0, 0)
            new.tail = (0, self.lengths[id], 0)
            new.matrix = matrix
            new.use_deform = 0 != bone.integer("BoneActive")
            # The position is relative to the parent, not to the rest rotation.
            new.use_local_location = False
            parent = self.names.get(get_parent(bone))
            if parent:
                new.parent = edit_bones[parent]
            self.names[id] = new.name
        bpy.ops.object.mode_set(mode="OBJECT")
        view_layer.objects.active = before
        self.ob.select_set(False)
        for name in self.names.values():
            self.ob.pose.bones[name].rotation_mode = "YXZ"

    def get_path(self, id, name):
        """Return the path of a property of a bone, from the armature's object."""
        bone = bpy.utils.escape_identifier(self.names[id])
        return f'pose.bones["{bone}"].{name}'

    def is_simple(self, bone, animator):
        """Return whether the angles can be used without the ones at rest.

        That is if the rotation at rest is only a difference in the angles.
        """
        rest = self.rests[bone.id][1]
        angles = animator.motion(bone, animator.frame)[1]
        zero = [abs(x) < CLOSE for x in rest]
        same = [
            abs(angle - x) < CLOSE and not animator.is_channel_animated(bone, 3 + i)
            for i, (angle, x) in enumerate(zip(angles, rest, strict=True))
        ]
        return zero[1] and zero[2] or zero[2] and same[0] or same[0] and same[1]

    def get_euler(self, bone, angles, simple, previous=None):
        rest = self.rests[bone.id][1]
        if simple:
            heading, pitch, bank = (x - y for x, y in zip(angles, rest, strict=True))
            return Euler((-pitch, -bank, -heading), "YXZ")
        matrix = rotation(rest).transposed() @ rotation(angles)
        return matrix.to_euler("YXZ", previous) if previous else matrix.to_euler("YXZ")

    def place(self, animator):
        """Pose the bones as they are at the frame of the animator."""
        for id, bone in self.bones.items():
            position, angles, scale = animator.motion(bone, animator.frame)
            pose = self.ob.pose.bones[self.names[id]]
            pose.location = swap(position) - swap(self.rests[id][0])
            simple = self.is_simple(bone, animator)
            pose.rotation_euler = self.get_euler(bone, angles, simple)
            pose.scale = swap(scale)

    def animate(self, animator):
        for id, bone in self.bones.items():
            position, angles = self.rests[id]
            path = self.get_path(id, "location")
            for index, channel in enumerate((0, 2, 1)):
                animator.animate_channel(
                    self.ob, path, index, bone, channel, 1.0, -position[channel]
                )
            path = self.get_path(id, "scale")
            for index, channel in enumerate((0, 2, 1)):
                animator.animate_channel(self.ob, path, index, bone, 6 + channel)

            path = self.get_path(id, "rotation_euler")
            if self.is_simple(bone, animator):
                for index, axis in enumerate((1, 2, 0)):
                    animator.animate_channel(
                        self.ob, path, index, bone, 3 + axis, -1.0, angles[axis]
                    )
            elif any(animator.is_channel_animated(bone, x) for x in (3, 4, 5)):
                self.animate_rotation(animator, bone, path)

    def animate_rotation(self, animator, bone, path):
        """Add a key for each frame, the curves can't be the same as in LightWave."""
        samples = []
        euler = None
        for frame in animator.get_channel_frames(bone, (3, 4, 5)):
            angles = animator.motion(bone, frame)[1]
            euler = self.get_euler(bone, angles, False, euler)
            samples.append((frame, tuple(euler)))
        for index in range(3):
            values = [(frame, x[index]) for frame, x in samples]
            add_samples(self.ob, path, index, values)

    def set_parent(self, ob, id):
        """Parent an object to a bone."""
        ob.parent = self.ob
        ob.parent_type = "BONE"
        ob.parent_bone = self.names[id]
        # Blender uses the end of the bone.
        inverse = Matrix.Translation((0, -self.lengths[id], 0))
        ob.matrix_parent_inverse = inverse @ Matrix.Translation(
            -swap(self.bones[id].pivot)
        )

    def bind(self, ob):
        """Let the bones move the points of an object."""
        mesh = ob.data
        bones = [x for x in self.bones.values() if 0 != x.integer("BoneActive")]
        if "MESH" != ob.type or not bones or not len(mesh.vertices):
            return
        if mesh.users > 1:
            mesh = ob.data = mesh.copy()
        maps = get_maps(ob, {x.text("BoneWeightMapName") for x in bones})
        weights = self.get_weights(mesh, bones, maps)
        rest = 1 - weights.sum(axis=1)
        if rest.max() > 1e-3:
            self.add_anchor()
            set_group(ob, ANCHOR, np.clip(rest, 0, None))
        for bone, column in zip(bones, weights.T, strict=True):
            name = self.names[bone.id]
            old = maps.get(name)
            if old is None or np.abs(old - column).max() > 1e-4:
                set_group(ob, name, column)
        modifier = ob.modifiers.new("Bones", "ARMATURE")
        modifier.object = self.ob
        # The bones move the points before the mesh is subdivided.
        ob.modifiers.move(len(ob.modifiers) - 1, 0)

    def add_anchor(self):
        if ANCHOR in self.ob.data.bones:
            return
        view_layer = bpy.context.view_layer
        before = view_layer.objects.active
        view_layer.objects.active = self.ob
        bpy.ops.object.mode_set(mode="EDIT")
        self.ob.data.edit_bones.new(ANCHOR).tail = (0, 1, 0)
        bpy.ops.object.mode_set(mode="OBJECT")
        view_layer.objects.active = before
        self.ob.select_set(False)
        self.ob.data.bones[ANCHOR].hide = True

    def get_weights(self, mesh, bones, maps):
        """Return how much each bone moves each point, as [point, bone].

        A bone has a weight map, or it gets weaker with the distance to it. How that
        works was measured by https://github.com/astrofra/legacy-lightwave-projects.
        """
        points = np.empty(3 * len(mesh.vertices), dtype=np.float32)
        mesh.vertices.foreach_get("co", points)
        points = points.reshape(-1, 3).astype(float)
        power = self.item.number("BoneFalloffType") or 0.0
        fields = np.zeros((len(points), len(bones)))
        fixed = np.zeros(len(bones), dtype=bool)
        for i, bone in enumerate(bones):
            weights = maps.get(bone.text("BoneWeightMapName"))
            if weights is not None and bone.integer("BoneWeightMapOnly"):
                fields[:, i] = weights
                fixed[i] = 0 == bone.integer("BoneNormalization")
                continue
            length = self.lengths[bone.id]
            matrix = self.matrices[bone.id]
            start, along = np.array(matrix.translation), np.array(matrix.col[1][:3])
            place = np.clip((points - start) @ along, 0, length)
            away = points - start - place[:, None] * along
            distance = np.sqrt((away**2).sum(axis=1))
            strength = bone.number("BoneStrength")
            strength = 1.0 if strength is None else strength
            if bone.integer("ScaleBoneStrength"):
                strength *= length
            fields[:, i] = strength / (distance**power + 1e-24)
            if weights is not None:
                fields[:, i] *= weights

        # The others share what is there. The fixed ones are used as they are.
        shared = fields[:, ~fixed]
        if self.item.integer("FasterBones") and shared.shape[1] > 4:
            fifth = np.sort(shared, axis=1)[:, -5]
            shared = np.clip(shared - fifth[:, None], 0, None)
        shared[shared < np.finfo(np.float32).eps] = 0
        total = shared.sum(axis=1)
        total[total == 0] = 1
        fields[:, ~fixed] = shared / total[:, None]
        return fields


def get_maps(ob, names):
    """Return the weight maps with these names, and the ones of the bones."""
    groups = {x.index: x.name for x in ob.vertex_groups}
    maps = {name: np.zeros(len(ob.data.vertices)) for name in groups.values()}
    if not names - {None}:
        return maps
    for vertex in ob.data.vertices:
        for x in vertex.groups:
            maps[groups[x.group]][vertex.index] = x.weight
    return maps


def set_group(ob, name, weights):
    """Add a vertex group. A weight map that has the name gets another one."""
    old = ob.vertex_groups.get(name)
    if old:
        old.name = f"{name} Map"
    group = ob.vertex_groups.new(name=name)
    used = np.flatnonzero(weights > 1e-5)
    values, places = np.unique(np.round(weights[used], 5), return_inverse=True)
    order = np.argsort(places, kind="stable")
    ends = np.cumsum(np.bincount(places, minlength=len(values)))
    start = 0
    for value, end in zip(values.tolist(), ends.tolist(), strict=True):
        group.add(used[order[start:end]].tolist(), value, "REPLACE")
        start = end


def build_rigs(lws, built, collection):
    """Return {ID of the object: _rig} for the objects that have bones."""
    owners: dict[int, list] = {}
    for bone in lws.bones:
        if bone.owner in built:
            owners.setdefault(bone.owner, []).append(bone)
    return {
        id: _rig(built[id][0], built[id][1], bones, lws, collection)
        for id, bones in owners.items()
    }
