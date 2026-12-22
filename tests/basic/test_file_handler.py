"""Check that Blender offers the importer for a file that is dropped into it."""

import bpy


def test_file_handler():
    handler = bpy.types.FileHandler.bl_rna_get_subclass_py("IO_FH_lwo")
    assert handler is not None
    assert handler.bl_import_operator == "import_scene.lwo"
    assert handler.bl_file_extensions.split(";") == [".lwo", ".lwo2"]

    # Blender passes the path of the file in this property.
    operator = bpy.ops.import_scene.lwo.get_rna_type()
    assert operator.properties["filepath"].subtype == "FILE_PATH"
