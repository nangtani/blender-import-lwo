"""Check the background and the ambient light of a scene file."""

import bpy
import pytest

SKY = (
    "SolidBackdrop 0",
    "ZenithColor 0 0 1",
    "SkyColor 0 1 0",
    "GroundColor 1 0 0",
    "NadirColor 1 1 0",
)


def texture(*lines, kind="ImageMap", opacity=1.0, blend=0):
    """Return the lines of a layer of a texture."""
    settings = [f"{{ {kind}", '"(-128)"', "{ Opacity", str(blend), str(opacity), "0"]
    return ["{ Texture", *settings, "}", "Enable 1", "Negative 0", "}", *lines, "}"]


def environment(*textures, enabled=1):
    lines = [x for lines in textures for x in lines]
    start = ["Plugin EnvironmentHandler 1 LW_TextureEnvironment", "1", "0", "1"]
    end = ["EndPlugin", f"PluginEnabled {enabled}"]
    return [*start, "{ TextureBlock", *lines, "}", *end]


def still(name, projection=2):
    clip = ["{ Image", "{ Clip", "{ Still", f'"{name}"', "}", "}", "}"]
    return [f"Projection {projection}", "Axis 1", *clip, "WrapOptions 1 1"]


@pytest.fixture
def render(tmp_path):
    """Return a function that renders what is in a direction, with Cycles."""
    scene = bpy.context.scene
    before = scene.render.engine, scene.view_settings.view_transform

    def run(direction):
        for ob in list(bpy.data.objects):
            bpy.data.objects.remove(ob)
        camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
        scene.collection.objects.link(camera)
        camera.data.angle = 0.01
        camera.rotation_euler = direction
        scene.camera = camera
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 1
        scene.cycles.use_denoising = False
        scene.render.resolution_x = scene.render.resolution_y = 4
        scene.render.image_settings.file_format = "OPEN_EXR"
        scene.render.filepath = str(tmp_path / "out.exr")
        scene.view_settings.view_transform = "Raw"
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(scene.render.filepath)
        pixels = image.pixels[:3]
        bpy.data.images.remove(image)
        return pixels

    yield run
    scene.render.engine, scene.view_settings.view_transform = before
    scene.world = None


# The rotations of a camera that looks this way
FRONT = (1.5708, 0, 0)
RIGHT = (1.5708, 0, -1.5708)
UP = (3.1416, 0, 0)
DOWN = (0, 0, 0)


def get_light(world):
    """Return the colors of the backgrounds, times their strength."""
    nodes = [x for x in world.node_tree.nodes if "BACKGROUND" == x.type]
    colors = []
    for node in nodes:
        strength = node.inputs["Strength"].default_value
        colors.append([x * strength for x in node.inputs["Color"].default_value[:3]])
    return colors


def test_color_and_ambient(load, render):
    load("AmbientColor 1 0.5 0", "AmbientIntensity 0.5", "BackdropColor 0 0 1")
    world = bpy.context.scene.world
    backdrop, ambient = get_light(world)
    assert backdrop == pytest.approx([0, 0, 1])
    assert ambient == pytest.approx([0.5, 0.25, 0])
    # Only the backdrop is seen.
    assert render(FRONT) == pytest.approx([0, 0, 1], abs=0.02)


def test_old_colors(load):
    load(
        "AmbientColor 255 51 0",
        "AmbIntensity 0.500000",
        "BackdropColor 0 0 255",
        version=1,
    )
    backdrop, ambient = get_light(bpy.context.scene.world)
    assert backdrop == pytest.approx([0, 0, 1])
    assert ambient == pytest.approx([0.5, 0.1, 0])


def test_radiosity(load):
    load("BackdropColor 0 0 1", "EnableRadiosity 1", "RadiosityIntensity 0.5")
    # The backdrop is a light as well.
    colors = get_light(bpy.context.scene.world)
    assert colors[0] == pytest.approx([0, 0, 1])
    assert colors[2] == pytest.approx([0, 0, 0.5])


def test_keep_world(load):
    world = bpy.data.worlds.new("Mine")
    bpy.context.scene.world = world
    load("BackdropColor 0 0 1", SCENE_SETTINGS=False)
    assert bpy.context.scene.world == world


def test_gradient(load, render):
    load(*SKY)
    assert render(UP) == pytest.approx([0, 0, 1], abs=0.02)
    assert render(DOWN) == pytest.approx([1, 1, 0], abs=0.02)
    # Just above and below the horizon
    assert render((1.58, 0, 0))[1] > 0.9
    assert render((1.56, 0, 0))[0] > 0.9


def save_image(path):
    """Save an image with four colors, from left to right."""
    path.parent.mkdir()
    image = bpy.data.images.new("make", 8, 4)
    colors = [(1, 0, 0, 1), (0, 1, 0, 1), (0, 0, 1, 1), (1, 1, 1, 1)]
    image.pixels = [x for _ in range(4) for c in colors for x in (*c, *c)]
    image.filepath_raw = str(path)
    image.file_format = "PNG"
    image.save()
    bpy.data.images.remove(image)


def test_image(load, render, tmp_path):
    save_image(tmp_path / "Images" / "sky.png")
    load(*environment(texture(*still("Images/sky.png"))))
    # It is the image of a ball around the scene, so it's mirrored from the inside.
    # The ends of the image are in front.
    assert render((1.5708, 0, 0.7854)) == pytest.approx([1, 0, 0], abs=0.02)
    assert render((1.5708, 0, -0.7854)) == pytest.approx([1, 1, 1], abs=0.02)


@pytest.mark.parametrize("heading, color", [(0, [0, 0, 1]), (1.5707964, [0, 1, 0])])
def test_image_world(load, render, tmp_path, heading, color):
    save_image(tmp_path / "Images" / "sky.png")
    clip = ("{ Clip", "{ Still", '"Images/sky.png"', "}", "}")
    start = ("Plugin EnvironmentHandler 1 LW_ImageWorld", "1", "0", str(heading))
    load(*start, "0", "1.5", "0.0003", *clip, "EndPlugin")
    # The heading turns the image to the right. It is brighter than the file.
    found = render((1.5708, 0, -0.7854))
    assert found == pytest.approx([x * 1.5 for x in color], abs=0.03)


def test_gradient_of_layer(load, render, tmp_path):
    save_image(tmp_path / "Images" / "sky.png")
    colors = ('ParamName "Previous Layer"', "GradStart 0", "GradEnd 1")
    keys = "KeyFloats 0 0 1 0 1 1 1 0 0 1"
    layers = (
        texture(*still("Images/sky.png")),
        texture(*colors, keys, kind="Gradient"),
    )
    load(*environment(*layers))
    # White gets the color of the last key.
    assert render((1.5708, 0, -0.7854)) == pytest.approx([1, 0, 0], abs=0.03)


def test_left_out(load, capfd):
    crust = texture("{ Func", '"Crust"', "0.1", "}", kind="Procedural")
    other = ("Plugin EnvironmentHandler 2 SkyTracer2", "4", "EndPlugin")
    missing = texture(*still("Images/none.png"))
    load(*environment(crust, missing), *other, "BackdropColor 0 0 1")
    out = capfd.readouterr().out
    assert "Left out of the background: Crust, SkyTracer2" in out
    assert "Images not found: none.png" in out
    # What is left is the color.
    assert get_light(bpy.context.scene.world)[0] == pytest.approx([0, 0, 1])


def test_disabled(load):
    crust = texture(*still("Images/none.png"))
    load(*environment(crust, enabled=0), "BackdropColor 0 0 1")
    nodes = bpy.context.scene.world.node_tree.nodes
    assert not [x for x in nodes if "TEX_IMAGE" == x.type]
