"""
Write an LWO2 file, from the same objects that reading a file gives.

Everything is written from the values. The raw lists are only used for blocks
that aren't understood, and for the order of the blocks. Nodes are the
exception, those that were read are written as they were.
"""

import struct

from .LWO2 import LWO2, POINT_COUNT, block_data
from .lwoBase import (
    _obj_clip,
    _obj_nodeRoot,
    _obj_nodeserver,
    _obj_nodeTag,
    _obj_surf,
    _surf_position,
    _surf_texture,
)
from .lwoChunk import LWOBlock, read_string
from .lwoFields import (
    CLIP_FIELDS,
    SURF_FIELDS,
    TEXTURE_FIELDS,
    encode,
    write_string,
    write_vx,
)

SURF_BLOCKS = {**LWO2.SURF_VALUES, **SURF_FIELDS}
TEXTURE_BLOCKS = {**LWO2.TEXTURE_VALUES, **TEXTURE_FIELDS}
HEADER_BLOCKS = {
    b"CHAN": ("channel", "4"),
    b"OPAC": ("opactype", "HfE"),
    b"ENAB": ("enab", "H"),
    b"NEGA": ("nega", "H"),
    b"AXIS": ("disp_axis", "H"),
}

# The blocks that something new gets, in the order that LightWave has them.
NEW_SURF = (
    *(b"COLR", b"LUMI", b"DIFF", b"SPEC", b"REFL", b"TRAN", b"TRNL", b"RIND"),
    *(b"BUMP", b"GLOS", b"SHRP", b"RBLR", b"TBLR", b"SMAN"),
)
NEW_HEADER = {
    "IMAP": (b"CHAN", b"OPAC", b"ENAB", b"NEGA"),
    "PROC": (b"CHAN", b"OPAC", b"ENAB", b"NEGA"),
    "GRAD": (b"CHAN", b"OPAC", b"ENAB", b"NEGA"),
    "SHDR": (b"ENAB",),
}
NEW_TEXTURE = {
    "IMAP": (b"TMAP", b"PROJ", b"AXIS", b"IMAG", b"WRAP", b"WRPW", b"WRPH", b"VMAP"),
    "PROC": (b"TMAP", b"AXIS", b"VALU", b"FUNC"),
    "GRAD": (b"PNAM", b"INAM", b"GRST", b"GREN", b"GRPT", b"FKEY", b"IKEY"),
    "SHDR": (b"FUNC",),
}
UV_PROJECTION = 5

# The version of the surfaces that have nodes, LightWave 2015 has this one.
NODE_SURF_VERSION = 2003

# The settings of a new image node: the value if it has none, and its layout. One
# with a number of values is a parameter, that could have an envelope.
NODE_IMAGE = (
    ("IPIX", 1, "I"),
    ("IMIP", 1, "I"),
    ("IMST", 0x3F800000, "I"),  # The strength of the mipmaps, a float of 1.0
)
NODE_COLORS = (
    ("IBGC", (0.0, 0.0, 0.0), 3),
    ("IOPC", None, 1),
    *NODE_IMAGE,
    ("IMOD", 0, "I"),
    ("IINC", 0, "I"),
    ("IINV", None, "I"),
)
NODE_NORMALS = (
    *NODE_IMAGE,
    ("IINX", 0, "I"),
    ("IINY", 0, "I"),
    ("IINZ", 0, "I"),
)
NODE_PLACE = (
    ("IBMP", (1.0,), 1),
    ("IMAP", None, "I"),
    ("IAXS", None, "I"),
    ("IWTI", None, "I"),
    ("IHTI", None, "I"),
    ("ISCL", None, 3),
    ("IPOS", None, 3),
    ("IROT", None, 3),
    ("IFAL", None, 3),
    ("IFOT", 0, "I"),
    ("IWRL", None, "I"),
    ("IREF", None, "S"),
    ("IUVI", None, "S"),
    ("IUTI", 0, "I"),
    ("ITIM", 0, "I"),
    ("IUTL", 1, "I"),
    ("IVTL", 1, "I"),
)


def pad(data):
    return data + b"\0" * (len(data) % 2)


def write_chunk(name, data):
    return struct.pack(">4sL", name, len(data)) + pad(data)


def write_block(name, data):
    if len(data) > 0xFFFF:
        raise ValueError(f"Too much data for a block of an LWO2 file: {name}")
    return struct.pack(">4sH", name, len(data)) + pad(data)


def write_known(name, data, b=None):
    """
    Write a block that is understood, b is what it was in the file.

    Some have more data at the end, that isn't read. This is kept if the values
    are still the same.
    """
    if b is not None and b.data.startswith(data):
        data = b.data
    return write_block(name, data)


def four(text):
    return text.encode("ascii").ljust(4)


def block_order(owner, raw, table, new, default):
    """
    Return [(name, raw block or None)], in the order to write them.

    These are the blocks that were in the file, and those of the values that
    were set since. Something that wasn't read from a file has the new ones.
    """
    if raw:
        order = [(b.name, b) for b in raw]
    else:
        order = [(name, None) for name in new]
    known = {name for name, _ in order}
    for name, (attribute, _) in table.items():
        value = getattr(owner, attribute, None)
        if name not in known and value != getattr(default, attribute, None):
            order.append((name, None))
    return order


def write_field(owner, name, table, b=None):
    """Write the block of an attribute, there is none if that is None."""
    attribute, layout = table[name]
    value = getattr(owner, attribute, None)
    if value is None:
        return b""
    envelopes = getattr(owner, "envelopes", {}).get(name.decode("ascii").strip(), 0)
    return write_known(name, encode(value, layout, envelopes), b)


class LWO2Writer:
    """Makes the contents of a file, lwo is an LWO2 object."""

    def __init__(self, lwo):
        self.lwo = lwo
        self.tags = list(lwo.tags)

    def write(self):
        """Return the contents of the file."""
        # The layers can add tags, for the names of bones.
        layers = b"".join(self.write_layer(i, x) for i, x in enumerate(self.lwo.layers))
        chunks = [write_chunk(b"TAGS", b"".join(map(write_string, self.tags)))]
        for name, text in (
            (b"DESC", self.lwo.description),
            (b"TEXT", self.lwo.comment),
        ):
            if text is not None:
                chunks.append(write_chunk(name, write_string(text)))
        for tag_type, tag in self.lwo.object_tags:
            chunks.append(write_chunk(b"OTAG", four(tag_type) + write_string(tag)))
        chunks.append(layers)
        for index, envelope in self.lwo.envelopes.items():
            chunks.append(self.write_envelope(index, envelope))
        chunks.extend(self.write_clips())
        chunks.extend(self.write_surf(x) for x in self.lwo.surfs.values())
        chunks.extend(write_chunk(b.name, b.data) for b in self.lwo.raw)
        return write_chunk(b"FORM", b"LWO2" + b"".join(chunks))

    # Layers

    def tag_index(self, tag):
        if tag not in self.tags:
            self.tags.append(tag)
        return self.tags.index(tag)

    def write_layer(self, position, layer):
        self.check_layer(layer)
        index = layer.index if layer.index >= 0 else position
        pivot = (layer.pivot[0], layer.pivot[2], layer.pivot[1])
        # The reader makes up a name if there is none.
        name = "" if layer.name == f"Layer {index + 1}" else layer.name
        data = struct.pack(">HHfff", index, layer.flags, *pivot) + write_string(name)
        if layer.parent_index >= 0:
            data += struct.pack(">h", layer.parent_index)
        chunks = [write_chunk(b"LAYR", data)]

        # Back to the axes of the file, and from its origin. Without a pivot
        # nothing is added, that would lose the sign of a negative zero.
        pnts = [
            [v + p if p else v for v, p in zip((x, y, z), pivot, strict=True)]
            for x, z, y in layer.pnts
        ]
        if pnts:
            data = b"".join(struct.pack(">fff", *pnt) for pnt in pnts)
            chunks.append(write_chunk(b"PNTS", data))
            axes = list(zip(*pnts, strict=True))
            box = (*map(min, axes), *map(max, axes))
            chunks.append(write_chunk(b"BBOX", struct.pack(">6f", *box)))

        chunks.extend(self.write_point_maps(layer, pivot))
        for i, group in enumerate(self.pol_groups(layer)):
            pol_type, first, end = group
            chunks.extend(self.write_pols(layer, pol_type, first, end, 0 == i))
        chunks.extend(self.write_bones(layer))
        for pol_type, pols in layer.other_pols.items():
            chunks.append(self.write_pol_list(pol_type, pols))
            chunks.extend(self.write_other_tags(layer, pol_type))
        chunks.extend(write_chunk(b.name, b.data) for b in layer.raw)
        return b"".join(chunks)

    def check_layer(self, layer):
        """Raise an error for what would make a file that can't be read."""
        count = len(layer.pnts)
        for pol in layer.pols:
            if len(pol) > POINT_COUNT:
                # There are files that have these, but it's not in the format.
                self.lwo.warning(f"Polygon with {len(pol)} points in {layer.name}")
            if any(not 0 <= pnt < count for pnt in pol):
                raise ValueError(f"Polygon with a missing point in {layer.name}")
        for tag, pols in layer.surf_tags.items():
            if not 0 <= tag < len(self.tags):
                raise ValueError(f"Surface tag {tag} in {layer.name} isn't in tags")
            if any(not 0 <= pol < len(layer.pols) for pol in pols):
                raise ValueError(f"Surface tag of a missing polygon in {layer.name}")

    def pol_groups(self, layer):
        """Return (type, first polygon, end), for all of the polygons."""
        groups = []
        end = 0
        for pol_type, first, count in layer.pol_types:
            end = min(first + count, len(layer.pols))
            groups.append((pol_type, first, end))
        if end < len(layer.pols):  # Polygons without a type
            groups.append(("FACE", end, len(layer.pols)))
        return groups

    def write_pol_list(self, pol_type, pols):
        data = [four(pol_type)]
        for flags, pnts in pols:
            data.append(struct.pack(">H", len(pnts) | flags))
            data.extend(map(write_vx, pnts))
        return write_chunk(b"POLS", b"".join(data))

    def write_tag_map(self, tag_type, tags):
        """The tags are {polygon: value}."""
        data = [four(tag_type)]
        for pol, value in tags.items():
            data.append(write_vx(pol) + struct.pack(">H", value))
        return write_chunk(b"PTAG", b"".join(data))

    def write_pols(self, layer, pol_type, first, end, is_first):
        """Write polygons of one type, with everything that belongs to them."""
        pols = [
            (layer.pol_flags.get(i, 0), layer.pols[i][::-1]) for i in range(first, end)
        ]
        yield self.write_pol_list(pol_type, pols)

        surfs: dict = {}
        for tag, indexes in layer.surf_tags.items():
            surfs.update((i - first, tag) for i in indexes if first <= i < end)
        if surfs:
            yield self.write_tag_map("SURF", dict(sorted(surfs.items())))
        for tag_type, tags in layer.pol_tags.items():
            tags = {i - first: tag for i, tag in tags.items() if first <= i < end}
            if tags:
                yield self.write_tag_map(tag_type, tags)

        for map_type, dimension, name, values in self.pol_maps(layer):
            found = {i - first: values[i] for i in values if first <= i < end}
            # A map without values is only written once.
            if found or (is_first and not values):
                data = [self.map_header(map_type, dimension, name)]
                fmt = struct.Struct(f">{dimension}f")
                for i, corners in found.items():
                    pol = write_vx(i)
                    for pnt, value in corners.items():
                        data.append(write_vx(pnt) + pol + fmt.pack(*value))
                yield from self.write_map_params(layer, map_type, name, -1)
                yield write_chunk(b"VMAD", b"".join(data))

    def write_bones(self, layer):
        if not layer.bones:
            return
        yield self.write_pol_list("BONE", [(0, pnts) for pnts in layer.bones])
        for tag_type, names in (("BONE", layer.bone_names), ("BNUP", layer.bone_rolls)):
            if names:
                tags = {i: self.tag_index(name) for i, name in names.items()}
                yield self.write_tag_map(tag_type, tags)
        yield from self.write_other_tags(layer, "BONE")

    def write_other_tags(self, layer, pol_type):
        for (tagged_type, tag_type), tags in layer.other_tags.items():
            if tagged_type == pol_type:
                yield self.write_tag_map(tag_type, tags)

    # Vertex maps

    def map_header(self, map_type, dimension, name):
        return four(map_type) + struct.pack(">H", dimension) + write_string(name)

    def write_map_params(self, layer, map_type, name, which):
        """A VMPA is for the map after it. A VMAP and a VMAD each have one."""
        found = [x[2:] for x in layer.vmap_params if x[:2] == (map_type, name)]
        if found:
            yield write_chunk(b"VMPA", struct.pack(">II", *found[which]))

    def write_point_maps(self, layer, pivot):
        for map_type, dimension, name, values in self.point_maps(layer, pivot):
            data = [self.map_header(map_type, dimension, name)]
            fmt = struct.Struct(f">{dimension}f")
            for pnt, value in values:
                data.append(write_vx(pnt) + fmt.pack(*value))
            yield from self.write_map_params(layer, map_type, name, 0)
            yield write_chunk(b"VMAP", b"".join(data))

    def point_maps(self, layer, pivot):
        """Yield (type, dimension, name, [(point, values)])."""
        for name, weights in layer.wmaps.items():
            yield "WGHT", 1, name, [(pnt, (value,)) for pnt, value in weights]
        for name, morph in layer.morphs.items():
            if name in layer.absolute_morphs:
                values = [
                    (pnt, (x + pivot[0], y + pivot[1], z + pivot[2]))
                    for pnt, x, z, y in morph
                ]
                yield "SPOT", 3, name, values
            else:
                values = []
                for pnt, x, z, y in morph:
                    base = layer.pnts[pnt]
                    values.append((pnt, (x - base[0], y - base[2], z - base[1])))
                yield "MORF", 3, name, values
        for name, maps in layer.uvmaps_vmap.items():
            yield "TXUV", 2, name, maps["PointMap"].items()
        for name, maps in layer.colmaps.items():
            if "PointMap" in maps:
                colors = maps["PointMap"]
                alphas = layer.colalphas.get(name, {}).get("PointMap")
                if alphas is None:
                    yield "RGB", 3, name, colors.items()
                else:
                    values = [(i, (*c, alphas.get(i, 1.0))) for i, c in colors.items()]
                    yield "RGBA", 4, name, values
        if layer.vnorms:
            values = [(i, (n[0], n[2], n[1])) for i, n in layer.vnorms.items()]
            yield "NORM", 3, layer.norm_name, values
        for vmap in layer.vmaps:
            if not vmap.per_pol:
                yield vmap.type, vmap.dimension, vmap.name, vmap.values.items()

    def pol_maps(self, layer):
        """Yield (type, dimension, name, {polygon: {point: values}})."""
        for name, maps in layer.uvmaps_vmad.items():
            yield "TXUV", 2, name, maps["FaceMap"]
        for name, maps in layer.colmaps.items():
            if "FaceMap" in maps:
                colors = maps["FaceMap"]
                alphas = layer.colalphas.get(name, {}).get("FaceMap")
                if alphas is None:
                    yield "RGB", 3, name, colors
                else:
                    values = {
                        pol: {
                            pnt: (*color, alphas.get(pol, {}).get(pnt, 1.0))
                            for pnt, color in corners.items()
                        }
                        for pol, corners in colors.items()
                    }
                    yield "RGBA", 4, name, values
        if layer.lnorms:
            values = {
                pol: {pnt: (x, y, z) for pnt, x, z, y in corners}
                for pol, corners in layer.lnorms.items()
            }
            yield "NORM", 3, layer.norm_name, values
        if layer.edge_weights:
            yield "WGHT", 1, "Edge Weight", self.edge_weights(layer)
        for vmap in layer.vmaps:
            if vmap.per_pol:
                yield vmap.type, vmap.dimension, vmap.name, vmap.values

    def edge_weights(self, layer):
        """A weight belongs to the first point of its edge, in each polygon."""
        values: dict = {}
        for i, pol in enumerate(layer.pols):
            for first, second in zip(pol, pol[1:] + pol[:1], strict=True):
                weight = layer.edge_weights.get(f"{second} {first}")
                if weight is not None:
                    values.setdefault(i, {})[first] = (weight,)
        return values

    # Envelopes and clips

    def write_envelope(self, index, envelope):
        keys = []
        for time, value, shape, parameters in envelope.keys:
            keys.append(write_block(b"KEY ", struct.pack(">ff", time, value)))
            if shape is not None:
                data = four(shape) + struct.pack(f">{len(parameters)}f", *parameters)
                keys.append(write_block(b"SPAN", data))
        plugins = [write_block(b"CHAN", encode(x, "SHR")) for x in envelope.plugins]

        blocks = {b"KEY ": b"".join(keys), b"SPAN": b"", b"CHAN": b"".join(plugins)}
        for name, value, layout in (
            (b"NAME", envelope.name or None, "S"),
            (b"TYPE", envelope.type, "BB"),
            (b"PRE ", envelope.pre, "H"),
            (b"POST", envelope.post, "H"),
        ):
            known = value is not None
            blocks[name] = write_block(name, encode(value, layout)) if known else b""

        order = [b"NAME", b"TYPE", b"PRE ", b"KEY ", b"POST", b"CHAN"]
        data = [write_vx(index), *(blocks[name] for name in order)]
        data.extend(
            write_block(b.name, block_data(b))
            for b in envelope.raw
            if b.name not in blocks
        )
        return write_chunk(b"ENVL", b"".join(data))

    def write_clips(self):
        """The paths are in clips, clip_info is only needed for the details."""
        for index in dict.fromkeys((*self.lwo.clip_info, *self.lwo.clips)):
            if index >= LWO2.FIRST_NODE_CLIP:
                continue  # This one is inside a node
            clip = self.lwo.clip_info.get(index)
            if clip is None:
                clip = _obj_clip()
            path = self.lwo.clips.get(index, clip.path)
            data = struct.pack(">I", index) + self.write_clip(clip, path)
            yield write_chunk(b"CLIP", data)

    def write_clip(self, clip, path):
        source = clip.source or "STIL"
        order = block_order(clip, clip.raw, CLIP_FIELDS, (), _obj_clip())
        if clip.source or not clip.raw:
            source_name = four(source)
            if source_name not in [name for name, _ in order]:
                order.insert(0, (source_name, None))
        else:
            source_name = None  # Only the raw data is known

        filters = iter(clip.info.get("filters", ()))
        data = []
        for name, b in order:
            if name == source_name:
                source_name = None  # Only the first one was read
                data.append(write_known(name, self.write_source(clip, path, source), b))
            elif name in (b"IFLT", b"PFLT"):
                _, *values = next(filters)
                data.append(write_block(name, encode(values, "SHR")))
            elif name in CLIP_FIELDS:
                data.append(write_field(clip, name, CLIP_FIELDS, b))
            else:
                data.append(write_block(name, b.data))
        return b"".join(data)

    def write_source(self, clip, path, source):
        info = clip.info
        if "ISEQ" == source:
            values = [info[k] for k in ("digits", "flags", "offset")]
            values += [0, info["start"], info["end"]]
            data = struct.pack(">BBhHhh", *values)
            return data + write_string(info["prefix"]) + write_string(info["suffix"])
        if "ANIM" == source:
            return encode((path, info["server"], info["flags"], info["data"]), "SSHR")
        if "XREF" == source:
            return encode((info["index"], info["name"]), "IS")
        if "STCC" == source:
            return encode((info["low"], info["high"], path), "hhS")
        return write_string(path)

    # Surfaces

    def write_surf(self, surf):
        order = block_order(surf, surf.raw, SURF_BLOCKS, NEW_SURF, _obj_surf())
        textures = iter(surf.texture_blocks)
        count = sum(b"BLOK" == name for name, _ in order)
        data = [write_string(surf.name) + write_string(surf.source_name)]
        for name, b in order:
            if b"BLOK" == name:
                # The last one is followed by those that were added.
                count -= 1
                if b is not None and self.is_unknown_texture(b):
                    data.append(write_block(name, b.data))
                else:
                    data.extend(map(self.write_texture, self.take(textures, 1)))
                if 0 == count:
                    data.extend(map(self.write_texture, textures))
            elif name in SURF_BLOCKS:
                data.append(write_field(surf, name, SURF_BLOCKS, b))
            else:
                data.append(write_block(name, b.data))
        data.extend(map(self.write_texture, textures))
        if surf.nodes is not None and b"NODS" not in [name for name, _ in order]:
            if surf.vers is None:
                data.append(write_block(b"VERS", encode(NODE_SURF_VERSION, "I")))
            data.append(write_block(b"NODS", self.write_nodes(surf.nodes)))
        return write_chunk(b"SURF", b"".join(data))

    # Nodes

    def write_nodes(self, nodes):
        """Write a network that wasn't read, it can only have image nodes."""
        root = nodes.root or _obj_nodeRoot()
        servers = list(nodes.servers)
        if not any("Surface" == node.name for node in servers):
            # The node that the others are connected to
            surface = _obj_nodeserver()
            surface.name = "Surface"
            servers.insert(0, surface)
        names = [self.node_name(node) for node in servers]
        for name in names:
            if names.count(name) > 1:
                raise ValueError(f"Two nodes with the same name: {name}")
        links = []
        for c in nodes.connections:
            for name in (c.name, c.inputnodename):
                if name not in names:
                    raise ValueError(f"Connection with a missing node: {name}")
            links.append(write_block(b"INME", write_string(c.name)))
            links.append(write_block(b"IINM", write_string(c.inputname)))
            links.append(write_block(b"IINN", write_string(c.inputnodename)))
            links.append(write_block(b"IONM", write_string(c.inputoutputname)))
        place = [
            write_block(b"NLOC", struct.pack(">II", *root.loc)),
            write_block(b"NZOM", struct.pack(">f", root.zoom or 1.0)),
            write_block(b"NSTA", struct.pack(">H", not root.disabled)),
        ]
        return b"".join(
            (
                write_block(b"NROT", b"".join(place)),
                write_block(b"NVER", struct.pack(">I", nodes.version or 1)),
                write_block(b"NNDS", b"".join(map(self.write_node, servers))),
                write_block(b"NCON", b"".join(links)),
            )
        )

    @staticmethod
    def node_name(node):
        """Return the name for the connections, "Default" is one that isn't set."""
        name = node.tag.name if node.tag else ""
        return node.name if name in ("", "Default") else name

    def write_node(self, node):
        tag = node.tag or _obj_nodeTag()
        if node.name in LWO2.IMAGE_NODES:
            data = self.write_node_image(node)
        elif "Surface" == node.name:
            data = b""
        else:
            raise ValueError(f"A new {node.name} node can't be written")
        blocks = [
            write_block(b"NRNM", write_string(node.name)),
            write_block(b"NNME", write_string(self.node_name(node))),
            write_block(b"NCRD", struct.pack(">ii", *(tag.coords or (0, 0)))),
            write_block(b"NMOD", struct.pack(">I", 1)),
            write_block(b"NDTA", data),
        ]
        for name, text in ((b"NPRW", tag.preview), (b"NCOM", tag.comment)):
            text = "" if text in (None, "Default") else text
            blocks.append(write_block(name, write_string(text)))
        name = write_block(b"NSRV", write_string(node.name))
        return name + write_block(b"NTAG", b"".join(blocks))

    def write_node_image(self, node):
        """The image and its place are in a texture, as for a texture layer."""
        texture = node.image
        if texture is None:
            raise ValueError(f"A node without an image: {self.node_name(node)}")
        info = self.lwo.clip_info.get(texture.clipid)
        path = self.lwo.clips.get(texture.clipid, info and info.path)
        if path is None:
            raise ValueError(f"The image of a node is missing: {self.node_name(node)}")
        p = texture.position
        wrap = texture.wrap or (1, 1)
        values = {
            **texture.settings,
            "IOPC": (texture.opac,),
            "IINV": texture.nega or 0,
            "IMAP": texture.projection,
            "IAXS": texture.axis,
            "IWTI": wrap[0],
            "IHTI": wrap[1],
            "ISCL": p.size[:3],
            "IPOS": p.cntr[:3],
            "IROT": p.rota[:3],
            "IFAL": p.fall[1:4],
            "IWRL": p.csys,
            "IREF": p.oref or "",
            "IUVI": texture.uvname if UV_PROJECTION == texture.projection else "",
        }
        still = write_block(b"STIL", write_string(path))
        clip = write_block(b"CLIP", still + write_block(b"FLAG", b"\0\0\0\x80"))
        first = NODE_NORMALS if "NormalMap" == node.name else NODE_COLORS
        return b"".join(
            (
                *(self.write_node_setting(values, *x) for x in first),
                write_block(b"IIMG", clip),
                *(self.write_node_setting(values, *x) for x in NODE_PLACE),
            )
        )

    @staticmethod
    def write_node_setting(values, name, default, layout):
        value = values.get(name, default)
        if isinstance(layout, int):
            # Without an envelope the values are followed by a zero.
            data = struct.pack(f">{layout}fH", *value, 0)
            start = struct.pack(">II", 3, 0)
            data = write_block(b"VPRM", start + write_block(b"VPVL", data))
        elif isinstance(value, bytes):  # As the reader keeps some of them
            data = value
        else:
            data = encode(value, layout)
        return write_block(name.encode("ascii"), data)

    @staticmethod
    def take(items, count):
        return [x for _, x in zip(range(count), items, strict=False)]

    @staticmethod
    def is_unknown_texture(b):
        """These aren't in texture_blocks."""
        first = next(iter(b), None)
        return first is not None and first.name not in LWO2.TEXTURE_TYPES

    def write_texture_header(self, texture):
        data = [write_string(texture.ordinal or b"\x80")]
        raw = []
        if texture.raw:
            header = texture.raw[0].data
            raw = list(LWOBlock(b"BLOK", header[read_string(header)[1] :]))
        new = NEW_HEADER[texture.type]
        order = block_order(texture, raw, HEADER_BLOCKS, new, _surf_texture())
        if texture.opac != 1.0 and b"OPAC" not in [name for name, _ in order]:
            order.append((b"OPAC", None))
        for name, b in order:
            if b"OPAC" == name:
                envelope = texture.envelopes.get("OPAC", 0)
                values = (texture.opactype, texture.opac)
                data.append(write_known(name, encode(values, "HfE", envelope), b))
            elif b"NEGA" == name and texture.nega is None and b is None:
                data.append(write_block(name, encode(0, "H")))
            elif name in HEADER_BLOCKS:
                data.append(write_field(texture, name, HEADER_BLOCKS, b))
            else:
                data.append(write_block(name, b.data))
        return write_block(four(texture.type), b"".join(data))

    def write_position(self, position):
        table = LWO2.POSITION_VALUES
        order = block_order(position, position.raw, table, table, _surf_position())
        return b"".join(
            (
                write_field(position, name, table, b)
                if name in table
                else write_block(name, b.data)
            )
            for name, b in order
        )

    def write_texture(self, texture):
        if texture.type not in NEW_TEXTURE:
            raise ValueError(f"Unknown type of texture: {texture.type}")
        default = _surf_texture()
        new = NEW_TEXTURE[texture.type]
        order = block_order(texture, texture.raw[1:], TEXTURE_BLOCKS, new, default)
        data = [self.write_texture_header(texture)]
        for name, b in order:
            if b"TMAP" == name:
                data.append(write_block(name, self.write_position(texture.position)))
            elif b"FUNC" == name:
                if texture.func is not None:
                    func = write_string(texture.func) + (texture.func_data or b"")
                    data.append(write_block(name, func))
            elif b"FKEY" == name:
                if texture.fkey is not None:
                    keys = [struct.pack(">5f", x, *c) for x, c in texture.fkey]
                    data.append(write_block(name, b"".join(keys)))
            elif b"IKEY" == name:
                if texture.ikey is not None:
                    ikey = struct.pack(f">{len(texture.ikey)}H", *texture.ikey)
                    data.append(write_block(name, ikey))
            elif b"VMAP" == name and b is None:
                # The attribute has a name even if there is no UV map.
                if UV_PROJECTION == texture.projection:
                    data.append(write_field(texture, name, TEXTURE_BLOCKS, b))
            elif name in TEXTURE_BLOCKS:
                data.append(write_field(texture, name, TEXTURE_BLOCKS, b))
            else:
                data.append(write_block(name, b.data))
        return write_block(b"BLOK", b"".join(data))
