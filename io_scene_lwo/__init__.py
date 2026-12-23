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

# Copyright (c) Ken Nign 2010
# ken@virginpi.com
#
# Version 1.3 - Aug 11, 2011
#
# Loads a LightWave .lwo object file, including the vertex maps such as
# UV, Morph, Color and Weight maps.
#
# Will optionally create an Armature from an embedded Skelegon rig.
#
# Point orders are maintained so that .mdds can exchanged with other
# 3D programs.
#
#
# Notes:
# NGons, polygons with more than 4 points, are supported. Blender can't have
# holes in them, so those are cut into more than one polygon.
#
# Blender is limited to only 8 UV Texture and 8 Vertex Color maps,
# thus only the first 8 of each can be imported.
#
# History:
#
# 1.3 Fixed CC Edge Weight loading.
#
# 1.2 Added Absolute Morph and CC Edge Weight support.
#     Made edge creation safer.
# 1.0 First Release

import os

import bpy
from bpy.props import BoolProperty, CollectionProperty, StringProperty
from bpy.types import Operator, OperatorFileListElement
from bpy_extras.io_utils import ExportHelper, ImportHelper, poll_file_object_drop

from .construct_mesh import build_objects
from .construct_scene import build_scene
from .export_object import Exporter
from .export_scene import SceneExporter
from .find_files import FileFinder
from .lwo_strut.lwoExceptions import lwoUnsupportedFileException
from .lwo_strut.lwsScene import lwsScene
from .read_object import read_object

bl_info = {
    "name": "Import LightWave Objects",
    "author": "Dave Keeshan, Ken Nign (Ken9) and Gert De Roost",
    "version": (1, 5, 0),
    "blender": (4, 2, 0),
    "location": "File > Import > LightWave Object (.lwo)",
    "description": "Imports a LWO file including any UV, Morph and Color maps. "
    "Can convert Skelegons to an Armature.",
    "warning": "",
    #     "Scripts/Import-Export/LightWave_Object",
    "category": "Import-Export",
}


class _choices:
    __slots__ = (
        "add_subd_mod",
        "load_hidden",
        "skel_to_arm",
        "use_existing_materials",
        "triangulate_ngons",
        "projections_to_uv",
        "search_paths",
        "cancel_search",
        "images",
        "recursive",
    )

    def __init__(
        self,
        ADD_SUBD_MOD=True,
        LOAD_HIDDEN=False,
        SKEL_TO_ARM=True,
        USE_EXISTING_MATERIALS=False,
        TRIANGULATE_NGONS=False,
        PROJECTIONS_TO_UV=False,
    ):
        self.add_subd_mod = ADD_SUBD_MOD
        self.load_hidden = LOAD_HIDDEN
        self.skel_to_arm = SKEL_TO_ARM
        self.use_existing_materials = USE_EXISTING_MATERIALS
        self.triangulate_ngons = TRIANGULATE_NGONS
        self.projections_to_uv = PROJECTIONS_TO_UV
        self.search_paths = []
        self.cancel_search = False
        self.images = {}
        self.recursive = True


def list_names(names):
    """Return the first names as text, a message has no room for all of them."""
    text = ", ".join(names[:3])
    if len(names) > 3:
        text += f" and {len(names) - 3} more"
    return text


def report_export(operator, problems, count):
    """Tell what couldn't be exported, the console has all of the names."""
    for text, names in problems.found.items():
        print(f"WARNING: not or partly exported: {text} ({', '.join(names)})")
    if problems.found:
        found = "; ".join(
            f"{text} ({list_names(names)})" for text, names in problems.found.items()
        )
        operator.report({"WARNING"}, f"Not or partly exported: {found}")
    else:
        operator.report({"INFO"}, f"Exported {count} objects")


class IMPORT_OT_lwo(Operator, ImportHelper):
    """Import LWO Operator"""

    bl_idname = "import_scene.lwo"
    bl_label = "Import LWO"
    bl_description = "Import LightWave Object files"
    bl_options = {"REGISTER", "UNDO"}
    filter_glob: StringProperty(default="*.lwo;*.lwo2", options={"HIDDEN"})
    # Blender sets these to all of the files that are chosen or dropped.
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})
    files: CollectionProperty(
        type=OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"}
    )

    CONTENT_FOLDER: StringProperty(
        name="Content Folder",
        description="Folder to look for the images in, with all of the folders "
        "inside it. If this is empty, the folders around the object are used",
        subtype="DIR_PATH",
    )
    ADD_SUBD_MOD: BoolProperty(
        name="Apply SubD Modifier",
        description="Apply the Subdivision Surface modifier to layers with Subpatches",
        default=True,
    )
    LOAD_HIDDEN: BoolProperty(
        name="Load Hidden Layers",
        description="Load object layers that have been marked as hidden",
        default=False,
    )
    SKEL_TO_ARM: BoolProperty(
        name="Create Armature",
        description="Create an armature from an embedded Skelegon rig",
        default=True,
    )
    USE_EXISTING_MATERIALS: BoolProperty(
        name="Use Existing Materials",
        description="Use existing materials if a material by that name already exists",
        default=False,
    )
    TRIANGULATE_NGONS: BoolProperty(
        name="Triangulate NGons",
        description="Split polygons with more than 4 points into triangles",
        default=False,
    )
    PROJECTIONS_TO_UV: BoolProperty(
        name="Projections to UV Maps",
        description="Make UV maps for images that are projected on the object. Other "
        "programs need those, for example if you export it",
        default=False,
    )

    def invoke(self, context, event):  # gui: no cover
        # This only asks for the options if the file was dropped into Blender.
        return self.invoke_popup(context, confirm_text="Import LWO")

    def execute(self, context):

        ch = bpy.types.Scene.ch
        ch.add_subd_mod = self.ADD_SUBD_MOD
        ch.load_hidden = self.LOAD_HIDDEN
        ch.skel_to_arm = self.SKEL_TO_ARM
        ch.use_existing_materials = self.USE_EXISTING_MATERIALS
        ch.triangulate_ngons = self.TRIANGULATE_NGONS
        ch.projections_to_uv = self.PROJECTIONS_TO_UV
        ch.images = {}
        folder = bpy.path.abspath(self.CONTENT_FOLDER)
        if folder and not os.path.isdir(folder):
            self.report({"ERROR"}, f"Content folder not found: {folder}")
            return {"CANCELLED"}

        paths = self.get_paths()
        # They are in the same folder, so what is found for one is kept for the rest.
        finder = FileFinder(paths[0], folder)
        errors = {}
        images = set()
        for path in paths:
            try:
                lwo, missing = read_object(path, ch, finder.find)
                build_objects(lwo, ch)
                images.update(missing)
            except lwoUnsupportedFileException as err:
                errors[path] = str(err)
            except Exception as err:
                errors[path] = f"Import failed: {err}"

        failed = [os.path.basename(path) for path in errors]
        if len(errors) == len(paths):
            if len(paths) == 1:
                self.report({"ERROR"}, errors[paths[0]])
            else:
                self.report({"ERROR"}, f"Files not imported: {list_names(failed)}")
            return {"CANCELLED"}

        messages = []
        if errors:
            for path, error in errors.items():
                print(f"WARNING: {path}: {error}")
            messages.append(f"Files not imported: {list_names(failed)}")
        if images:
            messages.append(
                f"Images not found: {list_names(sorted(images))}. Set the Content "
                "Folder to look for them in another folder"
            )
        if messages:
            self.report({"WARNING"}, ". ".join(messages))
        return {"FINISHED"}

    def get_paths(self):
        """Return the paths of the files that are chosen."""
        names = [file.name for file in self.files if file.name]
        if not names:
            return [self.filepath]
        folder = self.directory or os.path.dirname(self.filepath)
        return [os.path.join(folder, name) for name in names]

    def menu_func(self, context):  # gui: no cover
        self.layout.operator(IMPORT_OT_lwo.bl_idname, text="LightWave Object (.lwo)")


class IMPORT_OT_lws(Operator, ImportHelper):
    """Import LWS Operator"""

    bl_idname = "import_scene.lws"
    bl_label = "Import LWS"
    bl_description = "Import a LightWave Scene file, with its animation"
    bl_options = {"REGISTER", "UNDO"}
    filter_glob: StringProperty(default="*.lws", options={"HIDDEN"})
    # ImportHelper.invoke_popup needs this, it fails on a dropped file without it.
    files = ()

    CONTENT_FOLDER: StringProperty(
        name="Content Folder",
        description="Folder to look for the objects and images in, with all of the "
        "folders inside it. If this is empty, the folders around the scene are used",
        subtype="DIR_PATH",
    )
    SCENE_SETTINGS: BoolProperty(
        name="Scene Settings",
        description="Use the resolution, frame rate, frames, camera, background and "
        "ambient light of the file for the Blender scene",
        default=True,
    )
    ANIMATION: BoolProperty(
        name="Animation",
        description="Import the animation. Without it the scene is as it was at the "
        "frame that it was saved on",
        default=True,
    )
    ADD_SUBD_MOD: BoolProperty(
        name="Apply SubD Modifier",
        description="Apply the Subdivision Surface modifier to layers with Subpatches",
        default=True,
    )
    USE_EXISTING_MATERIALS: BoolProperty(
        name="Use Existing Materials",
        description="Use existing materials if a material by that name already exists",
        default=False,
    )
    TRIANGULATE_NGONS: BoolProperty(
        name="Triangulate NGons",
        description="Split polygons with more than 4 points into triangles",
        default=False,
    )
    PROJECTIONS_TO_UV: BoolProperty(
        name="Projections to UV Maps",
        description="Make UV maps for images that are projected on the object. Other "
        "programs need those, for example if you export it",
        default=False,
    )

    def invoke(self, context, event):  # gui: no cover
        return self.invoke_popup(context, confirm_text="Import LWS")

    def execute(self, context):
        # A copy, as the settings for LWO files are kept.
        ch = _choices(
            self.ADD_SUBD_MOD,
            True,
            False,
            self.USE_EXISTING_MATERIALS,
            self.TRIANGULATE_NGONS,
            self.PROJECTIONS_TO_UV,
        )
        folder = bpy.path.abspath(self.CONTENT_FOLDER)
        if folder and not os.path.isdir(folder):
            self.report({"ERROR"}, f"Content folder not found: {folder}")
            return {"CANCELLED"}

        try:
            lws = lwsScene(self.filepath)
            lws.read()
            finder = FileFinder(self.filepath, folder)
            result = build_scene(
                context, lws, ch, finder, self.SCENE_SETTINGS, self.ANIMATION
            )
        except lwoUnsupportedFileException as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        except Exception as err:
            self.report({"ERROR"}, f"Import failed: {err}")
            return {"CANCELLED"}

        messages = []
        if result.objects:
            names = list_names(result.objects)
            messages.append(f"Objects not found: {names}. Set the Content Folder")
        if result.failed:
            messages.append(f"Objects not imported: {list_names(result.failed)}")
        if result.images:
            messages.append(f"Images not found: {list_names(result.images)}")
        if result.plugins and self.ANIMATION:
            messages.append(
                f"{result.plugins} items are moved by plugins, that is left out"
            )
        if result.expressions:
            messages.append(f"{result.expressions} expressions can't be used")
        if result.backdrops:
            names = list_names(result.backdrops)
            messages.append(f"Left out of the background: {names}")
        if messages:
            for kind in ("objects", "failed", "images"):
                for name in getattr(result, kind):
                    print(f"WARNING: {kind}: {name}")
            self.report({"WARNING"}, ". ".join(messages))
        return {"FINISHED"}

    def menu_func(self, context):  # gui: no cover
        self.layout.operator(IMPORT_OT_lws.bl_idname, text="LightWave Scene (.lws)")


class EXPORT_OT_lwo(Operator, ExportHelper):
    """Export LWO Operator"""

    bl_idname = "export_scene.lwo"
    bl_label = "Export LWO"
    bl_description = "Export objects to a LightWave Object file, with a layer for each"
    bl_options = {"REGISTER"}
    filename_ext = ".lwo"
    filter_glob: StringProperty(default="*.lwo", options={"HIDDEN"})

    SELECTED_ONLY: BoolProperty(
        name="Selected Only",
        description="Export the selected objects. Without it all visible objects are "
        "exported",
        default=True,
    )
    APPLY_MODIFIERS: BoolProperty(
        name="Apply Modifiers",
        description="Export the objects as they look with their modifiers",
        default=True,
    )
    SUBPATCHES: BoolProperty(
        name="Subdivide in LightWave",
        description="Export objects with a Subdivision Surface modifier at the end as "
        "Catmull-Clark polygons, instead of applying the modifier",
        default=True,
    )

    def execute(self, context):
        objects = (
            context.selected_objects if self.SELECTED_ONLY else context.visible_objects
        )
        if not objects:
            self.report({"ERROR"}, "No objects are selected")
            return {"CANCELLED"}
        if context.mode != "OBJECT" and bpy.ops.object.mode_set.poll():
            # The changes that are made in Edit mode aren't in the mesh before this.
            bpy.ops.object.mode_set(mode="OBJECT")

        exporter = Exporter(context, self.APPLY_MODIFIERS, self.SUBPATCHES)
        try:
            count = exporter.export(objects, self.filepath)
        except Exception as err:
            self.report({"ERROR"}, f"Export failed: {err}")
            return {"CANCELLED"}
        if not count:
            self.report({"ERROR"}, "None of the objects have polygons")
            return {"CANCELLED"}

        report_export(self, exporter.problems, count)
        return {"FINISHED"}

    def menu_func(self, context):  # gui: no cover
        self.layout.operator(EXPORT_OT_lwo.bl_idname, text="LightWave Object (.lwo)")


class EXPORT_OT_lws(Operator, ExportHelper):
    """Export LWS Operator"""

    bl_idname = "export_scene.lws"
    bl_label = "Export LWS"
    bl_description = (
        "Export a LightWave Scene file. The objects are in a file next to it, with the "
        "same name and _objects.lwo"
    )
    bl_options = {"REGISTER"}
    filename_ext = ".lws"
    filter_glob: StringProperty(default="*.lws", options={"HIDDEN"})

    SELECTED_ONLY: BoolProperty(
        name="Selected Only",
        description="Export the selected objects, lights and cameras. Without it all "
        "that are visible are exported, and the camera of the scene",
        default=False,
    )
    ANIMATION: BoolProperty(
        name="Animation",
        description="Export the animation, from the start to the end frame of the "
        "scene. Without it the scene is as it is at the current frame",
        default=True,
    )
    APPLY_MODIFIERS: BoolProperty(
        name="Apply Modifiers",
        description="Export the objects as they look with their modifiers",
        default=True,
    )
    SUBPATCHES: BoolProperty(
        name="Subdivide in LightWave",
        description="Export objects with a Subdivision Surface modifier at the end as "
        "Catmull-Clark polygons, instead of applying the modifier",
        default=True,
    )

    def execute(self, context):
        if context.mode != "OBJECT" and bpy.ops.object.mode_set.poll():
            # The changes that are made in Edit mode aren't in the mesh before this.
            bpy.ops.object.mode_set(mode="OBJECT")
        if self.SELECTED_ONLY:
            objects = list(context.selected_objects)
        else:
            objects = list(context.visible_objects)
            camera = context.scene.camera
            if camera and camera not in objects:
                objects.append(camera)
            if self.ANIMATION:
                # These can be visible in other frames.
                objects += [
                    ob
                    for ob in context.view_layer.objects
                    if ob.hide_viewport
                    and ob not in objects
                    and ob.animation_data
                    and ob.animation_data.action
                    and not ob.hide_get()
                ]

        exporter = SceneExporter(
            context, self.APPLY_MODIFIERS, self.SUBPATCHES, self.ANIMATION
        )
        try:
            count = exporter.export(objects, self.filepath)
        except Exception as err:
            self.report({"ERROR"}, f"Export failed: {err}")
            return {"CANCELLED"}
        if not count:
            self.report({"ERROR"}, "There is nothing to export")
            return {"CANCELLED"}
        report_export(self, exporter.problems, count)
        return {"FINISHED"}

    def menu_func(self, context):  # gui: no cover
        self.layout.operator(EXPORT_OT_lws.bl_idname, text="LightWave Scene (.lws)")


class IO_FH_lwo(bpy.types.FileHandler):
    """Import a file that is dropped into Blender."""

    bl_idname = "IO_FH_lwo"
    bl_label = "LightWave Object"
    bl_import_operator = IMPORT_OT_lwo.bl_idname
    bl_file_extensions = ".lwo;.lwo2"

    @classmethod
    def poll_drop(cls, context):
        return poll_file_object_drop(context)


class IO_FH_lws(bpy.types.FileHandler):
    """Import a scene that is dropped into Blender."""

    bl_idname = "IO_FH_lws"
    bl_label = "LightWave Scene"
    bl_import_operator = IMPORT_OT_lws.bl_idname
    bl_file_extensions = ".lws"

    @classmethod
    def poll_drop(cls, context):
        return poll_file_object_drop(context)


classes = (
    IMPORT_OT_lwo,
    IMPORT_OT_lws,
    EXPORT_OT_lwo,
    EXPORT_OT_lws,
    IO_FH_lwo,
    IO_FH_lws,
)


def register():

    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.TOPBAR_MT_file_import.append(IMPORT_OT_lwo.menu_func)
    bpy.types.TOPBAR_MT_file_import.append(IMPORT_OT_lws.menu_func)
    bpy.types.TOPBAR_MT_file_export.append(EXPORT_OT_lwo.menu_func)
    bpy.types.TOPBAR_MT_file_export.append(EXPORT_OT_lws.menu_func)

    ch = _choices()
    bpy.types.Scene.ch = ch


def unregister():  # pragma: no cover

    for cls in classes:
        bpy.utils.unregister_class(cls)

    bpy.types.TOPBAR_MT_file_import.remove(IMPORT_OT_lwo.menu_func)
    bpy.types.TOPBAR_MT_file_import.remove(IMPORT_OT_lws.menu_func)
    bpy.types.TOPBAR_MT_file_export.remove(EXPORT_OT_lwo.menu_func)
    bpy.types.TOPBAR_MT_file_export.remove(EXPORT_OT_lws.menu_func)

    del bpy.types.Scene.ch


if __name__ == "__main__":  # pragma: no cover
    register()
