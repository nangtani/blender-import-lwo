"""Check the import of more than one LWO file at once."""

import os
import shutil

import bpy
import pytest
from blend_helper import delete_everything

BOX = "tests/basic/src/LWO2/box/"
IMAGE = "tests/assimp/src/LWO/LWO2/MappingModes/earth_planar_x.lwo"


@pytest.fixture
def folder(tmp_path):
    delete_everything()
    for name in ("box0.lwo", "box1.lwo"):
        shutil.copy(BOX + name, tmp_path)
    yield tmp_path
    delete_everything()


def load(folder, *names):
    return bpy.ops.import_scene.lwo(
        filepath=str(folder / names[0]),
        directory=str(folder) + os.sep,
        files=[{"name": name} for name in names],
    )


def get_names():
    return {ob.name for ob in bpy.data.objects if ob.type == "MESH"}


def test_all_are_imported(folder):
    assert load(folder, "box0.lwo", "box1.lwo") == {"FINISHED"}
    names = get_names()
    delete_everything()
    for name in ("box0.lwo", "box1.lwo"):
        bpy.ops.import_scene.lwo(filepath=str(folder / name))
    assert names == get_names()
    assert len(names) == 2


def test_directory_is_optional(folder):
    files = [{"name": "box0.lwo"}, {"name": "box1.lwo"}]
    bpy.ops.import_scene.lwo(filepath=str(folder / "box0.lwo"), files=files)
    assert len(get_names()) == 2


def test_damaged_file_does_not_stop_the_others(folder, capfd):
    (folder / "bad.lwo").write_bytes(b"This is not an object")
    assert load(folder, "bad.lwo", "box0.lwo", "box1.lwo") == {"FINISHED"}
    assert len(get_names()) == 2
    assert "Files not imported: bad.lwo" in capfd.readouterr().out


def test_only_damaged_files(folder):
    for name in ("a.lwo", "b.lwo"):
        (folder / name).write_bytes(b"This is not an object")
    with pytest.raises(RuntimeError, match="Files not imported: a.lwo, b.lwo"):
        load(folder, "a.lwo", "b.lwo")


def test_missing_images_are_in_one_warning(folder, capfd):
    for name in ("a.lwo", "b.lwo"):
        shutil.copy(IMAGE, folder / name)
    assert load(folder, "a.lwo", "b.lwo") == {"FINISHED"}
    assert capfd.readouterr().out.count("Images not found") == 1
