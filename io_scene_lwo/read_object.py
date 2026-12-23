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

from .gen_material import (
    add_alpha_clips,
    add_reflection_clips,
    use_metallic,
    use_nodes,
    use_old_glossiness,
    use_reflection_images,
    use_stored_paths,
    use_texture_alpha,
)
from .lwo_strut.lwoObject import lwoObject


def read_object(filepath, ch, find_image=None):
    """Read an LWO file and find its images.

    Return the object and the names of the images that aren't found. find_image is
    used for those that aren't in the usual places, it returns a path or None.
    """
    # LightWave stores the path that an image had on the computer that the file
    # was saved on, so it's common that some can't be found. The import goes
    # on without them.
    cancel_search = ch.cancel_search
    ch.cancel_search = True
    ch.images = {}
    try:
        lwo = lwoObject(filepath)
        lwo.read(ch)
        add_reflection_clips(lwo)
        add_alpha_clips(lwo)
        lwo.resolve_clips()
        if find_image:
            for clip, path in lwo.clips.items():
                if ch.images.get(clip) is None and path:
                    ch.images[clip] = find_image(path)
        lwo.validate_lwo()
        use_old_glossiness(lwo)
        use_nodes(lwo, ch.images)
        use_metallic(lwo)
        # A script can set cancel_search to leave missing images out.
        others = use_reflection_images(lwo, ch.images)
        others |= use_texture_alpha(lwo, ch.images)
        missing = [] if cancel_search else use_stored_paths(lwo)
        if not cancel_search:
            missing = sorted({*missing, *others})
    finally:
        ch.cancel_search = cancel_search
    return lwo, missing
