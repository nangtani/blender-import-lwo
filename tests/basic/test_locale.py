import importlib

import bpy
import pytest
from blend_helper import delete_everything
from bpy.app.translations import pgettext_data


@pytest.fixture(params=["ja_JP", "fr_FR"])
def translated_names(request):
    """Have Blender name new data in another language, as its UI can be set to."""
    if not bpy.app.build_options.international:
        pytest.skip("Blender built without translations")

    delete_everything()
    view = bpy.context.preferences.view
    saved = (view.language, view.use_translate_new_dataname)
    view.language = request.param
    view.use_translate_new_dataname = True
    try:
        if pgettext_data("Principled BSDF") == "Principled BSDF":
            pytest.skip(f"No {request.param} translation of the node name")
        yield
    finally:
        view.language, view.use_translate_new_dataname = saved
        delete_everything()


def test_load_lwo_translated_node_names(translated_names):
    infile = "tests/basic/src/LWO2/box/box1.lwo"
    bpy.ops.import_scene.lwo(filepath=infile)
    # The name of the addon's package depends on how it was installed.
    package = type(bpy.types.Scene.ch).__module__
    lwo = importlib.import_module(f"{package}.lwo_strut.lwoObject").lwoObject(infile)
    lwo.read()

    materials = [s.material for o in bpy.data.objects for s in o.material_slots]
    assert materials
    for material in materials:
        nodes = material.node_tree.nodes
        assert "Principled BSDF" not in nodes
        shaders = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
        assert len(shaders) == 1
        surf = next(s for s in lwo.surfs.values() if s.name == material.name)
        expected = (*surf.colr[:3], surf.diff)
        assert tuple(shaders[0].inputs[0].default_value) == pytest.approx(expected)
