"""Check the points that LightWave renders, like stars."""

import struct

import bpy
import pytest
from test_animate_lws import envelope, motion  # type: ignore[import-not-found]
from test_doubles import chunk, text  # type: ignore[import-not-found]
from test_morph_lws import add  # type: ignore[import-not-found]

# The first two are stars, and the last one isn't in a polygon.
POINTS = [(0, 0, 0), (0.2, 0, 0), (0, 9, 0), (1, 9, 0), (1, 8, 0), (-0.2, 0, 0)]
POLYGONS = [(0,), (1,), (2, 3, 4)]


def write_stars(path, polygons=POLYGONS, colors=((1, 0, 0), (0, 0, 1))):
    data = chunk(b"TAGS", text("A") + text("B"))
    data += chunk(b"LAYR", struct.pack(">HHfff", 0, 0, 0, 0, 0) + text(""))
    data += chunk(b"PNTS", b"".join(struct.pack(">fff", *x) for x in POINTS))
    faces = b"".join(struct.pack(f">H{len(x)}H", len(x), *x) for x in polygons)
    data += chunk(b"POLS", b"FACE" + faces)
    tags = struct.pack(">HHHHHH", 0, 0, 1, 1, 2, 0)
    data += chunk(b"PTAG", b"SURF" + tags)
    for name, color in zip("AB", colors, strict=True):
        values = b"COLR" + struct.pack(">HfffH", 14, *color, 0)
        values += b"LUMI" + struct.pack(">HfH", 6, 1, 0)
        values += b"DIFF" + struct.pack(">HfH", 6, 0, 0)
        data += chunk(b"SURF", text(name) + text("") + values)
    path.write_bytes(chunk(b"FORM", b"LWO2" + data))


def get_balls(ob):
    """Return the place and radius of each star."""
    graph = bpy.context.evaluated_depsgraph_get()
    return [
        (tuple(point.co), point.radius)
        for instance in graph.object_instances
        if instance.is_instance and instance.parent.original == ob
        if "POINTCLOUD" == instance.object.type
        for point in instance.object.data.points
    ]


@pytest.fixture
def scene(load, tmp_path):
    settings = bpy.context.scene.render
    before = settings.engine, settings.resolution_x, settings.resolution_y

    def run(*lines, distance=10, **options):
        for ob in list(bpy.data.objects):
            bpy.data.objects.remove(ob)
        write_stars(tmp_path / "Sky.lwo")
        return load(
            add("Sky", *lines, z=envelope([(0, distance, 3)])),
            "AddCamera",
            "CameraName Camera",
            "CameraMotion",
            motion(),
            "ZoomFactor 10",
            "FrameSize 40 20",
            "AmbientIntensity 0",
            **options,
        )

    yield run
    settings.engine, settings.resolution_x, settings.resolution_y = before
    settings.resolution_percentage = 100
    bpy.context.scene.world = None


@pytest.mark.parametrize("distance", [10, 1000])
@pytest.mark.parametrize("lines, size", [([], 1), (["ParticleThickness 3 3"], 3)])
def test_size(scene, distance, lines, size):
    ob = scene(*lines, distance=distance)["Sky"]
    balls = get_balls(ob)
    assert len(balls) == 2
    # The picture is 2 m high at 10 m, for 20 pixels.
    pixel = 0.01 * distance
    assert balls[0][1] == pytest.approx(pixel * size / 2, rel=1e-3)
    # It has as many pixels in a larger picture.
    bpy.context.scene.render.resolution_percentage = 200
    bpy.context.view_layer.update()
    assert get_balls(ob)[0][1] == pytest.approx(pixel * size / 4, rel=1e-3)


@pytest.mark.parametrize("dissolve", [0, 0.5])
def test_render(scene, tmp_path, dissolve):
    """The stars have the color of their own surface."""
    if dissolve and bpy.app.version < (4, 5):
        pytest.skip("Materials of points can't use a property of the object")
    scene("ParticleThickness 2 2", f"ObjectDissolve {dissolve}")
    settings = bpy.context.scene
    settings.render.engine = "CYCLES"
    settings.cycles.samples = 64
    settings.cycles.use_denoising = False
    settings.render.image_settings.file_format = "OPEN_EXR"
    settings.render.filepath = str(tmp_path / "out.exr")
    settings.view_settings.view_transform = "Raw"
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(settings.render.filepath)
    pixels, width = image.pixels[:], image.size[0]
    bpy.data.images.remove(image)

    def color(x, y):
        """Return the sum of the four pixels around a corner."""
        starts = [4 * (width * (y + j) + x + i) for i in (-1, 0) for j in (-1, 0)]
        return [sum(pixels[s + c] for s in starts) for c in range(3)]

    # A ball covers most of the four pixels.
    red, blue = color(20, 10), color(22, 10)
    assert red[0] == pytest.approx(2.8 * (1 - dissolve), rel=0.15)
    assert blue[2] == pytest.approx(2.8 * (1 - dissolve), rel=0.15)
    assert red[2] < 0.3 and blue[0] < 0.3
    # The point without a polygon isn't shown.
    assert sum(color(18, 10)) < 0.3


def test_without_settings(scene):
    assert get_balls(scene(SCENE_SETTINGS=False)["Sky"])[0][1] > 0


def test_object_file(scene, tmp_path):
    scene()
    bpy.ops.import_scene.lwo(filepath=str(tmp_path / "Sky.lwo"))
    ob = bpy.context.selected_objects[0]
    assert len(get_balls(ob)) == 2
    # The nodes that were only used by the first object of a scene are gone.
    assert all(x.users for x in bpy.data.node_groups if x.name.startswith("Stars"))


def test_clip(scene):
    """EEVEE can show stars that are far away, and near things aren't cut off."""
    scene()
    camera = bpy.context.scene.camera.data
    assert camera.clip_start == pytest.approx(0.1)
    scene(distance=5e6)
    camera = bpy.context.scene.camera.data
    assert camera.clip_end > 5e6
    assert 0.1 < camera.clip_start < 1


def test_left_over_points(tmp_path):
    """A model with a few points that nobody deleted isn't a star field."""
    write_stars(tmp_path / "Ship.lwo", [(0,), (2, 3, 4), (1, 2, 3)])
    bpy.ops.import_scene.lwo(filepath=str(tmp_path / "Ship.lwo"))
    assert "Stars" not in bpy.context.selected_objects[0].modifiers
