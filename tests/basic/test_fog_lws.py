"""Check the fog of a scene file."""

import math
import struct

import bpy
import pytest
from test_animate_lws import envelope, motion  # type: ignore[import-not-found]
from test_morph_lws import add, write_object  # type: ignore[import-not-found]

WALL = [(-9, -9, 0), (0, 18, 0), (9, -9, 0)]
OPAQUE = b"DIFF" + struct.pack(">Hfh", 6, 1.0, 0)
SKY = ["SolidBackdrop 0", "ZenithColor 0 0 1", "SkyColor 1 0 0", "SkySqueezeAmount 1"]


def fog(end, color="0.2 0.4 0.8", kind=1, backdrop=0, start=0, amount=1):
    return "\n".join(
        [
            f"FogType {kind}",
            f"FogMinDistance {start}",
            f"FogMaxDistance {end}",
            "FogMinAmount 0",
            f"FogMaxAmount {amount}",
            f"FogColor {color}",
            f"BackdropFog {backdrop}",
        ]
    )


@pytest.fixture
def look(load, tmp_path):
    """Return a function that renders a scene with a dark wall, 5 m from the camera."""
    scene = bpy.context.scene
    before = scene.render.engine, scene.view_settings.view_transform

    def run(*settings, wall=(), surface=OPAQUE, pitch=0.0, samples=1):
        for ob in list(bpy.data.objects):
            bpy.data.objects.remove(ob)
        write_object(tmp_path / "Wall.lwo", WALL, surface=surface)
        load(
            add("Wall", *wall, z=envelope([(0, 5, 3)])),
            "AddCamera",
            "CameraName Camera",
            "CameraMotion",
            motion(p=envelope([(0, pitch, 3)])),
            "ZoomFactor 200",
            "AmbientIntensity 0",
            *settings,
        )
        scene.render.engine = "CYCLES"
        scene.cycles.samples = samples
        scene.cycles.use_denoising = False
        scene.render.resolution_x = scene.render.resolution_y = 4
        scene.render.image_settings.file_format = "OPEN_EXR"
        scene.render.filepath = str(tmp_path / "out.exr")
        scene.view_settings.view_transform = "Raw"
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(scene.render.filepath)
        pixels = image.pixels[:3]
        bpy.data.images.remove(image)
        bpy.data.collections.remove(bpy.data.collections["test"])
        return pytest.approx(pixels, abs=2e-3 if 1 == samples else 0.05)

    yield run
    scene.render.engine, scene.view_settings.view_transform = before
    scene.world = None


@pytest.mark.parametrize(
    "settings, amount",
    [
        ({"end": 10}, 0.5),
        ({"end": 4}, 1),
        ({"end": 4, "amount": 0.25}, 0.25),
        ({"start": 6, "end": 10}, 0),
        ({"start": 4, "end": 8}, 0.25),
        ({"end": 10, "kind": 0}, 0),
    ],
)
def test_distance(look, settings, amount):
    assert [x * amount for x in (0.2, 0.4, 0.8)] == look(fog(**settings))


@pytest.mark.parametrize("pitch", [-0.2, -0.5])
def test_backdrop(look, pitch):
    """Something that is far away has the color of what is behind it."""
    sky = look(*SKY, wall=["ItemActive 0"], pitch=pitch).expected
    assert sky[0] > 0.1 and sky[2] > 0.1
    assert sky == look(*SKY, fog(4, backdrop=1), pitch=pitch)
    # It is further away at an angle.
    amount = 0.5 / math.cos(pitch)
    assert [x * amount for x in sky] == look(*SKY, fog(10, backdrop=1), pitch=pitch)


def test_unaffected(look):
    assert (0, 0, 0) == look(fog(10), wall=["UnaffectedByFog 1"])


def test_transparent(look):
    """There is no fog on what can't be seen."""
    clear = b"TRAN" + struct.pack(">Hfh", 6, 1.0, 0)
    assert (0, 1, 0) == look("BackdropColor 0 1 0", fog(4), surface=clear)
    clear += b"REFL" + struct.pack(">Hfh", 6, 0.5, 0)
    assert (0, 1, 0) == look("BackdropColor 0 1 0", fog(4), surface=clear)
    half = b"TRAN" + struct.pack(">Hfh", 6, 0.5, 0)
    assert (0.5, 0.5, 0) == look(
        "BackdropColor 0 1 0", fog(4, "1 0 0"), surface=half, samples=256
    )


def test_nonlinear(look, capfd):
    look(fog(10, kind=2))
    assert "Nonlinear fog" in capfd.readouterr().out
