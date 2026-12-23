"""Check the bones and the inverse kinematics of a scene file."""

import math
import shutil

import bpy
import pytest
from mathutils import Euler, Matrix, Vector
from test_animate_lws import (  # type: ignore[import-not-found]
    envelope,
    go_to,
    motion,
)
from test_drivers_lws import (  # type: ignore[import-not-found]
    drivers,
    library,
    linked,
    move,
    null,
    slider,
)

BOX = "tests/basic/src/LWO2/box/box0.lwo"
OWNER = "ParentItem 10000000"


def key(value):
    return envelope([(0, value, 3)])


def bone(name, position, *settings, rest=(0, 0, 0), length=1, **channels):
    """A bone, its rest direction is in degrees."""
    for axis, value in zip("xyz", position, strict=True):
        channels.setdefault(axis, key(value))
    for axis, value in zip("hpb", rest, strict=True):
        channels.setdefault(axis, key(math.radians(value)))
    lines = [
        "AddBone",
        f"BoneName {name}",
        "BoneActive 1",
        "BoneRestPosition " + " ".join(map(str, position)),
        "BoneRestDirection " + " ".join(map(str, rest)),
        f"BoneRestLength {length}",
        "BoneMotion",
        motion(**channels),
        *settings,
    ]
    return "\n".join(lines)


def turn(heading=0.0, pitch=0.0, bank=0.0):
    """A rotation with the angles of LightWave, in degrees."""
    angles = [math.radians(-x) for x in (pitch, bank, heading)]
    return Euler(angles, "YXZ").to_matrix().to_4x4()


def is_same(a, b):
    return all((x - y).length < 1e-4 for x, y in zip(a.col, b.col, strict=True))


def get_curves(ob):
    action = ob.animation_data.action
    if hasattr(action, "layers") and action.layers:
        bags = action.layers[0].strips[0].channelbags
        return [curve for bag in bags for curve in bag.fcurves]
    return action.fcurves  # Before Blender 4.4


def get_points(ob):
    mesh = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    return [ob.matrix_world @ x.co for x in mesh.vertices]


@pytest.fixture
def box(tmp_path):
    shutil.copy(BOX, tmp_path / "Box.lwo")
    return f"LoadObjectLayer 1 Box.lwo\nBoneFalloffType 2\nObjectMotion\n{motion()}"


def test_armature(load):
    objects = load(
        null("Leg", x=key(5)),
        bone("Upper", (0, 2, 0), OWNER, rest=(0, 90, 0), length=2),
        bone("Lower", (0, 0, 2), "ParentItem 40000000", rest=(0, -30, 0)),
        bone("Lower", (0, 0, 1), "ParentItem 40010000", "BoneActive 0"),
    )
    rig = objects["Leg Bones"]
    assert rig.parent == objects["Leg"]
    upper, lower, end = rig.data.bones
    assert [x.name for x in (upper, lower, end)] == ["Upper", "Lower", "Lower.001"]
    assert (lower.parent, end.parent) == (upper, lower)
    assert (upper.length, end.use_deform) == (pytest.approx(2), False)
    # A pitch of 90 degrees looks down.
    assert is_same(upper.matrix_local, Matrix.Translation((0, 0, 2)) @ turn(0, 90))
    assert (upper.tail_local - Vector((0, 0, 0))).length < 1e-4
    assert (rig.pose.bones["Lower"].head - Vector((0, 0, 0))).length < 1e-4


@pytest.mark.parametrize("rest", [(0, 0, 0), (0, -82, 0), (30, 0, 0), (20, 50, -10)])
def test_animation(load, rest):
    pitch = envelope([(0, math.radians(rest[1]), 3), (30, 1, 3)])
    heading = envelope([(0, math.radians(rest[0]), 3), (30, -1, 3)])
    channels = {"p": pitch, "y": envelope([(0, 1, 3), (30, 3, 3)])}
    if rest[0]:
        channels["h"] = heading
    pivot = "PivotRotation 10 20 30"
    objects = load(null("A"), bone("B", (0, 1, 0), OWNER, pivot, rest=rest, **channels))
    rig = objects["A Bones"]
    frames = {len(x.keyframe_points) for x in get_curves(rig)}
    # Only the last one can't be done with the keys of LightWave.
    assert (max(frames) == 2) == (rest != (20, 50, -10))
    for frame in (0, 12, 30):
        go_to(frame)
        part = frame / 30
        angles = [math.degrees(math.radians(x) * (1 - part)) for x in rest]
        angles[1] += math.degrees(part)
        angles[0] = angles[0] - math.degrees(part) if rest[0] else rest[0]
        angles[2] = rest[2]
        place = Matrix.Translation((0, 0, 1 + 2 * part))
        expected = place @ turn(10, 20, 30) @ turn(*angles)
        assert is_same(rig.pose.bones["B"].matrix, expected)


def test_driver(load):
    objects = load(
        slider((0, 0, 3)),
        null("Gear"),
        bone("Pad", (0, 1, 0), OWNER, rest=(0, -82, 0), y=linked("Down")),
        bone("Strut", (0, 1, 1), OWNER, rest=(0, -82, 0), p=linked("Turn")),
        null("Lamp", y=linked("Follow"), b=linked("Copy")),
        library(
            Down="1-[MC.Turn]",
            Turn="[MC.Turn]*10-82",
            Follow="[Gear.Pad.Position.Y]*2",
            Copy="[Gear.Strut.Rotation.P]",
        ),
    )
    rig, lamp = objects["Gear Bones"], objects["Lamp"]
    assert (len(drivers(rig)), len(drivers(lamp))) == (2, 2)
    for value in (0.0, 2.0):
        move(objects["Sliders"], "Turn", value)
        pad = Matrix.Translation((0, 0, 1 - value)) @ turn(0, -82)
        strut = Matrix.Translation((0, 1, 1)) @ turn(0, value * 10 - 82)
        assert is_same(rig.pose.bones["Pad"].matrix, pad)
        assert is_same(rig.pose.bones["Strut"].matrix, strut)
        assert lamp.location.z == pytest.approx(2 * (1 - value), abs=1e-5)
        angle = -math.radians(value * 10 - 82)
        assert lamp.rotation_euler.y == pytest.approx(angle, abs=1e-5)


def test_points(load, box):
    # The box is around the origin, the bones are above and below it.
    objects = load(
        box,
        bone("Top", (0, 0.5, -0.5), OWNER, x=envelope([(0, 0, 3), (30, 1, 3)])),
        bone("Bottom", (0, -0.5, -0.5), OWNER),
    )
    ob = objects["Box"]
    assert [x.type for x in ob.modifiers][0] == "ARMATURE"
    before = get_points(ob)
    assert all(
        (a - ob.matrix_world @ b.co).length < 1e-5
        for a, b in zip(before, ob.data.vertices, strict=True)
    )
    go_to(30)
    # The weight is 1 over the square of the distance, these are at 0.5 and 1.118.
    near, far = 1 / 0.25, 1 / 1.25
    for a, b in zip(before, get_points(ob), strict=True):
        weight = (near if a.z > 0 else far) / (near + far)
        assert (b - a - Vector((weight, 0, 0))).length < 1e-4


def test_far_points(load, box):
    # LightWave doesn't move points with a very low weight.
    objects = load(
        box.replace("Type 2", "Type 9"),
        bone("A", (0, 0, 20), OWNER, x=envelope([(0, 0, 3), (30, 1, 3)])),
    )
    before = get_points(objects["Box"])
    go_to(30)
    after = get_points(objects["Box"])
    assert all((a - b).length < 1e-5 for a, b in zip(before, after, strict=True))
    assert "Anchor" in objects["Box Bones"].data.bones


def leg(*settings, goal=(0, 0.5, 1)):
    """Two objects that are 1 long, and a foot with a goal."""
    x, y, z = goal
    return [
        null("Goal", x=key(x), y=key(y), z=key(z), h=key(0.5)),
        null("Hip", y=key(2)),
        "PController 3",
        null("Knee", z=key(1), p=key(0.2)),
        "ParentItem 10000001",
        "PController 3",
        "PLimits 5 170",
        null("Foot", z=key(1)),
        "ParentItem 10000002",
        "GoalItem 10000000",
        "FullTimeIK 1",
        *settings,
    ]


def test_ik(load):
    objects = load(*leg())
    go_to(0)
    foot, goal = (objects[x].matrix_world.translation for x in ("Foot", "Goal"))
    assert (foot - goal).length < 1e-3
    # It bends in the direction that the limits have.
    assert -math.radians(170) < objects["Knee"].rotation_euler.x < -math.radians(5)
    # Nothing moves, so there are no keys.
    assert not any(x.animation_data for x in objects)


def test_ik_out_of_reach(load):
    objects = load(*leg(goal=(0, 2, 9)))
    go_to(0)
    # As far as the limit of the knee lets it
    assert objects["Knee"].rotation_euler.x == pytest.approx(-math.radians(5), abs=1e-3)
    assert objects["Foot"].matrix_world.translation.y > 1.99


@pytest.mark.parametrize("use_animation", [True, False])
def test_moving_goal(load, use_animation):
    items = leg("MatchGoalOrientation 1")
    items[0] = null("Goal", y=key(0.5), z=envelope([(0, 1, 3), (30, 0.2, 3)]), h=key(1))
    objects = load(*items, frame=30, ANIMATION=use_animation)
    for frame in (0, 17, 30) if use_animation else (30,):
        go_to(frame)
        foot, goal = objects["Foot"].matrix_world, objects["Goal"].matrix_world
        assert is_same(foot, goal) or (
            (foot.translation - goal.translation).length < 1e-3
            and foot.to_quaternion().rotation_difference(goal.to_quaternion()).angle
            < 1e-3
        )


def test_ik_off(load):
    items = [x for x in leg() if x != "FullTimeIK 1"]
    objects = load(*items)
    assert objects["Knee"].rotation_euler.x == pytest.approx(-0.2)


def test_ik_anchor(load):
    items = leg()
    items.insert(3, "IKAnchor 1")
    objects = load(*items)
    # Only the knee turns.
    assert objects["Hip"].rotation_euler.x == 0
    assert objects["Knee"].rotation_euler.x != pytest.approx(-0.2)


def test_ik_bones(load):
    objects = load(
        null("Body"),
        bone("Hip", (0, 2, 0), OWNER, "PController 3"),
        bone("Knee", (0, 0, 1), "ParentItem 40000000", "PController 3", p=key(0.3)),
        bone(
            "Foot",
            (0, 0, 1),
            "ParentItem 40010000",
            "GoalItem 10000001",
            "FullTimeIK 1",
        ),
        null("Goal", y=envelope([(0, 0.5, 3), (30, 1, 3)]), z=key(0.5)),
    )
    rig = objects["Body Bones"]
    for frame in (0, 15, 30):
        go_to(frame)
        goal = objects["Goal"].matrix_world.translation
        assert (rig.pose.bones["Foot"].head - goal).length < 1e-3
