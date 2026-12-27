"""
The game's painted stages for the Creator's 3D view: a room that is one flat picture, placed, lit and shadowed as its
own scene file says.

As in the game, dragging turns the character, never the room, and zooming brings the character closer faster than the
room. It is the camera that goes round the character, and the room with it, always facing it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np
from PySide6 import QtGui
from core.logger import get_logger

SETTING = "creator.stage"

# key: (name, scene file, where the character stands in it). The robe shop's scene places no character: this is in
# front of its camera, where the middle of the painted rug meets the floor.
STAGES = {
    "robe_shop": ("Robe shop", "scene\\changpaodian\\changpaodian_banner_01.scn", (-5.5074, 0.0, 3.1)),
}


@dataclass(eq=False)
class FlatStage:
    """A stage with the character at its origin, in viewer space (x mirrored, as the models are)."""

    image: QtGui.QImage
    vertices: np.ndarray  # position, no normal (the view leaves it unlit, as the game does), texture place
    indices: np.ndarray
    ambient: tuple[float, float, float]
    shadow_direction: tuple[float, float, float]
    shadow_opacity: float  # 0: no shadow

    def __post_init__(self):
        low, high = self.vertices[:, :3].min(0), self.vertices[:, :3].max(0)
        self.across = max(1.0, float(min(-low[0], high[0])))  # to its nearer side edge from the camera's line
        self.bottom, self.top = float(low[1]), float(high[1])
        self.depth = -float(low[2])  # how far behind the character it is
        self.layers = [(self.image, self.vertices, self.indices)]

    def camera(self) -> StageCamera:
        return StageCamera(self)

    def matrix(self, camera, grow: float) -> np.ndarray:
        return picture_matrix(camera, grow)


def load_stage(index, key: str) -> FlatStage | None:
    """Read a stage from the game files, or None when one of them is missing (call it on a thread)."""
    from core.npk.stage_export import StageLoader, parse_scene

    _name, scene_path, stand = STAGES[key]
    found = index.read(scene_path)
    if found is None:
        get_logger().warning("Stage not found: %s", scene_path)
        return None
    _files, placements = parse_scene(found[0])
    loader = StageLoader(index, max_texture_size=2048)
    model = loader.model(placements[0][1]) if placements else None
    image = model[1][0]["image"] if model is not None and model[1] else None
    if image is None:
        get_logger().warning("Stage picture not found: %s (%s)", scene_path, loader.report)
        return None
    mesh, matrix = model[0], placements[0][2]
    count = len(mesh.position)
    places = np.c_[np.asarray(mesh.position, float), np.ones(count)] @ matrix.T
    places = (places[:, :3] - stand) * [-1.0, 1.0, 1.0]
    vertices = np.hstack([places, np.zeros((count, 3)), np.asarray(mesh.uv, float)]).astype(np.float32)
    data = image.convert("RGB").convert("RGBA").tobytes()  # the picture hides what is behind all of it
    picture = QtGui.QImage(data, *image.size, image.width * 4, QtGui.QImage.Format.Format_RGBA8888).copy()

    text = found[0].decode("utf-8", "replace")
    light = _numbers(text, "AmbientLight", "Color")  # alpha, red, green, blue
    shadow = re.search(r'<G92PlaneShadow\b[^>]*G92PlaneShadowVisible="true"', text) is not None
    direction = _numbers(text, "G92PlaneShadow", "G92LightDir")
    colour = _numbers(text, "G92PlaneShadow", "G92ShadowColor")
    shadow = shadow and len(direction) == 3 and direction[1] < -0.1 and len(colour) == 4
    return FlatStage(
        picture,
        vertices,
        np.asarray(mesh.face, np.uint32).reshape(-1),
        tuple(value / 255 for value in light[1:]) if len(light) == 4 else (136 / 255,) * 3,
        (-direction[0], direction[1], direction[2]) if shadow else (0.0, -1.0, 0.0),
        colour[0] / 255 if shadow else 0.0,
    )


def _numbers(text: str, tag: str, attribute: str) -> list[float]:
    found = re.search(rf'<{tag}\b[^>]*\b{attribute}="\[([^\]]*)\]"', text)
    try:
        return [float(value) for value in found.group(1).split(",")] if found else []
    except ValueError:
        return []


def load_worker(index, key: str, signals) -> None:
    """On a thread: emits the stage (None when it can't be read)."""
    try:
        stage = load_stage(index, key)
    except Exception:
        get_logger().exception("Could not load the stage %s", key)
        stage = None
    try:
        signals.stage.emit(key, stage)
    except RuntimeError:  # the window closed meanwhile
        pass


class StageCamera:
    """
    The camera in front of a flat stage: level, the character straight ahead. Far off, its height follows its
    distance, so the feet stay in place on the painted floor; closer, it rises towards the face, or lower by `lift`.
    """

    front = 0.0  # the turn that sees the character from the front, degrees
    one_button = False  # looking higher or lower is the right button's
    FOOT_SLOPE = 0.34  # the camera's height for each unit of distance: the feet are near the view's lower edge
    HEAD_SLOPE = 0.352  # the top of the head this far above the camera for each unit: near its upper edge
    NEAREST = 6.0
    FARTHEST = 1.06  # the first and furthest distance: a little more than the whole character needs

    def __init__(self, stage: FlatStage):
        self.stage = stage
        self.height = 17.5
        self.distance = 0.0
        self.lift = 1.0  # 1 looks at the head, 0 at the feet, when there is a choice
        self.aside = 0.0  # how far right of the view's middle the character is, of half its width
        self.reset()

    def reset(self, height: float | None = None):
        if height is not None:
            self.height = min(max(height, 14.0), 26.0)
        self.distance = self._first()
        self.lift = 1.0

    def _first(self) -> float:
        return self.height / (self.FOOT_SLOPE + self.HEAD_SLOPE) * self.FARTHEST

    def farthest(self, half: float, aspect: float) -> float:
        """
        The first view, or nearer where the picture would no longer fill the view. half: the tangent of half the
        view's angle.
        """
        stage = self.stage
        return min(
            self._first(),
            stage.across / (half * aspect) - stage.depth,
            (-stage.bottom - half * stage.depth) / max(half - self.FOOT_SLOPE, 1e-6),
            (stage.top - half * stage.depth) / (half + self.FOOT_SLOPE),
        )

    def heights(self) -> tuple[float, float]:
        """The camera's lowest and highest place at its distance (the same far off)."""
        low = self.FOOT_SLOPE * self.distance
        return low, max(low, self.height - self.HEAD_SLOPE * self.distance)

    def zoom(self, notches: float):
        self.distance *= 1.1**-notches  # place() keeps it in its limits

    def look(self, share: float):
        """Look lower or higher, by a share of the view's height, where there is a choice."""
        low, high = self.heights()
        if high - low > 1e-3:
            seen = 2 * math.tan(math.radians(45) / 2) * self.distance
            self.lift = min(max(self.lift + share * seen / (high - low), 0.0), 1.0)

    def turned(self, pixels: float, _height: int) -> float:
        """How many degrees a drag of this many pixels, in a view this high, turns the character."""
        return pixels * 0.5

    def place(self, camera) -> float:
        """Put the camera in its place; returns how much the picture must grow to fill a very wide view (1: none)."""
        half = math.tan(math.radians(camera.fov_y) / 2)
        aspect = camera.aspect_ratio * (1 + abs(self.aside))  # as wide as its wider side needs
        self.distance = max(self.NEAREST, min(self.distance, self.farthest(half, aspect)))
        low, high = self.heights()
        camera.perspective, camera.pitch, camera.roll = True, 0.0, 0.0
        camera.focus([0.0, low + (high - low) * self.lift, 0.0])
        camera.dist = self.distance
        return max(1.0, half * aspect * (self.distance + self.stage.depth) / self.stage.across)


def facing(camera) -> np.ndarray:
    """The rotation that keeps something in front of the camera as it goes round."""
    return np.array(camera.rot().inverted()[0].data(), float).reshape(4, 4).T


def picture_matrix(camera, grow: float) -> np.ndarray:
    """Places the picture: facing the camera, grown around the middle of the view."""
    height = camera.pos().y()
    fit = np.diag([grow, grow, 1.0, 1.0])
    fit[1, 3] = height * (1 - grow)
    return facing(camera) @ fit


def shadow_matrix(stage: FlatStage, camera) -> np.ndarray:
    """Lays the character flat on the floor, away from the stage's light (which stays with the room)."""
    x, y, z = facing(camera)[:3, :3] @ np.asarray(stage.shadow_direction, float)
    flat = np.eye(4)
    flat[0, 1], flat[1, 1], flat[2, 1] = -x / y, 0.0, -z / y
    return flat


# The shadow: the parts laid flat. Its stencil paints each pixel once, however many parts lie there.
SHADOW_VERTEX_SHADER = """
cbuffer Camera : register(b0) { row_major float4x4 view_proj; float4 light_dir; row_major float4x4 shadow_proj;
                                float4 shadow; };
cbuffer Draw : register(b2) { row_major float4x4 model; float4 base_color; float4 params; };
struct VSIn { float3 pos : TEXCOORD0; float3 nrm : TEXCOORD1; float2 uv : TEXCOORD2; };
struct VSOut { float4 position : SV_Position; float2 uv : TEXCOORD0; };
VSOut main(VSIn i)
{
    VSOut o;
    o.position = mul(mul(float4(i.pos, 1.0), model), shadow_proj);
    o.uv = i.uv;
    return o;
}
"""

SHADOW_PIXEL_SHADER = """
cbuffer Camera : register(b0) { row_major float4x4 view_proj; float4 light_dir; row_major float4x4 shadow_proj;
                                float4 shadow; };
cbuffer Draw : register(b2) { row_major float4x4 model; float4 base_color; float4 params; };
Texture2D tex : register(t1);
SamplerState samp : register(s1);
struct VSOut { float4 position : SV_Position; float2 uv : TEXCOORD0; };
float4 main(VSOut i) : SV_Target
{
    if (params.y > 0.0 && tex.Sample(samp, i.uv).a < params.y)
        discard;
    return shadow;
}
"""
