"""
The magic tailor's shop as the game shows it behind the dye screen: its real 3D scene (hgmd_fuzhuangdian.scn), seen by
the scene's own camera "camera_27", drawn once on the CPU into two pictures with their depth: the room, and the table
with the pedestal. The 3D view shows them as a stage, so they come closer as they should. The light is the scene's baked
one (lightmap.hlsl GetLightmapColor: texture x sRGB->linear of lightmap x its scale); models without a
lightmap show their texture as it is. The character stands where the screen's script puts the player (PLAYER_SPOT,
PLAYER_TURN); RoomCamera moves as that script moves camera_27.
"""

from __future__ import annotations

import math
import os
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import numpy as np
from PySide6 import QtGui

from core.logger import get_logger
from gui.widgets import cartoon_render as cartoon, flat_stage

SCENE = "res_dlc1_hogsmeade\\scene\\hgmd_fuzhuangdian\\hgmd_fuzhuangdian.scn"
CAMERA, CLOSEST = "camera_27", "camera_27_1"  # the furthest and nearest the screen's camera goes
PLAYER_SPOT = (-321.9, 0.0, -26.3)  # SeniorTailorDyePanel.PLAYER_MODEL_POS
PLAYER_TURN = 57.0  # PLAYER_MODEL_ROT_Y, degrees
STAND_IN = "nanzhu"  # the scene has a boy where the player goes: left out
HIDDEN = 1  # the bit of a model's Flag that hides it (nearer cabinets stand there unseen; the navigation mesh too)
NEAR = 0.5
BESIDE = 120.0  # models that end nearer than this are the table's layer, the others the room's
WIDEST = 2.4  # the picture's width by its height: enough for a very wide window (narrower ones show its middle)


def _numbers(text) -> list[float]:
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(text or ""))]


def _second_uvs(data: bytes, mesh) -> np.ndarray | None:
    """
    The second texture coordinates (the light's) of a .mesh that MeshLoader read, (vertices, 2); None when they aren't
    found. After the positions: normals, a flag, tangents if it is set, faces, then each sub-mesh's layouts in turn.
    """
    count = len(mesh.position)
    if not count or not mesh.mesh or sum(part[0] for part in mesh.mesh) != count or len(mesh.uv) != count:
        return None
    positions = np.asarray(mesh.position, "<f4").tobytes()
    at = data.find(positions)
    if at < 0 or at + 2 * len(positions) + 2 > len(data):
        return None
    at += 2 * len(positions)
    at += 2 + (count * 12 if struct.unpack_from("<H", data, at)[0] else 0) + len(mesh.face) * 6
    first, found, start = np.asarray(mesh.uv, np.float32), np.zeros((count, 2), np.float32), 0
    for vertices, _faces, layouts, _colours in mesh.mesh:
        size = vertices * 8
        if at + size * layouts > len(data):
            return None
        if layouts:
            own = np.frombuffer(data, "<f4", vertices * 2, at).reshape(-1, 2)
            if not np.array_equal(own, first[start : start + vertices], equal_nan=True):
                return None  # not where it should be
            last = at + size * min(1, layouts - 1)
            found[start : start + vertices] = np.frombuffer(data, "<f4", vertices * 2, last).reshape(-1, 2)
        at += size * layouts
        start += vertices
    return found


def camera_of(root, name: str = CAMERA) -> tuple[np.ndarray, float]:
    """A scene's named camera: its 4x4 (rows: right, up, forward, place) and its vertical field of view, degrees."""
    node = next(c for c in root.iter("Camera") if c.get("Name") == name)
    return np.array(_numbers(node.get("Transform"))).reshape(4, 4), float(node.get("Fov") or 30.0)


def read_camera(index) -> RoomCamera:
    root = ET.fromstring(index.read(SCENE)[0])
    (first, fov), (last, _fov) = camera_of(root), camera_of(root, CLOSEST)
    return RoomCamera(view_of_player(first), fov, float((last[3, :3] - first[3, :3]) @ first[2, :3]))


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

    def __init__(self, width: int, height: int, fov: float, top: int = 0):
        """top: this many of the picture's first rows are left out."""
        self.width, self.height, self.middle = width, height - top, height / 2 - top
        self.scale = height / 2 / math.tan(math.radians(fov) / 2)
        height = self.height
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
            y = self.middle - corner[:, 1] / corner[:, 2] * self.scale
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
    """
    The shop seen by camera_27: [(pixels uint8, distance ahead of the camera for each pixel (1e9: nothing there),
    pixels for one unit at distance 1, its middle row)], the room (RGB), then the table in front of it, twice as fine
    and only the rows it is in.
    """
    from core.npk.stage_export import StageLoader, clean_asset_path, decode_texture, parse_scene

    data = index.read(SCENE)[0]
    root = ET.fromstring(data)
    camera, fov = camera_of(root)
    view, half = np.linalg.inv(camera), math.tan(math.radians(fov) / 2)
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
    room, table = [], []  # what _Picture.triangles takes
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
            second = _second_uvs(raw[0], mesh) if raw else None
        layer = table if points[:, 2].max() < BESIDE else room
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
            layer.append((points[:, :3], uv, light_uv, own, pictures[id(image)], part["alpha"] != "OPAQUE", light))
    drawn = []
    for size, pieces in ((height, room), (height * 2, table)):
        rows = [size / 2 * (1 - (piece[0][:, 1] / np.maximum(piece[0][:, 2], NEAR)).max() / half) for piece in pieces]
        top = 0 if pieces is room or not rows else int(min(max(min(rows) - 2, 0), size - 1))
        picture = _Picture(int(round(size * aspect)), size, fov, top)
        for piece in pieces:
            picture.triangles(*piece)
        pixels = np.clip(_display(picture.colours()) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        drawn.append((pixels, picture.depth, picture.scale, picture.middle))
    return drawn


def _upwards(there: np.ndarray, *planes):
    """Fill what lies above each column's first pixel with that pixel, so no edge blends into nothing."""
    first = there.argmax(0)
    first[~there.any(0)] = there.shape[0] - 1
    rows = np.maximum(np.arange(there.shape[0])[:, None], first)
    return [np.take_along_axis(plane, rows if plane.ndim == 2 else rows[..., None], 0) for plane in planes]


def _relief(depth: np.ndarray, scale: float, middle: float, step: int):
    """A picture as a surface at its real distance, (vertices, faces) as the 3D view takes them: y up, z ahead."""
    height, width = depth.shape
    x, y = (np.unique(np.r_[np.arange(0, size, step), size]) for size in (width, height))
    z = depth[np.minimum(y, height - 1)[:, None], np.minimum(x, width - 1)]
    x, y = np.meshgrid(x.astype(np.float32), y.astype(np.float32))
    none = np.zeros_like(z)
    vertices = np.stack([(x - width / 2) / scale * z, (middle - y) / scale * z, z, none, none, none, x / width,
                         y / height], -1)
    at = np.arange(z.size).reshape(z.shape)
    a, b, c, d = at[:-1, :-1], at[1:, :-1], at[1:, 1:], at[:-1, 1:]
    return vertices.reshape(-1, 8).astype(np.float32), np.stack([a, b, c, a, c, d], -1).reshape(-1).astype(np.uint32)


def _layers(drawn):
    """draw_room's pictures as the 3D view shows them: (RGBA pixels, vertices, faces) each."""
    (pixels, depth, *lens), (near_pixels, near_depth, *near_lens) = drawn
    there = depth < 1e8
    furthest = depth[there].max() if there.any() else 1000.0
    layers = [(np.dstack([pixels, np.full(depth.shape, 255, np.uint8)]),
               *_relief(np.where(there, depth, furthest), *lens, 12))]
    there = near_depth < 1e8
    if there.any():
        colours, distance = _upwards(there, near_pixels, near_depth)
        distance = np.minimum(distance, near_depth[there].max())
        layers.append((np.dstack([colours, there.astype(np.uint8) * 255]), *_relief(distance, *near_lens, 16)))
    return layers


# the pictures, kept beside the program: drawing them takes several seconds
KEPT = "tailor_room_cache.npz"
VERSION = "2"


def _stamp(index) -> str:
    import zlib

    return f"{VERSION}-{zlib.crc32(index.read(SCENE)[0]):08x}"


def _kept_layers(path: str, stamp: str):
    try:
        with np.load(path, allow_pickle=False) as kept:
            if str(kept["scene"]) == stamp:
                return [tuple(kept[f"{name}{n}"] for name in ("pixels", "vertices", "faces"))
                        for n in range(int(kept["count"]))]
    except Exception:  # none yet, or one that can't be read
        get_logger().debug("Tailor: no kept shop at %s", path)
    return None


def _keep_layers(path: str, stamp: str, layers):
    values = {"scene": stamp, "count": len(layers)}
    for n, layer in enumerate(layers):
        values.update(zip((f"pixels{n}", f"vertices{n}", f"faces{n}"), layer))
    try:
        np.savez_compressed(path, **values)
    except OSError:
        get_logger().debug("Tailor: could not keep the shop's pictures at %s", path)


def room_layers(index, height: int = 1080, keep: bool = True):
    """The shop's layers for Room: the kept ones when the game's scene is still the same, else drawn (and kept)."""
    from core.utils import get_application_path

    path, stamp = os.path.join(get_application_path(), KEPT), _stamp(index)
    layers = _kept_layers(path, stamp) if keep else None
    if layers is None:
        layers = _layers(draw_room(index, height))
        if keep:
            _keep_layers(path, stamp, layers)
    return layers


class RoomCamera:
    """
    The dye screen's camera, as the game moves it (SeniorTailorDyePanel): a drag turns the character, and the camera
    goes straight ahead between camera_27 and camera_27_1. The closer it is, the further it can move up and down: it
    never sees more than camera_27 does.
    """

    one_button = True  # the drag that turns the character also moves the camera up and down
    STEP = 1.0  # the way ahead for a notch of the wheel
    DRAG, TURN = 0.025, math.degrees(0.02)  # up or down, and degrees round, for a layout unit dragged
    SCREEN = (1920.0, 1080.0)  # layout units

    def __init__(self, seen: dict, fov: float, travel: float):
        self.seen, self.fov, self.travel = seen, fov, travel
        eye, ahead = seen["eye"], seen["forward"]
        # it turns round the character's upright axis: look at the point of the view's middle nearest to that
        self.distance = float(-(eye[0] * ahead[0] + eye[2] * ahead[2]) / (ahead[0] ** 2 + ahead[2] ** 2))
        self.height = float(eye[1] + ahead[1] * self.distance)
        self.front = math.degrees(math.atan2(ahead[0], -ahead[2]))
        self.closer = self.lift = 0.0
        self.aside = 0.0
        self.high = self.SCREEN[1]  # the view's height in layout units

    def reset(self, _height: float | None = None):
        self.closer = self.lift = 0.0

    def zoom(self, notches: float):
        if notches < 0:  # straight back to where the furthest view is from
            left = max(0.0, 1.0 + notches * self.STEP / max(math.hypot(self.closer, self.lift), 1e-6))
            self.closer, self.lift = self.closer * left, self.lift * left
        self.closer += max(notches, 0.0) * self.STEP
        self._limit()

    def look(self, share: float):
        self.lift += share * self.high * self.DRAG
        self._limit()

    def turned(self, pixels: float, height: int) -> float:
        return pixels / height * self.high * self.TURN

    def _limit(self):
        self.closer = min(max(self.closer, 0.0), self.travel)
        reach = self.closer * math.tan(math.radians(self.fov) / 2)
        self.lift = min(max(self.lift, -reach), reach)

    def place(self, camera) -> float:
        """Put the camera in its place; returns how much the shop must grow to fill a very wide view (1: none)."""
        width, height = self.SCREEN
        self.high = height * max(1.0, width / height / camera.aspect_ratio)  # its screen fits whole into the view
        camera.perspective, camera.fov_y, camera.roll = True, self.fov, 0.0
        camera.pitch = math.degrees(math.asin(-self.seen["forward"][1]))
        up = flat_stage.facing(camera)[:3, 1] * self.lift
        camera.focus([float(up[0]), float(self.height + up[1]), float(up[2])])
        camera.dist = self.distance - self.closer
        return max(1.0, camera.aspect_ratio / WIDEST)


@dataclass(eq=False)
class Room:
    """The shop as a stage of the 3D view (see flat_stage.FlatStage); it stays before the camera, whichever way."""

    layers: list  # (picture, vertices, indices), the furthest first
    moves: RoomCamera
    ambient = cartoon.AMBIENT
    shadow_direction = (0.0, -1.0, 0.0)
    shadow_opacity = 0.0

    def camera(self) -> RoomCamera:
        return self.moves

    def matrix(self, camera, grow: float) -> np.ndarray:
        """Places the layers: their own space is camera_27's, x right, y up and z ahead."""
        moves = self.moves
        fit = np.diag([grow, grow, -1.0, 1.0])
        fit[1, 3], fit[2, 3] = -moves.lift * grow, moves.closer + camera.dist
        place, at = np.eye(4), camera.pos()
        place[:3, 3] = (at.x(), at.y(), at.z())
        return place @ flat_stage.facing(camera) @ fit


def make_room(layers, moves: RoomCamera) -> Room:
    """layers: room_layers()'s, or None: a dark room, until they are drawn."""
    if layers is None:
        layers = [(np.array([[[30, 18, 24, 255]]], np.uint8), *_relief(np.full((1, 1), 220.0), 0.3, 0.5, 1))]
    made = []
    for pixels, vertices, faces in layers:
        rows, columns = pixels.shape[:2]
        image = QtGui.QImage(pixels.tobytes(), columns, rows, columns * 4, QtGui.QImage.Format.Format_RGBA8888)
        made.append((image.copy(), vertices, faces))
    return Room(made, moves)
