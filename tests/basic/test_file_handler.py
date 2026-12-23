"""Check that Blender offers the importer for a file that is dropped into it."""

from types import SimpleNamespace

import bpy
import pytest


def test_file_handler():
    handler = bpy.types.FileHandler.bl_rna_get_subclass_py("IO_FH_lwo")
    assert handler is not None
    assert handler.bl_import_operator == "import_scene.lwo"
    assert handler.bl_file_extensions.split(";") == [".lwo", ".lwo2"]

    # Blender passes the path of the file in this property.
    operator = bpy.ops.import_scene.lwo.get_rna_type()
    assert operator.properties["filepath"].subtype == "FILE_PATH"


def drop(monkeypatch, name, **options):
    """Return the title of the window that asks for the options of dropped files.

    Without a window Blender runs execute instead of invoke, so call it from there.
    """
    titles = []

    def ask(operator, title="", **_):
        titles.append(title)
        return {"RUNNING_MODAL"}

    context = SimpleNamespace(window_manager=SimpleNamespace(invoke_props_dialog=ask))

    def execute(self, _):
        self.invoke(context, None)
        return {"FINISHED"}

    operator = bpy.types.Operator.bl_rna_get_subclass_py(f"IMPORT_SCENE_OT_{name}")
    monkeypatch.setattr(operator, "execute", execute)
    getattr(bpy.ops.import_scene, name)(**options)
    return titles


@pytest.mark.parametrize("name", ["lwo", "lws"])
def test_drop_a_file(monkeypatch, name):
    path = f"/folder/file.{name}"
    assert drop(monkeypatch, name, filepath=path) == [path]


def test_drop_more_files(monkeypatch):
    files = [{"name": "a.lwo"}, {"name": "b.lwo"}]
    titles = drop(monkeypatch, "lwo", filepath="/folder/a.lwo", files=files)
    assert titles == ["Import 2 files"]
