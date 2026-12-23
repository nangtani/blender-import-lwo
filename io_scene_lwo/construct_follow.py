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
Items that follow another item, with LightWave's plugin LW_Follower.

A channel that follows is the same as one with an expression that only has a channel of
the leader, so that is what it becomes here. If that isn't possible, because of a delay
or IK, there is a value for each frame.
"""

import math
from collections.abc import Iterable

from .lwo_strut.lwoBase import _obj_envelope
from .lwo_strut.lwsScene import CHANNEL_NAMES, EXPRESSION_LINK

FOLLOWER = "LW_Follower"

# Items can have the same name, so expressions have the ID of a leader after this.
LEADER = "@"

ANGLES = (3, 4, 5)

NAMES = {index: name for name, index in CHANNEL_NAMES.items()}


class _follower:
    """A channel that follows one of another item."""

    def __init__(self, item, channel, leader, source, scale, offset):
        self.item = item
        self.channel = channel
        self.leader = leader
        self.source = source
        # These work on degrees for an angle.
        self.scale = scale
        self.offset = offset
        self.delay = 0.0  # In seconds
        self.after_ik = True

    def convert(self, value):
        """Return the value of the follower for one of the leader."""
        if self.source in ANGLES:
            value = math.degrees(value)
        value = value * self.scale + self.offset
        return math.radians(value) if self.channel in ANGLES else value


def read_follower(lws, item, plugin):
    """Return the followers of a plugin, or None if it can't be used.

    The lines are the ID of the leader, a bit for each channel that follows with the
    channels of the leader, the delays, and the scale and offset of each channel.
    """
    lines = [x.strip('" ').split() for x in plugin.lines]
    try:
        leader = lws.find(int(lines[0][0]))
        channels = [int(x) for x in lines[1][1:11]]
        # TimeSlip 0.0000 Randomize 0.0000 PathSlip 0.0000 1
        delay, path_delay = float(lines[2][1]), float(lines[2][5])
        after_ik = "0" != lines[2][6]
        changes = [(float(x[1]), float(x[3])) for x in lines[3:12]]
    except (IndexError, ValueError):
        return None
    if leader is None or path_delay or len(channels) < 10 or len(changes) < 9:
        return None
    mask, *sources = channels
    found = []
    for channel, source in enumerate(sources):
        if mask >> channel & 1 and source in NAMES:
            change = changes[channel]
            follower = _follower(item, channel, leader, source, *change)
            follower.delay, follower.after_ik = delay, after_ik
            found.append(follower)
    return found


def link(lws, follower):
    """Give a channel an expression with the channel of its leader."""
    name = f"{LEADER}{follower.leader.id:08x}"
    lws.names[name] = follower.leader
    text = f"[{name}.{NAMES[follower.source]}]*{follower.scale}+{follower.offset}"
    key = f"{name}/{follower.item.id:08x}/{follower.channel}"
    lws.expressions[key] = text

    channels = follower.item.channels
    old = channels.get(follower.channel)
    envelope = _obj_envelope()
    envelope.index = follower.channel
    default = 1.0 if follower.channel > 5 else 0.0
    envelope.keys = [(0.0, old.evaluate(0.0) if old else default, "LINE", ())]
    envelope.plugins = [(EXPRESSION_LINK, 0, [key])]
    channels[follower.channel] = envelope


def add_followers(lws):
    """Link the items that follow another one, and return those that can't be.

    The first list has the followers with a delay, or that need the result of IK. The
    second one has the plugins that aren't used.
    """
    followers: dict[tuple, _follower] = {}
    failed = []
    for item in lws.items:
        for plugin in item.plugins:
            if FOLLOWER != plugin.name or not plugin.enabled:
                continue
            found = read_follower(lws, item, plugin)
            if found is None:
                failed.append(plugin)
            # The last plugin is used if there are more for a channel.
            for follower in found or ():
                followers[item.id, follower.channel] = follower
    for follower in followers.values():
        link(lws, follower)
    return list(followers.values()), failed


def solve_followers(followers, animator, use_animation):
    """Work out the values that can't come from a driver, once IK is solved."""
    lws, solved = animator.lws, animator.solved
    ends = [lws.first_frame or 0, lws.last_frame or 0, animator.frame]
    frames: Iterable = range(min(ends), max(ends) + 1)
    if not use_animation:
        frames = [animator.frame]

    waiting = [x for x in followers if (x.item.id, x.channel) not in solved]
    busy = True
    while busy:  # A leader can follow another item
        busy = False
        for follower in list(waiting):
            source = solved.get((follower.leader.id, follower.source))
            if source is None and not follower.delay:
                continue
            values = {}
            for frame in frames:
                before = frame - follower.delay * lws.fps
                if source and follower.after_ik:
                    motion = animator.motion(follower.leader, round(before))
                else:
                    motion = lws.motion(follower.leader, before / lws.fps)
                value = [x for part in motion for x in part][follower.source]
                values[frame] = follower.convert(value)
            solved[follower.item.id, follower.channel] = values
            waiting.remove(follower)
            busy = True
