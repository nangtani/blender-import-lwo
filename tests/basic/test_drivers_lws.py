"""Check the drivers that are made from the expressions in a scene file."""

import math

import bpy
import pytest
from test_animate_lws import envelope, go_to, motion  # type: ignore[import-not-found]

COS = "2*(1-cos([MC.Turn]*0.01745))"


def linked(name, *keys):
    """An envelope with an expression."""
    lines = envelope(list(keys) or [(0, 0, 3)]).split("\n")
    link = ["{ ChannelHandler", '".EnvExprLink"', "0", "1", f'"{name}"', "}"]
    return "\n".join([*lines[:-1], *link, "}"])


def null(name, **channels):
    return f"AddNullObject {name}\nObjectMotion\n{motion(**channels)}"


def library(**expressions):
    lines = [f'Expression "{k}" "{v}" 0' for k, v in expressions.items()]
    return "\n".join(["GraphEditorData", "{ GE_Expression_Lib", *lines, "}"])


def slider(*keys):
    return "\n".join(
        [
            "Plugin MasterHandler 1 LW_MasterChannel",
            *("1", "2", '"Turn"', '"MC"'),
            envelope(list(keys)),
            "EndPlugin",
        ]
    )


PANEL = "\n".join(
    [
        "Plugin CustomObjHandler 1 Sliders",
        *("2", "0 0", '"MC"', '"Turn"', "0", "0 35", "0.9 0.3 0.9"),
        "EndPlugin",
    ]
)


def drivers(ob):
    return ob.animation_data.drivers if ob.animation_data else []


def move(ob, name, value):
    ob[name] = value
    ob.update_tag()
    bpy.context.view_layer.update()


def test_slider(load):
    objects = load(
        slider((0, 35, 3)),
        null("Nacelle", x=linked("Move"), b=linked("Turn")),
        null("Panel") + "\n" + PANEL,
        library(Move=COS, Turn="[MC.Turn]*-1"),
    )
    sliders = objects["Sliders"]
    limits = sliders.id_properties_ui("Turn").as_dict()
    assert (sliders["Turn"], limits["soft_min"], limits["soft_max"]) == (35, 0, 35)

    nacelle = objects["Nacelle"]
    assert len(drivers(nacelle)) == 2
    # These also work in a file that isn't trusted.
    assert all(x.driver.is_simple_expression for x in drivers(nacelle))
    for angle in (35, 0, 10):
        move(sliders, "Turn", float(angle))
        # Blender turns the other way.
        assert nacelle.rotation_euler.y == pytest.approx(math.radians(angle), abs=1e-6)
        x = 2 * (1 - math.cos(angle * 0.01745))
        assert nacelle.location.x == pytest.approx(x, abs=1e-6)


def test_animated_slider(load):
    objects = load(
        slider((0, 0, 3), (40, 20, 3)),
        null("Nacelle", y=linked("Move")),
        library(Move="[MC.Turn] <= 10 ? [MC.Turn] : 10"),
    )
    for frame, height in ((0, 0), (10, 5), (20, 10), (40, 10)):
        go_to(frame)
        assert objects["Nacelle"].location.z == pytest.approx(height, abs=1e-5)


def test_other_item(load):
    keys = envelope([(0, 0, 3), (30, 1, 3)])
    objects = load(
        null("Lever", y=keys, p=keys),
        null("Gear", z=linked("Down", (0, 3, 3)), h=linked("Turn")),
        null("Door", x=linked("Chain"), y=linked("Own", (0, 4, 3))),
        library(
            Down="[Lever.Position.Y]*2",
            Turn="[Lever.Rotation.P]",
            Chain="[Gear.Position.Z]+1",
            Own="Value*[Lever.Position.Y]",
        ),
    )
    assert "Sliders" not in objects
    go_to(15)
    gear, door = objects["Gear"], objects["Door"]
    assert gear.location.y == pytest.approx(1)
    assert gear.rotation_euler.z == pytest.approx(-0.5)
    assert door.location.x == pytest.approx(2)
    assert door.location.z == pytest.approx(2)


def test_light(load):
    light = f"AddLight\nLightName Lamp\nLightIntensity (envelope)\n{linked('Power')}"
    objects = load(slider((0, 1, 3)), light, library(Power="[MC.Turn]*0.5"))
    lamp = objects["Lamp"].data
    before = lamp.energy
    assert before > 0
    assert len(drivers(lamp)) == 1
    move(objects["Sliders"], "Turn", 2.0)
    assert lamp.energy == pytest.approx(before * 2)


def test_still(load):
    items = [
        slider((0, 0, 3), (30, 30, 3)),
        null("Nacelle", x=linked("Move"), b=linked("Turn")),
        library(Move=COS, Turn="[MC.Turn]*-1"),
    ]
    objects = load(*items, frame=15, ANIMATION=False)
    assert "Sliders" not in objects
    nacelle = objects["Nacelle"]
    assert not drivers(nacelle)
    assert nacelle.rotation_euler.y == pytest.approx(math.radians(15))


@pytest.mark.parametrize(
    "text", ["[Gone.Position.X]", "1 +", "[Surfaces.Hull.Luminosity]*2"]
)
def test_not_used(load, text):
    keys = [(0, 0, 3), (30, 3, 3)]
    objects = load(null("A", x=linked("X", *keys)), library(X=text))
    # The keys are used.
    assert not drivers(objects["A"])
    go_to(10)
    assert objects["A"].location.x == pytest.approx(1)


def test_too_long(load):
    text = "+".join(["[MC.Turn]*sin([MC.Turn])"] * 20)
    objects = load(
        slider((0, 0, 3), (60, 3, 3)), null("A", x=linked("X")), library(X=text)
    )
    assert not drivers(objects["A"])
    go_to(20)
    assert objects["A"].location.x == pytest.approx(20 * math.sin(1), abs=1e-4)
