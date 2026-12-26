"""
The magic tailor's shop as the game shows it behind the dye screen: its real 3D scene (hgmd_fuzhuangdian.scn), seen by
the scene's own camera "camera_27", drawn once on the CPU into a picture for the 3D view's backdrop. The light is the
scene's baked one (lightmap.hlsl GetLightmapColor: texture x sRGB->linear of lightmap x its scale); models without a
lightmap show their texture as it is. The character stands where the screen's script puts the player (PLAYER_SPOT,
PLAYER_TURN): view_of_player() gives the 3D view the camera that sees it as camera_27 would.
"""

from __future__ import annotations

import math
import os
import re
import struct
import xml.etree.ElementTree as ET

import numpy as np

from core.logger import get_logger

SCENE = "res_dlc1_hogsmeade\\scene\\hgmd_fuzhuangdian\\hgmd_fuzhuangdian.scn"
CAMERA = "camera_27"
PLAYER_SPOT = (-321.9, 0.0, -26.3)  # SeniorTailorDyePanel.PLAYER_MODEL_POS
PLAYER_TURN = 57.0  # PLAYER_MODEL_ROT_Y, degrees
STAND_IN = "nanzhu"  # the scene has a boy where the player goes: left out
HIDDEN = 1  # the bit of a model's Flag that hides it (nearer cabinets stand there unseen; the navigation mesh too)
NEAR = 0.5
WIDEST = 2.4  # the picture's width by its height: enough for a very wide window (narrower ones show its middle)


def _numbers(text) -> list[float]:
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(text or ""))]


def camera_of(root, name: str = CAMERA) -> tuple[np.ndarray, float]:
    """A scene's named camera: its 4x4 (rows: right, up, forward, place) and its vertical field of view, degrees."""
    node = next(c for c in root.iter("Camera") if c.get("Name") == name)
    return np.array(_numbers(node.get("Transform"))).reshape(4, 4), float(node.get("Fov") or 30.0)


def read_camera(index) -> tuple[np.ndarray, float]:
    return camera_of(ET.fromstring(index.read(SCENE)[0]))


def view_of_player(camera: np.ndarray) -> dict:
    """
    Where camera_27 is, for a character standing at the origin and facing +z (as the 3D view has it), NeoX being left
    handed (x mirrored): eye, and the ways it looks (forward) and has up.
    """
    turn = math.radians(PLAYER_TURN)
    # the player's own axes in the scene: forward is +z turned about y
    ahead = np.array([math.sin(turn), 0.0, math.cos(turn)])
    side = np.array([math.cos(turn), 0.0, -math.sin(turn)])
    axes = np.stack([-side, [0.0, 1.0, 0.0], ahead])  # x mirrored
    return {
        "eye": axes @ (camera[3, :3] - np.array(PLAYER_SPOT)),
        "forward": axes @ camera[2, :3],
        "up": axes @ camera[1, :3],
    }


def _second_uvs(data: bytes, count: int) -> np.ndarray | None:
    """A .mesh file's second texture coordinates (the lightmap's), vertex by vertex; None when it has none."""
    try:
        end = struct.unpack_from("<I", data, 12)[0]
        submeshes, place, total = [], 16, 0
        while total < count:
            vertices, _faces, layers, colours = struct.unpack_from("<IIBB", data, place)
            submeshes.append((vertices, layers, colours))
            total += vertices
            place += 10
        if total != count:
            return None
        start = end - sum(v * (8 * layers + 4 * colours) for v, layers, colours in submeshes)
        out = []
        for vertices, layers, _colours in submeshes:
            layer = min(1, layers - 1)
            out.append(np.frombuffer(data, "<f4", vertices * 2, start + layer * vertices * 8).reshape(-1, 2))
            start += layers * vertices * 8
        return np.concatenate(out)
    except (struct.error, ValueError):
        return None


def _lightmaps(root) -> dict:
    """{model's name: [per sub-mesh: atlas number, colour scale, uv scale, uv offset]}"""
    found = {}
    for model in root.iter("model"):
        maps = model.findall("Lightmap/sub_lightmap")
        if maps:
            found[model.get("Name")] = [
                (int(m.get("texture_index")), _numbers(m.get("lightmap_scale")), _numbers(m.get("uv_scale")),
                 _numbers(m.get("uv_ofs"))) for m in maps]
    return found


def _sample(texture: np.ndarray, u, v) -> np.ndarray:
    """Bilinear, repeating."""
    height, width = texture.shape[:2]
    x, y = (u % 1.0) * width - 0.5, (v % 1.0) * height - 0.5
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[:, None].astype(np.float32), (y - y0)[:, None].astype(np.float32)
    x1, y1 = (x0 + 1) % width, (y0 + 1) % height
    x0, y0 = x0 % width, y0 % height
    return ((texture[y0, x0] * (1 - fx) + texture[y0, x1] * fx) * (1 - fy)
            + (texture[y1, x0] * (1 - fx) + texture[y1, x1] * fx) * fy)


def _linear(value):
    return np.where(value <= 0.04045, value / 12.92, ((np.maximum(value, 0) + 0.055) / 1.055) ** 2.4)


def _display(value):
    return np.where(value <= 0.0031308, value * 12.92, 1.055 * np.maximum(value, 1e-9) ** (1 / 2.4) - 0.055)


class _Picture:
    """
    A z-buffered picture (linear light) that takes textured triangles in the camera's own space (z ahead). Each pixel
    keeps what is nearest (material and texture coordinates); colours() then colours every pixel once.
    """

    def __init__(self, width: int, height: int, fov: float):
        self.width, self.height = width, height
        self.scale = height / 2 / math.tan(math.radians(fov) / 2)
        self.places = np.zeros((height, width, 4), np.float32)  # texture coordinates, lightmap coordinates
        self.material = np.zeros((height, width), np.int16)
        self.materials: list = []  # (texture, (atlas, colour scale) or None)
        self.depth = np.full((height, width), 1e9, np.float32)

    def triangles(self, points, uv, light_uv, faces, texture, cutout, light):
        self.materials.append((texture, light))
        table = np.concatenate([points, uv, light_uv], axis=1).astype(np.float64)
        corners = table[faces]
        ahead = corners[:, :, 2]
        corners = corners[(ahead > NEAR).any(1)]
        for corner in corners:
            if (corner[:, 2] <= NEAR).any():
                corner = self._clip(corner)
            x = self.width / 2 + corner[:, 0] / corner[:, 2] * self.scale
            y = self.height / 2 - corner[:, 1] / corner[:, 2] * self.scale
            for n in range(1, len(corner) - 1):
                pick = [0, n, n + 1]
                self._one(x[pick], y[pick], corner[pick], texture if cutout else None)

    @staticmethod
    def _clip(corner):
        out = []
        for i in range(3):
            a, b = corner[i], corner[(i + 1) % 3]
            if a[2] > NEAR:
                out.append(a)
            if (a[2] > NEAR) != (b[2] > NEAR):
                out.append(a + (b - a) * (NEAR + 1e-6 - a[2]) / (b[2] - a[2]))
        return np.array(out)

    def _one(self, x, y, corner, cutout):
        x0, x1 = max(int(x.min()), 0), min(int(x.max()) + 1, self.width)
        y0, y1 = max(int(y.min()), 0), min(int(y.max()) + 1, self.height)
        if x0 >= x1 or y0 >= y1:
            return
        area = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
        if abs(area) < 1e-9:
            return
        gx, gy = np.arange(x0, x1) + 0.5, (np.arange(y0, y1) + 0.5)[:, None]
        a = ((y[1] - y[2]) * (gx - x[2]) + (x[2] - x[1]) * (gy - y[2])) / area
        b = ((y[2] - y[0]) * (gx - x[2]) + (x[0] - x[2]) * (gy - y[2])) / area
        c = 1.0 - a - b
        near = 1.0 / corner[:, 2]
        inverse = a * near[0] + b * near[1] + c * near[2]
        held = self.depth[y0:y1, x0:x1]
        inside = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6) & (inverse * held > 1.0)
        if not inside.any():
            return
        depth = 1.0 / inverse[inside]
        weights = np.stack([a[inside] * near[0], b[inside] * near[1], c[inside] * near[2]], 1) * depth[:, None]
        at = weights @ corner[:, 3:]
        rows, columns = np.nonzero(inside)
        if cutout is not None:
            seen = _sample(cutout, at[:, 0], at[:, 1])[:, 3] > 0.5
            rows, columns, depth, at = rows[seen], columns[seen], depth[seen], at[seen]
        held[rows, columns] = depth
        self.places[y0 + rows, x0 + columns] = at
        self.material[y0 + rows, x0 + columns] = len(self.materials)

    def colours(self) -> np.ndarray:
        out = np.zeros((self.height, self.width, 3), np.float32)
        for number, (texture, light) in enumerate(self.materials, 1):
            here = self.material == number
            if not here.any():
                continue
            at = self.places[here]
            colour = _sample(texture, at[:, 0], at[:, 1])[:, :3]
            if light is not None:
                atlas, scale = light
                colour = colour * _linear(_sample(atlas, at[:, 2], at[:, 3])[:, :3] * scale)
            out[here] = colour
        return out


def _in_view(info, matrix, view, half, aspect) -> bool:
    """Whether a model's box (its .gim's BoundingInfo) can show in the camera."""
    values = _numbers(info)
    if len(values) < 6:
        return True
    centre, reach = np.array(values[:3]), np.array(values[3:6])
    signs = np.array([[i, j, k] for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)], float)
    points = np.c_[centre + signs * reach, np.ones(8)] @ matrix.T @ view
    ahead = points[:, 2]
    return bool((ahead > NEAR).any() and not (points[:, 0] > ahead * half * aspect).all()
                and not (points[:, 0] < -ahead * half * aspect).all() and not (points[:, 1] > ahead * half).all()
                and not (points[:, 1] < -ahead * half).all())


def draw_room(index, height: int = 1080, aspect: float = WIDEST):
    """The shop seen by camera_27: (pixels RGB uint8, distance ahead of the camera for each pixel, float32)."""
    from core.npk.stage_export import StageLoader, clean_asset_path, decode_texture, parse_scene

    data = index.read(SCENE)[0]
    root = ET.fromstring(data)
    camera, fov = camera_of(root)
    view, half = np.linalg.inv(camera), math.tan(math.radians(fov) / 2)
    picture = _Picture(int(round(height * aspect)), height, fov)
    lightmaps = _lightmaps(root)
    folder = root.find(".//ModelLightmaps")
    atlases: dict = {}

    def atlas(number):
        if number not in atlases:
            path = f"{folder.find('LightMapPath').get('Path')}\\{folder.find(f'lightmap_{number}').get('Path')}"
            found = index.read(clean_asset_path(path))
            atlases[number] = (np.asarray(decode_texture(found[0]).convert("RGB"), np.float32) / 255.0
                               if found else None)
        return atlases[number]

    hidden = {m.get("Name") for m in root.iter("model") if int(m.get("Flag") or 0) & HIDDEN}
    loader = StageLoader(index, max_texture_size=1024)
    pictures: dict = {}
    for name, path, matrix in parse_scene(data)[1]:
        if name in hidden or STAND_IN in name.lower() or not path.endswith(".gim"):
            continue
        matrix = np.asarray(matrix, float).reshape(4, 4)
        gim = index.read(path)
        info = re.search(rb'BoundingInfo="([^"]*)"', gim[0]) if gim else None
        if info and not _in_view(info[1].decode(), matrix, view, half, aspect):
            continue
        model = loader.model(path)
        if model is None:
            continue
        mesh, parts = model
        points = np.c_[np.asarray(mesh.position, float), np.ones(len(mesh.position))] @ matrix.T @ view
        uv, faces = np.asarray(mesh.uv, float).reshape(-1, 2), np.asarray(mesh.face)
        maps, second = lightmaps.get(name), None
        if maps:
            raw = index.read(path.rsplit(".", 1)[0] + ".mesh")
            second = _second_uvs(raw[0], len(points)) if raw else None
        first = 0
        for number, part in enumerate(parts):
            count = int(mesh.mesh[number][1]) if mesh.mesh else len(faces)
            own, first = faces[first:first + count], first + count
            image = part["image"]
            if id(image) not in pictures:
                pixels = (np.asarray(image.convert("RGBA"), np.float32) / 255.0 if image is not None
                          else np.ones((1, 1, 4), np.float32))
                pictures[id(image)] = np.concatenate([_linear(pixels[..., :3]), pixels[..., 3:]], -1).astype(np.float32)
            light, light_uv = None, np.zeros_like(uv)
            if second is not None:
                which, scale, uv_scale, uv_offset = maps[min(number, len(maps) - 1)]
                if atlas(which) is not None:
                    light = (atlas(which), np.array(scale, np.float32))
                    light_uv = second * uv_scale + uv_offset
            picture.triangles(points[:, :3], uv, light_uv, own, pictures[id(image)], part["alpha"] != "OPAQUE", light)
    get_logger().debug("Tailor: drew the shop (%d models)", len(loader._models))  # pylint: disable=protected-access
    return np.clip(_display(picture.colours()) * 255.0 + 0.5, 0, 255).astype(np.uint8), picture.depth


# the picture, kept beside the program: drawing it takes several seconds
KEPT = "tailor_room_cache.png"
VERSION = "1"


def _stamp(index) -> str:
    import zlib

    return f"{VERSION}-{zlib.crc32(index.read(SCENE)[0]):08x}"


def room_picture(index, height: int = 1080, keep: bool = True):
    """The shop as a QImage: the kept one when the game's scene is still the same, else drawn (and kept)."""
    from PySide6 import QtGui

    from core.utils import get_application_path

    path, stamp = os.path.join(get_application_path(), KEPT), _stamp(index)
    if keep and os.path.isfile(path):
        kept = QtGui.QImage(path)
        if not kept.isNull() and kept.text("scene") == stamp:
            return kept.convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
    pixels, _depth = draw_room(index, height)
    rows, columns = pixels.shape[:2]
    image = QtGui.QImage(pixels.tobytes(), columns, rows, columns * 3, QtGui.QImage.Format.Format_RGB888)
    image = image.convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
    if keep:
        image.setText("scene", stamp)
        if not image.save(path):
            get_logger().debug("Tailor: could not keep the shop's picture at %s", path)
    return image
