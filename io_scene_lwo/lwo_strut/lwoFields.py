"""
How the data of each block is laid out, and which attribute it is kept in.

Each entry is: block name -> (attribute, layout). The codes of a layout are:

    B H h I i f  as in the struct module, big endian
    4            a four character ID
    X            a variable-length index, 2 or 4 bytes
    E            an envelope index, kept apart from the values
    S            a zero-padded string
    *            all of the remaining data, as floats
    R            all of the remaining data, as bytes

A layout with one value gives that value, otherwise it is a tuple. Older files
can leave out the last values, these are None.
"""

import struct

from .lwoChunk import read_string

SURF_FIELDS = {
    b"SIDE": ("side", "H"),
    b"RFOP": ("rfop", "H"),
    b"RIMG": ("rimg", "X"),
    b"RSAN": ("rsan", "fE"),
    b"TROP": ("trop", "H"),
    b"TIMG": ("timg", "X"),
    b"TSAN": ("tsan", "fE"),
    b"CLRH": ("clrh", "fE"),
    b"CLRF": ("clrf", "fE"),
    b"ADTR": ("adtr", "fE"),
    b"GVAL": ("gval", "fE"),
    b"GLOW": ("glow", "HfEfE"),
    b"LINE": ("line", "HfEfffE"),
    b"ALPH": ("alph", "Hf"),
    b"VCOL": ("vcol", "fE4S"),
    b"NORM": ("norm", "S"),
    b"NVSK": ("nvsk", "H"),
    b"VERS": ("vers", "I"),
    b"CMNT": ("cmnt", "S"),
}

TEXTURE_FIELDS = {
    b"WRAP": ("wrap", "HH"),
    b"WRPW": ("wrpw", "fE"),
    b"WRPH": ("wrph", "fE"),
    b"AAST": ("aast", "Hf"),
    b"PIXB": ("pixb", "H"),
    b"STCK": ("stck", "Hf"),
    b"TAMP": ("tamp", "fE"),
    b"VALU": ("valu", "*"),
    b"PNAM": ("pnam", "S"),
    b"INAM": ("inam", "S"),
    b"GRST": ("grst", "f"),
    b"GREN": ("gren", "f"),
    b"GRPT": ("grpt", "H"),
}

CLIP_FIELDS = {
    b"TIME": ("time", "fff"),
    b"CLRS": ("clrs", "HHS"),
    b"CLRA": ("clra", "HHS"),
    b"FILT": ("filt", "H"),
    b"DITH": ("dith", "H"),
    b"CONT": ("cont", "fE"),
    b"BRIT": ("brit", "fE"),
    b"SATR": ("satr", "fE"),
    b"HUE ": ("hue", "fE"),
    b"GAMM": ("gamm", "fE"),
    b"NEGA": ("nega", "H"),
    b"AMOD": ("amod", "H"),
    b"FLAG": ("flag", "I"),
}

# LWOB. The float versions of the surface values are more precise than the
# ones that surf.diff and so on are set from.
SURF1_FIELDS = {
    b"FLAG": ("flag", "H"),
    b"VLUM": ("vlum", "f"),
    b"VDIF": ("vdif", "f"),
    b"VSPC": ("vspc", "f"),
    b"VRFL": ("vrfl", "f"),
    b"VTRN": ("vtrn", "f"),
    b"RFLT": ("rfop", "H"),
    b"RIMG": ("rimg", "S"),
    b"ALPH": ("alph", "HH"),
    b"GLOW": ("gval", "f"),
    b"EDGE": ("edge", "f"),
}

TEXTURE1_FIELDS = {
    b"TFLG": ("flags", "H"),
    b"TSIZ": ("size", "fff"),
    b"TCTR": ("cntr", "fff"),
    b"TFAL": ("fall", "fff"),
    b"TVEL": ("velocity", "fff"),
    b"TREF": ("oref", "S"),
    b"TCLR": ("colr", "BBBB"),
    b"TVAL": ("valu", "h"),
    b"TAMP": ("tamp", "f"),
    b"TOPC": ("opac", "f"),
    b"TAAS": ("aast", "f"),
    b"TWRP": ("wrap", "HH"),
    b"TALP": ("alpha", "R"),
    b"TFP0": ("tfp0", "f"),
    b"TFP1": ("tfp1", "f"),
    b"TFP2": ("tfp2", "f"),
    b"TFP3": ("tfp3", "f"),
    b"TIP0": ("tip0", "h"),
    b"TIP1": ("tip1", "h"),
    b"TIP2": ("tip2", "h"),
    b"TIP3": ("tip3", "h"),
}


def read_vx(data, offset):
    """Return a variable-length index, and the offset of what follows it."""
    if data[offset] != 255:
        return struct.unpack_from(">H", data, offset)[0], offset + 2
    return struct.unpack_from(">I", data, offset)[0] & 0xFFFFFF, offset + 4


def decode(data, layout):
    """Return the values, and the envelope indexes, of the data of a block."""
    values: list = []
    envelopes = []
    offset = 0
    for code in layout:
        value = None
        if "*" == code:
            count = (len(data) - offset) // 4
            values.extend(struct.unpack_from(f">{count}f", data, offset))
            offset += 4 * count
            continue
        elif "R" == code:
            value = data[offset:]
            offset = len(data)
        elif "S" == code:
            if offset < len(data):
                value, offset = read_string(data, offset)
        elif code in "XE":
            if offset + 2 <= len(data):
                value, offset = read_vx(data, offset)
            if "E" == code:
                envelopes.append(value or 0)
                continue
        else:
            fmt = ">4s" if "4" == code else ">" + code
            if offset + struct.calcsize(fmt) <= len(data):
                (value,) = struct.unpack_from(fmt, data, offset)
                offset += struct.calcsize(fmt)
            if "4" == code and value is not None:
                value = value.decode("ascii", "replace")
        values.append(value)

    if 1 == len(layout.replace("E", "")) and "*" != layout:
        return values[0], envelopes
    return tuple(values), envelopes


def write_vx(index):
    """The reverse of read_vx."""
    if not 0 <= index < 0xFFFFFF:
        raise ValueError(f"Index doesn't fit in an LWO file: {index}")
    if index < 0xFF00:
        return struct.pack(">H", index)
    return struct.pack(">I", index | 0xFF000000)


def write_string(text):
    """The reverse of read_string, text can be bytes as well."""
    if not isinstance(text, bytes):
        text = text.encode("utf-8")
    return text + b"\0" * (2 - len(text) % 2)


def encode(value, layout, envelopes=0):
    """
    The reverse of decode.

    The envelopes are one index, or a tuple of them if the layout has more.
    Values that are None at the end are left out, with all that follows them.
    """
    if 1 == len(layout.replace("E", "")) and "*" != layout:
        value = (value,)
    values = list(value)
    indexes = list(envelopes) if isinstance(envelopes, tuple) else [envelopes]
    data = b""
    for code in layout:
        if "*" == code:
            data += struct.pack(f">{len(values)}f", *values)
            break
        if "E" == code:
            data += write_vx(indexes.pop(0) if indexes else 0)
            continue
        x = values.pop(0)
        if x is None:
            break
        if "R" == code:
            data += x
        elif "S" == code:
            data += write_string(x)
        elif "X" == code:
            data += write_vx(x)
        elif "4" == code:
            data += x.encode("ascii").ljust(4)
        else:
            data += struct.pack(">" + code, x)
    return data


def set_envelopes(owner, name, envelopes):
    """Keep the envelopes that a block refers to, 0 means there is none."""
    if any(envelopes):
        name = name.decode("ascii", "replace").strip()
        single = 1 == len(envelopes)
        owner.envelopes[name] = envelopes[0] if single else tuple(envelopes)


def fill_missing(value, default):
    """Return the value, with the default for each part that the data was short of."""
    if value is None:
        return default
    if isinstance(value, tuple) and isinstance(default, (tuple, list)):
        if None in value and len(value) == len(default):
            pairs = zip(value, default, strict=True)
            return tuple(d if v is None else v for v, d in pairs)
    return value


def set_field(owner, name, data, fields):
    """Set the attribute that a block belongs to. Returns False if unknown."""
    if name not in fields:
        return False
    attribute, layout = fields[name]
    value, envelopes = decode(data, layout)
    setattr(owner, attribute, fill_missing(value, getattr(owner, attribute, None)))
    set_envelopes(owner, name, envelopes)
    return True
