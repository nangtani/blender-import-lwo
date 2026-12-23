# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

import logging
import struct
from typing import Any

from .lwoChunk import read_file_chunks, read_string
from .lwoEnvelope import evaluate
from .lwoFields import (
    CLIP_FIELDS,
    SURF1_FIELDS,
    SURF_FIELDS,
    TEXTURE_FIELDS,
)
from .lwoLogger import LWOLogger


def _names(*tables):
    """The names of the attributes in tables of fields."""
    return tuple(dict.fromkeys(name for t in tables for name, _ in t.values()))


class _lwo_base:
    # Attributes that aren't in the dict property, so that it stays the same
    # for the code that uses it. The details property has all of them. They
    # are None when the file doesn't have the value.
    DETAILS: tuple[str, ...] = ()
    __slots__: tuple[str, ...]

    def __eq__(self, x):
        if not isinstance(x, self.__class__):
            return False
        for k in (*self.__slots__, *self.DETAILS):
            # Objects that were pickled by an older version don't have all of
            # the attributes.
            if not hasattr(self, k) or not hasattr(x, k):
                continue
            a = getattr(self, k)
            b = getattr(x, k)
            if not a == b:
                print(f"{k} mismatch:")
                print(f"\t{a} != {b}")
                return False
        return True

    @property
    def dict(self):
        return {k: getattr(self, k) for k in self.__slots__}

    @property
    def details(self):
        """Everything that was read, including what the dict leaves out."""
        d = self.dict
        for k in self.DETAILS:
            d[k] = getattr(self, k, None)
        return d

    def clear_details(self):
        for k in self.DETAILS:
            setattr(self, k, None)

    def __repr__(self):
        return str(self.dict)


class _obj_layer(_lwo_base):
    __slots__ = (
        "name",
        "index",
        "parent_index",
        "pivot",
        "pols",
        "bones",
        "bone_names",
        "bone_rolls",
        "pnts",
        "vnorms",
        "lnorms",
        "wmaps",
        "colmaps",
        "uvmaps_vmad",
        "uvmaps_vmap",
        "morphs",
        "edge_weights",
        "surf_tags",
        "has_subds",
        "bbox",
    )
    DETAILS = (
        "flags",
        "colalphas",
        "vmaps",
        "vmap_params",
        "pol_types",
        "pol_flags",
        "pol_tags",
        "other_pols",
        "other_tags",
        "absolute_morphs",
        "norm_name",
        "raw",
    )

    def __init__(self):
        self.name = ""
        self.index = -1
        self.parent_index = -1
        self.pivot = [0, 0, 0]
        self.pols = []
        self.bones = []
        self.bone_names = {}
        self.bone_rolls = {}
        self.pnts = []
        self.vnorms = {}
        self.lnorms = {}
        self.wmaps = {}
        self.colmaps = {}
        self.uvmaps_vmad = {}
        self.uvmaps_vmap = {}
        self.morphs = {}
        self.edge_weights = {}
        self.surf_tags = {}
        self.has_subds = False
        self.bbox = [(0, 0, 0), (0, 0, 0)]

        self.flags = 0  # The lowest bit is set for a hidden layer
        # The alpha of RGBA maps, laid out in the same way as colmaps
        self.colalphas = {}
        self.vmaps = []  # Vertex maps that have no attribute of their own
        self.vmap_params = []  # (map type, map name, subdivision, color)
        self.pol_types = []  # (type, first polygon, number of polygons)
        self.pol_flags = {}  # Polygon: flags, for those that have any
        # Tag type: {polygon: value}, for all but the SURF tags. The value is
        # an index into the tags of the object, but a color for COLR.
        self.pol_tags = {}
        # Polygon type: [(flags, points)], for curves, metaballs and so on
        self.other_pols = {}
        # (polygon type, tag type): {polygon: value}, for the ones above, and
        # for the bones
        self.other_tags = {}
        self.absolute_morphs = []  # Names of the morphs that were SPOT maps
        self.norm_name = ""  # The name of the maps in vnorms and lnorms
        self.raw = []  # Chunks of the layer that aren't understood


class _obj_vmap(_lwo_base):
    """
    A vertex map of any type.

    The values are {point: values}, or {polygon: {point: values}} if it is
    a discontinuous one. The axes are the ones of the file.
    """

    __slots__ = ("type", "name", "dimension", "per_pol", "values")

    def __init__(self, type="", name="", dimension=0, per_pol=False):
        self.type = type
        self.name = name
        self.dimension = dimension
        self.per_pol = per_pol
        self.values = {}


class _obj_envelope(_lwo_base):
    """
    A value that changes over time, others refer to it by its index.

    Each key is (time, value, shape, parameters), the shape and parameters are
    those of the span that ends at the key.
    """

    __slots__ = ("index", "name", "type", "pre", "post", "keys", "plugins", "raw")

    def __init__(self):
        self.index = 0
        self.name = ""
        self.type = None  # (user format, type)
        self.pre = None
        self.post = None
        self.keys = []
        self.plugins = []  # (name, flags, data)
        self.raw = []

    def evaluate(self, time):
        """The value at any time, in seconds. Plugins aren't used."""
        return evaluate(self, time)


class _obj_clip(_lwo_base):
    """
    An image, and the changes that LightWave makes to it.

    The source is STIL, ISEQ, ANIM, XREF, STCC or UDIM. Everything that is
    only for one type of source is in the dictionary called info.
    """

    __slots__ = ("index", "source", "path", "info")
    DETAILS = (*_names(CLIP_FIELDS), "envelopes", "raw")

    def __init__(self):
        self.index = None
        self.source = None
        self.path = None
        self.info = {}
        self.clear_details()
        self.envelopes = {}
        self.raw = []


class _obj_surf(_lwo_base):
    __slots__ = (
        "name",
        "source_name",
        "colr",
        "diff",
        "lumi",
        "spec",
        "refl",
        "rblr",
        "tran",
        "rind",
        "tblr",
        "trnl",
        "glos",
        "shrp",
        "bump",
        "strs",
        "smooth",
        "textures",
    )
    DETAILS = (
        "angle",
        "nodes",
        *_names(SURF_FIELDS, SURF1_FIELDS),
        "texture_blocks",
        "envelopes",
        "raw",
    )

    nodes: Any

    def __init__(self):
        self.name = "Default"
        self.source_name = ""
        self.colr = [1.0, 1.0, 1.0]
        self.diff = 1.0  # Diffuse
        self.lumi = 0.0  # Luminosity
        self.spec = 0.0  # Specular
        self.refl = 0.0  # Reflectivity
        self.rblr = 0.0  # Reflection Bluring
        self.tran = 0.0  # Transparency (the opposite of Blender's Alpha value)
        self.rind = 1.0  # RT Transparency IOR
        self.tblr = 0.0  # Refraction Bluring
        self.trnl = 0.0  # Translucency
        self.glos = 0.4  # Glossiness
        self.shrp = 0.0  # Diffuse Sharpness
        self.bump = 1.0  # Bump
        self.strs = 0.0  # Smooth Threshold
        self.smooth = False  # Surface Smoothing
        self.textures = {}  # Textures list

        self.clear_details()
        self.angle = 0.0  # Surface Smoothing angle, in radians
        self.texture_blocks = []  # All textures and shaders, in file order
        self.envelopes = {}  # Block name: envelope index
        self.raw = []  # Every block, as it is in the file

    def lwoprint(self):  # debug: no cover
        print("SURFACE")
        print(f"Surface Name:       {self.name}")
        print(
            f"Color:              {int(self.colr[0]*256)} {int(self.colr[1]*256)} {int(self.colr[2]*256)}"
        )
        print(f"Luminosity:         {self.lumi*100:>8.1f}%")
        print(f"Diffuse:            {self.diff*100:>8.1f}%")
        print(f"Specular:           {self.spec*100:>8.1f}%")
        print(f"Glossiness:         {self.glos*100:>8.1f}%")
        print(f"Reflection:         {self.refl*100:>8.1f}%")
        print(f"Transparency:       {self.tran*100:>8.1f}%")
        print(f"Refraction Index:   {self.rind:>8.1f}")
        print(f"Translucency:       {self.trnl*100:>8.1f}%")
        print(f"Bump:               {self.bump*100:>8.1f}%")
        print(f"Smoothing:          {self.smooth:>8}")
        print(f"Smooth Threshold:   {self.strs*100:>8.1f}%")
        print(f"Reflection Bluring: {self.rblr*100:>8.1f}%")
        print(f"Refraction Bluring: {self.tblr*100:>8.1f}%")
        print(f"Diffuse Sharpness:  {self.shrp*100:>8.1f}%")
        print()
        for textures_type in self.textures.keys():
            print(textures_type)
            for texture in self.textures[textures_type]:
                texture.lwoprint(indent=1)


class _surf_position(_lwo_base):
    __slots__ = (
        "cntr",
        "size",
        "rota",
        "fall",
        "oref",
        "csys",
    )
    DETAILS = ("raw",)

    def __init__(self):
        self.cntr: tuple = (0.0, 0.0, 0.0, 0)
        self.size: tuple = (0.0, 0.0, 0.0, 0)
        self.rota: tuple = (0.0, 0.0, 0.0, 0)
        self.fall: tuple = (0, 0.0, 0.0, 0.0, 0)
        self.oref = ""
        self.csys = 0
        self.raw = []


class _surf_texture(_lwo_base):
    __slots__ = (
        "opac",
        "opactype",
        "enab",
        "clipid",
        "projection",
        "axis",
        "position",
        "enab",
        "uvname",
        "channel",
        "type",
        "func",
        "image",
        "nega",
    )
    DETAILS = (
        "output",
        "clip",
        "ordinal",
        "disp_axis",
        "func_data",
        "ikey",
        "fkey",
        *_names(TEXTURE_FIELDS),
        "settings",
        "envelopes",
        "raw",
    )

    def __init__(self):
        self.clear_details()
        self.clipid: int | None = 1
        self.rev = 9
        self.opac = 1.0
        self.opactype = 0
        self.enab = True
        self.projection = 5
        self.axis = 0
        self.position = _surf_position()
        self.uvname = "UVMap"
        self.channel = "COLR"
        self.type = "IMAP"
        self.func = None
        self.image = None
        self.nega = None
        self.output = None  # For an LWO3 image node, the output that is used

        # The clip in an LWO3 image node. The one with the same clipid can
        # have other changes made to the same image.
        self.clip = None
        self.ordinal = None  # Sorts the textures of a channel, as bytes
        self.disp_axis = None  # Axis of a displacement, axis is the projection
        self.func_data = None  # Parameters of a procedural or shader, as bytes
        # The keys of a gradient, [(input, (r, g, b, a))], and how each one
        # is reached: 0 linear, 1 spline, 2 step
        self.fkey = None
        self.ikey = None
        self.settings = {}  # For an LWO3 image node, everything by block name
        self.envelopes = {}  # Block name: envelope index
        self.raw = []  # Every block, as it is in the file

    def lwoprint(self, indent=0):  # debug: no cover
        print("TEXTURE")
        print(f"ClipID:         {self.clipid}")
        print(f"Opacity:        {self.opac*100:.1f}%")
        print(f"Opacity Type:   {self.opactype}")
        print(f"Enabled:        {self.enab}")
        print(f"Projection:     {self.projection}")
        print(f"Axis:           {self.axis}")
        print(f"UVname:         {self.uvname}")
        print(f"Channel:        {self.channel}")
        print(f"Type:           {self.type}")
        print(f"Function:       {self.func}")
        print(f"Image:          {self.image}")
        print()


class _obj_nodeTag(_lwo_base):

    __slots__ = (
        "name",
        "realname",
        "coords",
        "mode",
        "preview",
        "comment",
        "placement",
    )

    def __init__(self):
        self.name = "Default"
        self.realname = "Default"
        self.coords = (0, 0)
        self.mode = 0
        self.preview = "Default"
        self.comment = "Default"
        self.placement = 0

    def __str__(self):
        return f"\n{self.name}\n{self.realname}\n{self.coords}\n{self.mode}\n{self.preview}\n{self.comment}\n{self.placement}"


class _obj_nodeRoot(_lwo_base):

    __slots__ = (
        "loc",
        "zoom",
        "disabled",
    )

    def __init__(self):
        self.loc = (0, 0)
        self.zoom = 0.0
        self.disabled = False

    def __str__(self):
        return f"\n{self.loc}\n{self.zoom}\n{self.disabled}"


class _obj_nodeName(_lwo_base):

    __slots__ = (
        "name",
        "inputname",
        "inputnodename",
        "inputoutputname",
    )

    def __init__(self):
        self.name = "Default"
        self.inputname = "Default"
        self.inputnodename = "Default"
        self.inputoutputname = "Default"

    def __str__(self):
        return f"\n{self.name}\n{self.inputname}\n{self.inputnodename}\n{self.inputoutputname}"


class _obj_nodeserver(_lwo_base):
    """One node, with the attributes that were read from it by name."""

    __slots__ = (
        "name",
        "tag",
        "values",
        "textures",
        "image",
    )
    DETAILS = ("flags", "tags", "settings", "gradient", "envelopes", "raw")

    def __init__(self):
        self.name = ""
        self.tag = None
        self.values = {}
        # Texture layers, by attribute name in LWO3 and by block name in LWO2
        self.textures = {}
        self.image = None  # The texture of an Image or NormalMap node
        self.flags = {}  # Attribute name: flags
        self.tags = {}  # Attribute name: {tag: value}
        # The values that don't have an attribute name, by their block name
        self.settings = {}
        self.gradient = None  # Keys of a Gradient node, a dict for each
        self.envelopes = {}
        self.raw = []  # Every block of the node, as it is in the file


class _obj_node(_lwo_base):
    """The node network of a surface."""

    __slots__ = (
        "version",
        "root",
        "servers",
        "connections",
    )
    DETAILS = ("raw",)

    def __init__(self):
        self.version = 0
        self.root = None
        self.servers = []
        self.connections = []
        self.raw = []

    def find(self, name):
        """Return the node with this name, or None."""
        for node in self.servers:
            if node.tag and node.tag.name == name:
                return node
        return None

    @property
    def material(self):
        """
        The node connected to the Material input of the Surface node.

        Surfaces often hold other material nodes, that aren't connected.
        """
        for c in self.connections:
            if "Surface" == c.name and "Material" == c.inputname:
                return self.find(c.inputnodename)
        return None


class LWOBase:
    ch: Any  # The options of the lwoObject, it sets them before reading

    def __init__(self, filename=None, loglevel=logging.INFO):
        self.filename = filename
        self.file_types = []
        self.file_type = b""  # Of the file that was read
        self.layers = []
        self.surfs = {}
        self.materials = {}
        self.tags = []
        self.clips = {}
        self.images = []

        self.clip_info = {}  # The same IDs as clips, but with all the details
        self.envelopes = {}
        self.object_tags = []  # (type, tag)
        self.description = None
        self.comment = None
        self.raw = []  # Chunks that aren't understood

        self.pnt_count = 0

        self.l = LWOLogger("LWO", loglevel)
        self.offset = 0

    def debug(self, msg):
        self.l.debug(msg)

    def info(self, msg):
        self.l.info(msg)

    def warning(self, msg):
        self.l.warning(msg)

    def error(self, msg):
        if self.l.level < logging.INFO:
            raise Exception(f"{self.filename} {msg}")
        else:
            self.l.error(msg)

    def unpack(self, x):
        read_length = struct.calcsize(x)
        y = struct.unpack(x, self.bytes[self.offset : self.offset + read_length])
        self.offset += read_length
        return y

    def read_lwostring(self):
        """Parse a zero-padded string."""
        name, self.offset = read_string(self.bytes, self.offset)
        return name

    def read_tags(self):
        """Read the object's Tags chunk."""
        while self.offset < len(self.bytes):
            tag = self.read_lwostring()
            self.tags.append(tag)

    def read_pnts(self):
        """Read the layer's points."""
        self.info(f"    Reading Layer ({self.layers[-1].name }) Points")
        while self.offset < len(self.bytes):
            # pnts = struct.unpack(">fff", self.bytes[offset : offset + 12])
            pnts = self.unpack(">fff")
            # Re-order the points so that the mesh has the right pitch,
            # the pivot already has the correct order.
            pnts = [
                pnts[0] - self.layers[-1].pivot[0],
                pnts[2] - self.layers[-1].pivot[1],
                pnts[1] - self.layers[-1].pivot[2],
            ]
            self.pnt_count += 1
            self.layers[-1].pnts.append(pnts)

    def mapping_tags(self):
        """Read the chunk that is in chunkname and bytes."""
        raise NotImplementedError

    def read_lwo(self):
        with open(self.filename, "rb") as f:
            try:
                _, _, chunk_name = struct.unpack(">4sL4s", f.read(12))
            except struct.error:
                self.error(f"Error parsing file header! Filename {self.filename}")
                return

            if chunk_name not in self.file_types:
                raise Exception(
                    f"Incorrect file type: {chunk_name} not in {self.file_types}"
                )
            self.file_type = chunk_name

            self.info(f"Importing LWO: {self.filename}")
            self.info(f"{self.file_type.decode('ascii')} Format")

            cut_short = []

            def on_cut_short(msg):
                cut_short.append(msg)
                self.error(msg)

            for name, data in read_file_chunks(f, on_cut_short):
                self.chunkname = name
                self.bytes = data
                self.offset = 0
                try:
                    self.mapping_tags()
                except Exception:
                    # The end of the last chunk is missing, keep what was read.
                    if not cut_short:
                        raise
