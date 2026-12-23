"""LightWave's procedural textures, as Blender nodes.

A pattern is a value from 0 to 1 for each place, it is how much of the texture shows
there. This only needs an output with the place, so it isn't only for surfaces.

The patterns of the noises are not the same in Blender. Their size, the number of
sizes that are on top of each other and about how strong they are is kept.
"""

import struct
from dataclasses import dataclass


@dataclass
class Pattern:
    name: str
    count: int = 1  # Of the sizes that are on top of each other
    contrast: float = 0.0
    roughness: float = 0.5  # How strong the small sizes are
    width: float = 0.0  # Of the lines of a Grid


# For LWO2 files: the layout of the data, and the names of its values.
LAYOUTS = {
    "Fractal Noise": (">Iff", ("count", "contrast", "roughness")),
    "Turbulence": (">Iff", ("count", "contrast", "roughness")),
    "Crumple": (">If", ("count", "roughness")),
    "Grid": (">ff", ("width", "contrast")),
    "Value": (">", ()),
}

# For LWOB files: the attributes with the values.
OLD_FIELDS = {
    "Fractal Noise": {"count": "tip0", "contrast": "tfp0", "roughness": "tfp1"},
    "Fractal Bumps": {"count": "tip0"},
    "Turbulence": {"count": "tip0", "contrast": "tfp0", "roughness": "tfp1"},
    "Crumple": {"count": "tip0", "roughness": "tfp0"},
    "Grid": {"width": "tfp0"},
}


def read_pattern(texture):
    """Return the pattern of a procedural texture, or None if it isn't known."""
    if getattr(texture, "type", None) == "PROC":
        layout, names = LAYOUTS.get(texture.func, (None, ()))
        data = texture.func_data or b""
        if layout is None or len(data) < struct.calcsize(layout):
            return None
        values = dict(zip(names, struct.unpack_from(layout, data), strict=True))
        return Pattern(texture.func, **values)
    fields = OLD_FIELDS.get(getattr(texture, "name", None) or "")
    if fields is None:
        return None
    found = {name: getattr(texture, field, None) for name, field in fields.items()}
    values = {name: value for name, value in found.items() if value is not None}
    return Pattern(texture.name, **values)


def get_gain(pattern):
    """Return how much stronger the noise has to be than that of Blender.

    What LightWave does with the contrast isn't known, these look right.
    """
    if pattern.name == "Fractal Noise":
        return max(2.0 * pattern.contrast, 0.1)
    if pattern.name == "Turbulence":
        return 1.5 / (1.0 - min(max(pattern.contrast, 0.0), 0.95))
    return 1.0


def add_math(tree, operation, a, b):
    """Add a Math node for an output and another one, or a number."""
    node = tree.nodes.new("ShaderNodeMath")
    node.operation = operation
    tree.links.new(a, node.inputs[0])
    if isinstance(b, (int, float)):
        node.inputs[1].default_value = b
    else:
        tree.links.new(b, node.inputs[1])
    return node


def add_grid(tree, pattern, position):
    """Add the nodes of a Grid, it has lines around cubes with a size of 1."""
    nodes = []
    for operation, value in (("FRACTION", 0.0), ("SUBTRACT", 0.5), ("ABSOLUTE", 0.0)):
        node = tree.nodes.new("ShaderNodeVectorMath")
        node.operation = operation
        node.inputs[1].default_value = (value, value, value)
        tree.links.new(position, node.inputs[0])
        position = node.outputs["Vector"]
        nodes.append(node)
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(position, split.inputs["Vector"])
    x, y, z = split.outputs
    first = add_math(tree, "MAXIMUM", x, y)
    second = add_math(tree, "MAXIMUM", first.outputs[0], z)
    line = 0.5 - pattern.width / 2.0
    above = add_math(tree, "GREATER_THAN", second.outputs[0], line)
    return above.outputs[0], [*nodes, split, first, second, above]


def add_pattern(tree, pattern, position):
    """Add the nodes of a pattern, and return the output with its value.

    position is an output with the place, where the texture has a size of 1. The
    output is None if the texture shows everywhere.
    """
    if pattern.name == "Value":
        return None, []
    if pattern.name == "Grid":
        return add_grid(tree, pattern, position)

    crumple = pattern.name == "Crumple"
    kind = "ShaderNodeTexVoronoi" if crumple else "ShaderNodeTexNoise"
    noise = tree.nodes.new(kind)
    noise.inputs["Scale"].default_value = 1.0
    noise.inputs["Detail"].default_value = min(max(pattern.count - 1.0, 0.0), 15.0)
    noise.inputs["Roughness"].default_value = min(max(pattern.roughness, 0.0), 1.0)
    tree.links.new(position, noise.inputs["Vector"])
    if crumple:
        noise.normalize = True
        return noise.outputs["Distance"], [noise]
    gain = get_gain(pattern)
    if gain == 1.0:
        return noise.outputs[0], [noise]
    contrast = tree.nodes.new("ShaderNodeMapRange")
    contrast.inputs["From Min"].default_value = 0.5 - 0.5 / gain
    contrast.inputs["From Max"].default_value = 0.5 + 0.5 / gain
    tree.links.new(noise.outputs[0], contrast.inputs["Value"])
    return contrast.outputs["Result"], [noise, contrast]
