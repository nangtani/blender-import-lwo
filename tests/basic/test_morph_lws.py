"""Check the morphs of a scene file, and what is run by another channel."""

import struct

import bpy
import pytest
from blend_helper import delete_everything
from test_animate_lws import envelope, go_to, motion  # type: ignore[import-not-found]

POINTS = [(0, 0, 0), (1, 0, 0), (1, 1, 0)]


def chunk(name, data):
    return name + struct.pack(">I", len(data)) + data + b"\0" * (len(data) % 2)


def text(name):
    data = name.encode() + b"\0"
    return data + b"\0" * (len(data) % 2)


def write_object(path, points=POINTS, pivot=(0, 0, 0), surface=b"", **morphs):
    """Write an object with a triangle. A morph has how far it moves the last point.

    surface has the subchunks of the surface.
    """
    data = chunk(b"TAGS", text("Default"))
    data += chunk(b"LAYR", struct.pack(">HHfff", 0, 0, *pivot) + text(""))
    data += chunk(b"PNTS", b"".join(struct.pack(">fff", *x) for x in points))
    for name, move in morphs.items():
        name = text(name.replace("__", "."))
        values = struct.pack(">Hfff", 2, *move)
        data += chunk(b"VMAP", b"MORF" + struct.pack(">H", 3) + name + values)
    data += chunk(b"POLS", b"FACE" + struct.pack(">HHHH", 3, 0, 1, 2))
    if surface:
        data += chunk(b"PTAG", b"SURF" + struct.pack(">HH", 0, 0))
        data += chunk(b"SURF", text("Default") + text("") + surface)
    path.write_bytes(chunk(b"FORM", b"LWO2" + data))


def add(name, *lines, **channels):
    return "\n".join(
        [f"LoadObjectLayer 1 {name}.lwo", "ObjectMotion", motion(**channels), *lines]
    )


def mixer(*lines, enabled=1):
    start = "Plugin DisplacementHandler 1 LW_MorphMixer"
    return "\n".join([start, *lines, "EndPlugin", f"PluginEnabled {enabled}"])


def new_morph(name, keys):
    return "\n".join(["{ KeyedMorph", f'  "{name}"', keys, "}"])


def keys_of(ob):
    return ob.data.shape_keys.key_blocks


def last_point(ob):
    """Return where the last point is, with the shape keys."""
    graph = bpy.context.evaluated_depsgraph_get()
    return tuple(ob.evaluated_get(graph).data.vertices[-1].co)


def test_object_file(tmp_path):
    """Morphs are off if there is no scene that uses them."""
    delete_everything()
    write_object(tmp_path / "Ship.lwo", Open=(0, 0, 2), Close=(1, 0, 0))
    bpy.ops.import_scene.lwo(filepath=str(tmp_path / "Ship.lwo"))
    ship = bpy.data.objects["Ship"]
    assert [x.value for x in keys_of(ship)][1:] == [0, 0]
    assert last_point(ship) == (1, 0, 1)


def test_new_mixer(load, tmp_path):
    write_object(tmp_path / "Ship.lwo", Doors__Open=(0, 0, 2), Unused=(5, 5, 5))
    ship = load(
        add("Ship"),
        mixer(
            '"NEW"',
            "-100",
            '"Open"',
            '"Doors.Open"',
            "0",
            "1",
            new_morph("Doors.Open", envelope([(0, 0, 3), (30, 1.5, 3)])),
        ),
        frame=15,
    )["Ship"]
    key = keys_of(ship)["Doors.Open"]
    assert key.value == pytest.approx(0.75)
    assert last_point(ship) == pytest.approx((1, 1.5, 1), abs=1e-5)
    # The slider has to go as far as the animation does.
    go_to(30)
    assert key.value == pytest.approx(1.5)
    assert last_point(ship) == pytest.approx((1, 3, 1), abs=1e-5)


def test_old_mixer(load, tmp_path):
    write_object(tmp_path / "Head.lwo", Mouth__Open=(1, 0, 0), Open=(0, 1, 0))
    head = load(
        add("Head"),
        mixer(
            "2",
            "1",
            "{ MorfForm",
            '  "Open"',
            "  -0.5",
            "}",
            "{ Group",
            "  1",
            '  "Mouth"',
            "}",
            "{ MorfForm",
            '  "Open"',
            "  0",
            envelope([(0, 0.25, 3)]),
            "}",
        ),
    )["Head"]
    assert keys_of(head)["Open"].value == -0.5
    assert keys_of(head)["Mouth.Open"].value == 0.25
    assert head.data.shape_keys.animation_data is None


def test_same_object_twice(load, tmp_path):
    """Each one has its own values, but the shape keys belong to the mesh."""
    write_object(tmp_path / "Ship.lwo", Open=(0, 0, 1))
    for enabled in (1, 0):
        objects = load(
            add("Ship"),
            mixer(new_morph("Open", envelope([(0, 0.5, 3)]))),
            add("Ship"),
            mixer(new_morph("Open", envelope([(0, 1, 3)])), enabled=enabled),
        )
        a, b = objects
        assert keys_of(a)["Open"].value == 0.5
        assert keys_of(b)["Open"].value == enabled
        bpy.data.collections.remove(bpy.data.collections["test"])


def test_missing_morph(load, tmp_path, capfd):
    write_object(tmp_path / "Ship.lwo")
    ship = load(add("Ship"), mixer(new_morph("Gone", envelope([(0, 1, 3)]))))["Ship"]
    assert ship.data.shape_keys is None
    assert "there is no morph 'Gone'" in capfd.readouterr().out


def test_target(load, tmp_path):
    """An object can morph into another one, wherever that is."""
    points = [(0, 0, 0), (1, 0, 0), (3, 1, 2)]
    write_object(tmp_path / "Up.lwo", pivot=(1, 0, 0))
    write_object(tmp_path / "Down.lwo", points, pivot=(0, 0, 5))
    keys = envelope([(0, 0, 3), (30, 1, 3)])
    objects = load(
        add("Down", "PivotPosition 0 0 5", x=envelope([(0, 9, 3)])),
        add(
            "Up",
            "PivotPosition 1 0 0",
            f"MorphAmount (envelope)\n{keys}",
            "MorphTarget 1",
            "MorphSurfaces 0",
        ),
        add("Up", "MorphTarget 1"),
    )
    up = objects["Up"]
    assert last_point(up) == pytest.approx((0, 0, 1), abs=1e-5)
    go_to(15)
    assert last_point(up) == pytest.approx((1, 1, 1), abs=1e-5)
    go_to(30)
    assert last_point(up) == pytest.approx((2, 2, 1), abs=1e-5)
    # Without an amount there is nothing to do.
    assert objects["Up.001"].data.shape_keys is None


def test_old_target(load, tmp_path):
    write_object(tmp_path / "Up.lwo")
    write_object(tmp_path / "Down.lwo", [(0, 0, 0), (1, 0, 0), (3, 1, 2)])
    still = "ObjectMotion (unnamed)\n9\n1\n0 0 0 0 0 0 1 1 1\n0 0 0 0 0"
    up = load(
        f"LoadObject Down.lwo\n{still}",
        f"LoadObject Up.lwo\n{still}\nMetamorph 0.500000\nMorphTarget 1",
        version=1,
    )["Up"]
    assert last_point(up) == pytest.approx((2, 1, 1), abs=1e-5)


def cycler(keys, low, high, start, end, channel="Position.Y"):
    lines = ["  { ChannelHandler", '    "LW_Cycler"', "    0"]
    lines += [f"    {x}" for x in (low, high, start, end)]
    lines += ['    "Control"', f'    "{channel}"', "    2", "    10000000", "  }"]
    return "\n".join([keys.removesuffix("\n}"), *lines, "}"])


@pytest.mark.parametrize("use_animation", [True, False])
def test_cycler(load, tmp_path, use_animation):
    write_object(tmp_path / "Pad.lwo", Closed=(0, 0, 1))
    keys = cycler(envelope([(20, 1, 3), (30, 0, 3)]), 0, 3, 0, 30)
    objects = load(
        "AddNullObject Control",
        f"ObjectMotion\n{motion(y=envelope([(0, 2.5, 3)]))}",
        add("Pad"),
        mixer(new_morph("Closed", keys)),
        "AddLight",
        "LightName Lamp",
        "LightMotion",
        motion(),
        "LightIntensity (envelope)",
        cycler(envelope([(0, 0, 3), (10, 10, 3)]), 0, 5, 0, 10),
        "LightType 0",
        ANIMATION=use_animation,
    )
    key = keys_of(objects["Pad"])["Closed"]
    assert key.value == pytest.approx(0.5)
    if not use_animation:
        return
    # It depends on the control and not on the time.
    go_to(30)
    assert key.value == pytest.approx(0.5)
    lamp = objects["Lamp"].data
    before = lamp.energy
    for y, value in ((0, 1), (2, 1), (3, 0), (4, 0)):
        objects["Control"].location.z = y
        objects["Control"].update_tag()
        bpy.context.view_layer.update()
        assert key.value == pytest.approx(value, abs=1e-5)
        assert lamp.energy == pytest.approx(before * y / 2.5, abs=1e-5)
