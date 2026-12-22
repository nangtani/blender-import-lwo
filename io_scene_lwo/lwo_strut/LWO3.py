import copy
import struct

from .LWO2 import LWO2, block_data
from .lwoBase import _obj_surf, _surf_texture
from .lwoChunk import ANON, LWO3Block, read_string
from .lwoFields import SURF_FIELDS, decode, set_envelopes, set_field


class _obj_surf3(_obj_surf):
    __slots__ = _obj_surf.__slots__ + (
        "material",
        "roughness",
        "metallic",
        "lumi_colr",
        "nodes",
    )
    DETAILS = (*_obj_surf.DETAILS, "base_values")

    def __init__(self):
        super().__init__()
        self.side = 0
        self.material = None  # Type of the material node, "Standard" etc.
        # Values that only the physically based materials have, otherwise None
        self.roughness = None
        self.metallic = None
        self.lumi_colr = None  # Luminous Color
        self.nodes = None
        # Values that are kept outside the nodes, by block name: {"COLR": ...}
        self.base_values = {}


class LWO3(LWO2):
    """
    Read version 3 file, LW 2018+.

    The geometry chunks are the same as in LWO2. The surfaces and clips are
    not, their values are held in a tree of nested blocks.
    """

    # For each type of material node, its attributes: the surface value that
    # each one sets, and the channel that its textures belong to. Attributes
    # that LWO2 doesn't have use their own name as the channel. Everything
    # else that was read stays in the values of the node.
    MATERIALS = {
        "Standard": {
            "Color": ("colr", "COLR"),
            "Luminosity": ("lumi", "LUMI"),
            "Diffuse": ("diff", "DIFF"),
            "Specular": ("spec", "SPEC"),
            "Glossiness": ("glos", "GLOS"),
            "Reflection": ("refl", "REFL"),
            "Reflection Blur": ("rblr", "RBLR"),
            "Transparency": ("tran", "TRAN"),
            "Refraction Index": ("rind", "RIND"),
            "Refraction Blur": ("tblr", "TBLR"),
            "Translucency": ("trnl", "TRNL"),
            "Diffuse Sharpness": ("shrp", "SHRP"),
            "Bump": (None, "BUMP"),
            "Bump Height": ("bump", None),
            "Normal": (None, "NORM"),
        },
        "Principled BSDF": {
            "Color": ("colr", "COLR"),
            "Roughness": ("roughness", "Roughness"),
            "Metallic": ("metallic", "Metallic"),
            "Specular": ("spec", "SPEC"),
            "Luminous": ("lumi", "LUMI"),
            "Luminous Color": ("lumi_colr", "Luminous Color"),
            "Transparency": ("tran", "TRAN"),
            "Refraction Index": ("rind", "RIND"),
            "Translucency": ("trnl", "TRNL"),
            "Bump": (None, "BUMP"),
            "Bump Height": ("bump", None),
            "Normal": (None, "NORM"),
        },
        "Dielectric": {
            "Color": ("colr", "COLR"),
            "Roughness": ("roughness", "Roughness"),
            "Refraction Index": ("rind", "RIND"),
            "Bump": (None, "BUMP"),
            "Bump Height": ("bump", None),
            "Normal": (None, "NORM"),
        },
    }
    # The names above could have a different meaning in any other material.
    OTHER = {"Color": ("colr", "COLR"), "Normal": (None, "NORM")}
    COLORS = ("colr", "lumi_colr")
    IMAGE_PARAMETERS = (b"IOPC", b"ISCL", b"IPOS", b"IROT", b"IFAL")

    # The clips inside image nodes have no ID, they are given one from here.
    FIRST_NODE_CLIP = 0x1000000

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.file_types = [b"LWO3"]

    def read_clip(self, form):
        """Read an image, the path is what most code needs"""
        (c_id,) = form.value.unpack(">I")
        clip = self.read_clip_blocks(c_id, form)
        self.clip_info[c_id] = clip
        if clip.path is not None:
            self.clips[c_id] = clip.path

    def add_node_clip(self, clip):
        """Return the ID of the clip inside an image node, or None."""
        if clip.path is None:
            return None
        for c_id in self.clips:
            if clip.path == self.clips[c_id]:
                return c_id
        c_id = max([self.FIRST_NODE_CLIP - 1, *self.clips]) + 1
        clip.index = c_id
        self.clip_info[c_id] = clip
        self.clips[c_id] = clip.path
        return c_id

    def read_texture(self, form, name):
        """Read one texture layer, the BLOK of a surface attribute."""
        texture = _surf_texture()
        for b in form:
            texture.raw.append(b)
            if b.name in self.TEXTURE_TYPES:
                self.read_texture_header(texture, b, b)
            else:
                self.read_texture_block(texture, b)
        texture.channel = name
        return texture

    def read_attribute(self, form, node):
        """Read one named attribute, its value and its texture layers."""
        name = form.find(b"NAME").string
        valu = form.find(b"VALU")
        for b in form:
            if b"FLAG" == b.name:
                (node.flags[name],) = b.unpack(">I")
            elif b"TAG " == b.name:
                tag, offset = read_string(b.data)
                value = read_string(b.data, offset)[0]
                node.tags.setdefault(name, {})[tag] = value
        if valu is None:
            return

        for b in valu:
            if b"VALU" == b.name:
                # A count, followed by that many doubles.
                (count,) = b.value.unpack(">I")
                node.values[name] = struct.unpack(
                    f">{count}d", b.value.data[4 : 4 + 8 * count]
                )
            elif ANON == b.name:
                # The type, which for these types has the value after it.
                kind, offset = read_string(b.data)
                fmt = {"int": ">I", "double": ">d"}.get(kind)
                if fmt and len(b.data) >= offset + struct.calcsize(fmt):
                    node.values[name] = struct.unpack_from(fmt, b.data, offset)
            elif b"TXTR" == b.name:
                node.textures[name] = [
                    self.read_texture(blok, name)
                    for blok in b
                    if b"BLOK" == blok.name
                ]

    def read_attributes(self, form, node):
        """Find the attributes, wherever they are nested in the node data."""
        for b in form:
            if b"ENTR" == b.name:
                self.read_attribute(b, node)
            elif b.is_form:
                self.read_attributes(b, node)

    def read_node_data(self, form, node):
        super().read_node_data(form, node)
        if node.name in ("Image", "NormalMap"):
            self.read_image(form, node)
        else:
            self.read_attributes(form, node)

    def read_image(self, form, node):
        """
        Read the data of an image node, as a texture.

        The clip is held in the node, it doesn't refer to a top level clip.
        """
        texture = _surf_texture()
        p = texture.position
        for b in form:
            texture.raw.append(b)
            name = b.name.decode("ascii", "replace")
            parameter = self.read_parameter(b)
            if parameter is not None:
                self.add_setting(texture, name, parameter)
                values, envelope = parameter
                # The placement of a texture ends with an envelope index, all
                # of them are in the envelopes of the texture.
                index = 0
                if envelope is not None:
                    first = envelope[0] if isinstance(envelope, tuple) else envelope
                    index = getattr(first, "index", first)
            elif b.is_form and b.name in self.IMAGE_PARAMETERS:
                continue  # Not understood, it's only kept as raw data
            elif b.name in (b"IREF", b"IUVI"):
                texture.settings[name] = b.string
            elif 4 == len(b.data) and not b.is_form:
                (texture.settings[name],) = b.unpack(">I")
            elif not b.is_form:
                texture.settings[name] = b.data

            if b"IIMG" == b.name:
                clip = b.find(b"CLIP")
                if clip is not None:
                    texture.clip = self.read_clip_blocks(None, clip)
                    texture.clipid = self.add_node_clip(texture.clip)
                    node.image = texture
            elif b"IOPC" == b.name:
                (texture.opac,) = values
            elif b"IINV" == b.name:
                (texture.nega,) = b.unpack(">I")
            elif b"IMAP" == b.name:
                (texture.projection,) = b.unpack(">I")
            elif b"IAXS" == b.name:
                (texture.axis,) = b.unpack(">I")
            elif b"ISCL" == b.name:
                p.size = (*values, index)
            elif b"IPOS" == b.name:
                p.cntr = (*values, index)
            elif b"IROT" == b.name:
                p.rota = (*values, index)
            elif b"IFAL" == b.name:
                p.fall = (0, *values, index)
            elif b"IREF" == b.name:
                p.oref = b.string
            elif b"IWRL" == b.name:
                (p.csys,) = b.unpack(">I")
            elif b"IUVI" == b.name:
                texture.uvname = b.string

    def add_image(self, surf, connection, channel):
        """Add the image at the other end of a connection as a texture."""
        source = surf.nodes.find(connection.inputnodename)
        if source is None or source.image is None or source.image.clipid is None:
            name = source.name if source else connection.inputnodename
            self.debug(f"Surface {surf.name}: {channel} from {name} is not read")
            return
        # One image can be connected to more than one input.
        texture = copy.copy(source.image)
        texture.channel = channel
        texture.output = connection.inputoutputname
        surf.textures.setdefault(channel, []).append(texture)

    def apply_material(self, surf):
        """Copy the values of the surface's material node to the surface."""
        node = surf.nodes.material
        if node is None:
            self.warning(f"Surface {surf.name}: no material node found")
            return

        surf.material = node.name
        attributes = self.MATERIALS.get(node.name)
        if attributes is None:
            attributes = self.OTHER
            self.warning(
                f"Surface {surf.name}: only the color of a "
                f'"{node.name}" material is read'
            )

        for name, (key, channel) in attributes.items():
            if key and name in node.values:
                value = node.values[name]
                setattr(surf, key, value if key in self.COLORS else value[0])
            if channel and node.textures.get(name):
                surf.textures[channel] = node.textures[name]
                for texture in surf.textures[channel]:
                    texture.channel = channel

        for c in surf.nodes.connections:
            if node.tag.name == c.name:
                channel = attributes.get(c.inputname, (None, None))[1]
            elif "Surface" == c.name:
                channel = {"Normal": "NORM", "Bump": "BUMP"}.get(c.inputname)
            else:
                continue
            if channel:
                self.add_image(surf, c, channel)

    def read_surf(self, form):
        """Read the object's surface data."""
        if len(self.surfs) == 0:
            self.info("Reading Object Surfaces")

        surf = _obj_surf3()
        for b in form:
            surf.raw.append(b)
            if ANON == b.name:
                name, offset = read_string(b.data)
                surf.name = name or surf.name
                surf.source_name = read_string(b.data, offset)[0]
            elif b"NODS" == b.name:
                surf.nodes = self.read_nodes(b)
            elif b.name in self.SURF_VALUES and b"SMAN" != b.name:
                # These are next to the nodes in some files. A material node
                # that is connected is used instead.
                _, layout = self.SURF_VALUES[b.name]
                base = b.name.decode("ascii")
                surf.base_values[base], envelopes = decode(block_data(b), layout)
                set_envelopes(surf, b.name, envelopes)
            elif not (
                set_field(surf, b.name, block_data(b), {b"SMAN": ("angle", "f")})
                or set_field(surf, b.name, block_data(b), SURF_FIELDS)
            ):
                self.debug(f"Surface Block kept as raw data: {b.name}")
        surf.smooth = surf.angle > 0.0

        if surf.nodes is None or surf.nodes.material is None:
            for name, value in surf.base_values.items():
                if value is not None:
                    setattr(surf, self.SURF_VALUES[name.encode()][0], value)
        if surf.nodes is not None:
            self.apply_material(surf)
        self.surfs[surf.name] = surf

    def mapping_tags(self):
        if b"FORM" == self.chunkname:
            form = LWO3Block(self.bytes[:4], self.bytes[4:], True)
            if b"SURF" == form.name:
                self.read_surf(form)
            elif b"CLIP" == form.name:
                self.read_clip(form)
            elif b"ENVL" == form.name:
                (index,) = form.value.unpack(">H")
                self.envelopes[index] = self.read_envelope(index, form)
            else:
                self.raw.append(form)
                self.debug(f"FORM kept as raw data: {form.name}")
        elif b"OTAG" == self.chunkname:
            tag = read_string(self.bytes, 4)[0]
            self.object_tags.append((self.bytes[:4].decode("ascii").strip(), tag))
        else:
            super().mapping_tags()
