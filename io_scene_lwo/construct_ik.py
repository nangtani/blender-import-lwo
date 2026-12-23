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
Work out the inverse kinematics (IK) of a LightWave scene.

An item can have a goal, and the items above it are turned so that it gets there.
Blender only has this for bones, and turns those in another way. So the angles are
worked out here for every frame, and are used in the place of the keys.

This isn't the method that LightWave uses, that isn't published. If there is more
than one way to reach a goal the result can be different.
"""

import math

import numpy as np
from mathutils import Euler, Matrix, Vector

# The value of HController and so on, if IK turns an axis
CONTROLLED = 3
STEPS = 40


def swap(values):
    """Turn a position from LightWave's axes into Blender's."""
    x, y, z = values
    return Vector((x, z, y))


def rotation(angles):
    """Turn heading, pitch and bank into a matrix."""
    heading, pitch, bank = angles
    return Euler((-pitch, -bank, -heading), "YXZ").to_matrix().to_4x4()


def get_parent(item):
    if item.parent is None and "bone" == item.kind:
        return item.owner
    return item.parent


def is_static(envelope):
    return len({x[1] for x in envelope.keys}) < 2 and not envelope.plugins


class _group:
    """Goals that have to be reached together, as they turn the same items."""

    def __init__(self):
        self.goals = []  # The items that have a goal
        self.axes = []  # (ID, axis), heading is 0
        self.above = set()  # Everything that the goals and the items depend on
        self.moved = set()  # The items that turn when an axis does


class _solver:
    """The values of the channels that IK sets, those are in solved.

    solved is {(ID, channel): {frame: value}}.
    """

    def __init__(self, lws):
        self.lws = lws
        self.items = {x.id: x for x in lws.items}
        self.solved: dict[tuple, dict] = {}
        self.angles: dict[int, list] = {}  # The ones of this frame, by ID
        self.worlds: dict[int, Matrix] = {}
        self.fixed: dict[int, tuple] = {}
        self.time = 0.0
        self.groups = self.sort(self.get_groups())

    def get_chain(self, item):
        """Return everything above an item."""
        chain = []
        item = self.items.get(get_parent(item))
        seen = set()
        while item and item.id not in seen:
            seen.add(item.id)
            chain.append(item)
            item = self.items.get(get_parent(item))
        return chain

    def get_axes(self, item):
        """Return the axes that are turned to get this item to its goal."""
        axes = []
        for x in self.get_chain(item):
            if x.integer("IKAnchor"):
                break
            for axis, name in enumerate("HPB"):
                limits = x.numbers(f"{name}Limits")
                if limits and 2 == len(limits) and limits[0] >= limits[1]:
                    continue
                if CONTROLLED == x.integer(f"{name}Controller"):
                    axes.append((x.id, axis))
        return axes

    def get_groups(self):
        groups: list[_group] = []
        for item in self.lws.items:
            goal = self.items.get(item.goal)
            if goal is None or not item.integer("FullTimeIK"):
                continue
            axes = self.get_axes(item)
            if not axes and not item.integer("MatchGoalOrientation"):
                continue
            new = _group()
            new.goals = [item]
            new.axes = axes
            for group in [x for x in groups if set(x.axes) & set(axes)]:
                groups.remove(group)
                new.goals = group.goals + new.goals
                new.axes = group.axes + [x for x in new.axes if x not in group.axes]
            groups.append(new)

        for group in groups:
            turned = {i for i, _ in group.axes}
            for item in group.goals:
                goal = self.items[item.goal]
                for x in (item, goal):
                    chain = [x, *self.get_chain(x)]
                    group.above.update(y.id for y in chain)
                    last = max(
                        (i for i, y in enumerate(chain) if y.id in turned), default=-1
                    )
                    group.moved.update(y.id for y in chain[: last + 1])
        return groups

    def sort(self, groups):
        """Put the groups that others depend on first."""
        done = []
        while groups:
            for group in groups:
                others = {
                    i
                    for other in groups
                    if other is not group
                    for i in [*(x.id for x in other.goals), *(i for i, _ in other.axes)]
                }
                if not others & (group.above - {x.id for x in group.goals}):
                    break
            else:
                group = groups[0]  # They depend on each other
            groups.remove(group)
            done.append(group)
        return done

    def is_moving(self):
        """Return whether anything that the goals depend on is animated."""
        ids = set().union(*(x.above for x in self.groups))
        return any(
            not is_static(envelope)
            for i in ids
            for envelope in self.items[i].channels.values()
        )

    def get_motion(self, item):
        if item.id in self.fixed:
            return self.fixed[item.id]
        motion = self.lws.motion(item, self.time)
        if all(is_static(x) for x in item.channels.values()):
            self.fixed[item.id] = motion
        return motion

    def get_angles(self, item):
        return self.angles.get(item.id) or self.get_motion(item)[1]

    def get_base(self, item):
        """Return where an item is in the scene, before its own rotation."""
        parent = self.items.get(get_parent(item))
        base = self.get_world(parent) if parent else Matrix.Identity(4)
        position = Matrix.Translation(swap(self.get_motion(item)[0]))
        return base @ position @ rotation(item.pivot_rotation)

    def get_world(self, item):
        """Return the matrix that places the points of an item in the scene."""
        world = self.worlds.get(item.id)
        if world is None:
            scale = Matrix.Diagonal((*swap(self.get_motion(item)[2]), 1.0))
            world = self.get_base(item) @ rotation(self.get_angles(item)) @ scale
            world = world @ Matrix.Translation(-swap(item.pivot))
            self.worlds[item.id] = world
        return world

    def get_place(self, item):
        """Return where the pivot of an item is in the scene."""
        return self.get_world(item) @ swap(item.pivot)

    def set_angles(self, group, values):
        for (id, axis), value in zip(group.axes, values, strict=True):
            self.angles[id][axis] = value
        for i in group.moved:
            self.worlds.pop(i, None)

    def get_error(self, group, weights):
        errors = [
            self.get_place(self.items[x.goal]) - self.get_place(x) for x in group.goals
        ]
        return np.concatenate(
            [np.array(x) * w for x, w in zip(errors, weights, strict=True)]
        )

    def get_slopes(self, group, weights):
        """Return how far the items move for each of the axes."""
        slopes = np.zeros((3 * len(group.goals), len(group.axes)))
        chains = [{x.id for x in self.get_chain(item)} for item in group.goals]
        places = [self.get_place(x) for x in group.goals]
        for j, (id, axis) in enumerate(group.axes):
            item = self.items[id]
            base = self.get_base(item)
            heading, pitch, _ = self.get_angles(item)
            # The rotation is bank, then pitch, then heading.
            turn = rotation((heading if axis > 0 else 0, pitch if axis > 1 else 0, 0))
            frame = base @ turn
            inverse = frame.inverted_safe()
            around = Vector(((0, 0, -1), (-1, 0, 0), (0, -1, 0))[axis])
            for i, place in enumerate(places):
                if id in chains[i]:
                    move = frame.to_3x3() @ around.cross(inverse @ place)
                    slopes[3 * i : 3 * i + 3, j] = np.array(move) * weights[i]
        return slopes

    def solve(self, group):
        """Turn the axes until the items are at their goals, or as close as possible."""
        for id, _ in group.axes:
            self.angles.setdefault(id, list(self.get_motion(self.items[id])[1]))
        if group.axes:
            self.reach(group)
        for item in group.goals:
            if item.integer("MatchGoalOrientation"):
                self.match(item)
                for i in group.moved:
                    self.worlds.pop(i, None)

    def reach(self, group):
        strengths = [max(x.number("GoalStrength") or 1.0, 1e-3) for x in group.goals]
        weights = [x / max(strengths) for x in strengths]
        low, high, stiff = [], [], []
        for id, axis in group.axes:
            item = self.items[id]
            name = "HPB"[axis]
            limits = item.numbers(f"{name}Limits") or (-math.inf, math.inf)
            low.append(math.radians(limits[0]))
            high.append(math.radians(limits[1]))
            stiff.append(1 + max(item.number(f"{name}JointStiffness") or 0.0, 0.0))
        low, high, stiff = np.array(low), np.array(high), np.array(stiff)

        values = np.array([self.angles[id][axis] for id, axis in group.axes])
        values = np.clip(values, low, high)
        self.set_angles(group, values)
        error = self.get_error(group, weights)
        damping = 1e-4
        for _ in range(STEPS):
            slopes = self.get_slopes(group, weights)
            size = max((slopes**2).sum(axis=0).max(), 1e-12)
            if error @ error < 1e-12 * size:
                break
            pull = slopes.T @ error
            # The ones that are at a limit stay there if they would go past it.
            free = ~((values <= low) & (pull < 0) | (values >= high) & (pull > 0))
            if not free.any():
                break
            square = slopes[:, free].T @ slopes[:, free]
            better = False
            step = np.zeros(len(values))
            while damping < 1e4:
                extra = np.diag(stiff[free] * damping * size)
                step[free] = np.clip(np.linalg.solve(square + extra, pull[free]), -1, 1)
                new = np.clip(values + step, low, high)
                self.set_angles(group, new)
                new_error = self.get_error(group, weights)
                if new_error @ new_error < error @ error:
                    better = True
                    break
                damping *= 8
            if not better:
                self.set_angles(group, values)
                break
            gain = error @ error - new_error @ new_error
            small = np.abs(new - values).max() < 1e-6 or gain < 1e-9 * (error @ error)
            values, error = new, new_error
            damping = max(damping / 8, 1e-7)
            if small:
                break

    def match(self, item):
        """Give an item the rotation of its goal."""
        goal = self.items[item.goal]
        wanted = self.get_world(goal).to_quaternion().to_matrix()
        base = self.get_base(item).to_quaternion().to_matrix()
        heading, pitch, bank = self.get_angles(item)
        before = Euler((-pitch, -bank, -heading), "YXZ")
        x, y, z = (base.transposed() @ wanted).to_euler("YXZ", before)
        self.angles[item.id] = [-z, -x, -y]
        self.worlds.pop(item.id, None)

    def run(self, frames):
        """Work out the angles for these frames, each starts from the one before."""
        for frame in frames:
            self.time = frame / self.lws.fps
            self.worlds.clear()
            for id, values in self.angles.items():
                # The axes that IK doesn't turn have their keys.
                if not self.items[id].integer("MatchGoalOrientation"):
                    motion = self.get_motion(self.items[id])[1]
                    for axis in range(3):
                        if (id, 3 + axis) not in self.solved:
                            values[axis] = motion[axis]
            for group in self.groups:
                self.solve(group)
                turned = list(group.axes)
                for item in group.goals:
                    if item.integer("MatchGoalOrientation"):
                        turned += [(item.id, axis) for axis in range(3)]
                for id, axis in turned:
                    solved = self.solved.setdefault((id, 3 + axis), {})
                    solved[frame] = self.angles[id][axis]
        return self.solved


def solve(lws, frame, use_animation):
    """Return the channels that IK sets, as {(ID, channel): {frame: value}}."""
    solver = _solver(lws)
    if not solver.groups:
        return {}
    frames = [frame]
    if use_animation and solver.is_moving():
        first = lws.first_frame or 0
        last = max(lws.last_frame or 0, first)
        frames = list(range(min(first, frame), max(last, frame) + 1))
    return solver.run(frames)
