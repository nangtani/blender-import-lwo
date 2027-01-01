"""Check the objects that are made from a scene file."""

import math
import os
import shutil

import bpy
import pytest
from blend_helper import delete_everything
from mathutils import Matrix, Vector

BOX = "tests/basic/src/LWO2/box/box0.lwo"
UV_BOX = "tests/basic/src/LWO2/box/box1-uv.lwo"
NGON = "tests/basic/src/LWO2/ngon/ngon0.lwo"


def motion(*values):
    """Return the lines with the motion of an item, a value can be a list of keys.

    Each key is a time, in seconds, and a value.
    """
    defaults = (0, 0, 0, 0, 0, 0, 1, 1, 1)
    lines = [f"NumChannels {len(defaults)}"]
    for i, default in enumerate(defaults):
        keys = values[i] if i < len(values) else default
        if not isinstance(keys, list):
            keys = [(0, keys)]
        lines += [f"Channel {i}", "{ Envelope", f"  {len(keys)}"]
        lines += [f"  Key {value} {time} 3 0 0 0 0 0 0" for time, value in keys]
        lines += ["  Behaviors 1 1", "}"]
    return "\n".join(lines)


@pytest.fixture
def load(tmp_path):
    """Return a function that writes a scene and imports it."""
    delete_everything()
    (tmp_path / "Scenes").mkdir()
    (tmp_path / "Objects").mkdir()
    shutil.copy(BOX, tmp_path / "Objects" / "Box.lwo")

    def run(*items, frame=0, version=3, **options):
        lines = ["LWSC", str(version), "", "FirstFrame 0", "LastFrame 60"]
        lines += [f"CurrentFrame {frame}", "FramesPerSecond 30", "", *items]
        path = tmp_path / "Scenes" / "test.lws"
        path.write_text("\n".join(lines) + "\n")
        assert bpy.ops.import_scene.lws(filepath=str(path), **options) == {"FINISHED"}
        return bpy.data.collections["test"].objects

    yield run
    delete_everything()


def middle(ob):
    """Return the middle of the points of an object, in the scene."""
    points = [ob.matrix_world @ v.co for v in ob.data.vertices]
    return sum(points, Vector()) / len(points)


def is_close(a, b):
    return (Vector(a) - Vector(b)).length < 1e-4


def test_shared_mesh(load):
    path = "LoadObjectLayer 1 Objects/box.lwo"
    a, b = load(path, motion(1, 2, 3), path, motion(-1, 0, 0))
    assert a.data == b.data
    # LightWave's Y is up.
    assert is_close(a.matrix_world.translation, (1, 3, 2))
    # The object that was copied is gone.
    assert a.data.users == 2
    assert [ob for ob in bpy.data.objects if ob.name.startswith("Box")] == [a, b]
    assert {a.name, b.name} == {"Box", "Box.001"}


@pytest.mark.parametrize("triangulate, size", [(False, 143), (True, 3)])
def test_ngons(load, tmp_path, triangulate, size):
    shutil.copy(NGON, tmp_path / "Objects" / "NGon.lwo")
    path = "LoadObjectLayer 1 Objects/NGon.lwo"
    (ob,) = load(path, motion(), TRIANGULATE_NGONS=triangulate)
    assert max(len(polygon.vertices) for polygon in ob.data.polygons) <= size
    assert (len(ob.data.polygons) < 10) != triangulate


def test_parent_and_pivots(load):
    ship, box = load(
        "AddNullObject Ship",
        motion(10, 0, 0, math.pi / 2),
        "PivotPosition 1 0 0",
        "LoadObjectLayer 1 Objects/Box.lwo",
        motion(1, 0, 2),
        "PivotPosition 0 0.5 0",
        "ParentItem 10000000",
    )
    assert box.parent == ship
    # The pivot of the ship is at the position of the ship. The box is 2 along Z
    # from there, and a heading of 90 degrees turns that to X.
    assert is_close(box.matrix_world.translation, (12, 0, 0))
    # The pivot is in the top of the box, which is around the origin of the file.
    assert is_close(middle(box), (12, 0, -0.5))


@pytest.mark.parametrize(
    "angles, point",
    [
        # Where a point at the front of LightWave's Z ends up, in Blender.
        ((math.pi / 2, 0, 0), (1, 0, 0)),  # Heading, to the right
        ((0, math.pi / 2, 0), (0, 0, -1)),  # Pitch, down
        ((0, 0, math.pi / 2), (0, 1, 0)),
        ((math.pi / 2, math.pi / 2, 0), (0, 0, -1)),
    ],
)
def test_rotation(load, angles, point):
    (ob,) = load("AddNullObject Null", motion(0, 0, 0, *angles))
    assert is_close(ob.matrix_world @ Vector((0, 1, 0)), point)


def test_bank(load):
    (ob,) = load("AddNullObject Null", motion(0, 0, 0, 0, 0, math.pi / 2))
    # LightWave's axes are left-handed, so X turns to Y.
    assert is_close(ob.matrix_world @ Vector((1, 0, 0)), (0, 0, 1))


def test_frame_between_keys(load):
    (ob,) = load("AddNullObject Null", motion([(0, 0), (1, 4)]), frame=15)
    assert is_close(ob.location, (2, 0, 0))
    assert bpy.context.scene.frame_current == 15
    assert bpy.context.scene.frame_end == 60


CAMERA = (
    "AddCamera",
    "CameraName Main",
    motion(0, 1, -5),
    "ZoomFactor 4",
    "FrameSize 800 400",
    "PixelAspect 1",
    "ApertureHeight 0.015",
)


def test_camera(load):
    (camera,) = load(*CAMERA)
    assert bpy.context.scene.camera == camera
    assert is_close(camera.location, (0, -5, 1))
    # It looks along LightWave's Z, with Y up.
    turn = camera.matrix_world.to_3x3()
    assert is_close(turn @ Vector((0, 0, -1)), (0, 1, 0))
    assert is_close(turn @ Vector((0, 1, 0)), (0, 0, 1))
    # The zoom is relative to half of the height of the image.
    assert math.tan(camera.data.angle_y / 2) == pytest.approx(1 / 4)
    render = bpy.context.scene.render
    assert (render.resolution_x, render.resolution_y, render.fps) == (800, 400, 30)


def test_keep_scene_settings(load):
    before = bpy.context.scene.render.resolution_x
    load(*CAMERA, SCENE_SETTINGS=False)
    assert bpy.context.scene.render.resolution_x == before


def test_child_of_camera(load):
    camera, null = load(
        *CAMERA, "AddNullObject Null", motion(0, 0, 2), "ParentItem 30000000"
    )
    assert null.parent == camera
    assert is_close(null.matrix_world.translation, (0, -3, 1))
    assert is_close(null.matrix_world @ Vector((0, 1, 0)), (0, -2, 1))


def add_light(kind, *lines):
    return "\n".join(
        ["AddLight", "LightName Key", motion(), *lines, f"LightType {kind}"]
    )


def test_lights(load):
    sun, point, spot, area = load(
        add_light(0, "LightColor 1 0.5 0", "LightIntensity 2"),
        add_light(1, "LightIntensity 1", "LightFalloffType 3", "LightRange 2"),
        add_light(2, "LightConeAngle 30", "LightEdgeAngle 15"),
        add_light(4),
    )
    types = [ob.data.type for ob in (sun, point, spot, area)]
    assert types == ["SUN", "POINT", "SPOT", "AREA"]
    assert tuple(sun.data.color) == (1, 0.5, 0)
    # A white surface that is lit with an intensity of 1 is fully white. For that
    # Blender's sun has a strength of pi.
    assert sun.data.energy == pytest.approx(2 * math.pi)
    assert point.data.energy == pytest.approx(4 * math.pi**2 * 2**2)
    assert spot.data.spot_size == pytest.approx(math.radians(60))
    assert spot.data.spot_blend == pytest.approx(0.5)


def get_brightness(distance, path):
    """Return how bright a white surface is that the light Key shines on."""
    scene = bpy.context.scene
    light = bpy.data.objects["Key"]
    for ob in set(bpy.data.objects) - {light}:
        bpy.data.objects.remove(ob)
    light.matrix_world = Matrix.Translation((0, 0, distance))
    mesh = bpy.data.meshes.new("Floor")
    points = [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]
    mesh.from_pydata(points, [], [range(4)])
    material = bpy.data.materials.new("White")
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    shader = tree.nodes.new("ShaderNodeBsdfDiffuse")
    shader.inputs["Color"].default_value = (1, 1, 1, 1)
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(shader.outputs[0], output.inputs["Surface"])
    mesh.materials.append(material)
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 0.01
    camera.location = (0, 0, 1)
    for ob in (bpy.data.objects.new("Floor", mesh), camera):
        scene.collection.objects.link(ob)
    before = scene.render.engine
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 4
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    scene.render.engine = before
    image = bpy.data.images.load(str(path))
    value = image.pixels[0]
    bpy.data.images.remove(image)
    return value


@pytest.mark.parametrize(
    "falloff, expected",
    [
        (0, lambda x: 1),
        (1, lambda x: max(1 - x / 10, 0)),
        (2, lambda x: 10 / x),
        (3, lambda x: (10 / x) ** 2),
    ],
)
@pytest.mark.parametrize("distance", [2, 8, 15])
def test_falloff(load, tmp_path, falloff, expected, distance):
    """In Cycles the light is right at each distance, not only at one."""
    load(add_light(1, f"LightFalloffType {falloff}", "LightRange 10"))
    value = get_brightness(distance, tmp_path / "out.exr")
    assert value == pytest.approx(expected(distance), rel=0.02, abs=1e-3)


@pytest.mark.parametrize("distance", [5, 20])
def test_falloff_since_version_8(load, tmp_path, distance):
    """It is only off or on, and that is inverse squared."""
    lines = ("LightFalloffType 1", "LightRange 10", f"LightIntensity {math.pi}")
    load(add_light(1, *lines), version=8)
    value = get_brightness(distance, tmp_path / "out.exr")
    assert value == pytest.approx((10 / distance) ** 2, rel=0.02)


@pytest.mark.parametrize(
    "lines, size, aspect",
    [
        (["Resolution 1", "PixelAspectRatio 2"], (640, 480), 1),
        (["Resolution 0", "PixelAspectRatio 2"], (320, 240), 1),
        (["Resolution 1", "PixelAspectRatio 1"], (720, 486), 0.9),
        (["Resolution 1", "PixelAspectRatio -1", "CustomPixelRatio 2"], (640, 480), 2),
        (["Resolution 2", "CustomSize 800 600", "PixelAspectRatio 2"], (800, 600), 1),
    ],
)
def test_old_size(load, lines, size, aspect):
    """Version 1 has numbers for the size and the shape of the pixels."""
    camera = ["ShowCamera 1", "CameraMotion (unnamed)", "  9", "  1"]
    camera += ["  0 0 0 0 0 0 1 1 1", "  0 0 0 0 0", "EndBehavior 1"]
    load(*camera, *lines, version=1)
    render = bpy.context.scene.render
    assert (render.resolution_x, render.resolution_y) == size
    ratio = render.pixel_aspect_x / render.pixel_aspect_y
    assert ratio == pytest.approx(aspect)


def test_target(load):
    light, _ = load(
        "\n".join(["AddLight", motion(0, 0, 0), "TargetItem 10000000", "LightType 2"]),
        "AddNullObject Null",
        motion(3, 0, 0),
    )
    direction = light.matrix_world.to_3x3() @ Vector((0, 0, -1))
    assert is_close(direction, (1, 0, 0))


def test_old_scene(load):
    """Version 1 has frames and degrees, and the number of the parent."""
    ship, box = load(
        "AddNullObject Ship",
        "ObjectMotion (unnamed)",
        "  9",
        "  2",
        "  0 0 0 0 0 0 1 1 1",
        "  0 1 0 0 0",
        "  6 0 0 90 0 0 1 1 1",
        "  30 1 0 0 0",
        "EndBehavior 1",
        "LoadObject Objects/Box.lwo",
        "ObjectMotion (unnamed)",
        "  9",
        "  1",
        "  0 0 1 0 0 0 1 1 1",
        "  0 0 0 0 0",
        "EndBehavior 1",
        "ParentObject 1",
        version=1,
        frame=30,
    )
    assert is_close(ship.location, (6, 0, 0))
    assert is_close(box.matrix_world.translation, (7, 0, 0))


def test_hidden(load):
    a, b = load(
        "AddNullObject Off", motion(), "ItemActive 0", "AddNullObject On", motion()
    )
    assert (a.hide_render, b.hide_render) == (True, False)


def test_items_on_bones(load):
    path = "LoadObjectLayer 1 Objects/Box.lwo"
    objects = load(
        path,
        motion(1, 0, 0),
        "AddBone",
        "BoneName Arm",
        motion(0, 2, 0),
        "ParentItem 10000000",
        "AddBone",
        "BoneName Unused",
        motion(),
        "ParentItem 10000000",
        "AddNullObject Hand",
        motion(0, 0, 3),
        "ParentItem 40000000",
    )
    assert {ob.name for ob in objects} == {"Box", "Box Bones", "Hand"}
    assert (objects["Hand"].parent, objects["Hand"].parent_bone) == (
        objects["Box Bones"],
        "Arm",
    )
    assert is_close(objects["Hand"].matrix_world.translation, (1, 3, 2))


def test_missing_object(load, capfd):
    a, b = load(
        r"LoadObjectLayer 1 D:\Old\Gone.lwo",
        motion(1, 0, 0),
        "LoadObjectLayer 7 Objects/Box.lwo",
        motion(),
        "ParentItem 10000000",
    )
    # What is parented to it stays in place.
    assert (a.type, b.type) == ("EMPTY", "EMPTY")
    assert is_close(b.matrix_world.translation, (1, 0, 0))
    out = capfd.readouterr().out
    assert "Gone.lwo" in out
    assert "Box.lwo layer 7" in out


def test_damaged_object(load, tmp_path, capfd):
    (tmp_path / "Objects" / "bad.lwo").write_bytes(b"FORM\0\0\0\4NOPE")
    (ob,) = load("LoadObjectLayer 1 Objects/bad.lwo", motion())
    assert ob.type == "EMPTY"
    assert "Objects not imported: bad.lwo" in capfd.readouterr().out


def test_moved_files(load, tmp_path):
    """Files are found by their name, the one with the most of the path first."""
    for folder in ("a/Ship", "b/Ship", "c/Other"):
        (tmp_path / "Library" / folder).mkdir(parents=True)
    shutil.copy(BOX, tmp_path / "Library" / "c/Other" / "Hull.lwo")
    shutil.copy(UV_BOX, tmp_path / "Library" / "b/Ship" / "HULL.LWO")
    image = tmp_path / "Library" / "cc0.png"
    shutil.copy("tests/basic/src/LWO2/box/cc0.png", image)
    (ob,) = load(
        r"LoadObjectLayer 1 F:\LightWave\b\Ship\hull.lwo",
        motion(),
        CONTENT_FOLDER=str(tmp_path / "Library"),
    )
    assert ob.type == "MESH"
    (found,) = [x for x in bpy.data.images if x.name == "cc0.png"]
    assert os.path.samefile(bpy.path.abspath(found.filepath), image)


def test_wrong_file(tmp_path):
    path = tmp_path / "wrong.lws"
    path.write_text("Something else\n")
    with pytest.raises(RuntimeError):
        bpy.ops.import_scene.lws(filepath=str(path))


def test_file_handler():
    handler = bpy.types.FileHandler.bl_rna_get_subclass_py("IO_FH_lws")
    assert handler.bl_import_operator == "import_scene.lws"
    assert handler.bl_file_extensions == ".lws"
