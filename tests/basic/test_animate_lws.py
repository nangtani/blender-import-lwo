"""Check the animation that is made from a scene file."""

import importlib
import math

import bpy
import pytest
from blend_helper import delete_everything
from mathutils import Vector


def envelope(keys, pre=1, post=1):
    """Return the lines of an envelope, with keys of (frame, value, shape, ...)."""
    lines = ["{ Envelope", f"  {len(keys)}"]
    for frame, value, shape, *parameters in keys:
        numbers = (parameters + [0] * 6)[:6]
        lines.append(
            f"  Key {value} {frame / 30} {shape} {' '.join(map(str, numbers))}"
        )
    return "\n".join([*lines, f"  Behaviors {pre} {post}", "}"])


def motion(**channels):
    """Return the motion of an item, each channel has the lines of an envelope."""
    lines = ["NumChannels 9"]
    for i, name in enumerate(("x", "y", "z", "h", "p", "b", "sx", "sy", "sz")):
        default = envelope([(0, 1 if i > 5 else 0, 3)])
        lines += [f"Channel {i}", channels.get(name, default)]
    return "\n".join(lines)


@pytest.fixture
def load(tmp_path):
    """Return a function that writes a scene and imports it."""
    delete_everything()

    def run(*items, frame=0, **options):
        lines = ["LWSC", "3", "", "FirstFrame 0", "LastFrame 60"]
        lines += [f"CurrentFrame {frame}", "FramesPerSecond 30", "", *items]
        path = tmp_path / "test.lws"
        path.write_text("\n".join(lines) + "\n")
        assert bpy.ops.import_scene.lws(filepath=str(path), **options) == {"FINISHED"}
        return bpy.data.collections["test"].objects

    yield run
    delete_everything()


def go_to(frame):
    whole = math.floor(frame)
    bpy.context.scene.frame_set(whole, subframe=frame - whole)


def lws_modules():
    # The name of the addon's package depends on how it was installed.
    package = type(bpy.types.Scene.ch).__module__
    names = ("construct_scene", "lwo_strut.lwsScene")
    return [importlib.import_module(f"{package}.{name}") for name in names]


KEYS = [(0, 1), (10, 3), (25, -2), (40, 0.5)]
SHAPES = {
    "tcb": [(*key, 0, 0.5, -0.3, 0.2) for key in KEYS],
    "hermite": [(*key, 1, 2, -1) for key in KEYS],
    "bezier": [(*key, 2, 1, 3) for key in KEYS],
    "line": [(*key, 3) for key in KEYS],
    "step": [(*key, 4) for key in KEYS],
    "handles": [(*key, 5, -0.1, 0.5, 0.05, 1) for key in KEYS],
    "mixed": [(*key, shape) for key, shape in zip(KEYS, (0, 3, 0, 4), strict=True)],
}


@pytest.mark.parametrize("behavior", range(6))
@pytest.mark.parametrize("shape", SHAPES)
def test_curve(load, tmp_path, shape, behavior):
    """The value is the one that LightWave has, also between and outside the keys."""
    (ob,) = load(
        "AddNullObject Null",
        motion(
            x=envelope(SHAPES[shape], behavior, 1),
            y=envelope(SHAPES[shape], 1, behavior),
        ),
    )
    _, reader = lws_modules()
    lws = reader.lwsScene(str(tmp_path / "test.lws"))
    lws.read()
    (item,) = lws.items
    # Not at the frames where a repeated curve jumps, the rounding differs there.
    for frame in (-54, -20, -7, 0, 3, 9.5, 10, 17, 24.25, 33, 40, 47, 90, 101):
        go_to(frame)
        x, y, _ = item.motion(frame / 30)[0]
        assert ob.location.x == pytest.approx(x, abs=2e-3)
        assert ob.location.z == pytest.approx(y, abs=2e-3)


ANGLES = {
    "h": envelope([(0, 0.3, 0), (30, 2.5, 0), (60, 7, 0)]),
    "p": envelope([(0, -0.5, 0), (60, 1, 0)]),
}
BANK = {"b": envelope([(0, 0, 0), (60, 4, 0)])}


@pytest.mark.parametrize("angles", [ANGLES, {**ANGLES, **BANK}, BANK])
@pytest.mark.parametrize("kind", ["AddNullObject Null", "AddLight", "AddCamera"])
def test_rotation(load, tmp_path, kind, angles):
    (ob,) = load(kind, motion(**angles), "PivotRotation 20 30 40")
    scene, reader = lws_modules()
    lws = reader.lwsScene(str(tmp_path / "test.lws"))
    lws.read()
    (item,) = lws.items
    for frame in range(0, 61, 6):
        go_to(frame)
        pivot = scene.rotation(item.pivot_rotation)
        matrix = pivot @ scene.rotation(item.motion(frame / 30)[1])
        if "Null" not in kind:
            matrix = matrix @ scene.TURN
        for a, b in zip(ob.matrix_world.to_3x3(), matrix.to_3x3(), strict=True):
            assert (a - b).length < 1e-4


def test_only_moving_channels(load):
    """What doesn't change has no curves, and can still be edited."""
    null, _ = load(
        "AddNullObject Null",
        motion(
            sy=envelope([(0, 1, 0), (30, 3, 0)]), x=envelope([(0, 2, 0), (30, 2, 0)])
        ),
        "AddNullObject Still",
        motion(),
    )
    path = null.animation_data.action.name
    assert path.startswith("Null")
    go_to(30)
    assert tuple(null.scale) == pytest.approx((1, 1, 3))
    assert null.location.x == 2
    assert len(bpy.data.actions) == 1


def test_parent(load):
    _, child = load(
        "AddNullObject Parent",
        motion(h=envelope([(0, 0, 3), (30, math.pi, 3)])),
        "AddNullObject Child",
        motion(z=envelope([(0, 1, 3)])),
        "ParentItem 10000000",
    )
    go_to(15)
    assert (child.matrix_world.translation - Vector((1, 0, 0))).length < 1e-4


def test_light_and_camera(load):
    light, camera = load(
        "AddLight",
        motion(),
        "LightIntensity (envelope)",
        envelope([(0, 0, 3), (30, 2, 3)]),
        "LightConeAngle (envelope)",
        # Unlike the setting without an envelope this is in radians.
        envelope([(0, 0.5, 3), (30, 1, 3)]),
        "LightType 2",
        "AddCamera",
        motion(),
        "ZoomFactor (envelope)",
        envelope([(0, 2, 3), (30, 4, 3)]),
        "ApertureHeight 0.02",
    )
    go_to(0)
    assert light.data.energy == 0
    assert light.data.spot_size == pytest.approx(1)
    assert camera.data.lens == pytest.approx(20)
    go_to(15)
    half = light.data.energy
    assert light.data.spot_size == pytest.approx(1.5)
    go_to(30)
    assert half > 0
    assert light.data.energy == pytest.approx(2 * half)
    assert camera.data.lens == pytest.approx(40)


def test_dissolve(load):
    (ob,) = load(
        "AddNullObject Null",
        motion(),
        "ObjectDissolve (envelope)",
        envelope([(0, 1, 3), (10, 1, 3), (20, 0, 3)]),
    )
    hidden = []
    for frame in (0, 10, 11, 40):
        go_to(frame)
        hidden.append((ob.hide_render, ob.hide_viewport))
    assert hidden == [(True, True), (True, True), (False, False), (False, False)]


def test_without_animation(load):
    x = envelope([(0, 0, 3), (30, 3, 3)])
    (ob,) = load("AddNullObject Null", motion(x=x), frame=10, ANIMATION=False)
    assert ob.location.x == pytest.approx(1)
    assert ob.animation_data is None


def test_keep_frame(load):
    x = envelope([(0, 0, 3), (30, 3, 3)])
    (ob,) = load("AddNullObject Null", motion(x=x), frame=10)
    assert bpy.context.scene.frame_current == 10
    assert ob.location.x == pytest.approx(1)


def test_plugins_are_reported(load, capfd):
    lines = ["Plugin ItemMotionHandler 1 LW_Follower", "EndPlugin"]
    load("AddNullObject Null", motion(), *lines)
    assert "1 items are moved by plugins" in capfd.readouterr().out
