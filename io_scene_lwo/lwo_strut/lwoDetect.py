import logging
import struct

from .LWO1 import LWO1
from .LWO2 import LWO2
from .LWO3 import LWO3
from .lwoBase import LWOBase
from .lwoExceptions import lwoUnsupportedFileException


def LWODetect(filename, loglevel=logging.INFO) -> LWOBase:
    """Return the parser for the version of the file."""
    with open(filename, "rb") as f:
        header = f.read(12)
    try:
        _, _, chunk_name = struct.unpack(">4sL4s", header)
    except struct.error as e:
        raise Exception(f"Error parsing file header! Filename {filename}") from e

    if chunk_name == b"LWO2":
        return LWO2(filename, loglevel)
    if chunk_name == b"LWO3":
        return LWO3(filename, loglevel)
    if chunk_name in (b"LWOB", b"LWLO"):
        # LWOB and LWLO are the old format, LWLO is a layered object.
        return LWO1(filename, loglevel)
    raise lwoUnsupportedFileException(f"Invalid LWO File Type: {filename}")
