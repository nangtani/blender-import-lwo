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
The color spaces of a LightWave scene.

A scene of a newer LightWave can say how its images and its render are converted. The
older ones aren't converted at all, and many newer ones are set to do the same. Blender
would show those too bright, and with other colors.
"""

import re

import bpy

from .gen_material import load_image

LINEAR = "linear"
# Blender's names for these settings, its default changes the colors of a render.
VIEWS = {LINEAR: "Raw", "srgb": "Standard"}


def get_color_space(lws, keyword):
    """Return the name of a color space in lower case, it is linear if it isn't set."""
    for settings in (lws, *lws.items):
        text = settings.text(keyword)
        # It is in quotes, and the name of a file with colors can be after it.
        match = re.match(r'\s*(?:"([^"]*)"|(\S+))', text or "")
        if match:
            return (match[1] or match[2] or LINEAR).lower()
    return LINEAR


def find_images(tree, seen):
    """Return the nodes with an image in a node tree, and in its groups."""
    if tree is None or tree in seen:
        return []
    seen.add(tree)
    nodes = []
    for node in tree.nodes:
        if node.type in ("TEX_IMAGE", "TEX_ENVIRONMENT") and node.image:
            nodes.append(node)
        elif node.type == "GROUP":
            nodes += find_images(node.node_tree, seen)
    return nodes


def use_linear_images(trees):
    """Use the colors of the images with 8 bits as they are in the file.

    An image can be used by other scenes too, so those get their own copy.
    """
    seen: set = set()
    changed = {}
    for tree in trees:
        for node in find_images(tree, seen):
            image = node.image
            if image.colorspace_settings.is_data or image.is_float:
                continue
            if image not in changed:
                changed[image] = load_image(bpy.path.abspath(image.filepath), False)
            node.image = changed[image]
    for old, new in changed.items():
        if not old.users:
            name = old.name
            bpy.data.images.remove(old)
            new.name = name


def set_colors(scene, lws, materials):
    """Use the color spaces of a scene for its new materials, its world and the view."""
    if get_color_space(lws, "ColorSpace8BitFiles") == LINEAR:
        trees = [x.node_tree for x in (*materials, scene.world) if x]
        use_linear_images(trees)
    view = VIEWS.get(get_color_space(lws, "ColorSpaceOutput"))
    if view:
        try:
            scene.view_settings.view_transform = view
            scene.view_settings.look = "None"
        except TypeError:
            print(f"WARNING: Blender has no view transform called {view}")
