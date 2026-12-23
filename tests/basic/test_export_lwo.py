"""Export objects, and check what is in the file and what importing it gives."""

import math
import os
import shutil

import bmesh
import bpy
import pytest
from blend_helper import delete_everything
from mathutils import Vector

IMAGE = os.path.abspath("tests/basic/src/LWO2/box/cc0.png")


@pytest.fixture
def path(tmp_path):
    delete_everything()
    yield str(tmp_path / "test.lwo")
    delete_everything()


def add_object(name, data):
    ob = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(ob)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    return ob


def add_mesh(name="Box", pnts=None, pols=None):
    """Add a mesh, or a cube with a UV map if there are no points."""
    me = bpy.data.meshes.new(name)
    if pnts is None:
        bm = bmesh.new()
        bm.loops.layers.uv.new("Texture")
        bmesh.ops.create_cube(bm, size=2.0, calc_uvs=True)
        bm.to_mesh(me)
        bm.free()
    else:
        me.from_pydata(pnts, [], pols)
    return add_object(name, me)


def add_material(ob, name="Paint", **values):
    """Add a material, and return its nodes and its shader."""
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    ob.data.materials.append(material)
    tree = material.node_tree
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    for key, value in values.items():
        shader.inputs[key.replace("_", " ")].default_value = value
    return tree, shader


def add_image(tree, path=IMAGE):
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = bpy.data.images.load(path)
    return node


def export(path, **options):
    assert bpy.ops.export_scene.lwo(filepath=path, **options) == {"FINISHED"}


def reload(path, **options):
    """Import the file in an empty scene, and return its meshes by name."""
    delete_everything()
    assert bpy.ops.import_scene.lwo(filepath=path, **options) == {"FINISHED"}
    return {ob.name: ob for ob in bpy.data.objects if ob.type == "MESH"}


def read(path):
    """Return what is in the file, without making anything in Blender."""
    from importlib import import_module

    package = type(bpy.types.Scene.ch).__module__
    lwo_object = import_module(f"{package}.lwo_strut.lwoObject").lwoObject
    x = lwo_object(path)
    x.read()
    return x


def get_centers(ob):
    """Return the center and the normal of each polygon, in the scene."""
    found = []
    # The normal of a mirrored object still points to the outside.
    normals = ob.matrix_world.to_3x3().inverted().transposed()
    for polygon in ob.data.polygons:
        found.extend(ob.matrix_world @ polygon.center)
        found.extend((normals @ polygon.normal).normalized())
    return found


def test_menu():
    assert "LightWave" in bpy.ops.export_scene.lwo.get_rna_type().description
    draws = bpy.types.TOPBAR_MT_file_export._dyn_ui_initialize()
    assert "EXPORT_OT_lwo.menu_func" in [x.__qualname__ for x in draws]


def test_nothing_selected(path):
    ob = add_mesh()
    ob.select_set(False)
    with pytest.raises(RuntimeError, match="No objects are selected"):
        bpy.ops.export_scene.lwo(filepath=path)
    add_object("Empty", None)
    with pytest.raises(RuntimeError, match="None of the objects have polygons"):
        bpy.ops.export_scene.lwo(filepath=path)
    assert not os.path.exists(path)

    export(path, SELECTED_ONLY=False)
    assert [x.name for x in read(path).layers] == ["Box"]


def test_place(path):
    """The rotation and scale go into the points, the location is the pivot."""
    a, b, c = add_mesh("A"), add_mesh("B"), add_mesh("C")
    a.location = 1, 2, 3
    a.rotation_euler = 0.3, 0.2, 0.1
    middle = add_object("Middle", None)
    middle.parent = a
    middle.location = 0, 0, 5
    b.parent = middle
    b.scale = 1, 2, -3  # Mirrored
    c.location = -4, 0, 0
    bpy.context.view_layer.update()
    expected = {ob.name: get_centers(ob) for ob in (a, b, c)}
    places = {ob.name: ob.matrix_world.translation.copy() for ob in (a, b, c)}
    export(path)

    objects = reload(path)
    bpy.context.view_layer.update()
    for name, ob in objects.items():
        assert get_centers(ob) == pytest.approx(expected[name], abs=1e-4)
        assert (ob.matrix_world.translation - places[name]).length < 1e-5
    assert objects["B"].parent == objects["A"]


def test_nested_layers(path):
    """Each layer has its pivot from the origin, not from that of its parent."""
    parent = None
    for i, name in enumerate(("A", "B", "C", "D")):
        ob = add_mesh(name)
        ob.location = i + 1, 0, 2
        ob.parent = parent
        parent = ob
    export(path)
    pivots = {x.name: tuple(x.pivot) for x in read(path).layers}
    assert pivots == {"A": (1, 0, 2), "B": (3, 0, 4), "C": (6, 0, 6), "D": (10, 0, 8)}
    objects = reload(path)
    bpy.context.view_layer.update()
    assert {k: tuple(x.matrix_world.translation) for k, x in objects.items()} == pivots


def test_two_surfaces(path):
    """An edge between two surfaces is only smooth if both of them allow it."""
    ob = add_mesh("Strip", *grid((20, 50)))
    for name in ("Paint", "Other"):
        add_material(ob, name)
    ob.data.polygons[2].material_index = 1
    for polygon in ob.data.polygons:
        polygon.use_smooth = True
    edge = next(e for e in ob.data.edges if set(e.vertices) == {4, 5})
    edge.use_edge_sharp = True
    export(path)
    surfs = read(path).surfs
    assert 20 < math.degrees(surfs["Paint"].angle) < 50
    assert 0 < math.degrees(surfs["Other"].angle) < 50


def test_glowing_color(path, capfd):
    ob = add_mesh()
    light = {"Emission_Strength": 2.0, "Emission_Color": (0.5, 1.0, 0.0, 1.0)}
    add_material(ob, "Dark", Base_Color=(0, 0, 0, 1), **light)
    add_material(ob, "Half", Base_Color=(0.25, 0.5, 0, 1), **light)
    add_material(ob, "Other", Base_Color=(1, 0, 0, 1), **light)
    for i in range(3):
        ob.data.polygons[i].material_index = i
    export(path)
    assert "the color of emission (Other)" in capfd.readouterr().out
    surfs = read(path).surfs
    for name, diffuse in (("Dark", 0.0), ("Half", 0.5)):
        assert surfs[name].colr == pytest.approx((0.5, 1.0, 0.0))
        assert (surfs[name].diff, surfs[name].lumi) == (diffuse, 2.0)


def test_scene_is_unchanged(path):
    ob = add_mesh()
    ob.shape_key_add(name="Basis")
    ob.shape_key_add(name="Open").mute = True
    ob.active_shape_key_index = 1
    ob.modifiers.new("Subdivision", "SUBSURF")
    ob.modifiers.new("Split", "EDGE_SPLIT")
    meshes = len(bpy.data.meshes)
    export(path)
    assert len(bpy.data.meshes) == meshes
    assert all(x.show_viewport for x in ob.modifiers)
    assert ob.active_shape_key.name == "Open" and ob.active_shape_key.mute
    assert not ob.show_only_shape_key


def test_maps(path):
    ob = add_mesh()
    me = ob.data
    second = me.uv_layers.new(name="Second")
    for i, x in enumerate(second.data):
        x.uv = i / 24, 1 - i / 24
    colors = me.color_attributes.new("Colors", "BYTE_COLOR", "CORNER")
    for i, x in enumerate(colors.data):
        x.color_srgb = (i / 24, 0.5, 0.25, 1.0)
    points = me.color_attributes.new("Points", "FLOAT_COLOR", "POINT")
    for i, x in enumerate(points.data):
        x.color_srgb = (0.5, i / 8, 0.25, i / 8)
    group = ob.vertex_groups.new(name="Weight")
    group.add([1, 3], 0.25, "REPLACE")
    ob.shape_key_add(name="Basis")
    ob.shape_key_add(name="Open").data[2].co += Vector((1, 2, 3))

    def describe(ob):
        me = ob.data
        co = [v.co for v in me.vertices]
        maps = {
            uvs.name: {
                (
                    tuple(co[loop.vertex_index]),
                    tuple(co[me.loops[p.loop_start].vertex_index]),
                )
                + tuple(round(x, 4) for x in uvs.data[i].uv)
                for p in me.polygons
                for i in p.loop_indices
                for loop in [me.loops[i]]
            }
            for uvs in me.uv_layers
        }
        weights = {(v.index, g.weight) for v in me.vertices for g in v.groups}
        shape = [tuple(x.co) for x in me.shape_keys.key_blocks["Open"].data]
        return maps, weights, shape

    expected = describe(ob)
    wanted = [tuple(x.color_srgb) for x in colors.data]
    export(path)
    layer = read(path).layers[0]
    assert set(layer.colmaps) == {"Colors", "Points"}
    assert set(layer.colalphas) == {"Points"}
    assert layer.colalphas["Points"]["PointMap"][4] == 0.5

    ob = reload(path)["Box"]
    maps, weights, shape = describe(ob)
    assert (weights, shape) == expected[1:]
    # The corners can start at another point of the polygon
    for name, found in maps.items():
        assert {x[:1] + x[2:] for x in found} == {
            x[:1] + x[2:] for x in expected[0][name]
        }
    found = [tuple(x.color_srgb) for x in ob.data.color_attributes["Colors"].data]
    for a, b in zip(sorted(found), sorted(wanted), strict=True):
        assert a == pytest.approx(b, abs=0.01)


def test_shape_keys_with_modifier(path):
    ob = add_mesh()
    ob.shape_key_add(name="Basis")
    ob.shape_key_add(name="Open").data[0].co.x -= 1
    modifier = ob.modifiers.new("Array", "ARRAY")
    modifier.use_relative_offset = False
    modifier.use_constant_offset = True
    modifier.constant_offset_displace = (5, 0, 0)
    export(path)
    layer = read(path).layers[0]
    assert len(layer.pnts) == 16
    assert [x[0] for x in layer.morphs["Open"]] == [0, 8]
    export(path, APPLY_MODIFIERS=False)
    assert len(read(path).layers[0].pnts) == 8


def test_subdivision(path):
    ob = add_mesh()
    ob.modifiers.new("Subdivision", "SUBSURF").levels = 1
    creases = ob.data.edge_creases_ensure()
    creases.data[0].value = 0.5
    edge = set(ob.data.edges[0].vertices)
    export(path)
    layer = read(path).layers[0]
    assert layer.has_subds and len(layer.pols) == 6
    assert {frozenset(map(int, k.split())) for k in layer.edge_weights} == {
        frozenset(edge)
    }
    ob = next(iter(reload(path).values()))
    assert ob.modifiers[0].type == "SUBSURF"
    values = [x.value for x in ob.data.edge_creases.data]
    assert sorted(values)[-2:] == [0, 0.5]

    delete_everything()
    add_mesh().modifiers.new("Subdivision", "SUBSURF").levels = 1
    export(path, SUBPATCHES=False)
    layer = read(path).layers[0]
    assert not layer.has_subds and len(layer.pols) == 24


def test_other_types(path, capfd):
    curve = bpy.data.curves.new("Text", "FONT")
    curve.body = "LWO"
    add_object("Text", curve)
    add_object("Lamp", bpy.data.lights.new("Lamp", "POINT"))
    export(path)
    assert "objects without polygons (Lamp)" in capfd.readouterr().out
    (layer,) = read(path).layers
    assert layer.name == "Text" and layer.pols


def test_edit_mode(path):
    add_mesh()
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.transform.translate(value=(0, 0, 4))
    export(path)
    assert min(x[2] for x in read(path).layers[0].pnts) == 3


def test_odd_polygons(path):
    """Loose edges are kept, and polygons that are too large are cut."""
    count = 2000
    pnts = [
        (math.cos(2 * math.pi * i / count), math.sin(2 * math.pi * i / count), 0)
        for i in range(count)
    ]
    ob = add_mesh("Circle", pnts, [list(range(count))])
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bm.edges.new([bm.verts.new((0, 0, z)) for z in (1, 2)])
    bm.to_mesh(ob.data)
    bm.free()
    export(path)
    pols = read(path).layers[0].pols
    assert len(pols) == count - 2 + 1
    assert set(pols[-1]) == {count, count + 1}


def grid(angles):
    """Return the points and polygons of a strip, bent by these angles."""
    direction = 0.0
    place = Vector((0, 0, 0))
    pnts = [(0, 0, 0), (0, 1, 0)]
    for angle in (0.0, *angles):
        direction += math.radians(angle)
        place = place + Vector((math.cos(direction), 0, math.sin(direction)))
        pnts += [(place.x, 0, place.z), (place.x, 1, place.z)]
    count = len(angles) + 1
    return pnts, [(2 * i, 2 * i + 2, 2 * i + 3, 2 * i + 1) for i in range(count)]


@pytest.mark.parametrize(
    "smooth, sharp, low, high",
    [
        (False, (), 0, 0),
        (True, (), 180, 180),
        (True, (60,), 30, 60),
        (True, (30, 60), 10, 30),
        (True, (10, 30, 60), 0, 10),
        (True, (10,), 60, 180),  # Can't be done with one angle
    ],
)
def test_smoothing(path, capfd, smooth, sharp, low, high):
    angles = (10, 30, 60)
    ob = add_mesh("Strip", *grid(angles))
    add_material(ob)
    for polygon in ob.data.polygons:
        polygon.use_smooth = smooth
    for i, angle in enumerate(angles):
        a = 2 * i + 2
        edge = next(e for e in ob.data.edges if set(e.vertices) == {a, a + 1})
        edge.use_edge_sharp = angle in sharp
    export(path)
    limit = math.degrees(read(path).surfs["Paint"].angle)
    assert low - 1e-3 <= limit <= high + 1e-3
    text = "some sharp or smooth edges (Paint)"
    assert (text in capfd.readouterr().out) == (sharp == (10,))


def test_values(path, capfd):
    ob = add_mesh()
    values = {
        "Base_Color": (0.1, 0.2, 0.3, 1.0),
        "Roughness": 0.3,
        "Specular_IOR_Level": 0.25,
        "Alpha": 0.75,
        "Emission_Strength": 0.5,
        "Emission_Color": (0.1, 0.2, 0.3, 1.0),
    }
    add_material(ob, **values)
    export(path)
    assert "not or partly" not in capfd.readouterr().out
    reload(path)
    tree = bpy.data.materials["Paint"].node_tree
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    for name, value in values.items():
        found = shader.inputs[name.replace("_", " ")].default_value
        if isinstance(value, tuple):
            found = tuple(found)
        assert found == pytest.approx(value)


def test_glowing_image(path, capfd):
    """Only the parts that the image lights up give light."""
    ob = add_mesh()
    tree, shader = add_material(ob, Emission_Strength=1.5)
    color, light = add_image(tree), add_image(tree)
    light.image = light.image.copy()
    tree.links.new(color.outputs[0], shader.inputs["Base Color"])
    tree.links.new(light.outputs[0], shader.inputs["Emission Color"])
    export(path)
    assert "the color of emission (Paint)" in capfd.readouterr().out
    surf = read(path).surfs["Paint"]
    assert surf.lumi == 0.0
    textures = {t.channel: t for t in surf.texture_blocks}
    assert set(textures) == {"COLR", "LUMI"}
    assert textures["LUMI"].opac == 1.5

    # The same image for both is what a surface does by itself.
    tree.links.new(color.outputs[0], shader.inputs["Emission Color"])
    export(path)
    assert "not or partly" not in capfd.readouterr().out
    assert read(path).surfs["Paint"].lumi == 1.5

    # A texture that can't be exported doesn't make everything glow.
    noise = tree.nodes.new("ShaderNodeTexNoise")
    tree.links.new(noise.outputs[0], shader.inputs["Emission Color"])
    export(path)
    assert read(path).surfs["Paint"].lumi == 0.0


def test_glass(path, capfd):
    ob = add_mesh()
    tree, shader = add_material(ob)
    glass = tree.nodes.new("ShaderNodeBsdfGlass")
    glass.inputs["Color"].default_value = (0.5, 0.75, 1.0, 1.0)
    glass.inputs["IOR"].default_value = 1.25
    output = next(n for n in tree.nodes if n.type == "OUTPUT_MATERIAL")
    tree.links.new(glass.outputs[0], output.inputs["Surface"])
    export(path)
    assert "not or partly" not in capfd.readouterr().out
    surf = read(path).surfs["Paint"]
    assert (tuple(surf.colr), surf.tran, surf.rind) == ((0.5, 0.75, 1.0), 1.0, 1.25)


def get_shader(name="Paint"):
    nodes = bpy.data.materials[name].node_tree.nodes
    return next(n for n in nodes if n.type == "BSDF_PRINCIPLED")


@pytest.mark.parametrize("metallic", [0.25, 1.0])
def test_metallic(path, capfd, metallic):
    ob = add_mesh()
    color = (0.5, 0.25, 0.125, 1.0)
    add_material(ob, Metallic=metallic, Roughness=0.5, Base_Color=color)
    export(path)
    assert "not or partly" not in capfd.readouterr().out
    surf = read(path).surfs["Paint"]
    assert (surf.refl, surf.clrh, surf.diff) == (metallic, metallic, 1.0 - metallic)
    assert surf.rblr == 0.5

    reload(path)
    shader = get_shader()
    assert shader.inputs["Metallic"].default_value == metallic
    assert tuple(shader.inputs["Base Color"].default_value) == color
    assert len(shader.id_data.nodes) == 2


@pytest.mark.parametrize("inverted", [False, True])
def test_metallic_image(path, capfd, inverted):
    ob = add_mesh()
    tree, shader = add_material(ob)
    output = add_image(tree).outputs[0]
    if inverted:
        invert = tree.nodes.new("ShaderNodeInvert")
        tree.links.new(output, invert.inputs["Color"])
        output = invert.outputs[0]
    tree.links.new(output, shader.inputs["Metallic"])
    export(path)
    assert "not or partly" not in capfd.readouterr().out
    surf = read(path).surfs["Paint"]
    textures = {t.channel: t.nega for t in surf.texture_blocks}
    assert textures == {"REFL": inverted, "DIFF": not inverted}

    reload(path)
    shader = get_shader()
    node = shader.inputs["Metallic"].links[0].from_node
    if inverted:
        assert node.type == "INVERT"
        node = node.inputs["Color"].links[0].from_node
    assert node.image.name == "cc0.png"
    assert not shader.inputs["Base Color"].is_linked
    assert shader.outputs[0].links[0].to_node.type == "OUTPUT_MATERIAL"


def test_reflection_is_not_metallic(path):
    """Only what the export makes of a metal is imported as one."""
    ob = add_mesh()
    add_material(ob, Metallic=0.5)
    export(path)
    x = read(path)
    for name, value in (("clrh", 1.0), ("refl", 0.25), ("diff", 0.75)):
        surf = x.surfs["Paint"]
        old = getattr(surf, name)
        setattr(surf, name, value)
        x.write(path)
        setattr(surf, name, old)
        reload(path)
        assert get_shader().inputs["Metallic"].default_value == 0.0
        assert get_shader().outputs[0].links[0].to_node.type == "ADD_SHADER"


def test_normal_map(path, capfd):
    ob = add_mesh()
    ob.data.uv_layers.new(name="Other")
    tree, shader = add_material(ob)
    normal = tree.nodes.new("ShaderNodeNormalMap")
    normal.uv_map = "Other"
    normal.inputs["Strength"].default_value = 0.5
    bump = tree.nodes.new("ShaderNodeBump")
    tree.links.new(normal.outputs[0], bump.inputs["Normal"])
    tree.links.new(bump.outputs[0], shader.inputs["Normal"])
    export(path)  # Without an image it doesn't do anything.
    assert "not or partly" not in capfd.readouterr().out
    assert read(path).surfs["Paint"].nodes is None

    image = add_image(tree)
    tree.links.new(image.outputs[0], normal.inputs["Color"])
    tree.links.new(image.outputs[0], bump.inputs["Height"])
    tree.links.new(image.outputs[0], shader.inputs["Base Color"])
    export(path)
    assert "not or partly" not in capfd.readouterr().out
    surf = read(path).surfs["Paint"]
    assert {t.channel for t in surf.texture_blocks} == {"COLR", "BUMP"}
    node = surf.nodes.find("NormalMap (1)")
    assert (node.image.uvname, node.settings["IBMP"]) == ("Other", (0.5,))

    reload(path)
    shader = get_shader()
    assert shader.inputs["Base Color"].links[0].from_node.image.name == "cc0.png"
    bump = shader.inputs["Normal"].links[0].from_node
    normal = bump.inputs["Normal"].links[0].from_node
    assert (bump.type, normal.type, normal.uv_map) == ("BUMP", "NORMAL_MAP", "Other")
    assert normal.inputs["Strength"].default_value == 0.5
    assert normal.inputs["Color"].links[0].from_node.image.name.startswith("cc0.png")


def test_problems(path, capfd):
    ob = add_mesh()
    tree, shader = add_material(ob, Coat_Weight=1.0)
    noise = tree.nodes.new("ShaderNodeTexNoise")
    tree.links.new(noise.outputs[0], shader.inputs["Roughness"])
    normal = tree.nodes.new("ShaderNodeNormalMap")
    normal.space = "OBJECT"
    tree.links.new(add_image(tree).outputs[0], normal.inputs["Color"])
    tree.links.new(normal.outputs[0], shader.inputs["Normal"])
    export(path)
    out = capfd.readouterr().out
    normal_maps = "normal maps that aren't in tangent space"
    for text in ("coat", "textures that aren't images", normal_maps):
        assert f"not or partly exported: {text} (Paint)" in out


def test_no_material(path):
    ob = add_mesh()
    export(path)
    x = read(path)
    assert x.tags == ["Default"] and x.surfs["Default"].side == 3
    ob.data.materials.append(None)
    add_material(ob, "Second")
    ob.data.polygons[2].material_index = 1
    export(path)
    x = read(path)
    tags = {x.tags[k]: v for k, v in x.layers[0].surf_tags.items()}
    assert tags == {"Default": [0, 1, 3, 4, 5], "Second": [2]}


def test_images(path, tmp_path, capfd):
    """Each input goes to its own channel, and back to the same input."""
    image = shutil.copy(IMAGE, tmp_path)
    ob = add_mesh()
    ob.data.uv_layers.new(name="Second")
    tree, shader = add_material(ob)
    color = add_image(tree, image)
    color.extension = "MIRROR"
    uv_map = tree.nodes.new("ShaderNodeUVMap")
    uv_map.uv_map = "Second"
    tree.links.new(uv_map.outputs[0], color.inputs[0])
    tree.links.new(color.outputs[0], shader.inputs["Base Color"])
    value = add_image(tree, image)
    for name in ("Specular IOR Level", "Alpha", "Roughness"):
        tree.links.new(value.outputs[0], shader.inputs[name])
    bump = tree.nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = 0.1
    bump.inputs["Strength"].default_value = 0.5
    bump.invert = True
    tree.links.new(value.outputs[0], bump.inputs["Height"])
    tree.links.new(bump.outputs[0], shader.inputs["Normal"])
    export(path)
    out = capfd.readouterr().out
    assert "nodes between an image and the shader (Paint)" in out  # The roughness
    assert out.count("not or partly") == 1

    x = read(path)
    assert len(x.clips) == 1
    textures = {t.channel: t for t in x.surfs["Paint"].texture_blocks}
    assert set(textures) == {"COLR", "SPEC", "TRAN", "GLOS", "BUMP"}
    assert textures["COLR"].uvname == "Second" and textures["COLR"].wrap == (2, 2)
    assert textures["SPEC"].uvname == "Texture"
    assert {k for k, t in textures.items() if t.nega} == {"GLOS", "TRAN"}

    reload(path)
    tree = bpy.data.materials["Paint"].node_tree
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    for name in ("Base Color", "Specular IOR Level", "Alpha", "Roughness"):
        assert shader.inputs[name].is_linked
    bump = next(n for n in tree.nodes if n.type == "BUMP")
    assert bump.inputs["Distance"].default_value == pytest.approx(0.05)
    assert bump.invert

    # What the import made can be exported again, without any change.
    capfd.readouterr()
    for ob in bpy.data.objects:
        ob.select_set(ob.type == "MESH")
    export(path)
    assert "not or partly" not in capfd.readouterr().out
    again = {t.channel: t for t in read(path).surfs["Paint"].texture_blocks}
    assert again.keys() == textures.keys()
    for channel, texture in again.items():
        old = textures[channel]
        assert (texture.nega, texture.wrap) == (old.nega, old.wrap)
        assert texture.uvname == old.uvname
    assert again["BUMP"].tamp == pytest.approx(textures["BUMP"].tamp, rel=1e-4)


def test_images_that_are_left_out(path, capfd):
    ob = add_mesh()
    tree, shader = add_material(ob)
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = bpy.data.images.new("Generated", 4, 4)
    tree.links.new(node.outputs[0], shader.inputs["Base Color"])
    node = add_image(tree)
    tree.links.new(node.outputs["Alpha"], shader.inputs["Alpha"])
    place = tree.nodes.new("ShaderNodeTexCoord")
    node = add_image(tree)
    tree.links.new(place.outputs["Object"], node.inputs[0])
    tree.links.new(node.outputs[0], shader.inputs["Specular IOR Level"])
    export(path)
    out = capfd.readouterr().out
    assert "images that aren't saved as a file" in out
    assert "the alpha of images" in out
    assert "images without a UV map" in out
    assert not read(path).surfs["Paint"].texture_blocks


def test_missing_uv_map(path, capfd):
    ob = add_mesh()
    tree, shader = add_material(ob)
    node = add_image(tree)
    uv_map = tree.nodes.new("ShaderNodeUVMap")
    uv_map.uv_map = "Other"
    tree.links.new(uv_map.outputs[0], node.inputs[0])
    tree.links.new(node.outputs[0], shader.inputs["Base Color"])
    export(path)
    out = capfd.readouterr().out
    assert "images with a UV map that the object doesn't have (Paint)" in out
    assert not read(path).surfs["Paint"].texture_blocks

    # Another object can have the UV map.
    other = add_mesh("Other")
    other.data.uv_layers[0].name = "Other"
    other.data.materials.append(ob.data.materials[0])
    export(path)
    assert "not or partly" not in capfd.readouterr().out
    assert read(path).surfs["Paint"].texture_blocks[0].uvname == "Other"


def test_failure_keeps_the_file(path):
    add_mesh()
    export(path)
    with pytest.raises(RuntimeError, match="Export failed"):
        bpy.ops.export_scene.lwo(filepath=os.path.join(path, "no", "folder.lwo"))
    assert len(read(path).layers) == 1


def test_convert_path():
    from importlib import import_module

    package = type(bpy.types.Scene.ch).__module__
    convert = import_module(f"{package}.export_material").convert_path
    assert convert("C:\\Users\\me\\a.png") == "C:Users/me/a.png"
    assert convert("/home/me/a.png") == "/home/me/a.png"
