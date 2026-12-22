"""Check that a file can be imported if its images aren't found."""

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


def test_find_missing_image(infile, tmp_path, capfd):
    assert bpy.ops.import_scene.lwo(filepath=str(infile)) == {"FINISHED"}
    assert "Images not found: cc0.png." in capfd.readouterr().out
    assert len(bpy.data.meshes) == 1

    node = image_node()
    (link,) = node.outputs["Color"].links
    assert link.to_socket.name == "Base Color"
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
