"""
What the Main Character Creator makes from the game's files at its start, kept next to the app for the next one: the
interface pictures and the item lists. Each file goes with the game's packs and the app's version it was made from;
when either has changed it is made anew.
"""

from __future__ import annotations

import io
import json
import os
import pickle
import sys
import zlib
from pathlib import Path

from core.logger import get_logger
from core.npk import game_pack, game_tables
from core.npk.stage_export import resource_dirs

VERSION = 1
SPRITES = "creator_pictures_cache.bin"
LISTS = "creator_lists_cache.bin"


def _path(name: str) -> str:
    from core.utils import get_application_path

    return os.path.join(get_application_path(), name)


def _file_stamp(path) -> tuple:
    stat = os.stat(path)
    return str(path).lower(), stat.st_size, stat.st_mtime_ns


def _app_stamp() -> list:
    """The app's program file, and its sources where it runs from them."""
    files = [_file_stamp(sys.executable)]
    source = Path(_app_stamp.__code__.co_filename)
    if source.is_file():
        root = source.resolve().parents[2]
        files += [_file_stamp(path) for part in ("core", "gui") for path in sorted((root / part).rglob("*.py"))]
    return files


def stamp(index, *also) -> str | None:
    """Changes with the game's packs, the app and also; None: nothing can be kept (no game folder)."""
    packs = getattr(index, "packs", None)
    if not packs:
        return None
    try:
        paths = {path for places in packs.values() for path in places}
        for layer in index.layers:
            others = [res / "resdb" for res in resource_dirs(layer)]
            others += [layer / game_tables.ROOT_PACK, layer / game_tables.PATCH_FOLDER / game_tables.ROOT_PACK]
            paths.update(path for path in others if path.is_file())
        files = [_file_stamp(path) for path in sorted(paths)]
        return f"{VERSION}-{zlib.crc32(repr((files, _app_stamp(), also)).encode('utf-8')):08x}"
    except OSError:
        return None


def _read(name: str, current: str | None):
    """(what the header holds, the parts' bytes) of a kept file, or None when there is none for this stamp."""
    if current is None:
        return None
    try:
        with open(_path(name), "rb") as stream:
            header = json.loads(stream.readline())
            if header["stamp"] != current:
                return None
            parts = [zlib.decompress(stream.read(size)) for size in header["sizes"]]
        return header["holds"], parts
    except FileNotFoundError:
        return None
    except Exception:
        get_logger().debug("Could not read the kept file %s", name, exc_info=True)
        return None


def _write(name: str, current: str | None, holds, parts) -> None:
    if current is None:
        return
    path = _path(name)
    part = f"{path}.{os.getpid()}"  # put in place once whole
    try:
        packed = [zlib.compress(data, 1) for data in parts]
        header = {"stamp": current, "holds": holds, "sizes": [len(data) for data in packed]}
        with open(part, "wb") as stream:
            stream.write(json.dumps(header).encode("utf-8") + b"\n")
            stream.writelines(packed)
        os.replace(part, path)
    except OSError:
        get_logger().debug("Could not keep %s", path, exc_info=True)
        if os.path.exists(part):
            os.remove(part)


def sprites(current: str | None) -> dict:
    """The kept pictures, name -> PIL image; {} when there are none."""
    from PIL import Image

    kept = _read(SPRITES, current)
    if kept is None:
        return {}
    pictures, (pixels,) = kept
    found, start = {}, 0
    for name, width, height in pictures:
        end = start + width * height * 4
        found[name] = Image.frombytes("RGBA", (width, height), pixels[start:end])
        start = end
    return found


def keep_sprites(current: str | None, pictures: dict) -> None:
    if pictures:
        sizes = [(name, *image.size) for name, image in pictures.items()]
        _write(SPRITES, current, sizes, [b"".join(image.tobytes() for image in pictures.values())])


class _Unpickler(pickle.Unpickler):
    """Reads plain data and the app's own classes; the stand-ins are given again."""

    def __init__(self, data: bytes, stand_ins=()):
        super().__init__(io.BytesIO(data))
        self.given = dict(stand_ins)

    def persistent_load(self, pid):
        return self.given[pid]

    def find_class(self, module, name):
        found = super().find_class(module, name) if module.startswith(("core.", "gui.")) else None
        if not isinstance(found, type):
            raise pickle.UnpicklingError(f"{module}.{name} is not kept")
        return found


def pack_lists(value, stand_ins, tables) -> list[bytes] | None:
    """The lists and the tables they were made from as bytes, for keep_lists: before anything changes them."""
    try:
        parts = []
        for thing, given in ((value, stand_ins), (tables.kept_rows(), ())):
            stream = io.BytesIO()
            game_pack.dump(thing, stream, given)
            parts.append(stream.getvalue())
        return parts
    except Exception:
        get_logger().debug("Could not keep the item lists", exc_info=True)
        return None


def keep_lists(current: str | None, parts: list[bytes] | None) -> None:
    if parts:
        _write(LISTS, current, None, parts)


def lists(current: str | None, stand_ins, tables):
    """The value given to pack_lists, its tables decoded again in tables; None when it isn't kept."""
    kept = _read(LISTS, current)
    if kept is None:
        return None
    try:
        value = _Unpickler(kept[1][0], stand_ins).load()
        tables.give_rows(lambda: _Unpickler(kept[1][1]).load())
        return value
    except Exception:
        get_logger().debug("Could not read the kept item lists", exc_info=True)
        return None
