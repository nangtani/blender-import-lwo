"""Check that a file can be imported if its images aren't found."""

import importlib
import os
import shutil

import bpy
import pytest
from blend_helper import delete_everything

BOX = "tests/basic/src/{}/box/box1-uv.lwo"


@pytest.fixture(params=["LWO2", "LWO3"])
def infile(request, tmp_path):
    """A file with one image, cc0.png, in a folder without that image."""
    delete_everything()
    yield shutil.copy(BOX.format(request.param), tmp_path)
    delete_everything()


def image_node():
    (node,) = [
        n
        for m in bpy.data.materials
        for n in m.node_tree.nodes
        if n.type == "TEX_IMAGE"
    ]
    return node


def base_color(node):
    (shader,) = [n for n in node.id_data.nodes if n.type == "BSDF_PRINCIPLED"]
    return shader.inputs["Base Color"]


def test_find_missing_image(infile, tmp_path, capfd):
    assert bpy.ops.import_scene.lwo(filepath=str(infile)) == {"FINISHED"}
    assert "Images not found: cc0.png." in capfd.readouterr().out
    assert len(bpy.data.meshes) == 1

    # It would make the surface pink.
    node = image_node()
    assert not node.outputs["Color"].links
    assert not base_color(node).is_linked
    assert not os.path.isfile(bpy.path.abspath(node.image.filepath))

    # The image can be found with what Blender has for this.
    folder = tmp_path / "other" / "images"
    folder.mkdir(parents=True)
    shutil.copy("tests/basic/src/LWO2/box/cc0.png", folder)
    bpy.ops.file.find_missing_files(directory=str(tmp_path / "other"))
    found = bpy.path.abspath(node.image.filepath)
    assert os.path.samefile(found, folder / "cc0.png")
    node.image.reload()
    assert node.image.size[0] > 1


@pytest.mark.parametrize("option", [True, False])
def test_search_other_folders(infile, tmp_path, capfd, option):
    """Look in the Content Folder, or in the project that the object is part of."""
    folder = tmp_path / "Project" / "Objects" / "Ships"
    images = tmp_path / ("Library" if option else "Project") / "Images" / "Maps"
    folder.mkdir(parents=True)
    images.mkdir(parents=True)
    shutil.copy(infile, folder)
    shutil.copy("tests/basic/src/LWO2/box/cc0.png", images / "CC0.png")
    options = {"CONTENT_FOLDER": str(tmp_path / "Library")} if option else {}
    path = str(folder / os.path.basename(infile))
    assert bpy.ops.import_scene.lwo(filepath=path, **options) == {"FINISHED"}
    assert "Images not found" not in capfd.readouterr().out
    node = image_node()
    assert os.path.samefile(bpy.path.abspath(node.image.filepath), images / "CC0.png")
    assert base_color(node).is_linked


def test_find_whole_path(tmp_path):
    """LightWave has no slash after the drive, which is another path on Windows."""
    package = type(bpy.types.Scene.ch).__module__
    find_files = importlib.import_module(f"{package}.find_files")
    assert find_files.add_slash("D:Ships/hull.png") == "D:/Ships/hull.png"
    for path in ("D:/Ships/hull.png", "D:\\Ships\\hull.png", "Ships/hull.png", "/a"):
        assert find_files.add_slash(path) == path

    image = tmp_path / "images" / "hull.png"
    image.parent.mkdir()
    image.touch()
    folder = tmp_path / "a" / "b" / "c" / "d" / "e" / "f"  # Too far to look around
    finder = find_files.FileFinder(str(folder / "ship.lwo"))
    stored = image.as_posix().replace(":/", ":")
    assert finder.find(stored) == str(image)


def test_find_nearby(tmp_path):
    """Find images that are in a folder next to the one of the object."""
    package = type(bpy.types.Scene.ch).__module__
    find_files = importlib.import_module(f"{package}.find_files")
    folders = [tmp_path / "Ship" / name for name in ("Lightwave", "Maps", "Other")]
    for folder in folders:
        folder.mkdir(parents=True)
    (folders[1] / "Hull.png").touch()
    (folders[2] / "wing.png").touch()
    finder = find_files.FileFinder(str(folders[0] / "ship.lwo"))
    stored = "F:Objects/WIP/Ship_v02/{}"
    assert finder.find(stored.format("maps/hull.png")) == str(folders[1] / "Hull.png")
    # The name alone could be that of a file of another project.
    assert finder.find(stored.format("maps/wing.png")) is None
    assert finder.find("wing.png") is None

    # What is in the folder of the object is still found first.
    (folders[0] / "hull.png").touch()
    finder = find_files.FileFinder(str(folders[0] / "ship.lwo"))
    assert finder.find(stored.format("maps/hull.png")) == str(folders[0] / "hull.png")


def test_wrong_content_folder(infile, tmp_path):
    with pytest.raises(RuntimeError, match="Content folder not found"):
        bpy.ops.import_scene.lwo(
            filepath=str(infile), CONTENT_FOLDER=str(tmp_path / "nothing")
        )


def test_never_search_home_folder(tmp_path, monkeypatch):
    package = type(bpy.types.Scene.ch).__module__
    find_files = importlib.import_module(f"{package}.find_files")
    folder = str(tmp_path / "Objects")
    assert find_files.guess_folder(folder) == str(tmp_path)
    monkeypatch.setattr(find_files.os.path, "expanduser", lambda x: str(tmp_path))
    assert find_files.guess_folder(folder) == folder


def test_leave_out_missing_image(infile, capfd):
    ch = bpy.types.Scene.ch
    ch.cancel_search = True
    try:
        assert bpy.ops.import_scene.lwo(filepath=str(infile)) == {"FINISHED"}
        assert ch.cancel_search
    finally:
        ch.cancel_search = False
    assert "Images not found" not in capfd.readouterr().out
    assert len(bpy.data.images) == 0


def test_no_extra_operators():
    # Asked for by the reviewers of extensions.blender.org.
    assert not hasattr(bpy.types, "WM_OT_messagebox")
    assert not hasattr(bpy.types, "WM_OT_lwo_open_browser")
