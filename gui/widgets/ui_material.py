"""
The shader materials the game's interface sprites carry (its cocos fork, "cocossplendor"): a sprite's options in a
layout (.csb, a flatbuffer) hold more than stock cocos reads. After the picture (field 1) and its blend (field 2: two
GL enums, 1, 1 = added as light) come the shader (field 3: ../shader/cocossplendor/<name>.spm), its textures (field 4:
[name, path]), its numbers (field 5: [name, floats]: one for a scalar, four for a colour) and field 6 (empty in the
tailor's files). The app's layout parser stops at the blend and reads it as floats, so it came out as 0.

read_materials(data) -> {actionTag: Material}, for the sprites that have a shader or a blend of their own.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

# GL blend factors as cocos stores them
GL_ONE, GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA = 1, 0x0302, 0x0303


@dataclass
class Material:
    shader: str | None  # its name: common_noise, voronoiflow, lightray, tyndall, ...
    blend: tuple[int, int] = (GL_ONE, GL_ONE_MINUS_SRC_ALPHA)  # (src, dst)
    textures: dict[str, str] = field(default_factory=dict)  # sampler -> path under ui\ (material/noise_08.png)
    numbers: dict[str, tuple[float, ...]] = field(default_factory=dict)

    @property
    def additive(self) -> bool:
        return self.blend[1] == GL_ONE

    def number(self, name: str, default: float = 0.0) -> float:
        values = self.numbers.get(name)
        return float(values[0]) if values else default

    def colour(self, name: str, default=(1.0, 1.0, 1.0, 1.0)) -> tuple[float, ...]:
        values = self.numbers.get(name)
        return tuple(float(v) for v in values) if values and len(values) >= 3 else default


class _Buffer:
    def __init__(self, data: bytes):
        self.data = data

    def u16(self, at):
        return struct.unpack_from("<H", self.data, at)[0]

    def u32(self, at):
        return struct.unpack_from("<I", self.data, at)[0]

    def i32(self, at):
        return struct.unpack_from("<i", self.data, at)[0]

    def field(self, table, slot):
        """Where a table's field lies (slot 0, 1, ...), or None."""
        vtable = table - self.i32(table)
        offset = 4 + 2 * slot
        if offset >= self.u16(vtable):
            return None
        inside = self.u16(vtable + offset)
        return table + inside if inside else None

    def follow(self, at):
        return at + self.u32(at)

    def table(self, table, slot):
        at = self.field(table, slot)
        return self.follow(at) if at is not None else None

    def string(self, table, slot):
        at = self.field(table, slot)
        if at is None:
            return None
        start = self.follow(at)
        return self.data[start + 4: start + 4 + self.u32(start)].decode("utf-8", "replace")

    def vector(self, table, slot):
        at = self.field(table, slot)
        if at is None:
            return []
        start = self.follow(at)
        return [start + 4 + 4 * i for i in range(self.u32(start))]


def _shader_name(path: str | None) -> str | None:
    if not path:
        return None
    return path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()


def read_materials(data: bytes) -> dict[int, Material]:
    """{actionTag: Material} of a layout's sprites with a shader or a blend of their own; {} if it cannot be read."""
    buf, found = _Buffer(data), {}
    try:
        root = buf.follow(0)
        tree = buf.table(root, 3)  # CSParseBinary.nodeTree
    except (struct.error, IndexError):
        return {}

    def walk(node, depth):
        if node is None or depth > 64:
            return
        try:
            kind = buf.string(node, 0)
            options = buf.table(node, 2)
            data_table = buf.table(options, 0) if options is not None else None
            if kind == "Sprite" and data_table is not None:
                widget = buf.table(data_table, 0)
                tag_at = buf.field(widget, 1) if widget is not None else None
                tag = buf.i32(tag_at) if tag_at is not None else 0
                blend_at = buf.field(data_table, 2)
                blend = (buf.i32(blend_at), buf.i32(blend_at + 4)) if blend_at is not None else None
                shader = _shader_name(buf.string(data_table, 3))
                textures = {}
                for at in buf.vector(data_table, 4):
                    entry = buf.follow(at)
                    textures[buf.string(entry, 0) or ""] = buf.string(entry, 1) or ""
                numbers = {}
                for at in buf.vector(data_table, 5):
                    entry = buf.follow(at)
                    values = buf.field(entry, 1)
                    if values is not None:
                        start = buf.follow(values)
                        count = buf.u32(start)
                        numbers[buf.string(entry, 0) or ""] = struct.unpack_from(f"<{count}f", buf.data, start + 4)
                if shader or (blend is not None and blend != (0, 0)):
                    material = Material(shader, textures=textures, numbers=numbers)
                    if blend is not None and blend != (0, 0):
                        material.blend = blend
                    found[tag] = material
            for at in buf.vector(node, 1):
                walk(buf.follow(at), depth + 1)
        except (struct.error, IndexError):
            return

    walk(tree, 0)
    return found
