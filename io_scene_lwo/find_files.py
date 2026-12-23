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
Find the files that a scene or an object uses.

LightWave stores paths that start at its content folder, or the whole path on the
computer that the file was saved on. The file doesn't say what the content folder
was, and the files have often been moved since.
"""

import os
import re

# How many folders above the one of the scene can be the content folder
LEVELS = 4


def split_path(path):
    """Return the parts of a path from any system, without the drive."""
    return [x for x in re.split(r"[/\\\\:]", path) if x not in ("", ".")]


def add_slash(path):
    """Return the path with a slash after the drive, LightWave leaves that out."""
    return re.sub(r"^([A-Za-z]:)(?![/\\])", r"\1/", path)


def guess_folder(folder):
    """Return the folder of the project that a file in this folder is part of."""
    home = os.path.expanduser("~")
    path = folder
    for _ in range(LEVELS):
        path, name = os.path.split(path)
        # Never search everything that somebody has.
        if not name or path == home:
            break
        # The names are like "Scenes", "5.6Scenes" or "Objects".
        if re.search(r"(scene|object)s?$", name, re.IGNORECASE):
            folder = path
    # Never search a whole disk.
    return folder if os.path.dirname(folder) != folder else None


class FileFinder:
    def __init__(self, filename, content=""):
        folder = os.path.dirname(os.path.abspath(filename))
        self.content = os.path.abspath(content) if content else guess_folder(folder)
        self.folders = [self.content] if self.content else []
        for _ in range(LEVELS + 1):
            if folder not in self.folders:
                self.folders.append(folder)
            folder = os.path.dirname(folder)
        self.names = {}  # {folder: {name in lower case: name}}
        self.files = None  # {name in lower case: [path]}
        self.found = {}

    def get_name(self, folder, name):
        """Return the name as it is in the folder, LightWave ignores the case."""
        if folder not in self.names:
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                names = []
            self.names[folder] = {x.lower(): x for x in names}
        return self.names[folder].get(name.lower())

    def join(self, folder, parts):
        """Return the file with this path in a folder, or None."""
        for part in parts:
            name = part if ".." == part else self.get_name(folder, part)
            if name is None:
                return None
            folder = os.path.join(folder, name)
        return os.path.normpath(folder) if os.path.isfile(folder) else None

    def search(self, parts):
        """Return the file with this name in the content folder, or None.

        If there are more, it's the one that has most of the path in common.
        """
        if self.files is None:
            self.files = {}
            for folder, folders, names in os.walk(self.content or ""):
                folders.sort()
                for name in sorted(names):
                    path = os.path.join(folder, name)
                    self.files.setdefault(name.lower(), []).append(path)

        wanted = [x.lower() for x in reversed(parts)]

        def count_common(path):
            count = 0
            for a, b in zip(wanted, reversed(split_path(path.lower())), strict=False):
                if a != b:
                    break
                count += 1
            return count

        return max(self.files.get(wanted[0], []), key=count_common, default=None)

    def find(self, path):
        """Return where the file with this path is now, or None."""
        if path not in self.found:
            self.found[path] = self.find_new(path)
        return self.found[path]

    def find_new(self, path):
        parts = split_path(path)
        if not parts:
            return None
        whole = add_slash(path)
        if os.path.isabs(whole) and os.path.isfile(whole):
            return os.path.normpath(whole)
        for folder in self.folders:
            found = self.join(folder, parts)
            if found:
                return found
        return self.search(parts) or self.find_nearby(parts)

    def find_nearby(self, parts):
        """Return the file with the end of this path in one of the folders, or None.

        The images are often in a folder next to the one of the object, while the
        path starts with folders that only the author had. The name of the file
        isn't enough here, as these folders can have files of other projects.
        """
        for start in range(1, len(parts) - 1):
            for folder in self.folders:
                found = self.join(folder, parts[start:])
                if found:
                    return found
        return None
