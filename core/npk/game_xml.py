"""Reading the game's XML files (.gim, .sfx, .animconfig, the rig): their bytes, their tree, the mesh a .gim draws."""

from __future__ import annotations

import xml.etree.ElementTree as ET

END = b"</NeoX>"


def reader(index):
    """read(path) -> the file's bytes from the game index, or None."""

    def read(path):
        found = index.read(path)
        return found[0] if found else None

    return read


def parse(data: bytes):
    """The root element of a file's bytes. Some files carry bytes after their closing tag: they are cut off."""
    end = data.find(END)
    return ET.fromstring(data[: end + len(END)] if end >= 0 else data)


def gim_mesh(read, gim: str) -> str:
    """The .mesh a .gim draws: its Mesh attribute, else the file of the same name next to it."""
    data = read(gim)
    try:
        attribute = ET.fromstring(data).get("Mesh") if data else None
    except ET.ParseError:
        attribute = None
    if attribute and attribute.lower() != "false":
        return attribute.replace("/", "\\")
    return gim.rsplit(".", 1)[0] + ".mesh"
