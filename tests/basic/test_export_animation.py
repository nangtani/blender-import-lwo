"""Export animated scenes, and compare each frame with what importing them gives."""

import importlib
import math

import bpy
import pytest
from blend_helper import delete_everything
from mathutils import Matrix, Vector

START, END = 5, 30


def addon(name):
    return importlib.import_module(f"io_scene_lwo.{name}")


def clear():
    delete_everything()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)


@pytest.fixture
def path(tmp_path):
    clear()
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = START, END
    scene.render.fps, scene.render.fps_base = 24, 1.001
    yield str(tmp_path / "test.lws")
    clear()


def add(name, data=None, parent=None, location=(0, 0, 0)):
    ob = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(ob)
    ob.parent, ob.location = parent, location
    return ob


def add_mesh(name):
    me = bpy.data.meshes.new(name)
    points = [(0, 0, 0), (1, 0, 0), (0, 2, 0), (0, 0, 3)]
    me.from_pydata(points, [], [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
    return me


def animate(data, path, *keys):
    """Add keys of (frame, value)."""
    for frame, value in keys:
        setattr(data, path, value)
        data.keyframe_insert(path, frame=frame)


def get_name(ob):
    return ob.name.split(":")[-1]


def record(read, frames=range(START, END + 1)):
    """Return what a function gives in each frame."""
    found = []
    for frame in frames:
        bpy.context.scene.frame_set(frame)
        found.append(read({get_name(x): x for x in bpy.context.scene.objects}))
    return found


def get_matrices(objects):
    return {name: ob.matrix_world.copy() for name, ob in objects.items()}


def compare(before, after, size=1e-3):
    for i, (a, b) in enumerate(zip(before, after, strict=True)):
        assert set(a) == set(b)
        for name in a:
            for x, y in zip(a[name], b[name], strict=True):
                assert (x - y).length < size, (name, i + START, a[name], b[name])


def export(path, **settings):
    return bpy.ops.export_scene.lws(filepath=path, **settings)


def reimport(path):
    clear()
    assert bpy.ops.import_scene.lws(filepath=path) == {"FINISHED"}


def read(path):
    lws = addon("lwo_strut.lwsScene").lwsScene(path)
    lws.read()
    return lws


def test_find_keys():
    find_keys = addon("export_animation").find_keys
    times = [x / 25 for x in range(101)]
    assert find_keys(times[:1], [1.0]) == [0]
    assert find_keys(times, [3 * x for x in times]) == [0, 100]
    bend = [min(x, 40) for x in range(101)]
    assert find_keys(times, bend) == [0, 40, 100]
    jump = [0.0] * 50 + [1.0] * 51
    assert find_keys(times, jump) == [0, 49, 50, 100]
    # No value is further from the lines than the limit.
    curve = [math.sin(5 * x) + x * x for x in times]
    keys = find_keys(times, curve)
    for a, b in zip(keys, keys[1:], strict=False):
        for i in range(a, b + 1):
            part = (times[i] - times[a]) / (times[b] - times[a])
            line = curve[a] + part * (curve[b] - curve[a])
            assert abs(line - curve[i]) < 5e-5


def test_movement(path):
    """Everything is in the same place in every frame, whatever moves it."""
    ship = add("Ship")
    animate(ship, "location", (5, (0, 0, 0)), (20, (10, 5, 1)), (30, (0, 0, 9)))
    # This turns more than once.
    animate(ship, "rotation_euler", (5, (0, 0, 0)), (30, (0.5, 1.0, 15.0)))
    hull = add("Hull", add_mesh("Hull"), ship, (0, 3, 0))
    animate(hull, "scale", (5, (1, 1, 1)), (30, (2, 0.5, 3)))
    camera = add("Eye", bpy.data.cameras.new("Eye"), None, (20, -20, 5))
    camera.constraints.new("TRACK_TO").target = hull
    lamp = add("Lamp", bpy.data.lights.new("Lamp", "SPOT"), camera, (1, 1, 1))
    lamp.rotation_mode = "QUATERNION"
    animate(lamp, "rotation_quaternion", (5, (1, 0, 0, 0)), (30, (0.5, 0.5, 0.5, 0.5)))
    part = add("Part", add_mesh("Part"), lamp, (0, 0, -2))
    part.driver_add("location", 0).driver.expression = "frame / 10"
    add("Still", add_mesh("Still"), None, (1, 2, 3))
    bpy.context.scene.frame_set(12)
    before = record(get_matrices)
    bpy.context.scene.frame_set(12)
    assert export(path) == {"FINISHED"}
    assert bpy.context.scene.frame_current == 12

    lws = read(path)
    assert (lws.first_frame, lws.last_frame, lws.current_frame) == (START, END, 12)
    still = lws.objects[-1]
    assert still.name == "test_objects"
    assert {len(x.keys) for x in still.channels.values()} == {1}
    reimport(path)
    # The film of a camera and the size of a lamp aren't part of the scale.
    compare(before, record(get_matrices))


def test_without_animation(path):
    ob = add("Null")
    animate(ob, "location", (5, (0, 0, 0)), (15, (10, 0, 0)), (30, (0, 0, 0)))
    bpy.context.scene.frame_set(15)
    export(path, ANIMATION=False)
    item = read(path).objects[0]
    assert {len(x.keys) for x in item.channels.values()} == {1}
    assert item.motion(0)[0] == pytest.approx((10, 0, 0))


def test_scale_that_becomes_zero(path):
    """There is no rotation in that frame, it keeps the one from before."""
    ob = add("Null")
    ob.rotation_euler = (0.1, 0.2, 0.3)
    animate(ob, "scale", (5, (1, 1, 1)), (15, (0, 0, 0)), (30, (1, 1, 1)))
    export(path)
    channels = read(path).objects[0].channels
    for i in (3, 4, 5):
        assert len(channels[i].keys) == 1
    assert channels[6].evaluate(15 * 1.001 / 24) == pytest.approx(0, abs=1e-6)


def get_lights(objects):
    return [
        x
        for name in ("Sun", "Spot", "Area", "Bulb")
        for data in [objects[name].data]
        for x in (data.energy, *data.color, getattr(data, "spot_size", 0.0))
    ]


def test_values(path):
    """The lights and the zoom can change as well."""
    sun, spot, area, bulb = (
        bpy.data.lights.new(name, kind)
        for name, kind in (
            ("Sun", "SUN"),
            ("Spot", "SPOT"),
            ("Area", "AREA"),
            ("Bulb", "POINT"),
        )
    )
    for light in (sun, spot, area, bulb):
        add(light.name, light)
    animate(sun, "energy", (5, 1.0), (30, 4.0))
    animate(spot, "spot_size", (5, 0.5), (30, 1.5))
    animate(area, "energy", (5, 0.0), (15, 200.0), (30, 50.0))
    animate(area, "size", (5, 1.0), (30, 3.0))
    animate(bulb, "color", (5, (1, 0, 0)), (30, (0, 0.5, 1)))
    camera = bpy.data.cameras.new("Eye")
    add("Eye", camera)
    animate(camera, "lens", (5, 20.0), (30, 90.0))

    def get_all(objects):
        lamp, eye = objects["Area"], objects["Eye"].data
        width = lamp.data.size * lamp.matrix_world.to_scale().x
        # The film can be another one.
        zoom = eye.lens / (
            eye.sensor_height if eye.sensor_fit == "VERTICAL" else 36 * 9 / 16
        )
        return [*get_lights(objects), width, zoom]

    before = record(get_all)
    bpy.context.scene.frame_set(5)
    assert export(path) == {"FINISHED"}
    lws = read(path)
    items = {x.name: x for x in lws.lights}
    # The strongest light has an intensity of 1.
    keys = items["Area"].envelopes["LightIntensity"][0].keys
    assert max(x[1] for x in keys) == pytest.approx(1)
    assert "LightIntensity" not in items["Bulb"].envelopes
    assert items["Bulb"].intensity == pytest.approx(1)
    reimport(path)
    for a, b in zip(before, record(get_all), strict=True):
        assert a == pytest.approx(b, rel=1e-3, abs=1e-3)


@pytest.mark.parametrize("current", [5, 15])
def test_visibility(path, current):
    """An object can be hidden in the frame that is shown now."""
    add("Null")
    box, lamp = add("Box", add_mesh("Box")), add(
        "Lamp", bpy.data.lights.new("L", "SUN")
    )
    other = add("Other", add_mesh("Other"))
    animate(box, "location", (5, (0, 0, 0)), (30, (25, 0, 0)))
    for ob in (box, lamp):
        for name in ("hide_render", "hide_viewport"):
            animate(ob, name, (5, True), (10, False), (20, True))
    animate(other, "hide_render", (5, False), (12, True))
    bpy.context.scene.frame_set(current)
    export(path)
    assert box.hide_viewport == (current == 5)
    lws = read(path)
    assert [x.kind for x in lws.items] == ["null", "object", "object", "light"]
    reimport(path)

    def get_visible(objects):
        light = objects["Lamp"].data.energy > 0
        return [not objects["Box"].hide_render, light, not objects["Other"].hide_render]

    expected = [[10 <= x < 20, 10 <= x < 20, x < 12] for x in range(START, END + 1)]
    assert record(get_visible) == expected
    (moved,) = record(get_matrices, [15])
    assert moved["Box"].translation.x == pytest.approx(10, abs=5)


def test_shape_keys(path, capfd):
    ob = add("Box", add_mesh("Box"))
    add("Other", add_mesh("Other"))
    ob.shape_key_add(name="Basis")
    for name, value in (("Door.Open", 0.0), ("It's half", 0.25), ("Muted", 1.0)):
        key = ob.shape_key_add(name=name)
        key.data[1].co.x += len(name)
        key.value = value
    key.mute = True
    key = ob.shape_key_add(name='With "quotes"')
    key.value = 0.0  # New ones are on in Blender 5.2 and later
    keys = ob.data.shape_keys
    animate(keys.key_blocks[1], "value", (5, 0.0), (15, 1.0), (30, 0.5))

    def get_points(objects):
        graph = bpy.context.evaluated_depsgraph_get()
        mesh = objects["Box"].evaluated_get(graph).to_mesh()
        return {"Box": Matrix([v.co for v in mesh.vertices][:3])}

    before = record(get_points)
    export(path)
    # The scene has no way to write that name.
    out = capfd.readouterr().out
    assert "shape keys with quotes in their name (Box)" in out
    assert "values of shape keys" not in out
    reimport(path)
    assert "there is no morph" not in capfd.readouterr().out
    compare(before, record(get_points))


def test_keys_are_few(path):
    """Only the frames that are needed get a key."""
    ob = add("Null")
    animate(ob, "location", (5, (0, 0, 0)), (15, (10, 0, 0)), (30, (0, 0, 0)))
    if hasattr(ob.animation_data.action, "fcurves"):
        curves = ob.animation_data.action.fcurves
    else:
        bag = ob.animation_data.action.layers[0].strips[0].channelbags[0]
        curves = bag.fcurves
    for curve in curves:
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
    export(path)
    x, y, _ = (read(path).objects[0].channels[i] for i in range(3))
    frames = [round(key[0] * 24 / 1.001, 3) for key in x.keys]
    assert frames == [5, 15, 30]
    assert len(y.keys) == 1
    assert Vector((x.keys[1][1], 0, 0)).x == pytest.approx(10)
