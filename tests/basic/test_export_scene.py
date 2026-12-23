"""Export scenes, and check that importing them gives the same scene."""

import math
import os

import bpy
import pytest
from blend_helper import delete_everything
from mathutils import Euler, Matrix, Vector


def clear():
    """Start with a scene without anything, also without a camera and a light."""
    delete_everything()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)
    for world in list(bpy.data.worlds):
        bpy.data.worlds.remove(world)


@pytest.fixture
def path(tmp_path):
    clear()
    yield str(tmp_path / "test.lws")
    delete_everything()


def add(name, data=None, parent=None, location=(0, 0, 0), angles=(0, 0, 0), scale=1.0):
    ob = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(ob)
    ob.parent = parent
    ob.location = location
    ob.rotation_euler = angles
    ob.scale = (scale,) * 3 if isinstance(scale, float) else scale
    return ob


def add_mesh(name="Box"):
    """Add a mesh that is different from every side."""
    me = bpy.data.meshes.new(name)
    points = [(0, 0, 0), (1, 0, 0), (0, 2, 0), (0, 0, 3)]
    me.from_pydata(points, [], [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
    return me


def add_light(name, kind, energy=100.0, **settings):
    light = bpy.data.lights.new(name, kind)
    light.energy = energy
    for key, value in settings.items():
        setattr(light, key, value)
    return light


def export(path, **settings):
    bpy.context.view_layer.update()
    return bpy.ops.export_scene.lws(filepath=path, **settings)


def read(path, addon):
    lws = addon("lwo_strut.lwsScene").lwsScene(path)
    lws.read()
    return lws


@pytest.fixture
def addon():
    import importlib

    return lambda name: importlib.import_module(f"io_scene_lwo.{name}")


def get_name(ob):
    """Return the name without the one of the file."""
    return ob.name.split(":")[-1]


def reimport(path):
    clear()
    assert bpy.ops.import_scene.lws(filepath=path) == {"FINISHED"}
    bpy.context.view_layer.update()
    return {get_name(ob): ob for ob in bpy.context.scene.objects}


def get_points(ob):
    return [ob.matrix_world @ v.co for v in ob.data.vertices]


def is_close(a, b, size=1e-4):
    return all((Vector(x) - Vector(y)).length < size for x, y in zip(a, b, strict=True))


def test_places(path):
    """Everything is where it was, also with parents of another type."""
    ship = add("Ship", None, None, (1, 2, 3), (0.3, -0.5, 2.1), (2.0, 2.0, 2.0))
    hull = add("Hull", add_mesh(), ship, (4, 5, -6), (1, 2, 3), (1.0, 2.0, 0.5))
    hull.matrix_parent_inverse = Matrix.Translation((1, 1, 1))
    mirror = add("Mirror", add_mesh(), ship, (0, 1, 0), (0, 0, 1), (-1.0, 1.0, 1.0))
    camera = add("Eye", bpy.data.cameras.new("Eye"), ship, (0, -9, 1), (1.2, 0.3, 0.4))
    lamp = add("Lamp", add_light("Lamp", "SPOT"), camera, (1, 0, 0), (0.1, 0.2, 0.3))
    part = add("Part", add_mesh(), lamp, (1, 2, 3), (0.5, 0.6, 0.7))
    target = add("Follower", add_mesh(), None, (5, 5, 5))
    target.constraints.new("TRACK_TO").target = ship
    bpy.context.view_layer.update()
    points = {ob.name: get_points(ob) for ob in (hull, mirror, part, target)}
    looks = {ob.name: ob.matrix_world.copy() for ob in (camera, lamp)}

    assert export(path) == {"FINISHED"}
    objects = reimport(path)
    assert set(objects) == {"Ship", "Hull", "Mirror", "Eye", "Lamp", "Part", "Follower"}
    for name, old in points.items():
        assert is_close(get_points(objects[name]), old), name
    for name, old in looks.items():
        new = objects[name].matrix_world
        assert (new.translation - old.translation).length < 1e-4
        a, b = new.to_quaternion(), old.to_quaternion()
        assert abs(a.dot(b)) == pytest.approx(1, abs=1e-6)
    assert objects["Hull"].parent == objects["Ship"]
    assert objects["Part"].parent == objects["Lamp"]


def test_parent_that_is_left_out(path):
    group = add("Group", None, None, (1, 0, 0))
    middle = add("Middle", None, group, (0, 2, 0))
    box = add("Box", add_mesh(), middle, (0, 0, 3))
    other = add("Other", add_mesh("Other"))
    for ob in (group, box, other):
        ob.select_set(True)
    middle.select_set(False)
    export(path, SELECTED_ONLY=True)
    objects = reimport(path)
    assert set(objects) == {"Group", "Box", "Other"}
    assert objects["Box"].parent == objects["Group"]
    assert is_close([objects["Box"].matrix_world.translation], [(1, 2, 3)])


def test_flat_and_skewed_objects(path, capfd):
    parent = add("Parent", None, None, (1, 1, 1), (0, 0, 0), (1.0, 3.0, 1.0))
    skewed = add("Skewed", add_mesh(), parent, (0, 1, 0))
    skewed.matrix_parent_inverse[0][1] = 0.5
    flat = add("Flat", None, None, (0, 0, 1), (0, 0, 0), (1.0, 1.0, 0.0))
    add("Child", add_mesh(), flat, (0, 1, 0))
    assert export(path) == {"FINISHED"}
    out = capfd.readouterr().out
    assert "the skew of objects (Skewed)" in out
    objects = reimport(path)
    assert is_close([objects["Skewed"].matrix_world.translation], [(1.5, 4, 1)])


def test_copies_share_a_layer(path, addon):
    me = add_mesh()
    paint, other = (bpy.data.materials.new(x) for x in ("Paint", "Other"))
    me.materials.append(paint)
    obs = [add(f"Copy{i}", me, None, (i, 0, 0)) for i in range(4)]
    obs[2].material_slots[0].link = "OBJECT"
    obs[2].material_slots[0].material = other
    obs[3].modifiers.new("Mirror", "MIRROR")
    add("Empty mesh", bpy.data.meshes.new("Nothing"))
    export(path)
    lws = read(path, addon)
    assert [x.layer for x in lws.objects] == [1, 1, 2, 3, None]
    assert {x.path for x in lws.objects[:4]} == {"test_objects.lwo"}
    assert (lws.objects[4].kind, lws.objects[4].name) == ("null", "Empty mesh")
    assert sorted(os.listdir(os.path.dirname(path))) == ["test.lws", "test_objects.lwo"]


@pytest.mark.parametrize("kind", ["SUN", "POINT", "SPOT", "AREA"])
def test_lights(path, addon, kind):
    settings: dict = {"color": (1, 0.5, 0.25)}
    if kind == "SPOT":
        settings |= {"spot_size": math.radians(50), "spot_blend": 0.25}
    if kind == "AREA":
        settings |= {"shape": "RECTANGLE", "size": 2.0, "size_y": 3.0}
    parent = add("Parent", None, None, (0, 0, 0), (0, 0, 0), 2.0)
    add("Lamp", add_light("Lamp", kind, 250.0, **settings), parent, (1, 2, 3))
    export(path)
    item = read(path, addon).lights[0]
    assert item.name == "Lamp"
    if kind == "SUN":
        assert item.intensity == pytest.approx(250 / math.pi)
    else:
        # A white surface at this distance is lit fully.
        area = math.pi if kind == "AREA" else 4 * math.pi
        assert item.intensity == 1
        assert 250 / area / item.range**2 / math.pi == pytest.approx(1)
    ob = reimport(path)["Lamp"]
    light = ob.data
    assert light.type == kind
    assert light.energy == pytest.approx(250)
    assert tuple(light.color) == pytest.approx((1, 0.5, 0.25))
    if kind == "SPOT":
        assert light.spot_size == pytest.approx(math.radians(50))
        assert light.spot_blend == pytest.approx(0.25)
    if kind == "AREA":
        scale = ob.matrix_world.to_scale()
        assert light.size * scale.x == pytest.approx(4)
        assert light.size_y * scale.y == pytest.approx(6)


@pytest.mark.parametrize("falloff", [0, 1, 2, 3])
@pytest.mark.parametrize("kind", [1, 4])
def test_falloff_that_was_imported(path, addon, falloff, kind):
    """The nodes that the import adds are turned into the same falloff."""
    module = addon("lwo_strut.lwsScene")
    scene = module.lwsScene(path)
    light = module._scene_light(module.item_id(module.LIGHT, 0))
    light.name, light.type, light.intensity = "Lamp", kind, 0.75
    light.falloff, light.range = falloff, 8.0
    light.place((0, 0, 3))
    box = module._scene_object(module.item_id(module.OBJECT, 0), "Null")
    scene.items = [box, light]
    scene.write()
    lamp = reimport(path)["Lamp"].data
    energy = lamp.energy

    def get_nodes(lamp):
        return [
            [x.default_value for x in node.inputs if x.type == "VALUE"]
            for node in (lamp.node_tree.nodes if lamp.use_nodes else ())
            if node.type == "MATH"
        ]

    nodes = get_nodes(lamp)
    assert export(path) == {"FINISHED"}
    item = read(path, addon).lights[0]
    assert item.falloff == falloff
    if falloff < 2:
        assert item.intensity == pytest.approx(0.75)
    if falloff == 1:
        assert item.range == pytest.approx(8)
    lamp = reimport(path)["Lamp"].data
    assert lamp.energy == pytest.approx(energy)
    for a, b in zip(get_nodes(lamp), nodes, strict=True):
        assert a == pytest.approx(b, rel=1e-5)


def test_light_without_energy(path):
    add("Lamp", add_light("Lamp", "POINT", 0.0, use_shadow=False))
    export(path)
    with open(path) as f:
        assert "ShadowType 0\n" in f.read()
    assert reimport(path)["Lamp"].data.energy == 0


@pytest.mark.parametrize("fit", ["AUTO", "HORIZONTAL", "VERTICAL"])
@pytest.mark.parametrize("size", [(1920, 800, 1.0), (600, 900, 1.0), (720, 576, 2.0)])
def test_cameras(path, fit, size):
    """It sees the same, whatever the settings of the film are."""
    camera = bpy.data.cameras.new("Eye")
    camera.lens, camera.sensor_fit = 35, fit
    camera.sensor_width, camera.sensor_height = 36, 20
    scene = bpy.context.scene
    render = scene.render
    render.resolution_x, render.resolution_y, render.pixel_aspect_x = size
    render.resolution_percentage = 50
    add("Other", bpy.data.cameras.new("Other"))
    eye = add("Eye", camera, None, (0, -5, 0), (math.pi / 2, 0, 0))
    scene.camera = eye
    scene.frame_start, scene.frame_end = 10, 90
    scene.render.fps, scene.render.fps_base = 24, 1.001
    scene.frame_set(20)

    def get_view():
        graph = bpy.context.evaluated_depsgraph_get()
        ob = bpy.context.scene.camera
        render = bpy.context.scene.render
        return ob.calc_matrix_camera(
            graph,
            x=render.resolution_x,
            y=render.resolution_y,
            scale_x=render.pixel_aspect_x,
            scale_y=render.pixel_aspect_y,
        )

    before = get_view()
    export(path)
    # This starts with a new scene.
    reimport(path)
    scene = bpy.context.scene
    assert get_name(scene.camera) == "Eye"
    after = get_view()
    for i in range(2):
        assert after[i][i] == pytest.approx(before[i][i], rel=1e-5)
    assert scene.render.resolution_x == size[0] // 2
    assert (scene.frame_start, scene.frame_end, scene.frame_current) == (10, 90, 20)
    assert scene.render.fps / scene.render.fps_base == pytest.approx(24 / 1.001)


def set_world(color, strength):
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    node = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    node.inputs["Color"].default_value = (*color, 1.0)
    node.inputs["Strength"].default_value = strength
    bpy.context.scene.world = world
    return world.node_tree, node


def test_world(path, addon):
    add("Null")
    set_world((0.5, 0.25, 0.0), 0.5)
    export(path)
    for _ in range(2):
        lws = read(path, addon)
        assert lws.number("AmbientIntensity") == pytest.approx(0.25)
        assert lws.numbers("AmbientColor") == pytest.approx([1, 0.5, 0])
        assert lws.numbers("BackdropColor") == pytest.approx([0.25, 0.125, 0])
        # The world of the import has other nodes, that has to give the same.
        reimport(path)
        export(path)


def test_world_that_was_imported(path, addon):
    """The backdrop doesn't have to be the color of the light."""
    add("Null")
    scene = addon("lwo_strut.lwsScene").lwsScene(path)
    scene.settings |= {
        "AmbientIntensity": ["0.5"],
        "BackdropColor": ["0 0 1"],
        "EnableRadiosity": ["1"],
        "RadiosityIntensity": ["0.25"],
    }
    scene.write()
    reimport(path)
    add("Null")
    export(path)
    lws = read(path, addon)
    assert lws.numbers("BackdropColor") == [0, 0, 1]
    assert lws.number("AmbientIntensity") == 0.75
    assert lws.numbers("AmbientColor") == pytest.approx([2 / 3, 2 / 3, 1])


def test_world_with_an_image(path, addon, capfd):
    add("Null")
    tree, node = set_world((1, 1, 1), 1.0)
    image = tree.nodes.new("ShaderNodeTexEnvironment")
    tree.links.new(image.outputs["Color"], node.inputs["Color"])
    export(path)
    assert "the background (World)" in capfd.readouterr().out
    assert read(path, addon).number("AmbientIntensity") == 0
    bpy.context.scene.world = None
    export(path)
    assert "background" not in capfd.readouterr().out


def test_colors(path, addon):
    add("Null")
    view = bpy.context.scene.view_settings
    for name, wanted in (("Standard", '"sRGB" "none"'), ("Raw", '"Linear" "none"')):
        view.view_transform = name
        export(path)
        lws = read(path, addon)
        assert lws.text("ColorSpace8BitFiles") == wanted
        assert lws.text("ColorSpaceOutput") == wanted
        assert lws.text("ColorSpaceLightColor") == '"Linear" "none"'


def test_hidden_objects(path):
    for name in ("Off", "Unseen", "Hidden"):
        add(name, add_mesh(name))
    add("Dark", add_light("Dark", "POINT")).hide_render = True
    bpy.data.objects["Off"].hide_render = True
    bpy.data.objects["Unseen"].visible_camera = False
    bpy.data.objects["Hidden"].hide_set(True)
    export(path)
    objects = reimport(path)
    assert set(objects) == {"Off", "Unseen", "Dark"}
    assert [objects[x].hide_render for x in ("Off", "Unseen", "Dark")] == [1, 0, 1]
    assert not objects["Unseen"].visible_camera


def test_warnings(path, capfd):
    ob = add("Box", add_mesh())
    ob.shape_key_add(name="Basis")
    ob.data.shape_keys.use_relative = False
    ob.modifiers.new("Cloth", "WAVE")
    markers = bpy.context.scene.timeline_markers
    marker = markers.new("Cut", frame=5)
    markers.new("First", frame=1).camera = add("Start", bpy.data.cameras.new("Start"))
    add("Rig", bpy.data.armatures.new("Rig"))
    camera = bpy.data.cameras.new("Eye")
    camera.type, camera.shift_x, camera.dof.use_dof = "ORTHO", 0.5, True
    marker.camera = add("Eye", camera)
    lamp = add_light("Lamp", "POINT")
    lamp.use_nodes = True
    lamp.node_tree.nodes.new("ShaderNodeLightPath")
    add("Lamp", lamp)
    add("Sound", bpy.data.speakers.new("Sound"))
    collection = bpy.data.collections.new("Group")
    collection.objects.link(ob)
    copy = add("Copy")
    copy.instance_type, copy.instance_collection = "COLLECTION", collection
    assert export(path) == {"FINISHED"}
    out = capfd.readouterr().out
    for text in (
        "values of shape keys (Box)",
        "modifiers that move the points (Box)",
        "switching to another camera (Scene)",
        "bones (Rig)",
        "cameras without perspective (Eye)",
        "the shift of cameras (Eye)",
        "depth of field (Eye)",
        "nodes of lights (Lamp)",
        "other types of objects (Sound)",
        "instances (Copy)",
    ):
        assert text in out, text


def test_errors(path, tmp_path):
    with pytest.raises(RuntimeError, match="nothing to export"):
        export(path)
    assert not os.listdir(tmp_path)
    add("Null")
    with pytest.raises(RuntimeError, match="Export failed"):
        export(str(tmp_path / "no folder" / "x.lws"))


def test_rotation_is_what_lightwave_has(path, addon):
    """The camera looks along Y in Blender, that is Z in LightWave."""
    add("Ahead", bpy.data.cameras.new("Ahead"), None, (1, 2, 3), (math.pi / 2, 0, 0))
    right = Euler((math.pi / 2, 0, -math.pi / 2))
    add("Right", bpy.data.cameras.new("Right"), None, (0, 0, 0), right)
    export(path)
    ahead, right = read(path, addon).cameras
    assert ahead.motion(0)[0] == pytest.approx((1, 3, 2))
    assert ahead.motion(0)[1] == pytest.approx((0, 0, 0), abs=1e-6)
    assert right.motion(0)[1] == pytest.approx((math.pi / 2, 0, 0), abs=1e-6)
