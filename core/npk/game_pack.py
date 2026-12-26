"""
A folder that stands in for the game's own: the files the Main Character Creator reads, unpacked, and its finished
lists. PackIndex and RootTables open it like a game folder. It holds the game's art, so it is not for sharing.
"""

from __future__ import annotations

import io
import mmap
import pickle
from pathlib import Path

NAMES = "files.idx"  # {"files": [path], "places": an array of (part, offset, stored size, size), "parts": how many}
PART = "files_{}.bin"
KEPT = "kept_{}.pkl"  # a finished list, by name
TABLE = "table_{}.pkl"  # a game table's rows
ROOT = "<root>\\"  # before the name of a file of the root packs, which RootTables reads


def is_pack(folder) -> bool:
    return (Path(folder) / NAMES).is_file()


def dump(value, stream, stand_ins=()) -> None:
    """Pickle value; each of stand_ins, (name, object), is only named in it and given again to load()."""
    names = {id(thing): name for name, thing in stand_ins}

    class Pickler(pickle.Pickler):
        def persistent_id(self, thing):
            return names.get(id(thing))

    Pickler(stream, protocol=5).dump(value)


def load(data: bytes, stand_ins=()):
    given = dict(stand_ins)

    class Unpickler(pickle.Unpickler):
        def persistent_load(self, name):
            return given[name]

    return Unpickler(io.BytesIO(data)).load()


class PackFiles:
    def __init__(self, folder):
        self.folder = Path(folder)
        with open(self.folder / NAMES, "rb") as stream:
            names = pickle.load(stream)
        self.paths: list[str] = names["files"]
        self.places = names["places"]
        self.numbers = {path: number for number, path in enumerate(self.paths)}
        self.parts = []
        for number in range(names["parts"]):
            with open(self.folder / PART.format(number), "rb") as stream:
                self.parts.append(mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ))

    def data(self, number: int) -> bytes:
        part, offset, stored, size = (int(value) for value in self.places[number])
        blob = self.parts[part][offset : offset + stored] if stored else b""
        if stored == size:
            return blob
        import lz4.block

        return lz4.block.decompress(blob, uncompressed_size=size)

    def kept(self, name: str, stand_ins=()):
        """A finished list, or None when the pack has none of that name."""
        path = self.folder / name
        return load(path.read_bytes(), stand_ins) if path.is_file() else None


_OPEN: dict[str, PackFiles] = {}


def files_of(folder) -> PackFiles:
    """The pack in a folder, opened once."""
    key = str(folder)
    if key not in _OPEN:
        _OPEN[key] = PackFiles(folder)
    return _OPEN[key]
