"""
Import the same models, saved by LightWave as LWO2 and as LWO3.

LWO2 is the reference: Blender has to end up with the same data for both.
"""

import os

import bpy
import pytest
from blend_helper import delete_everything
from lwo_helper import ImportFile

BOX = "tests/basic/src/{}/box/"
HULL = (
    "tests/lwo_interceptor/src/{}/Federation - Interceptor/objects/interceptor_hull.lwo"
)


def mesh_data(mesh):
    layers = [[tuple(d.uv) for d in m.data] for m in mesh.uv_layers]
    layers += [[tuple(c.color) for c in m.data] for m in mesh.vertex_colors]

    # Blender 4.x doesn't always add the triangles of an NGON in the same order,
    # not even for the same file. So sort the polygons, and start each of them
    # at its lowest point.
    corner_data = []
    polygons = []
    for p in mesh.polygons:
        corners = [
            (mesh.loops[i].vertex_index, *(layer[i] for layer in layers))
            for i in p.loop_indices
        ]
        first = corners.index(min(corners))
        corner_data.append(corners[first:] + corners[:first])
        surface = mesh.materials[p.material_index].name
        polygons.append((sorted(p.vertices), surface, p.use_smooth))
    return {
        "points": [tuple(v.co) for v in mesh.vertices],
        "polygons": sorted(polygons),
        "corners": sorted(corner_data),
        "uv maps": [m.name for m in mesh.uv_layers],
        "color maps": [m.name for m in mesh.vertex_colors],
    }


def material_data(material):
    nodes = material.node_tree.nodes
    (shader,) = [n for n in nodes if n.type == "BSDF_PRINCIPLED"]
    images = [n.image.name for n in nodes if n.type == "TEX_IMAGE"]
    color = shader.inputs["Base Color"]
    # With an image the color isn't used, and the diffuse value is in a node.
    value = None if color.is_linked else tuple(color.default_value)
    return value, sorted(images)


def load(infile, **kwargs):
    """Import a file, and return its objects and materials by name."""
    delete_everything()
    # Only the import is of interest here, not the comparison with a blend.
    importfile = ImportFile(infile, delimit="no blend", **kwargs)
    ch = bpy.types.Scene.ch
    try:
        importfile.check_file()
        importfile.import_objects()

        # An object can be named after its layer or after the file, depending on
        # the order of the layers, and the two formats don't use the same order.
        name = os.path.splitext(os.path.basename(infile))[0]
        objects = {}
        for ob in bpy.data.objects:
            if ob.type == "MESH":
                key = "Layer 1" if ob.name == name else ob.name
                objects[key] = (tuple(ob.location), mesh_data(ob.data))
        materials = {m.name: material_data(m) for m in bpy.data.materials}
    finally:
        importfile.clean_up()
        ch.search_paths = []
        ch.cancel_search = False
    return objects, materials


@pytest.mark.parametrize(
    "infile, layers, images",
    [
        (BOX + "box1.lwo", 1, 0),
        (BOX + "box1-uv.lwo", 1, 1),
        (BOX + "box2-uv.lwo", 2, 1),
        (BOX + "box3-uv-layers.lwo", 3, 1),
        (HULL, 1, None),
    ],
)
def test_lwo3_matches_lwo2(infile, layers, images):
    # The images of the hull are not with the LWO3 file.
    kwargs = {"cancel_search": True} if infile == HULL else {}
    objects2, materials2 = load(infile.format("LWO2"), **kwargs)
    objects3, materials3 = load(infile.format("LWO3"), **kwargs)

    assert len(objects3) == layers
    assert objects2.keys() == objects3.keys()
    for name in objects2:
        location2, mesh2 = objects2[name]
        location3, mesh3 = objects3[name]
        assert location2 == location3
        if infile == HULL:
            # It has polygons that use the same points as another one. Blender
            # keeps one of them, and that isn't always the same one.
            del mesh2["corners"], mesh3["corners"]
        for k in mesh2:
            # Don't let pytest diff these, the hull has 160,000 points.
            same = mesh2[k] == mesh3[k]
            assert same, f"{name}: {k}"

    assert materials2.keys() == materials3.keys()
    for name in materials2:
        color2, images2 = materials2[name]
        color3, images3 = materials3[name]
        if color2 and color3:
            assert color2 == pytest.approx(color3)
        if images is not None:
            assert images2 == images3
    if images is not None:
        assert len({i for _, names in materials3.values() for i in names}) == images


def test_lwo3_box0():
    # There is no reference blend for box0, so check what is in the file.
    objects, materials = load(BOX.format("LWO3") + "box0.lwo")
    ((_, mesh),) = objects.values()
    assert len(mesh["points"]) == 8
    assert len(mesh["polygons"]) == 6
    assert list(materials) == ["Default"]
    color, images = materials["Default"]
    assert color[:3] == pytest.approx((200 / 255,) * 3)
    assert images == []
