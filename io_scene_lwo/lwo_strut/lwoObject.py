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

import logging
import os
import re
from glob import escape, glob
from pprint import pprint

from .LWO2 import LWO2
from .lwo2Writer import LWO2Writer
from .lwoBase import LWOBase
from .lwoDetect import LWODetect
from .lwoExceptions import lwoNoImageFoundException, lwoUnsupportedFileException
from .lwoLogger import LWOLogger


class chd:
    def __init__(self):
        self.load_hidden = True
        self.skel_to_arm = False
        self.search_paths = []
        self.recursive = True
        self.images = {}
        self.cancel_search = False


class lwoObject:

    def __init__(self, filename, loglevel=logging.INFO):
        self.name, self.ext = os.path.splitext(os.path.basename(filename))
        self.filename = os.path.abspath(filename)
        self.dirpath = os.path.dirname(self.filename)

        self.allow_images_missing = False
        self.absfilepath = True
        self.cwd = os.getcwd()
        self.loglevel = loglevel
        self.resolved_images = False
        self.texture_num = 0

        self.l = LWOLogger("WRAP", self.loglevel)
        self.ch = chd()
        # Without a file being read this is an empty object, to add things to.
        self.lwo: LWOBase = LWO2(self.filename, self.loglevel)
        self.lwo.ch = self.ch

    @property
    def layers(self):
        return self.lwo.layers

    @property
    def surfs(self):
        return self.lwo.surfs

    @property
    def materials(self):
        return self.lwo.materials

    @property
    def tags(self):
        return self.lwo.tags

    @property
    def clips(self):
        return self.lwo.clips

    @property
    def images(self):
        return self.lwo.images

    @property
    def clip_info(self):
        return self.lwo.clip_info

    @property
    def envelopes(self):
        return self.lwo.envelopes

    @property
    def object_tags(self):
        return self.lwo.object_tags

    @property
    def description(self):
        return self.lwo.description

    @property
    def comment(self):
        return self.lwo.comment

    @property
    def raw(self):
        return self.lwo.raw

    def __eq__(self, x):
        __slots__ = (
            "layers",
            "surfs",
            "tags",
            "clips",
            "images",
        )
        for k in __slots__:
            a = getattr(self, k)
            b = getattr(x, k)
            if not a == b:
                #                 print(f"{k} mismatch:")
                #                 print(f"\t{a} != {b}")
                return False
        return True

    def read(self, ch=None):
        if ch is not None:
            self.ch = ch

        self.lwo = LWODetect(self.filename, self.loglevel)
        self.lwo.ch = self.ch
        self.lwo.read_lwo()

    def write(self, filename=None):
        """
        Write an LWO2 file.

        This works for a new object, and for one that was read from LWO2. For
        a new one the filename can be left out, it's the one of the object.
        """
        if filename is None:
            if self.lwo.file_type:
                raise ValueError("Writing over the file that was read needs its name")
            filename = self.filename
        if self.lwo.file_type not in (b"LWO2", b""):
            raise lwoUnsupportedFileException(
                f"Only LWO2 can be written, this is {self.lwo.file_type.decode()}"
            )
        # Nothing is written if this raises an error.
        data = LWO2Writer(self.lwo).write()
        with open(filename, "wb") as f:
            f.write(data)

    @property
    def elements(self):
        return {
            "layers": [x.dict for x in self.layers],
            "surfs": {name: surf.dict for name, surf in self.surfs.items()},
            "tags": self.tags,
            "clips": self.clips,
            "images": self.images,
        }

    def pprint(self):
        pprint(self.elements, sort_dicts=False)

    @property
    def search_paths(self):
        paths = [self.dirpath]
        for s in self.ch.search_paths:
            if not re.search("^/", s) and not re.search("^.:", s):
                x = os.path.join(self.dirpath, s)
                y = os.path.abspath(x)
                paths.append(y)
            else:
                paths.append(s)
        return paths

    def find_stored_path(self, clip):
        """Return the image at the path that is in the file, or None."""
        for search_path in self.search_paths:
            # This is the path itself if it's absolute.
            path = os.path.join(search_path, clip)
            if os.path.isfile(path):
                return path
        return None

    def image_path(self, path):
        """Return the path in the form that absfilepath asks for."""
        if not self.absfilepath:
            try:
                return os.path.relpath(path)
            except ValueError:
                pass  # Windows has no relative path to another drive.
        return os.path.abspath(path)

    def resolve_clips(self):
        self.l.info("Resolving Images:")
        self.l.debug(f"Recursive: {self.ch.recursive}")
        files = []
        for search_path in self.search_paths:
            # The name of a folder can have characters that glob uses, like "[".
            folder = escape(search_path)
            if self.ch.recursive:
                files.extend(glob(f"{folder}/**/*.*", recursive=self.ch.recursive))
            else:
                files.extend(glob(f"{folder}/*.*"))

        for c_id in self.clips:
            # LW is windows tools, so windows path need to be replaced
            # under linux, and treated the sameunder windows
            clip = self.clips[c_id].replace("\\", os.sep)
            imagefile = os.path.basename(clip).lower()
            found = self.find_stored_path(clip)
            if found is None:
                for f in files:
                    if imagefile == os.path.basename(f).lower():
                        found = f

            ifile = None
            if found is not None:
                ifile = self.image_path(found)
                if ifile not in self.images:
                    self.images.append(ifile)

            self.ch.images[c_id] = ifile
            self.l.debug(f"    I: {self.clips[c_id]}")
            self.l.debug(f"    O: {ifile}")

        for c_id in self.clips:
            if None is self.ch.images[c_id] and not self.ch.cancel_search:
                raise lwoNoImageFoundException(
                    f'Can\'t find filepath for image: "{self.clips[c_id]}"'
                )
        self.resolved_images = True

    def validate_lwo(self):
        if not self.resolved_images:
            self.resolve_clips()
        self.l.info(f"Validating LWO: {self.filename}")

        for surf_key in self.surfs:
            surf_data = self.surfs[surf_key]
            for textures_type in surf_data.textures:
                for texture in surf_data.textures[textures_type]:
                    ci = texture.clipid
                    if ci not in self.clips:
                        self.l.debug(f"WARNING in material {surf_data.name}")
                        self.l.debug(f"    ci={ci}, not present in self.clips:")
                        self.ch.images[ci] = None

                    texture.image = self.ch.images[ci]
                    self.texture_num += 1

        self.l.info(f"    {len(self.layers):<6} layers")
        self.l.info(f"    {len(self.images):<6} images")
        self.l.info(f"    {len(self.surfs):<6} surfs")
        self.l.info(f"    {self.texture_num:<6} textures")
        self.l.info(f"    {self.lwo.pnt_count:<6} points")
