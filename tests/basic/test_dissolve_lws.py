"""Check the objects of a scene file that are partly dissolved."""

import struct

import bpy
import pytest
from test_animate_lws import envelope, go_to, motion  # type: ignore[import-not-found]
from test_morph_lws import add, write_object  # type: ignore[import-not-found]

WALL = [(-9, -9, 0), (0, 18, 0), (9, -9, 0)]
OPAQUE = b"DIFF" + struct.pack(">Hfh", 6, 1.0, 0)
HALF = b"TRAN" + struct.pack(">Hfh", 6, 0.5, 0)


def render(tmp_path):
    """Return the color that the camera sees, in Cycles."""
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 256
    scene.cycles.use_denoising = False
    scene.render.resolution_x = scene.render.resolution_y = 4
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.filepath = str(tmp_path / "out.exr")
    scene.view_settings.view_transform = "Raw"
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(scene.render.filepath)
    pixels = image.pixels[:]
    bpy.data.images.remove(image)
    return [sum(pixels[i::4]) / 16 for i in range(3)]


@pytest.fixture
def scene(load, tmp_path):
    """Return a function that loads walls in front of a green background."""
    before = bpy.context.scene.render.engine

    def run(*walls, surface=OPAQUE, settings=(), **options):
        for ob in list(bpy.data.objects):
            bpy.data.objects.remove(ob)
        write_object(tmp_path / "Wall.lwo", WALL, surface=surface)
        return load(
            *(
                add("Wall", *lines, z=envelope([(0, 5 + i, 3)]))
                for i, lines in enumerate(walls)
            ),
            "AddCamera",
            "CameraName Camera",
            "CameraMotion",
            motion(),
            "ZoomFactor 200",
            "AmbientIntensity 0",
            "BackdropColor 0 1 0",
            *settings,
            **options,
        )

    yield run
    bpy.context.scene.render.engine = before
    bpy.context.scene.world = None


def test_partly(scene, tmp_path):
    ob = scene(["ObjectDissolve 0.25"])["Wall"]
    assert ob["Dissolve"] == 0.25
    assert not ob.hide_render
    assert render(tmp_path) == pytest.approx((0, 0.25, 0), abs=0.05)


def test_shared_material(scene, tmp_path):
    """The other object with the material isn't dissolved."""
    front, back, _ = scene(["ObjectDissolve 0.25"], [])
    assert front.data.materials[0] == back.data.materials[0]
    assert "Dissolve" not in back
    assert render(tmp_path) == pytest.approx((0, 0, 0), abs=1e-3)


def test_transparent_with_fog(scene, tmp_path):
    fog = ["FogType 1", "FogMaxDistance 10", "FogMaxAmount 1", "FogColor 1 0 0"]
    scene(["ObjectDissolve 0.5"], surface=HALF, settings=fog)
    # A quarter of the wall is left, and half of that is fog.
    color = render(tmp_path)
    assert color == pytest.approx((0.125, 0.75, 0), abs=0.07)


def test_animated(scene, tmp_path):
    keys = envelope([(0, 0, 3), (30, 1, 3)])
    ob = scene([f"ObjectDissolve (envelope)\n{keys}"])["Wall"]
    for frame, value in ((0, 0), (15, 0.5), (30, 1)):
        go_to(frame)
        assert ob["Dissolve"] == pytest.approx(value)
        assert ob.hide_render == (30 == frame)
    go_to(15)
    assert render(tmp_path) == pytest.approx((0, 0.5, 0), abs=0.07)


def test_without_animation(scene):
    keys = envelope([(0, 0, 3), (30, 1, 3)])
    lines = [f"ObjectDissolve (envelope)\n{keys}"]
    ob = scene(lines, frame=15, ANIMATION=False)["Wall"]
    assert ob["Dissolve"] == pytest.approx(0.5)
    assert ob.animation_data is None


@pytest.mark.parametrize(
    "value",
    ["0", "1", "(envelope)\n" + envelope([(0, 0, 3), (10, 1, 4), (20, 0, 4)])],
)
def test_not_needed(scene, value):
    """Showing or hiding an object doesn't change its material."""
    ob = scene([f"ObjectDissolve {value}"])["Wall"]
    assert "Dissolve" not in ob
    nodes = ob.data.materials[0].node_tree.nodes
    assert not any("MIX_SHADER" == x.type for x in nodes)
