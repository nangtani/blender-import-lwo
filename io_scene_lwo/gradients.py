"""Make the nodes of the gradients in the texture layers of LightWave surfaces.

A gradient gives a color, or a value, for something that is different at each point of
the object, such as the angle to the camera or a weight map.
"""

import math
from dataclasses import dataclass

from .patterns import add_math

# The opacity type of a layer that cuts out the one below it
ALPHA = 5

# The channels that have colors. On the others only the first number of a key is used,
# the second and third one can be anything.
COLOR_CHANNELS = ("COLR", "Luminous Color")

# How a key is reached from the one before it. Files have a spline as 1, that starts
# and ends slowly.
LINEAR, SPLINE, STEP = range(3)
INTERPOLATIONS = {LINEAR: "LINEAR", SPLINE: "EASE", STEP: "CONSTANT"}

# The most colors that a Color Ramp node can have
MAX_STOPS = 32
# How many extra ones a spline gets, if it is made from straight lines
SPLINE_STOPS = 3
# The space between two colors at the same place, as a part of the ramp
GAP = 1e-4


@dataclass
class Gradient:
    """The input of a gradient, and its keys.

    Each key is (input, red, green, blue, opacity), in the order of the input. modes
    has how each of them is reached, for the first one it isn't used.
    """

    parameter: str
    item: str
    keys: list[tuple[float, ...]]
    modes: list[int]

    @property
    def name(self):
        return f"{self.parameter} Gradient"


def read_gradient(texture):
    """Return the gradient of a texture layer, or None if its input isn't known.

    The bumps, the angle to a light and the distance to an object aren't known to a
    material in Blender.
    """
    if getattr(texture, "type", None) != "GRAD" or not texture.fkey:
        return None
    parameter = texture.pnam or ""
    if parameter not in INPUTS:
        return None
    if parameter == "Previous Layer" and texture.opactype == ALPHA:
        # It would be cut out by its own colors, no file was seen that has this.
        return None

    has_colors = texture.channel in COLOR_CHANNELS
    modes = list(texture.ikey or ())
    modes += [LINEAR] * (len(texture.fkey) - len(modes))
    found = []
    for (place, color), mode in zip(texture.fkey, modes, strict=False):
        values = color[:3] if has_colors else color[:1] * 3
        key = (place, *values, color[3])
        if all(math.isfinite(x) for x in key):
            found.append((key, mode if mode in INTERPOLATIONS else LINEAR))
    if not found:
        return None
    found.sort(key=lambda x: x[0][0])
    keys = [key for key, _ in found]
    if texture.opactype == ALPHA:
        # What isn't opaque doesn't cut out anything.
        keys = [(x, *(1.0 - a * (1.0 - c) for c in rgb), 1.0) for x, *rgb, a in keys]
    return Gradient(parameter, texture.inam or "", keys, [mode for _, mode in found])


def add_previous(tree, gradient, below, color):
    """Add the node for how bright the layer below is, or the plain color."""
    brightness = tree.nodes.new("ShaderNodeRGBToBW")
    if below is None:
        brightness.inputs[0].default_value = color
    else:
        tree.links.new(below, brightness.inputs[0])
    return brightness.outputs[0], [brightness]


def add_incidence(tree, gradient, below, color):
    """Add the nodes for the angle to the camera.

    It is 0 at the edge of an object, and 90 where it faces the camera.
    """
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    facing = tree.nodes.new("ShaderNodeVectorMath")
    facing.operation = "DOT_PRODUCT"
    tree.links.new(geometry.outputs["Normal"], facing.inputs[0])
    tree.links.new(geometry.outputs["Incoming"], facing.inputs[1])
    size = add_math(tree, "ABSOLUTE", facing.outputs["Value"], 0.0)
    limit = add_math(tree, "MINIMUM", size.outputs[0], 1.0)
    angle = add_math(tree, "ARCSINE", limit.outputs[0], 0.0)
    degrees = add_math(tree, "DEGREES", angle.outputs[0], 0.0)
    return degrees.outputs[0], [geometry, facing, size, limit, angle, degrees]


def add_slope(tree, gradient, below, color):
    """Add the nodes for how steep the surface is.

    It is 0 for level ground and 1 for a wall. The values between those aren't
    documented, so they are a guess.
    """
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(geometry.outputs["Normal"], split.inputs[0])
    slope = add_math(tree, "MULTIPLY_ADD", split.outputs["Z"], -1.0)
    slope.inputs[2].default_value = 1.0
    return slope.outputs[0], [geometry, split, slope]


def add_distance(tree, gradient, below, color):
    """Add the node for the distance to the camera."""
    camera = tree.nodes.new("ShaderNodeCameraData")
    return camera.outputs["View Distance"], [camera]


def add_weight(tree, gradient, below, color):
    """Add the node for a weight map, it is 0 for an object that doesn't have it."""
    weight = tree.nodes.new("ShaderNodeAttribute")
    if gradient.item != "(none)":
        weight.attribute_name = gradient.item
    return weight.outputs["Fac"], [weight]


# The inputs that are used, by their name in the file
INPUTS = {
    "Previous Layer": add_previous,
    "Incidence Angle": add_incidence,
    "Slope": add_slope,
    "Distance to Camera": add_distance,
    "Weight Map": add_weight,
}


def get_stops(gradient):
    """Return the interpolation of a Color Ramp, and its colors.

    The places go from 0 at the first key to 1 at the last one. Blender has a single
    interpolation for all of the colors, so more of them are added if the keys have
    different ones.
    """
    keys, modes = gradient.keys[:MAX_STOPS], gradient.modes[:MAX_STOPS]
    start = keys[0][0]
    size = (keys[-1][0] - start) or 1.0
    stops = [((key[0] - start) / size, key[1:]) for key in keys]
    used = set(modes[1:]) or {LINEAR}
    if len(used) == 1:
        return INTERPOLATIONS[used.pop()], stops

    extra = min(SPLINE_STOPS, (MAX_STOPS - len(stops)) // (len(stops) - 1))
    found = stops[:1]
    pairs = zip(stops, stops[1:], modes[1:], strict=False)
    for (place, color), (next_place, next_color), mode in pairs:
        if mode == STEP and extra:
            found.append((max(next_place - GAP, place), color))
        elif mode == SPLINE:
            for i in range(1, extra + 1):
                x = i / (extra + 1)
                part = x * x * (3.0 - 2.0 * x)
                between = zip(color, next_color, strict=True)
                mixed = tuple(a + (b - a) * part for a, b in between)
                found.append((place + (next_place - place) * x, mixed))
        found.append((next_place, next_color))
    return "LINEAR", found


def add_gradient_layer(tree, gradient, below, color):
    """Add the nodes of a gradient, and return the outputs with its color and opacity.

    below is the output of the layer under this one, or None if that is the color.
    The opacity is None if it is opaque.
    """
    value, row = INPUTS[gradient.parameter](tree, gradient, below, color)
    start, end = gradient.keys[0][0], gradient.keys[-1][0]
    if end > start and (start, end) != (0.0, 1.0):
        place = tree.nodes.new("ShaderNodeMapRange")
        place.inputs["From Min"].default_value = start
        place.inputs["From Max"].default_value = end
        tree.links.new(value, place.inputs["Value"])
        value = place.outputs["Result"]
        row.append(place)

    ramp = tree.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation, stops = get_stops(gradient)
    elements = ramp.color_ramp.elements
    while len(elements) > 1:
        elements.remove(elements[-1])
    for i, (position, values) in enumerate(stops):
        element = elements.new(position) if i else elements[0]
        element.position = position
        element.color = values
    tree.links.new(value, ramp.inputs[0])
    row.append(ramp)
    opaque = all(key[4] == 1.0 for key in gradient.keys)
    return ramp.outputs["Color"], None if opaque else ramp.outputs["Alpha"], row
