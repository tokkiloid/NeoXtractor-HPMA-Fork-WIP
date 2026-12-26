"""
The game's interface shaders (shader/cocossplendor/<name>_gl.smp, their High GL pixel pass) on the CPU, for sprites
whose layout gives them a material (ui_material). Each is the GL code step by step; what fills its uniform slots was
read from the pass's slot table (the "0u" entry beside it: parameters, sums and time x speed, in slot order):

common_noise  noise read at time*Speed + ((uv*NoiseDist - (NoiseDist/2 - 1/2)) * (NoiseX, ScaleY)) bends the
              picture's uv by noise^2 * DistPower; colour sqrt(vertex * Color * picture^2 * picture alpha)
voronoiflow   the mask picture, plus where it is solid, a flow noise read through a rotation (Rotator) at
              time*FlowSpeed + uv*FlowScale + noise(time*NoiseSpeed + uv*NoiseScale)*NoisePower - 1/2, through
              smoothstep(Smooth, 1, flow - Range) * FlowPower * Color
lightray      rays round the middle: two noise reads at (angle/pi + 1, radius) * scale + time*speed, faded out by
              smoothstep(Mask, Mask + MaskSmooth, 1 - radius); not tinted by the node (no vertex colour)
tyndall       a fan of light from above: the noise read along the fan's angle at two offsets (low_speed_x * 0.02, which
              does not move, and time * high_speed_x), squared and multiplied, faded at the sides, the top and the
              corner; sqrt for the screen

Time is in seconds (assumed: the engine's time unit is not known; it fits the speeds). The vertex colour is the node's
colour (times its opacity when the sprite adds light: cocos' premultiplied sprites, assumed), opacity in alpha.
"""

from __future__ import annotations

import io
import math

import numpy as np

SHADERS = ("common_noise", "voronoiflow", "lightray", "tyndall")
MOST_CELLS = 384  # the longest side of the grid a shader is worked out on (drawn stretched over the sprite)
RATE = 30.0  # pictures a second
_WORKER = None  # one thread works the pictures out (numpy lets the window run meanwhile)


def _worker():
    global _WORKER  # pylint: disable=global-statement
    if _WORKER is None:
        from concurrent.futures import ThreadPoolExecutor

        _WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ui_shaders")
    return _WORKER


def load_textures(index, materials) -> dict[str, np.ndarray]:
    """{path: Texture} of the textures the materials name (paths under ui\\, any extension)."""
    from PIL import Image

    found = {}
    for material in materials:
        for path in material.textures.values():
            if not path or path in found:
                continue
            stem = "ui\\" + path.replace("/", "\\").rsplit(".", 1)[0]
            for extension in (".png", ".dds"):
                data = index.read(stem + extension)
                data = data[0] if isinstance(data, tuple) else data
                if not data:
                    continue
                try:
                    image = Image.open(io.BytesIO(data)).convert("RGBA")
                except Exception:
                    continue
                found[path] = Texture(np.asarray(image, np.float32) / 255.0)
                break
    return found


class Texture:
    """A texture ready for sample(): its pixels in a flat list (and its red alone), 0..1."""

    def __init__(self, pixels: np.ndarray):
        pixels = np.asarray(pixels, np.float32)
        if pixels.ndim == 2:
            pixels = np.dstack([pixels, pixels, pixels, np.ones_like(pixels)])
        self.h, self.w = pixels.shape[:2]
        self.flat = np.ascontiguousarray(pixels.reshape(-1, pixels.shape[2]))
        self.red = np.ascontiguousarray(self.flat[:, 0])


def sample(texture: Texture, u: np.ndarray, v: np.ndarray, red: bool = False) -> np.ndarray:
    """
    texture2D with wrapping and smoothing between pixels at (u, v), v down from the top row: (..., 4), or (...) of
    the red alone.
    """
    shape = np.shape(u)
    fx = np.ravel(u) * texture.w - 0.5
    fy = np.ravel(v) * texture.h - 0.5
    x0f, y0f = np.floor(fx), np.floor(fy)
    tx, ty = (fx - x0f).astype(np.float32), (fy - y0f).astype(np.float32)
    x0 = np.remainder(x0f.astype(np.int64), texture.w)
    y0 = np.remainder(y0f.astype(np.int64), texture.h)
    x1 = np.where(x0 + 1 == texture.w, 0, x0 + 1)
    row0, row1 = y0 * texture.w, np.where(y0 + 1 == texture.h, 0, y0 + 1) * texture.w
    data = texture.red if red else texture.flat
    if not red:
        tx, ty = tx[:, None], ty[:, None]
    top = data.take(row0 + x0, axis=0) * (1 - tx) + data.take(row0 + x1, axis=0) * tx
    bottom = data.take(row1 + x0, axis=0) * (1 - tx) + data.take(row1 + x1, axis=0) * tx
    out = top * (1 - ty) + bottom * ty
    return out.reshape(shape if red else (*shape, out.shape[-1]))


def _smoothstep(edge0, edge1, x):
    span = edge1 - edge0
    if abs(span) < 1e-9:
        return (x >= edge1).astype(np.float32)
    t = np.clip((x - edge0) / span, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


_WHITE = Texture(np.ones((1, 1, 4), np.float32))


def _common_noise(m, tex, u, v, t, vertex):
    n = m.number
    noise_tex, picture = tex("TexNoise"), tex("TexUI")
    dist = n("NoiseDist", 5.0)
    nu = (u * dist - (dist * 0.5 - 0.5)) * n("NoiseX", 0.5) + t * n("SpeedX", 0.1)
    nv = (v * dist - (dist * 0.5 - 0.5)) * n("ScaleY", 0.5) + t * n("SpeedY", 0.5)
    noise = sample(noise_tex, nu, nv, red=True)
    bend = noise * noise * n("DistPower", 0.03)
    seen = sample(picture, u + bend, v + bend)
    colour = np.array(m.colour("Color")[:3], np.float32)
    rgb = np.sqrt(np.maximum(vertex[:3] * colour * seen[..., :3] ** 2 * seen[..., 3:4], 0.0))
    alpha = np.clip(vertex[3] * seen[..., 3] * n("Alpha", 1.0), 0.0, 1.0)
    return rgb, alpha


def _voronoiflow(m, tex, u, v, t, vertex):
    n = m.number
    mask = sample(tex("MaskTex"), u, v)
    noise = sample(tex("NoiseTex"), t * n("NoiseSpeed_X") + u * n("NoiseScale_X", 1.0),
                   t * n("NoiseSpeed_Y") + v * n("NoiseScale_Y", 1.0), red=True) * n("NoisePower", 0.1)
    fx = t * n("FlowSpeed_X") + u * n("FlowScale_X", 1.0) + noise - 0.5
    fy = t * n("FlowSpeed_Y") + v * n("FlowScale_Y", 1.0) + noise - 0.5
    turn = n("Rotator")
    c, s = math.cos(turn), math.sin(turn)
    flow = sample(tex("FlowTex"), c * fx + s * fy + 0.5, -s * fx + c * fy + 0.5, red=True)
    glow = (_smoothstep(n("Smooth"), 1.0, flow - n("Range", 0.5)) * n("FlowPower", 1.0))[..., None] \
        * np.array(m.colour("Color")[:3], np.float32)
    base = mask[..., :3] * mask[..., 3:4] * n("MaskPower", 2.0)
    lit = np.clip(base + _smoothstep(0.1, 1.0, mask[..., 3])[..., None] * glow, 0.0, 1.0)
    rgb = np.maximum(vertex[:3] * n("Alpha", 1.0) * lit, 0.0)
    alpha = np.clip(vertex[3] * mask[..., 3] * n("Alpha", 1.0), 0.0, 1.0)
    return rgb, alpha


def _polar(u, v, mask, smooth):
    """(angle, radius, fade) of the lightray grid: they never change."""
    x, y = u - 0.5, v - 0.5
    angle = np.arctan2(x, y) / math.pi + 1.0  # the shader's own atan(x, y), as 0..2 round the middle
    radius = np.sqrt(x * x + y * y)
    return angle, radius, _smoothstep(mask, mask + smooth, 1.0 - radius)


def _lightray(m, tex, u, v, t, _vertex, fixed=None):
    n = m.number
    noise = tex("MainTex")
    angle, radius, fade = fixed if fixed is not None else _polar(u, v, n("Mask", 0.5), n("MaskSmooth", 0.5))
    first = sample(noise, angle, t * n("SpeedDiffusion2") + radius * n("DiffusionScale", 1.5), red=True)
    second = sample(noise, t * n("SpeedRotator") + angle * n("ScaleX", 4.0),
                    t * n("SpeedDiffusion1") + radius * n("ScaleY", 0.5), red=True)
    light = n("Power", 1.0) * first * fade * second * n("Alpha", 1.0)
    rgb = np.maximum(np.array(m.colour("Color")[:3], np.float32) * light[..., None], 0.0)
    return rgb, np.clip(light, 0.0, 1.0)


def _fan(m, u, v):
    """(angle, the masks and the still read) of the tyndall grid: they never change."""
    n = m.number
    angle = np.arctan2((u - 0.5) * 0.73 + 0.5, 1.5 + (v - 0.5) * 2.01)  # the shader's own numbers
    up_pos, down_pos, mask_pos = n("UpMask_pos"), n("downmask_pos"), n("mask_pos")
    one = _smoothstep(up_pos, up_pos + n("UpMask_intens"),
                      u * n("downmask_right_r") + (1.0 - v) * n("downmask_left_r"))
    two = _smoothstep(down_pos, down_pos + n("downmask_intens"),
                      v * n("UpMask_right_r") + (1.0 - u) * n("UpMask_left_r"))
    corner = n("ScalarParam10")
    three = _smoothstep(mask_pos, mask_pos + n("mask_intens", 1.0),
                        1.0 - np.sqrt((u - corner) ** 2 + (v - corner) ** 2))
    return angle, one * two * three * n("opacity", 1.0)


def _tyndall(m, tex, u, v, t, vertex, fixed=None):
    n = m.number
    noise = tex("maintex")
    angle, masks = fixed if fixed is not None else _fan(m, u, v)
    first = sample(noise, n("low_speed_x") * 0.02 + angle, angle, red=True) ** 2  # this offset does not move
    second = sample(noise, t * n("high_speed_x") + angle, angle, red=True) ** 2
    colour = np.array(m.colour("color")[:3], np.float32)
    light = (first * second * masks)[..., None] * colour
    rgb = np.sqrt(np.maximum(light * vertex[:3], 0.0))
    return rgb, np.ones(u.shape, np.float32)


_PASSES = {"common_noise": _common_noise, "voronoiflow": _voronoiflow, "lightray": _lightray, "tyndall": _tyndall}


class ShadedSprite:
    """One sprite's material: its picture now, as a QImage over the sprite's box (top row at the sprite's top)."""

    def __init__(self, material, textures: dict, size: tuple[float, float], picture: np.ndarray | None = None):
        self.material = material
        self.textures = textures
        self.picture = picture  # the sprite's own picture (a Texture): what a shader's missing texture falls back to
        w, h = max(1.0, size[0]), max(1.0, size[1])
        scale = min(1.0, MOST_CELLS / max(w, h))
        if material.shader in ("lightray", "tyndall"):  # soft light: a coarse grid is enough
            scale = min(scale, 128.0 / max(w, h))
        self.columns, self.rows = max(2, round(w * scale)), max(2, round(h * scale))
        u = (np.arange(self.columns, dtype=np.float32) + 0.5) / self.columns
        v = (np.arange(self.rows, dtype=np.float32) + 0.5) / self.rows
        self.u, self.v = np.meshgrid(u, v)
        self._made: tuple | None = None  # (key, QImage): the last picture made
        self._pending = None  # the next, being made on the thread
        self.fixed = None  # what a shader works out once for the grid
        if material.shader == "lightray":
            self.fixed = _polar(self.u, self.v, material.number("Mask", 0.5), material.number("MaskSmooth", 0.5))
        elif material.shader == "tyndall":
            self.fixed = _fan(material, self.u, self.v)

    def _texture(self, name: str) -> np.ndarray:
        found = self.textures.get(self.material.textures.get(name, ""))
        if found is not None:
            return found
        return self.picture if self.picture is not None else _WHITE

    @property
    def usable(self) -> bool:
        return self.material.shader in _PASSES

    def image(self, seconds: float, colour=(255, 255, 255), opacity: float = 1.0):
        """
        The picture at a time (RATE a second). The first is made at once; after that the next is worked out on a
        thread while the last one made is shown, so the window never waits for it.
        """
        key = (round(seconds * RATE), tuple(colour), round(opacity, 3))
        if self._made is None:
            self._made = (key, self._make(key))
        if self._made[0] != key:
            if self._pending is not None and self._pending.done():
                try:
                    self._made = self._pending.result()
                except Exception:  # pylint: disable=broad-except
                    pass
                self._pending = None
            if self._pending is None and self._made[0] != key:
                self._pending = _worker().submit(lambda: (key, self._make(key)))
        return self._made[1]

    def _make(self, key):
        from PySide6 import QtGui

        frame, colour, opacity = key
        # premultiplied for light (blend one, one); a normal blend keeps the node's colour as it is
        tint = opacity if self.material.additive else 1.0
        vertex = np.array([c / 255.0 * tint for c in colour] + [opacity], np.float32)
        work = _PASSES[self.material.shader]
        extra = {"fixed": self.fixed} if self.fixed is not None else {}
        rgb, alpha = work(self.material, self._texture, self.u, self.v, frame / RATE, vertex, **extra)
        out = np.empty((self.rows, self.columns, 4), np.uint8)
        out[..., :3] = np.clip(rgb * 255.0 + 0.5, 0, 255)
        if self.material.additive:  # light: its own cover, premultiplied (as creator_tailor.glowing)
            out[..., 3] = out[..., :3].max(-1)
            kind = QtGui.QImage.Format.Format_RGBA8888_Premultiplied
        else:
            out[..., 3] = np.clip(alpha * 255.0 + 0.5, 0, 255)
            kind = QtGui.QImage.Format.Format_RGBA8888
        return QtGui.QImage(out.tobytes(), self.columns, self.rows, self.columns * 4, kind).copy()
