"""Check the items that follow another one in a scene file."""

import math

import bpy
import pytest
from test_animate_lws import envelope, go_to, motion  # type: ignore[import-not-found]

LEADER, FOLLOWER = 0x10000000, 0x10000001


def null(name, **channels):
    return f"AddNullObject {name}\nObjectMotion\n{motion(**channels)}"


def follow(leader, sources, delay=0.0, path_delay=0.0, enabled=1, **changes):
    """Return the lines of the plugin, sources has the channel that each one uses."""
    mask = sum(1 << channel for channel in sources)
    numbers = " ".join(str(sources.get(i, 0)) for i in range(9))
    lines = [
        "Plugin ItemMotionHandler 1 LW_Follower",
        f'"{leader}  1"',
        f'"Channels {mask}  {numbers}"',
        f'"TimeSlip {delay} Randomize 0.0 PathSlip {path_delay} 1"',
    ]
    for i in range(9):
        scale, offset = changes.get(f"c{i}", (1.0, 0.0))
        lines.append(f'"Scale {scale:.4f} Add {offset:.4f}"')
    return "\n".join([*lines, "EndPlugin", f"PluginEnabled {enabled}"])


def drivers(ob):
    return ob.animation_data.drivers if ob.animation_data else []


def test_follow(load):
    objects = load(
        null("Left", x=envelope([(0, 1, 3), (30, 3, 3)]), h=envelope([(0, 0.5, 3)])),
        null("Right", y=envelope([(0, 7, 3)])),
        follow(LEADER, {0: 0, 5: 3}, c0=(-2.0, 1.0), c5=(0.5, 10.0)),
    )
    left, right = objects["Left"], objects["Right"]
    for frame, x in ((0, -1), (15, -3), (30, -5)):
        go_to(frame)
        assert right.location.x == pytest.approx(x, abs=1e-5)
    # What is added to an angle is in degrees.
    assert right.rotation_euler.y == pytest.approx(-(0.25 + math.radians(10)))
    # The other channels keep their own value.
    assert right.location.z == pytest.approx(7)

    # It still follows when the leader is moved in Blender.
    assert all(x.driver.is_simple_expression for x in drivers(right))
    left.rotation_euler.z = -1.0
    left.update_tag()
    bpy.context.view_layer.update()
    assert right.rotation_euler.y == pytest.approx(-(0.5 + math.radians(10)))


def test_same_names(load):
    a, _, c = load(
        null("Door", x=envelope([(0, 1, 3)])),
        null("Door", x=envelope([(0, 2, 3)])),
        null("Door"),
        follow(FOLLOWER, {0: 0}),
    )
    assert (a.location.x, c.location.x) == (1, 2)


def test_chain(load):
    _, _, c = load(
        null("A", x=envelope([(0, 0, 3), (30, 3, 3)])),
        null("B"),
        follow(LEADER, {0: 0}, c0=(2.0, 0.0)),
        null("C"),
        follow(FOLLOWER, {2: 0}, c2=(1.0, 1.0)),
    )
    go_to(30)
    assert c.location.y == pytest.approx(7)


def test_delay(load):
    _, ship = load(
        null("Leader", x=envelope([(0, 0, 3), (30, 3, 3)])),
        null("Ship"),
        follow(LEADER, {0: 0}, delay=0.5, c0=(1.0, 1.0)),
    )
    assert not drivers(ship)
    for frame, x in ((0, 1), (15, 1), (30, 2.5), (45, 4)):
        go_to(frame)
        assert ship.location.x == pytest.approx(x, abs=1e-5)


def test_without_animation(load):
    _, ship = load(
        null("Leader", x=envelope([(0, 0, 3), (30, 3, 3)])),
        null("Ship"),
        follow(LEADER, {0: 0}, delay=0.5),
        frame=30,
        ANIMATION=False,
    )
    assert ship.location.x == pytest.approx(1.5)
    assert ship.animation_data is None


@pytest.mark.parametrize(
    "options, left_out",
    [({"path_delay": 1.5}, True), ({"enabled": 0}, False), ({}, True)],
)
def test_not_followed(load, capfd, options, left_out):
    leader = LEADER if options else 0
    _, ship = load(
        null("Leader", x=envelope([(0, 5, 3)])),
        null("Ship", x=envelope([(0, 2, 3)])),
        follow(leader, {0: 0}, **options),
    )
    assert ship.location.x == 2
    assert ("moved by plugins" in capfd.readouterr().out) == left_out


def test_circle(load):
    a, b = load(
        null("A", x=envelope([(0, 1, 3)])),
        follow(FOLLOWER, {0: 0}),
        null("B", x=envelope([(0, 2, 3)])),
        follow(LEADER, {0: 0}),
    )
    # There is no right answer, as long as it can be imported.
    assert {a.location.x, b.location.x} <= {1, 2}
