"""Check the color spaces of scenes."""

import os

import bpy
import pytest

BOX = os.path.abspath("tests/assimp/src/LWO/LWO2/boxuv.lwo")
ITEM = f"LoadObjectLayer 1 {BOX}"


def get_view():
    # The settings are other ones after a new file, so don't keep them.
    return bpy.context.scene.view_settings.view_transform


def get_images():
    trees = [x.node_tree for x in bpy.data.materials if x.node_tree]
    nodes = [node for tree in trees for node in tree.nodes]
    return [x.image for x in nodes if x.type == "TEX_IMAGE"]


def spaces(images, output):
    lines = f'ColorSpace8BitFiles "{images}" "none"\nColorSpaceOutput "{output}" "none"'
    return lines.splitlines()


@pytest.mark.parametrize(
    "lines, is_data, name",
    [
        ([], True, "Raw"),  # From before there were color spaces
        (spaces("Linear", "Linear"), True, "Raw"),
        (spaces("sRGB", "sRGB"), False, "Standard"),
        (spaces("Linear", "sRGB"), True, "Standard"),
    ],
)
def test_color_spaces(load, lines, is_data, name):
    load(*lines, ITEM)
    images = get_images()
    assert images
    assert {x.colorspace_settings.is_data for x in images} == {is_data}
    assert get_view() == name
    # Nothing is left of an image that was replaced.
    assert {x for x in bpy.data.images if x.type == "IMAGE"} == set(images)


def test_unknown_color_space(load):
    before = get_view()
    load(*spaces("Rec709", "Cineon"), ITEM)
    assert not any(x.colorspace_settings.is_data for x in get_images())
    assert get_view() == before


def test_without_scene_settings(load):
    before = get_view()
    load(ITEM, SCENE_SETTINGS=False)
    assert not any(x.colorspace_settings.is_data for x in get_images())
    assert get_view() == before


def test_other_materials_do_not_change(load):
    bpy.ops.import_scene.lwo(filepath=BOX)
    before = {x: x.colorspace_settings.is_data for x in get_images()}
    load(ITEM)
    assert set(before.values()) == {False}
    assert all(not x.colorspace_settings.is_data for x in before)
    assert any(x.colorspace_settings.is_data for x in get_images())
