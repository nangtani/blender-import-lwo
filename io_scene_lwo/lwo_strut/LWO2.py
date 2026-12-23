import struct
from typing import Any

from .lwoBase import (
    LWOBase,
    _obj_clip,
    _obj_envelope,
    _obj_layer,
    _obj_node,
    _obj_nodeName,
    _obj_nodeRoot,
    _obj_nodeserver,
    _obj_nodeTag,
    _obj_surf,
    _obj_vmap,
    _surf_position,
    _surf_texture,
)
from .lwoChunk import ANON, LWOBlock, read_string
from .lwoFields import (
    CLIP_FIELDS,
    SURF_FIELDS,
    TEXTURE_FIELDS,
    decode,
    read_vx,
    set_envelopes,
    set_field,
)

# The top 6 bits of the number of points in a polygon are flags.
POINT_COUNT = 0x03FF


def block_data(b):
    """The data of a block, LWO3 holds it in a nested block for some."""
    return b.value.data if b.is_form and b.value else b.data


class LWO2(LWOBase):
    """Read version 2 file, LW 6+."""

    # Chunks that belong to the layer before them.
    LAYER_CHUNKS = (
        b"PNTS",
        b"BBOX",
        b"VMPA",
        b"VMAP",
        b"VMAD",
        b"POLS",
        b"PTAG",
    )

    # These set the values of the surface that every version has.
    SURF_VALUES = {
        b"COLR": ("colr", "fffE"),
        b"DIFF": ("diff", "fE"),
        b"LUMI": ("lumi", "fE"),
        b"SPEC": ("spec", "fE"),
        b"REFL": ("refl", "fE"),
        b"RBLR": ("rblr", "fE"),
        b"TRAN": ("tran", "fE"),
        b"RIND": ("rind", "fE"),
        b"TBLR": ("tblr", "fE"),
        b"TRNL": ("trnl", "fE"),
        b"GLOS": ("glos", "fE"),
        b"SHRP": ("shrp", "fE"),
        b"BUMP": ("bump", "fE"),
        b"SMAN": ("angle", "f"),
    }
    # The last value of these is the index of an envelope.
    POSITION_VALUES = {
        b"CNTR": ("cntr", "fffX"),
        b"SIZE": ("size", "fffX"),
        b"ROTA": ("rota", "fffX"),
        b"FALL": ("fall", "HfffX"),
        b"OREF": ("oref", "S"),
        b"CSYS": ("csys", "H"),
    }
    TEXTURE_VALUES = {
        b"IMAG": ("clipid", "X"),
        b"PROJ": ("projection", "H"),
        b"AXIS": ("axis", "H"),
        b"VMAP": ("uvname", "S"),
    }
    TEXTURE_TYPES = (b"IMAP", b"PROC", b"GRAD", b"SHDR")
    IMAGE_NODES = ("Image", "NormalMap")
    IMAGE_PARAMETERS = (b"IOPC", b"ISCL", b"IPOS", b"IROT", b"IFAL")

    # The clips inside image nodes have no ID, they are given one from here.
    FIRST_NODE_CLIP = 0x1000000

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.file_types = [b"LWO2"]
        self.last_pols_count = 0
        self.pols_type = "FACE"  # Type of the last polygons that were read
        self.last_vmap = ("", "")
        self.next_vmap_params = None  # From a VMPA chunk, for the next map
        self.handle_layer = True

    def read_vx(self):
        """Read a variable-length index."""
        if self.offset + 2 > len(self.bytes):
            self.error(f"Incomplete lwo file, no more valid points: {self.filename}")
        index, self.offset = read_vx(self.bytes, self.offset)
        return index

    def set_clip_source(self, clip, b):
        """Read the block that says where the image comes from."""
        data = block_data(b)
        clip.source = b.name.decode("ascii")
        if b"STIL" == b.name:
            clip.path = read_string(data)[0]
        elif b"ISEQ" == b.name:
            digits, flags, offset, _, start, end = struct.unpack_from(">BBhHhh", data)
            prefix, pos = read_string(data, 10)
            suffix = read_string(data, pos)[0]
            clip.info = dict(
                digits=digits,
                flags=flags,
                offset=offset,
                start=start,
                end=end,
                prefix=prefix,
                suffix=suffix,
            )
            # Use the first image of the sequence.
            clip.path = f"{prefix}{start:0{digits}d}{suffix}"
        elif b"ANIM" == b.name:
            (clip.path, server, flags, rest), _ = decode(data, "SSHR")
            clip.info = dict(server=server, flags=flags, data=rest)
        elif b"XREF" == b.name:
            (index, name), _ = decode(data, "IS")
            clip.info = dict(index=index, name=name)
            clip.path = self.clips.get(index)
        elif b"STCC" == b.name:
            (low, high, clip.path), _ = decode(data, "hhS")
            clip.info = dict(low=low, high=high)
        elif b"UDIM" == b.name:
            clip.path = read_string(data)[0]
        else:
            clip.source = None
            return False
        return True

    def read_clip_blocks(self, index, blocks):
        """Read the source of a clip, and what is changed in the image."""
        clip = _obj_clip()
        clip.index = index
        for b in blocks:
            if ANON == b.name:
                continue
            clip.raw.append(b)
            if clip.source is None and self.set_clip_source(clip, b):
                continue
            if b.name in (b"IFLT", b"PFLT"):  # Plug-in filters
                (name, flags, data), _ = decode(block_data(b), "SHR")
                clip.info.setdefault("filters", []).append(
                    (b.name.decode("ascii"), name, flags, data)
                )
            elif not set_field(clip, b.name, block_data(b), CLIP_FIELDS):
                self.debug(f"Clip Block kept as raw data: {b.name}")
        if clip.path is None:
            names = [b.name for b in clip.raw]
            self.error(f"Unsupported Clip: {names}")
        return clip

    def read_clip(self):
        """Read an image, the path is what most code needs"""
        (c_id,) = self.unpack(">L")
        clip = self.read_clip_blocks(c_id, LWOBlock(b"CLIP", self.bytes[self.offset :]))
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

    def read_envelope(self, index, blocks):
        """Read the keys of an envelope."""
        envelope = _obj_envelope()
        envelope.index = index
        for b in blocks:
            if ANON == b.name:
                continue
            envelope.raw.append(b)
            data = block_data(b)
            if b"NAME" == b.name:
                envelope.name = read_string(data)[0]
            elif b"TYPE" == b.name:
                envelope.type = decode(data, "BB")[0]
            elif b"PRE " == b.name:
                envelope.pre = decode(data, "H")[0]
            elif b"POST" == b.name:
                envelope.post = decode(data, "H")[0]
            elif b"KEY " == b.name:
                envelope.keys.append((*decode(data, "ff")[0], None, ()))
            elif b"SPAN" == b.name and envelope.keys:
                shape, *parameters = decode(data, "4*")[0]
                time, value, _, _ = envelope.keys[-1]
                envelope.keys[-1] = (time, value, shape.strip(), tuple(parameters))
            elif b"CHAN" == b.name:
                envelope.plugins.append(decode(data, "SHR")[0])
            else:
                self.debug(f"Envelope Block kept as raw data: {b.name}")
        return envelope

    def read_layr(self):
        """Read the object's layer data."""
        new_layr = _obj_layer()
        new_layr.index, flags = self.unpack(">HH")
        new_layr.flags = flags

        # The chunks that follow belong to this layer, skip them too.
        self.handle_layer = not (flags > 0 and not self.ch.load_hidden)
        if not self.handle_layer:
            return

        self.info("Reading Object Layer")
        pivot = self.unpack(">fff")
        # Swap Y and Z to match Blender's pitch.
        new_layr.pivot = [pivot[0], pivot[2], pivot[1]]
        layr_name = self.read_lwostring()

        if layr_name:
            new_layr.name = layr_name
        else:
            new_layr.name = f"Layer {new_layr.index + 1}"

        if len(self.bytes) == self.offset + 2:
            (new_layr.parent_index,) = self.unpack(">h")

        self.layers.append(new_layr)

    def read_weightmap(self):
        """Read a weight map's values."""
        self.offset += 2
        name = self.read_lwostring()
        weights = []

        while self.offset < len(self.bytes):
            pnt_id = self.read_vx()
            (value,) = self.unpack(">f")
            weights.append([pnt_id, value])

        self.layers[-1].wmaps[name] = weights

    def read_morph(self, is_abs):
        """Read an endomorph's relative or absolute displacement values."""
        self.offset += 2
        name = self.read_lwostring()
        deltas = []

        while self.offset < len(self.bytes):
            pnt_id = self.read_vx()
            pos = self.unpack(">fff")
            pnt = self.layers[-1].pnts[pnt_id]

            if is_abs:
                if name not in self.layers[-1].absolute_morphs:
                    self.layers[-1].absolute_morphs.append(name)
                # The same place as in read_pnts: Y and Z swapped, from the pivot.
                pivot = self.layers[-1].pivot
                deltas.append(
                    [pnt_id, pos[0] - pivot[0], pos[2] - pivot[1], pos[1] - pivot[2]]
                )
            else:
                # Swap the Y and Z to match Blender's pitch.
                deltas.append(
                    [pnt_id, pnt[0] + pos[0], pnt[1] + pos[2], pnt[2] + pos[1]]
                )

            self.layers[-1].morphs[name] = deltas

    def read_colmap(self):
        """Read the RGB or RGBA color map."""
        (dia,) = self.unpack(">H")
        name = self.read_lwostring()
        colors = {}
        alphas = {}

        if dia == 3:
            while self.offset < len(self.bytes):
                pnt_id = self.read_vx()
                col = self.unpack(">fff")
                colors[pnt_id] = (col[0], col[1], col[2])
        elif dia == 4:
            while self.offset < len(self.bytes):
                pnt_id = self.read_vx()
                col = self.unpack(">ffff")
                colors[pnt_id] = (col[0], col[1], col[2])
                alphas[pnt_id] = col[3]
            self.add_alphas(name, "PointMap", alphas)

        if name in self.layers[-1].colmaps:
            if "PointMap" in self.layers[-1].colmaps[name]:
                self.layers[-1].colmaps[name]["PointMap"].update(colors)
            else:
                self.layers[-1].colmaps[name]["PointMap"] = colors
        else:
            self.layers[-1].colmaps[name] = dict(PointMap=colors)

    def add_alphas(self, name, kind, alphas):
        maps = self.layers[-1].colalphas.setdefault(name, {})
        maps.setdefault(kind, {}).update(alphas)

    def read_normmap(self):
        """Read vertex normal maps."""
        self.offset += 2
        self.layers[-1].norm_name = self.read_lwostring()
        vnorms = {}

        while self.offset < len(self.bytes):
            pnt_id = self.read_vx()
            norm = self.unpack(">fff")
            vnorms[pnt_id] = [norm[0], norm[2], norm[1]]

        self.layers[-1].vnorms = vnorms

    def read_color_vmad(self):
        """Read the Discontinuous (per-polygon) RGB values."""
        (dia,) = self.unpack(">H")
        name = self.read_lwostring()
        colors: dict = {}
        alphas: dict = {}
        abs_pid = len(self.layers[-1].pols) - self.last_pols_count

        if dia == 3:
            while self.offset < len(self.bytes):
                pnt_id = self.read_vx()
                pol_id = self.read_vx()

                # The PolyID in a VMAD can be relative, this offsets it.
                pol_id += abs_pid
                col = self.unpack(">fff")
                if pol_id in colors:
                    colors[pol_id][pnt_id] = (col[0], col[1], col[2])
                else:
                    colors[pol_id] = dict({pnt_id: (col[0], col[1], col[2])})
        elif dia == 4:
            while self.offset < len(self.bytes):
                pnt_id = self.read_vx()
                pol_id = self.read_vx()

                pol_id += abs_pid
                col = self.unpack(">ffff")
                if pol_id in colors:
                    colors[pol_id][pnt_id] = (col[0], col[1], col[2])
                else:
                    colors[pol_id] = dict({pnt_id: (col[0], col[1], col[2])})
                alphas.setdefault(pol_id, {})[pnt_id] = col[3]
            self.add_alphas(name, "FaceMap", alphas)

        if name in self.layers[-1].colmaps:
            if "FaceMap" in self.layers[-1].colmaps[name]:
                self.layers[-1].colmaps[name]["FaceMap"].update(colors)
            else:
                self.layers[-1].colmaps[name]["FaceMap"] = colors
        else:
            self.layers[-1].colmaps[name] = dict(FaceMap=colors)

    def read_uvmap(self):
        """Read the simple UV coord values."""
        self.offset += 2
        name = self.read_lwostring()
        uv_coords = {}

        while self.offset < len(self.bytes):
            pnt_id = self.read_vx()
            pos = self.unpack(">ff")
            uv_coords[pnt_id] = (pos[0], pos[1])

        if name in self.layers[-1].uvmaps_vmap:
            if "PointMap" in self.layers[-1].uvmaps_vmap[name]:
                self.layers[-1].uvmaps_vmap[name]["PointMap"].update(uv_coords)
            else:
                self.layers[-1].uvmaps_vmap[name]["PointMap"] = uv_coords
        else:
            self.layers[-1].uvmaps_vmap[name] = dict(PointMap=uv_coords)

    def read_uv_vmad(self):
        """Read the Discontinuous (per-polygon) uv values."""
        self.offset += 2
        name = self.read_lwostring()
        uv_coords: dict = {}
        abs_pid = len(self.layers[-1].pols) - self.last_pols_count

        while self.offset < len(self.bytes):
            pnt_id = self.read_vx()
            pol_id = self.read_vx()

            pol_id += abs_pid
            pos = self.unpack(">ff")
            if pol_id in uv_coords:
                uv_coords[pol_id][pnt_id] = (pos[0], pos[1])
            else:
                uv_coords[pol_id] = dict({pnt_id: (pos[0], pos[1])})

        if name in self.layers[-1].uvmaps_vmad:
            if "FaceMap" in self.layers[-1].uvmaps_vmad[name]:
                self.layers[-1].uvmaps_vmad[name]["FaceMap"].update(uv_coords)
            else:
                self.layers[-1].uvmaps_vmad[name]["FaceMap"] = uv_coords
        else:
            self.layers[-1].uvmaps_vmad[name] = dict(FaceMap=uv_coords)

    def read_weight_vmad(self):
        """Read the VMAD Weight values."""
        self.offset += 2
        name = self.read_lwostring()
        if name != "Edge Weight":
            # Only the Catmull-Clark edge weights have their own attribute
            self.read_vmap(True)
            return

        # Some info: LW stores a face's points in a clock-wize order (with the
        # normal pointing at you). This gives edges a 'direction' which is used
        # when it comes to storing CC edge weight values. The weight is given
        # to the point preceding the edge that the weight belongs to.
        abs_pid = len(self.layers[-1].pols) - self.last_pols_count
        while self.offset < len(self.bytes):
            pnt_id = self.read_vx()
            pol_id = self.read_vx() + abs_pid
            (weight,) = self.unpack(">f")

            face_pnts = self.layers[-1].pols[pol_id]
            try:
                # Find the point's location in the polygon's point list
                first_idx = face_pnts.index(pnt_id)
            except ValueError:
                continue

            # Then get the next point in the list, or wrap around to the first
            if first_idx == len(face_pnts) - 1:
                second_pnt = face_pnts[0]
            else:
                second_pnt = face_pnts[first_idx + 1]

            self.layers[-1].edge_weights[f"{second_pnt} {pnt_id}"] = weight

    def read_normal_vmad(self):
        """Read the VMAD Split Vertex Normals"""
        self.offset += 2
        self.layers[-1].norm_name = self.read_lwostring()
        lnorms = self.layers[-1].lnorms
        abs_pid = len(self.layers[-1].pols) - self.last_pols_count

        while self.offset < len(self.bytes):
            pnt_id = self.read_vx()
            pol_id = self.read_vx() + abs_pid
            norm = self.unpack(">fff")
            if pol_id not in lnorms.keys():
                lnorms[pol_id] = []
            lnorms[pol_id].append([pnt_id, norm[0], norm[2], norm[1]])

        self.info(f"LENGTH {len(lnorms.keys())}")

    def read_vmap(self, per_pol):
        """Read any vertex map, without changing the values."""
        dimension, name = decode(self.bytes, "4HS")[0][1:]
        vmap = _obj_vmap(self.last_vmap[0], name, dimension, per_pol)
        abs_pid = len(self.layers[-1].pols) - self.last_pols_count
        data = self.bytes
        fmt = struct.Struct(f">{dimension}f")
        offset = read_string(data, 6)[1]
        while offset < len(data):
            pnt_id, offset = read_vx(data, offset)
            values = vmap.values
            if per_pol:
                pol_id, offset = read_vx(data, offset)
                values = values.setdefault(pol_id + abs_pid, {})
            values[pnt_id] = fmt.unpack_from(data, offset)
            offset += fmt.size
        self.layers[-1].vmaps.append(vmap)

    def parse_pols(self, mask):
        """
        Return the polygons as [(flags, points)], or None if that isn't what
        the data holds.
        """
        data = self.bytes
        offset = self.offset
        pols = []
        try:
            while offset < len(data):
                (count,) = struct.unpack_from(">H", data, offset)
                offset += 2
                pnts = []
                for _ in range(count & mask):
                    pnt, offset = read_vx(data, offset)
                    pnts.append(pnt)
                pols.append((count & ~mask, pnts))
        except (IndexError, struct.error):
            return None
        return pols

    def split_pols(self):
        """
        Read the polygons of any type.

        The format has at most 1023 points in a polygon, with flags in the
        rest of the bits of the count. There are files with more points than
        that, so it's only taken as flags if it doesn't make sense otherwise.
        """
        pols = self.parse_pols(0xFFFF)
        if pols is not None:
            count = len(self.layers[-1].pnts)
            if all(len(x) <= POINT_COUNT or max(x) < count for _, x in pols):
                return pols
        masked = self.parse_pols(POINT_COUNT)
        if masked is None and pols is None:
            self.error(f"Incomplete lwo file, no more valid points: {self.filename}")
        return masked or pols or []

    def read_pols(self):
        """Read the layer's polygons, each one is just a list of point indexes."""
        layer = self.layers[-1]
        self.info(f"    Reading Layer ({layer.name}) Polygons")
        old_pols_count = len(layer.pols)

        for flags, pnts in self.split_pols():
            if flags:
                layer.pol_flags[len(layer.pols)] = flags
            pnts.reverse()  # correct normals
            layer.pols.append(pnts)

        self.last_pols_count = len(layer.pols) - old_pols_count
        layer.pol_types.append((self.pols_type, old_pols_count, self.last_pols_count))

    def read_bones(self):
        """Read the layer's skelegons."""
        self.info(f"    Reading Layer ({self.layers[-1].name}) Bones")

        for _, pnts in self.split_pols():
            self.layers[-1].bones.append(pnts)

    def read_bone_tags(self, type):
        """Read the bone name or roll tags."""

        if "BONE" == type:
            bone_dict = self.layers[-1].bone_names
        elif "BNUP" == type:
            bone_dict = self.layers[-1].bone_rolls
        else:
            return

        while self.offset < len(self.bytes):
            pid = self.read_vx()
            (tid,) = self.unpack(">H")
            bone_dict[pid] = self.tags[tid]

    def read_tag_map(self, tag_type):
        """Read the tags of polygons, of a type that isn't used here."""
        layer = self.layers[-1]
        if "FACE" == self.pols_type:
            first = len(layer.pols) - self.last_pols_count
            tags = layer.pol_tags.setdefault(tag_type, {})
        else:
            first = 0
            tags = layer.other_tags.setdefault((self.pols_type, tag_type), {})

        data = self.bytes
        offset = self.offset
        while offset < len(data):
            pol_id, offset = read_vx(data, offset)
            (tags[pol_id + first],) = struct.unpack_from(">H", data, offset)
            offset += 2

    def read_position(self, blocks):
        """Read the placement of a texture."""
        p = _surf_position()
        for b in blocks:
            p.raw.append(b)
            if not set_field(p, b.name, block_data(b), self.POSITION_VALUES):
                self.debug(f"Position Block kept as raw data: {b.name}")
        return p

    def read_texture_header(self, texture, header, blocks):
        """Read what every type of texture has."""
        texture.type = header.name.decode("ascii")
        for b in blocks:
            data = block_data(b)
            if ANON == b.name:
                texture.ordinal = data.split(b"\0")[0]
            elif b"CHAN" == b.name:
                texture.channel = data[:4].decode("ascii")
            elif b"OPAC" == b.name:
                values, envelopes = decode(data, "HfE")
                texture.opactype, texture.opac = values
                set_envelopes(texture, b.name, envelopes)
            elif b"ENAB" == b.name:
                (texture.enab,) = b.unpack(">H")
            elif b"NEGA" == b.name:
                (texture.nega,) = b.unpack(">H")
            elif b"AXIS" == b.name:
                (texture.disp_axis,) = b.unpack(">H")
                texture.axis = texture.disp_axis
            else:
                self.debug(f"Texture Header Block is raw data only: {b.name}")

    def read_texture_block(self, texture, b):
        """Read what depends on the type of the texture."""
        data = block_data(b)
        if b"TMAP" == b.name:
            texture.position = self.read_position(b)
        elif b"FUNC" == b.name:  # This is the procedural or shader
            texture.func, offset = read_string(data)
            texture.func_data = data[offset:]
        elif b"FKEY" == b.name:
            keys = struct.iter_unpack(">5f", data[: len(data) // 20 * 20])
            texture.fkey = [(key[0], key[1:]) for key in keys]
        elif b"IKEY" == b.name:
            texture.ikey = struct.unpack(f">{len(data) // 2}H", data)
        elif not (
            set_field(texture, b.name, data, self.TEXTURE_VALUES)
            or set_field(texture, b.name, data, TEXTURE_FIELDS)
        ):
            self.debug(f"Texture Block kept as raw data: {b.name}")

    def read_texture(self, blok):
        """Read one texture layer or shader, or return None."""
        texture = _surf_texture()
        for i, b in enumerate(blok):
            texture.raw.append(b)
            if 0 == i:
                if b.name not in self.TEXTURE_TYPES:
                    self.error(f"Unimplemented texture type: {b.name}")
                    return None
                # The first thing in the header is a string, not a block.
                offset = read_string(b.data)[1]
                texture.ordinal = b.data.split(b"\0")[0]
                self.read_texture_header(texture, b, LWOBlock(b.name, b.data[offset:]))
            else:
                self.read_texture_block(texture, b)
        return texture

    def read_surf_tags(self):
        """Read the list of PolyIDs and tag indexes."""
        self.info(f"    Reading Layer ({self.layers[-1].name}) Surface Assignments")

        # Read in the PolyID/Surface Index pairs.
        abs_pid = len(self.layers[-1].pols) - self.last_pols_count
        if 0 == len(self.layers[-1].pols):
            return
        if abs_pid < 0:
            raise Exception(
                len(self.layers[-1].pols), self.last_pols_count, self.layers[-1].pols
            )
        while self.offset < len(self.bytes):
            pid = self.read_vx()
            (sid,) = self.unpack(">H")
            if sid not in self.layers[-1].surf_tags:
                self.layers[-1].surf_tags[sid] = []
            self.layers[-1].surf_tags[sid].append(pid + abs_pid)

    def read_surf(self):
        """Read the object's surface data."""
        if len(self.surfs) == 0:
            self.info("Reading Object Surfaces")

        surf = _obj_surf()
        name = self.read_lwostring()
        if len(name) != 0:
            surf.name = name
        surf.source_name = self.read_lwostring()

        for b in LWOBlock(b"SURF", self.bytes[self.offset :]):
            surf.raw.append(b)
            if b"BLOK" == b.name:
                texture = self.read_texture(b)
                if texture is not None:
                    surf.texture_blocks.append(texture)
                    surf.textures.setdefault(texture.channel, []).append(texture)
            elif b"NODS" == b.name:
                surf.nodes = self.read_nodes(b)
            elif not (
                set_field(surf, b.name, b.data, self.SURF_VALUES)
                or set_field(surf, b.name, b.data, SURF_FIELDS)
            ):
                self.debug(f"Surface Block kept as raw data: {b.name}")

        surf.smooth = surf.angle > 0.0
        self.surfs[surf.name] = surf

    def read_parameter(self, b):
        """
        Return (values, envelope) of a node setting, or None if it isn't
        stored as a parameter.

        The envelope is None if there isn't one. It is the envelope itself if
        the node holds it, otherwise a tuple with the index of the envelope of
        each value.
        """
        if b.is_form:
            vprm = b.find(b"VPRM")
            vpvl = vprm and vprm.find(b"VPVL")
            first, *blocks = list(vpvl or []) or [None]
            data = first and first.data
        elif b"VPRM" == b.data[:4]:
            # There are two numbers before the block with the values.
            vpvl = LWOBlock(b"VPRM", b.find(b"VPRM").data[8:]).find(b"VPVL")
            data = vpvl and vpvl.data
            blocks = []
            if data and b"ENVL" in data:
                end = data.index(b"ENVL")
                blocks = list(LWOBlock(b"VPVL", data[end:]))
                data = data[:end]
        else:
            return None
        if not data:
            return None

        envelopes = []
        for e in blocks:
            if b"ENVL" != e.name:
                continue
            if e.is_form:
                (index,) = e.value.unpack(">H")
                envelopes.append(self.read_envelope(index, e))
            else:
                index, offset = read_vx(e.data, 0)
                form = LWOBlock(b"ENVL", e.data[offset:])
                envelopes.append(self.read_envelope(index, form))

        # The values are followed by a flag, that says if there are envelopes.
        # If these aren't in the node, then there is an index for each value.
        length = len(data) - 2
        if 0 == length % 6 and not blocks and data[-2:] != b"\0\0":
            count = length // 6
            *values, flag = struct.unpack_from(f">{count}fH", data)
            if flag:
                return tuple(values), struct.unpack_from(
                    f">{count}H", data, 4 * count + 2
                )
        if 0 != length % 4:
            self.warning(f"Unknown layout of a node setting: {b.name}")
            return None
        *values, _ = struct.unpack(f">{length // 4}fH", data)
        if len(envelopes) < 2:
            return tuple(values), envelopes[0] if envelopes else None
        return tuple(values), tuple(envelopes)

    def add_setting(self, owner, name, parameter):
        """Keep a value that was returned by read_parameter."""
        values, envelope = parameter
        owner.settings[name] = values
        if envelope is not None:
            owner.envelopes[name] = envelope

    def read_gradient(self, form):
        """Return the keys of a gradient node, each starts with a CINP."""
        keys: list = []
        for b in form:
            if b"CINP" == b.name:
                keys.append({})
            if not keys:
                continue
            name = b.name.decode("ascii", "replace")
            parameter = self.read_parameter(b)
            if parameter is not None:
                keys[-1][name], envelope = parameter
                if envelope is not None:
                    keys[-1].setdefault("envelopes", {})[name] = envelope
            elif b"CKNM" == b.name:
                keys[-1][name] = b.string
            elif 4 == len(b.data):
                (keys[-1][name],) = b.unpack(">I")
            else:
                keys[-1][name] = b.data
        return keys

    def read_node_data(self, form, node):
        """Read the settings of a node, by the name of their block."""
        for b in form:
            name = b.name.decode("ascii", "replace")
            parameter = self.read_parameter(b)
            if parameter is not None:
                self.add_setting(node, name, parameter)
            elif b"CKEY" == b.name:
                node.gradient = self.read_gradient(b)
            elif not b.is_form:
                node.settings[name] = b.data
                if b"IWAT" == b.data[:4] and type(b) is LWOBlock:
                    node.textures[name] = self.read_node_layers(b)
        if node.name in self.IMAGE_NODES:
            self.read_image(form, node)

    def read_node_layers(self, b):
        """Read the texture layers that a node holds, such as a Color Layer."""
        iwat = b.find(b"IWAT")
        tblk = iwat.find(b"TBLK")
        textures = [
            self.read_texture(blok) for blok in tblk or () if b"BLOK" == blok.name
        ]
        return [texture for texture in textures if texture is not None]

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
                index: Any = 0
                if envelope is not None:
                    first = envelope[0] if isinstance(envelope, tuple) else envelope
                    index = getattr(first, "index", first)
            elif b.name in self.IMAGE_PARAMETERS:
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

    def read_node_tags(self, form, node):
        t = _obj_nodeTag()
        node.raw = list(form)
        for b in form:
            if b"NRNM" == b.name:  # RealName
                t.realname = b.string
            elif b"NNME" == b.name:  # Name
                t.name = b.string
            elif b"NCRD" == b.name:  # Coordinates
                t.coords = b.unpack(">ii")
            elif b"NMOD" == b.name:  # Mode
                (t.mode,) = b.unpack(">I")
            elif b"NDTA" == b.name:  # Data
                self.read_node_data(b, node)
            elif b"NPRW" == b.name:  # Preview
                t.preview = b.string
            elif b"NCOM" == b.name:  # Comment
                t.comment = b.string
            elif b"NPLA" == b.name:  # Placement
                (t.placement,) = b.unpack(">I")
        node.tag = t

    def read_node_root(self, form):
        t = _obj_nodeRoot()
        for b in form:
            if b"NLOC" == b.name:  # Location
                t.loc = b.unpack(">II")
            elif b"NZOM" == b.name:  # Zoom
                (t.zoom,) = b.unpack(">f")
            elif b"NSTA" == b.name:  # State
                # The LWO3 format page has 1 as disabled. The node editor page
                # of the SDK has 1 as enabled, and that is what files have.
                t.disabled = 0 == b.unpack(">H")[0]
        return t

    def read_node_servers(self, form):
        """Read the nodes, each one is a server name followed by its tags."""
        servers = []
        for b in form:
            if b"NSRV" == b.name:
                node = _obj_nodeserver()
                node.name = b.string
                servers.append(node)
            elif b"NTAG" == b.name and servers:
                self.read_node_tags(b, servers[-1])
        return servers

    def read_node_connections(self, form):
        """Read the links between nodes, each one starts with an INME."""
        connections = []
        for b in form:
            if b"INME" == b.name:  # NodeName
                connections.append(_obj_nodeName())
                connections[-1].name = b.string
            elif not connections:
                continue
            elif b"IINM" == b.name:  # InputName
                connections[-1].inputname = b.string
            elif b"IINN" == b.name:  # InputNodeName
                connections[-1].inputnodename = b.string
            elif b"IONM" == b.name:  # InputOutputName
                connections[-1].inputoutputname = b.string
        return connections

    def read_nodes(self, form):
        n = _obj_node()
        n.raw = list(form)
        for b in form:
            if b"NVER" == b.name:
                (n.version,) = b.unpack(">I")
            elif b"NROT" == b.name:
                n.root = self.read_node_root(b)
            elif b"NNDS" == b.name:
                n.servers = self.read_node_servers(b)
            elif b"NCON" == b.name:
                n.connections = self.read_node_connections(b)
            else:
                self.debug(f"Unimplemented Node Block: {b.name}")
        return n

    def set_last_vmap(self):
        """Keep which vertex map this is, and the VMPA chunk before it."""
        vmap_type, _, name = decode(self.bytes, "4HS")[0]
        self.last_vmap = (vmap_type.strip(), name)
        if self.next_vmap_params is not None:
            params = (*self.last_vmap, *self.next_vmap_params)
            self.layers[-1].vmap_params.append(params)
            self.next_vmap_params = None

    def mapping_tags(self):
        if not self.handle_layer and self.chunkname in self.LAYER_CHUNKS:
            self.debug(f"Hidden Layer, skipping: {self.chunkname}")
        elif b"TAGS" == self.chunkname:
            self.read_tags()
        elif b"LAYR" == self.chunkname:
            self.read_layr()
        elif b"PNTS" == self.chunkname:
            self.read_pnts()
        elif b"VMAP" == self.chunkname:
            (vmap_type,) = self.unpack("4s")
            self.set_last_vmap()

            if vmap_type == b"WGHT":
                self.read_weightmap()
            elif vmap_type == b"MORF":
                self.read_morph(False)
            elif vmap_type == b"SPOT":
                self.read_morph(True)
            elif vmap_type == b"TXUV":
                self.read_uvmap()
            elif vmap_type == b"RGB " or vmap_type == b"RGBA":
                self.read_colmap()
            elif vmap_type == b"NORM":
                self.read_normmap()
            else:
                self.read_vmap(False)

        elif b"VMAD" == self.chunkname:
            (vmad_type,) = self.unpack("4s")
            self.set_last_vmap()

            if vmad_type == b"TXUV":
                self.read_uv_vmad()
            elif vmad_type == b"RGB " or vmad_type == b"RGBA":
                self.read_color_vmad()
            elif vmad_type == b"WGHT":
                # We only read the Edge Weight map if it's there.
                self.read_weight_vmad()
            elif vmad_type == b"NORM":
                self.read_normal_vmad()
            else:
                self.read_vmap(True)

        elif b"POLS" == self.chunkname:
            (face_type,) = self.unpack("4s")
            # PTCH is LW's Subpatches, SUBD is CatmullClark.
            if face_type in (b"FACE", b"PTCH", b"SUBD"):
                self.pols_type = face_type.decode("ascii")
                self.read_pols()
                self.pols_type = "FACE"
                if face_type != b"FACE":
                    self.layers[-1].has_subds = True
            elif face_type == b"BONE":
                self.pols_type = "BONE"
                self.read_bones()
            else:
                self.pols_type = face_type.decode("ascii", "replace").strip()
                pols = self.parse_pols(POINT_COUNT)
                if pols is None:
                    self.layers[-1].raw.append(LWOBlock(self.chunkname, self.bytes))
                    self.error(f"Unsupported face_type: {face_type}")
                else:
                    self.layers[-1].other_pols.setdefault(self.pols_type, []).extend(
                        pols
                    )

        elif b"PTAG" == self.chunkname:
            (tag_type,) = self.unpack("4s")
            # The tags are for the polygons before them, which can be bones.
            if tag_type == b"SURF" and "FACE" == self.pols_type:
                self.read_surf_tags()
            elif tag_type == b"BNUP":
                self.read_bone_tags("BNUP")
            elif tag_type == b"BONE":
                self.read_bone_tags("BONE")
            else:
                self.read_tag_map(tag_type.decode("ascii", "replace").strip())
        elif b"SURF" == self.chunkname:
            self.read_surf()
        elif b"CLIP" == self.chunkname:
            self.read_clip()
        elif b"BBOX" == self.chunkname:
            self.layers[-1].bbox[0] = self.unpack(">fff")
            self.layers[-1].bbox[1] = self.unpack(">fff")
        elif b"VMPA" == self.chunkname:  # For the vertex map after it
            self.next_vmap_params = self.unpack(">II")
        elif b"ENVL" == self.chunkname:
            index = self.read_vx()
            blocks = LWOBlock(b"ENVL", self.bytes[self.offset :])
            self.envelopes[index] = self.read_envelope(index, blocks)
        elif b"DESC" == self.chunkname:
            self.description = self.read_lwostring()
        elif b"TEXT" == self.chunkname:
            self.comment = self.read_lwostring()
        elif b"OTAG" == self.chunkname:
            tag = read_string(self.bytes, 4)[0]
            self.object_tags.append((self.bytes[:4].decode("ascii").strip(), tag))
        else:
            self.raw.append(LWOBlock(self.chunkname, self.bytes))
            self.debug(f"Chunk kept as raw data: {self.chunkname}")
