from .lwoBase import LWOBase, _lwo_base, _names, _obj_layer, _obj_surf
from .lwoChunk import LWOBlock
from .lwoFields import SURF1_FIELDS, TEXTURE1_FIELDS, set_field


class _surf_texture_5(_lwo_base):
    __slots__ = ("id", "image", "X", "Y", "Z")
    flags: int
    DETAILS = ("channel", "name", "path", *_names(TEXTURE1_FIELDS), "raw")

    def __init__(self):
        self.clear_details()
        self.clipid = id(self)
        self.rev = 5
        self.image = None
        self.X = False
        self.Y = False
        self.Z = False
        self.channel = None  # COLR, DIFF, SPEC, REFL, TRAN, BUMP or LUMI
        self.name = None  # The type of texture, "Planar Image Map" etc.
        self.path = None
        self.envelopes = {}
        self.raw = []


class LWO1(LWOBase):
    """Read version 1 file, LW < 6."""

    # The block that starts a texture, and the channel that it is for.
    CHANNELS = {
        b"CTEX": "COLR",
        b"DTEX": "DIFF",
        b"STEX": "SPEC",
        b"RTEX": "REFL",
        b"TTEX": "TRAN",
        b"BTEX": "BUMP",
        b"LTEX": "LUMI",
    }
    # These are whole numbers, where 256 is 100%.
    PERCENTAGES = {
        b"DIFF": "diff",
        b"LUMI": "lumi",
        b"SPEC": "spec",
        b"REFL": "refl",
        b"TRAN": "tran",
        b"GLOS": "glos",
    }
    # The chunks that belong to the layer before them.
    LAYER_CHUNKS = (b"PNTS", b"POLS", b"PCHS", b"CRVS")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.file_types = [b"LWOB", b"LWLO"]
        self.handle_layer = True

    def read_layr(self):
        """Read the object's layer data."""
        new_layr = _obj_layer()
        new_layr.index, flags = self.unpack(">HH")
        # The lowest bit is set for an active layer, and not for one that is in the
        # background. That is the other way around in LWO2, where it means hidden.
        new_layr.flags = flags ^ 1

        # The chunks that follow belong to this layer, skip them too.
        self.handle_layer = bool(flags & 1) or self.ch.load_hidden
        if not self.handle_layer:
            return

        self.info("Reading Object Layer")
        layr_name = self.read_lwostring()

        if len(layr_name) > 1 and layr_name != "noname":
            new_layr.name = layr_name
        else:
            new_layr.name = f"Layer {new_layr.index}"

        self.layers.append(new_layr)

    def read_pol(self):
        """Return the point indexes of the next polygon, and its surface number."""
        (count,) = self.unpack(">H")
        points = list(self.unpack(f">{count}H"))
        points.reverse()
        return points, self.unpack(">h")[0]

    def read_pols(self):
        """
        Read the polygons, each one is just a list of point indexes.
        But it also includes the surface index.
        """
        self.info(f"    Reading Layer ({self.layers[-1].name}) Polygons")
        layer = self.layers[-1]
        old_pols_count = len(layer.pols)

        while self.offset < len(self.bytes):
            points, surface = self.read_pol()
            if surface == 0:
                # Surfaces are numbered from 1, so it doesn't have one.
                self.warning(f"Polygon {len(layer.pols)} has no surface")
            else:
                layer.surf_tags.setdefault(abs(surface) - 1, []).append(len(layer.pols))
            layer.pols.append(points)

            if surface < 0:
                # Detail polygons, these are drawn on top of this one.
                (details,) = self.unpack(">H")
                for _ in range(details):
                    points, surface = self.read_pol()
                    pols = layer.other_pols.setdefault("DETAIL", [])
                    if surface != 0:
                        tags = layer.other_tags.setdefault(("DETAIL", "SURF"), {})
                        tags[len(pols)] = abs(surface) - 1
                    pols.append((0, points))

        return len(layer.pols) - old_pols_count

    def read_crvs(self):
        """Read the curves, they are kept in the same way as those of LWO2."""
        layer = self.layers[-1]
        curves = layer.other_pols.setdefault("CURV", [])
        while self.offset < len(self.bytes):
            (count,) = self.unpack(">H")
            points = list(self.unpack(f">{count}H"))
            surface, flags = self.unpack(">hH")
            if surface != 0:
                tags = layer.other_tags.setdefault(("CURV", "SURF"), {})
                tags[len(curves)] = abs(surface) - 1
            # If the first and the last point are only for the continuity.
            curves.append(((flags & 3) << 10, points))

    def read_surf(self):
        """Read the object's surface data."""
        if len(self.surfs) == 0:
            self.info("Reading Object Surfaces 5")

        surf = _obj_surf()
        # LightWave leaves out the values that are zero. The others have that as
        # their default.
        surf.diff = 0.0
        name = self.read_lwostring()
        if len(name) != 0:
            surf.name = name

        texture = None
        for b in LWOBlock(b"SURF", self.bytes[self.offset :]):
            surf.raw.append(b)
            if b"COLR" == b.name:
                color = b.unpack(">BBBB")
                surf.colr = [color[0] / 255.0, color[1] / 255.0, color[2] / 255.0]
            elif b.name in self.PERCENTAGES:
                value = b.unpack(">h")[0] / 256.0  # Yes, 256 not 255.
                setattr(surf, self.PERCENTAGES[b.name], value)
            elif b"RIND" == b.name:
                (surf.rind,) = b.unpack(">f")
            elif b"SMAN" == b.name:
                (surf.angle,) = b.unpack(">f")
                surf.smooth = surf.angle > 0.0
            elif b.name in self.CHANNELS:
                texture = _surf_texture_5()
                texture.channel = self.CHANNELS[b.name]
                texture.name = b.string
                texture.raw.append(b)
                surf.texture_blocks.append(texture)
            elif b"TIMG" == b.name:
                self.read_image(surf, texture, b)
            elif texture is not None and b.name in TEXTURE1_FIELDS:
                texture.raw.append(b)
                set_field(texture, b.name, b.data, TEXTURE1_FIELDS)
                if b"TFLG" == b.name:
                    texture.X = bool(texture.flags & 1)
                    texture.Y = 2 == texture.flags & 3
                    texture.Z = 4 == texture.flags & 7
            elif not set_field(surf, b.name, b.data, SURF1_FIELDS):
                self.debug(f"Surface Block kept as raw data: {b.name}")

        self.surfs[surf.name] = surf

    def read_image(self, surf, texture, b):
        """Read the image of a texture, those without one aren't in textures."""
        if texture is None:
            texture = _surf_texture_5()
            surf.texture_blocks.append(texture)
        texture.raw.append(b)
        path = b.string
        if path == "(none)":
            return
        texture.path = path
        self.clips[texture.clipid] = path
        surf.textures[texture.clipid] = [texture]

    def mapping_tags(self):
        if not self.handle_layer and self.chunkname in self.LAYER_CHUNKS:
            self.debug(f"Background Layer, skipping: {self.chunkname}")
        elif b"SRFS" == self.chunkname:
            self.read_tags()
        elif b"LAYR" == self.chunkname:
            self.read_layr()
        elif b"PNTS" == self.chunkname:
            if len(self.layers) == 0:
                # LWOB files have no LAYR chunk to set this up.
                nlayer = _obj_layer()
                nlayer.name = "Layer 1"
                self.layers.append(nlayer)
            self.read_pnts()
        elif b"POLS" == self.chunkname:
            self.last_pols_count = self.read_pols()
        elif b"PCHS" == self.chunkname:
            self.last_pols_count = self.read_pols()
            self.layers[-1].has_subds = True
        elif b"CRVS" == self.chunkname:
            self.read_crvs()
        elif b"SURF" == self.chunkname:
            self.read_surf()
        else:
            self.raw.append(LWOBlock(self.chunkname, self.bytes))
            self.debug(f"Chunk kept as raw data: {self.chunkname}")
