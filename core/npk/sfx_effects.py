"""
Effects (.sfx): trees of nodes (Dummy, Model, ParticleSystem, ...) that start after FxStartTime, live FxLifeSpan
seconds and move by their tracks (scale, rotation, circle, line, recorded .trk path). Read here: the Model nodes and
what moves, colours and scrolls them. Particles, sprites and trails are in core.npk.sfx_particles.

Keyframe times run 0..1 over the node's life; colours are [A, R, G, B] 0..255; matrices are row-vector (p @ M).
"""

from __future__ import annotations

import bisect
import math
import ntpath
import re
import struct
import threading
import xml.etree.ElementTree as ET

import numpy as np
from core.caches import Bounded
from core.npk.game_xml import parse

MAX_DEPTH = 6  # effects nest other effects (ParticleRes); none goes this deep
COLOR_NAMES = ("color", "a_color", "MainColor")  # shader inputs that tint a mesh part, in the order looked for
TEXTURE_NAMES = ("Tex0", "MainTexture2D", "BaseTex", "Tex1")  # the shader input holding the main texture
# TransparentMode of the blended pieces that hide what is behind them, their own far side too: whole props that fade in
# and out
SOLID_MODE = "4"
MATERIAL_GLOWS = ("1", "5")  # a material's TransparentMode that adds light on a node of mode 0 (1 is assumed)
# TransparentMode of glowing parts; 0 and 2 are plain see-through blends
ADDITIVE_MODES = {"5"}
TRACKS = ("TrackScale", "TrackRotate", "TrackCircle", "TrackLine", "TrackSampled")
_PATHS: dict[str, tuple | None] = {}  # recorded paths (.trk) read so far: (times in seconds, positions) or None
_READER: list = [None]  # read(path) -> bytes or None, set by whoever reads effect files (use_reader)
_PATHS_LOCK = threading.Lock()


def use_reader(read) -> None:
    """The game files' reader, for the recorded paths (.trk) effect nodes name."""
    _READER[0] = read


def read_path(data: bytes) -> tuple | None:
    """
    A recorded path (.trk, "NTRK"): (times in seconds, positions [n, 3]), or None. Layout: frame count (uint16) at 48,
    times in ms (float32) from 50, six flag bytes, 3 float32 per frame; rotations and scales follow, unread.
    """
    if not data or data[:4] != b"NTRK" or len(data) < 56:
        return None
    count = struct.unpack_from("<H", data, 48)[0]
    start = 50 + 4 * count + 6
    if count < 1 or data[50 + 4 * count] != 1 or len(data) < start + 12 * count:
        return None
    times = np.array(struct.unpack_from(f"<{count}f", data, 50), float) / 1000.0
    positions = np.array(struct.unpack_from(f"<{3 * count}f", data, start), float).reshape(count, 3)
    if not np.all(np.isfinite(positions)) or np.any(np.diff(times) < 0):
        return None
    return times, positions


def _recorded(path: str) -> tuple | None:
    key = path.replace("/", "\\").lower()
    with _PATHS_LOCK:
        if key not in _PATHS:
            read = _READER[0]
            try:
                _PATHS[key] = read_path(read(key)) if read is not None else None
            except Exception:  # an unreadable path leaves the node where it is
                _PATHS[key] = None
            if len(_PATHS) > 256:
                _PATHS.pop(next(iter(_PATHS)))
        return _PATHS[key]


def _floats(text: str | None) -> list[float]:
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?", text or "")]


def _number(element, name: str, default: float = 0.0) -> float:
    values = _floats(element.get(name)) if element is not None else []
    return values[0] if values else default


def _vector(element, name: str, default=(0.0, 0.0, 0.0)) -> np.ndarray:
    values = _floats(element.get(name)) if element is not None else []
    return np.array(values[:3] if len(values) >= 3 else default, float)


class Curve:
    """
    Keyframes (<Frame Time= Value=>) read linearly over 0..1; a default when there are none. Past 1 (an endless node,
    Node.phase) the keys loop, except a fade-in (ends at its highest, above its start), which holds its end.
    """

    def __init__(self, element, default):
        frames = []
        for frame in element.iter("Frame") if element is not None else ():
            value = _floats(frame.get("Value"))
            if value and frame.get("Time") is not None:
                frames.append((float(frame.get("Time")), np.array(value, float)))
        frames.sort(key=lambda frame: frame[0])
        self.times = np.array([time for time, _value in frames], float)
        self.values = [value for _time, value in frames]
        self.default = np.atleast_1d(np.asarray(default, float))
        # The keys as np.interp reads them: their first numbers, and as [A, R, G, B]
        self.singles = np.array([float(value[0]) for value in self.values])
        self.colors = np.array([np.resize(value, 4) for value in self.values], float).reshape(-1, 4)
        # Whether they never change (many files key one value twice)
        self.level = bool(len(self.values)) and bool(np.all(self.singles == self.singles[0]))
        self.plain = bool(len(self.values)) and bool(np.all(self.colors == self.colors[0]))
        self._stops = self.times.tolist()
        self.holds = False
        if len(self.values) > 1 and all(len(v) == len(self.values[0]) for v in self.values):
            keys = np.array(self.values, float)
            first, last = keys[0], keys[-1]
            scale = np.maximum(np.abs(keys).max(0), 1e-6)
            self.holds = bool(np.all(last >= keys.max(0) - 1e-3 * scale) and np.any(last > first + 1e-3 * scale))

    def __bool__(self):
        return bool(self.values)

    def at(self, phase: float) -> np.ndarray:
        if not self.values:
            return self.default
        if phase > 1.0:
            phase = 1.0 if self.holds else phase % 1.0
        if phase <= self.times[0] or len(self.values) == 1:
            return self.values[0]
        if phase >= self.times[-1]:
            return self.values[-1]
        after = bisect.bisect_right(self._stops, phase)
        before = after - 1
        span = self.times[after] - self.times[before]
        mix = (phase - self.times[before]) / span if span > 0 else 0.0
        low, high = self.values[before], self.values[after]
        if len(low) != len(high):
            return low
        return low + (high - low) * mix


def _axis_rotation(axis, degrees: float) -> np.ndarray:
    """A row-vector rotation about an axis."""
    axis = np.asarray(axis, float)
    length = np.linalg.norm(axis)
    matrix = np.eye(4)
    if length < 1e-9 or not degrees:
        return matrix
    x, y, z = axis / length
    angle = math.radians(degrees)
    c, s, t = math.cos(angle), math.sin(angle), 1 - math.cos(angle)
    column = np.array(
        [
            [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
            [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
            [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
        ]
    )
    matrix[:3, :3] = column.T
    return matrix


def _facing(forward) -> np.ndarray:
    """The rotation turning a node's +Z to its Forward direction, keeping +Y up when it can."""
    forward = np.asarray(forward, float)[:3]
    length = np.linalg.norm(forward)
    matrix = np.eye(4)
    if length < 1e-9:
        return matrix
    z = forward / length
    up = np.array([0.0, 1.0, 0.0]) if abs(z[1]) < 0.99 else np.array([1.0, 0.0, 0.0])
    x = np.cross(up, z)
    x /= np.linalg.norm(x)
    matrix[:3, :3] = [x, np.cross(z, x), z]
    return matrix


def _perpendicular(axis) -> tuple[np.ndarray, np.ndarray]:
    """Two directions across an axis, for a circle around it."""
    axis = np.asarray(axis, float)
    axis = axis / (np.linalg.norm(axis) or 1.0)
    helper = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 0.0, 1.0])
    first = np.cross(axis, helper)
    first /= np.linalg.norm(first)
    return first, np.cross(axis, first)


class Track:
    """A node's movement: TrackScale, TrackRotate, TrackCircle or TrackLine."""

    def __init__(self, element):
        self.kind = element.tag
        self.cycle = element.get("CycleType", "0")
        self.length = _number(element, "TimeLen", 1.0)
        if self.kind == "TrackScale":
            self.scales = [Curve(element.find(axis), 1.0) for axis in ("XScale", "YScale", "ZScale")]
            self.copy_x = element.get("YZCopyFromX") in ("1", "true")
        elif self.kind in ("TrackRotate", "TrackCircle"):
            self.axis = _vector(element, "AxesDir", (0.0, 1.0, 0.0))
            self.angles = (_number(element, "StartAngle"), _number(element, "EndAngle"))
            self.radius = Curve(element.find("RadiusFrame"), 0.0)
        elif self.kind == "TrackLine":
            self.ends = (_vector(element, "StartPos"), _vector(element, "EndPos"))
        elif self.kind == "TrackSampled":
            # A recorded path; trkRotate (degrees about x, y, z, assumed) and trkScale are applied to its points
            self.path = _recorded(element.get("TrackSampledName") or "")
            if self.path is not None:
                turn = np.eye(4)
                for axis, degrees in zip(np.eye(3), _vector(element, "trkRotate")):
                    turn = turn @ _axis_rotation(axis, degrees)
                points = self.path[1] * _vector(element, "trkScale", (1.0, 1.0, 1.0))
                self.path = (self.path[0], points @ turn[:3, :3])

    def phase(self, age: float, life: float) -> float:
        """How far through the track (0 to 1): 0 loops every TimeLen, 1 plays once, 2 loops over the node's life."""
        if self.cycle == "2" and life > 0:
            return (age % life) / life
        if self.length <= 0:
            return 0.0
        if self.cycle == "1":
            return min(age / self.length, 1.0)
        return (age % self.length) / self.length

    def apply(self, phase: float, scale: np.ndarray, rotation: np.ndarray, position: np.ndarray):
        """(scale, rotation, position) changed by the track at a phase."""
        if self.kind == "TrackScale":
            values = [float(curve.at(phase)[0]) for curve in self.scales]
            if self.copy_x:
                values = [values[0]] * 3
            return scale * values, rotation, position
        if self.kind == "TrackRotate":
            angle = self.angles[0] + (self.angles[1] - self.angles[0]) * phase
            return scale, rotation @ _axis_rotation(self.axis, angle), position
        if self.kind == "TrackCircle":
            angle = math.radians(self.angles[0] + (self.angles[1] - self.angles[0]) * phase)
            first, second = _perpendicular(self.axis)
            radius = float(self.radius.at(phase)[0])
            return scale, rotation, position + radius * (math.cos(angle) * first + math.sin(angle) * second)
        if self.kind == "TrackLine":
            start, end = self.ends
            return scale, rotation, position + start + (end - start) * phase
        if self.kind == "TrackSampled" and self.path is not None:
            # TimeLen is how long one pass over the whole path takes
            times, points = self.path
            at = phase * times[-1]
            point = [np.interp(at, times, points[:, axis]) for axis in range(3)]
            return scale, rotation, position + np.array(point)
        return scale, rotation, position


def _held_life(element) -> float:
    """
    The longest FxLifeSpan under a Dummy, counted from the effect's start: a Dummy lives at least that long, since
    many keep the editor's 0.5 s while their children play for seconds.
    """
    longest = 0.0
    for child in element:
        if child.get("FxIgnore") in ("1", "true"):
            continue
        life = _number(child, "FxLifeSpan")
        if child.tag == "Dummy":
            life = max(life, _held_life(child))
        longest = max(longest, _number(child, "FxStartTime") - _number(element, "FxStartTime") + life)
    return longest


class Node:
    """One node of the tree: when it plays, where it sits and how its tracks move it."""

    def __init__(self, element, endless: bool = True, held: float = 0.0):
        self.name = element.get("Name", "")
        self.start = _number(element, "FxStartTime")
        self.life = _number(element, "FxLifeSpan")
        if element.tag == "Dummy":
            held = max(held, _held_life(element))
        self.life = max(self.life, held)  # held: how long what it holds plays (a ParticleRes: its effect's, held_life)
        self.offset = _vector(element, "PosOffset")
        fixed = element.find("TrackFixPoint")
        self.facing = _facing(_floats(fixed.get("Forward"))[:3]) if fixed is not None else np.eye(4)
        self.tracks = [Track(child) for child in element if child.tag in TRACKS]
        self.scale = Curve(element.find("ScaleFrame"), 1.0)
        self.still = None  # its matrix, once worked out, when nothing moves it
        # In an endless effect (EndLessPlay), nodes that inherit it keep going past their life (their tracks run on,
        # their keyframes loop); the others play once, from the outfit's intro emote, and are gone after their life
        self.endless = endless and element.get("InheritEndLessPlay", "1") not in ("0", "false")

    def age(self, time: float) -> float | None:
        """Seconds since the node started, or None before it starts and, for one that plays once, after its life."""
        age = time - self.start
        if age < 0 or (not self.endless and self.life > 0 and age >= self.life):
            return None
        return age

    def matrix(self, age: float) -> np.ndarray:
        """Where it is at an age, as a row-vector matrix. Don't modify the returned array: a still node keeps it."""
        if self.still is not None:
            return self.still
        scale, rotation, position = np.ones(3), np.eye(4), self.offset.copy()
        for track in self.tracks:
            scale, rotation, position = track.apply(track.phase(age, self.life), scale, rotation, position)
        if self.scale:
            scale = scale * float(self.scale.at(self.phase(age))[0])
        matrix = np.diag([*scale, 1.0]) @ rotation @ self.facing
        matrix[3, :3] += position
        if not self.tracks and not self.scale:
            self.still = matrix
        return matrix

    def phase(self, age: float) -> float:
        """How many lives the node has played (past 1 only for an endless one): each Curve loops or holds there."""
        return age / self.life if self.life > 0 else 0.0


class MeshPart:
    """
    A Model node of an effect: its .gim, its texture, whether it glows (additive) and the nodes above it. at(time)
    gives its matrix in the effect's space, or None while it isn't playing; look(time) its colour and UV scroll.
    """

    def __init__(self, element, chain: list[Node], source: str, endless: bool = True):
        self.name = element.get("Name", "") or "effect"
        self.source = source
        gim = (element.get("ModelName") or "").replace("/", "\\")
        self.gim = gim if gim.lower().endswith(".gim") else gim + ".gim"
        self.chain = chain + [Node(element, endless)]
        self.anim = element.get("AnimName", "") or ""  # an animated model plays this clip of its own
        self.mode = element.get("TransparentMode", "2")
        self.additive = self.mode in ADDITIVE_MODES  # mode 0 may take its material's instead (follow_material)
        self.solid = self.mode == SOLID_MODE  # it hides its own far side: drawn far to near (effect_render)
        uniforms = element.find("ShaderComponent/Uniforms")
        semantics = {s.get("Name"): s for s in element.iter("Semantic")}
        textures = [semantics[n].get("Value") for n in TEXTURE_NAMES if n in semantics]
        self.texture = next((t.replace("/", "\\") for t in textures if t), None)

        def curve(name, default):
            semantic = semantics.get(name)
            found = uniforms.find(semantic.get("Value")) if semantic is not None and uniforms is not None else None
            return Curve(found, default)

        self.color = next((c for c in (curve(n, (255, 255, 255, 255)) for n in COLOR_NAMES) if c), None)
        self.alpha = curve("AlphaMtl", 1.0)
        self.speed = (curve("tex_speedx", 0.0), curve("tex_speedy", 0.0))
        # The node's own shader values (core.npk.effect_shading): pictures by name, keyframed values, switches
        self.strings = {n: s.get("Value") for n, s in semantics.items() if s.get("Type") == "String" and s.get("Value")}
        keyed = ("FloatKeyFrame", "ColorKeyFrame")
        self.curves = {n: curve(n, 0.0) for n, s in semantics.items() if s.get("Type") in keyed}
        macros = element.find("ShaderComponent/Macros/Variables")
        self.macros = {m.get("Name"): m.get("Value") for m in macros if m.get("Name")} if macros is not None else {}

    def phase(self, time: float) -> float:
        """How far through its own life the part is (its keyframes' time), 0 while it isn't playing."""
        ages = self._ages(time)
        return self.chain[-1].phase(ages[-1]) if ages else 0.0

    def _ages(self, time: float) -> list[float] | None:
        """
        Each node's age, root first, None while one isn't playing. FxStartTime counts from the effect's start, not
        the parent's; a child still waits for its parent.
        """
        ages = []
        for node in self.chain:
            age = node.age(time)
            if age is None:
                return None
            ages.append(age)
        return ages

    def at(self, time: float) -> np.ndarray | None:
        ages = self._ages(time)
        if ages is None:
            return None
        matrix = np.eye(4)
        for node, age in zip(self.chain, ages):
            matrix = node.matrix(age) @ matrix
        return matrix

    def look(self, time: float) -> tuple[np.ndarray, tuple[float, float]]:
        """(RGBA from 0 to 1, UV offset) at a time."""
        ages = self._ages(time)
        phase = self.chain[-1].phase(ages[-1]) if ages else 0.0
        rgba = np.array([1.0, 1.0, 1.0, 1.0])
        if self.color is not None:
            argb = self.color.at(phase)
            if len(argb) >= 4:
                rgba = np.array([argb[1], argb[2], argb[3], argb[0]], float) / 255.0
        rgba[3] *= float(np.clip(self.alpha.at(phase)[0], 0.0, 1.0))
        scroll = (float(self.speed[0].at(phase)[0]) * time, float(self.speed[1].at(phase)[0]) * time)
        return np.clip(rgba, 0.0, 1.0), scroll


    def reference(self) -> tuple[float, np.ndarray]:
        """(time, matrix) of the part's first visible placement: where a still export shows it."""
        end = max(node.start for node in self.chain) + max(self.chain[-1].life, 1.0)
        for time in np.linspace(0.0, end, 24):
            matrix = self.at(float(time))
            if matrix is not None and abs(np.linalg.det(matrix[:3, :3])) > 1e-9:
                return float(time), matrix
        return 0.0, np.eye(4)


class MeshEmitter:
    """
    A mesh part drawn with an effect's particles (gui.widgets.effect_render): its triangles in the effect's space at
    a time, tinted and scrolled as the effect says. positions and uvs: three rows per triangle, the model's own.
    """

    frames = ((0.0, 0.0, 1.0, 1.0),)
    facing = None
    one_sided = False  # its material hides back faces (CullMode 2): effect_render leaves out those turned away

    def __init__(self, part: MeshPart, positions, uvs, shading=None, normals=None):
        self.part, self.name, self.additive = part, part.name, part.additive
        self.solid = getattr(part, "solid", False)
        positions = np.asarray(positions, float).reshape(-1, 3)
        self.positions = np.hstack([positions, np.ones((len(positions), 1))])
        self.uvs = np.asarray(uvs, float).reshape(-1, 2)
        self.shading = shading  # core.npk.effect_shading.EffectShading, or None: its picture tinted and scrolled
        normals = None if normals is None else np.asarray(normals, float).reshape(-1, 3)
        self.normals = normals if normals is not None and len(normals) == len(positions) else None

    def normals_at(self, time: float):
        """Each corner's normal in the effect's space at a time (the fresnel shader's edge), or None."""
        matrix = self.part.at(time)
        if self.normals is None or matrix is None or abs(np.linalg.det(matrix[:3, :3])) < 1e-12:
            return None
        turned = self.normals @ np.linalg.inv(matrix[:3, :3]).T  # placed as rows (p @ M): normals by M's inverse
        return turned / np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-9)

    def origin(self, time: float) -> np.ndarray:
        """Where the model's own origin is in the effect's space at a time, (x, y, z, 1) (fx_ghost_fade's height)."""
        matrix = self.part.at(time)
        return np.array([0.0, 0.0, 0.0, 1.0]) if matrix is None else np.asarray(matrix, float)[3]

    def triangles(self, time: float) -> np.ndarray:
        """
        (3T, 9) float32: position, texture place and colour of each corner; none while the part is off. A shaded
        part's corners are white and unmoved: its shader colours and moves them (uniforms).
        """
        matrix = self.part.at(time)
        if matrix is None or abs(np.linalg.det(matrix[:3, :3])) < 1e-12:
            return np.zeros((0, 9), np.float32)
        places = self.positions
        if getattr(self.shading, "wobbles", False) and self.normals is not None:
            places = places.copy()
            places[:, :3] += self.shading.wobble(self.uvs, self.normals, self.part.phase(time), time)
        corners = np.ones((len(places), 9), np.float32)
        corners[:, 3:5] = self.uvs
        if self.shading is None:
            rgba, scroll = self.part.look(time)
            if rgba[3] <= 0.002:
                return np.zeros((0, 9), np.float32)
            corners[:, 3:5] = self.uvs + np.asarray(scroll, float)
            corners[:, 5:] = rgba
        corners[:, :3] = places @ matrix[:, :3]
        return corners

    def uniforms(self, time: float):
        """The shader's values at a time (effect_shading.EffectShading.uniforms), None for a plain part."""
        return None if self.shading is None else self.shading.uniforms(self.part.phase(time), time)

    def pieces(self, time: float) -> list:
        """[(triangles, uniforms)]: what is drawn at a time, one piece per set of shader values."""
        triangles = self.triangles(time)
        return [(triangles, self.uniforms(time))] if len(triangles) else []

    def faced_pieces(self, time: float) -> list:
        """pieces with each one's normals (normals_at) as well: [(triangles, uniforms, normals or None)]."""
        return [(*piece, self.normals_at(time)) for piece in self.pieces(time)]


class SkinnedMeshEmitter(MeshEmitter):
    """
    A mesh part moving with a clip of its own model: skinned(age) gives its corners' (positions, normals) that long
    after its node starts.
    """

    def __init__(self, part: MeshPart, skinned, uvs, shading=None):
        positions, normals = skinned(0.0)
        super().__init__(part, positions, uvs, shading, normals)
        self.skinned, self._posed_at = skinned, 0.0

    def _pose(self, time: float) -> None:
        ages = self.part._ages(time)
        if ages is not None and ages[-1] != self._posed_at:
            positions, self.normals = self.skinned(ages[-1])
            self.positions[:, :3] = positions
            self._posed_at = ages[-1]

    def normals_at(self, time: float):
        self._pose(time)
        return super().normals_at(time)

    def triangles(self, time: float) -> np.ndarray:
        self._pose(time)
        return super().triangles(time)


DISSOLVING = "cartoon_simple_dissolve"  # the only shader a ShaderCtrl puts on a model that is ported


class ShaderControl:
    """
    A ShaderCtrl node of an effect: for its life it changes how the model the effect sits on is drawn, then the model
    is as before (IsParamRestore). Read: its opacity (AlphaMtl) and a picture dissolve (cartoon_simple_dissolve).
    """

    def __init__(self, element):
        values = MeshPart(element, [], "", endless=False)
        self.start, self.life = _number(element, "FxStartTime"), _number(element, "FxLifeSpan")
        self.alpha = values.curves.get("AlphaMtl")
        self.curves = values.curves
        shader = ntpath.basename((element.get("DecalTech") or "").split("::")[0].replace("/", "\\"))
        self.shader = shader.rsplit(".", 1)[0].lower()
        picture = values.strings.get("TexDissolveShape") if self.shader == DISSOLVING else None
        self.picture = picture.replace("/", "\\") if picture else None
        self.known = bool(self.picture) or (not self.shader and self.alpha is not None)

    def look(self, age: float):
        """
        How the model looks age seconds into the effect: (opacity, dissolve), None while the node isn't playing.
        dissolve: (cut-off, edge's width, near colour, far colour), the picture's red below the cut-off stays; or None.
        """
        age -= self.start
        if not 0.0 <= age <= self.life or self.life <= 0:
            return None
        phase = age / self.life
        opacity = 1.0 if self.alpha is None else float(np.clip(self.alpha.at(phase)[0], 0.0, 1.0))
        if self.picture is None:
            return opacity, None
        value = lambda name, other: float(self.curves[name].at(phase)[0]) if self.curves.get(name) else other  # noqa: E731

        def colour(name, other):  # keyed [A, R, G, B] from 0 to 255
            found = self.curves[name].at(phase) if self.curves.get(name) else ()
            return tuple(float(v) / 255.0 for v in found[1:4]) if len(found) >= 4 else other

        return opacity, (value("dissolving", 1.0), value("disso_range", 0.0), colour("disso_color", (1.0, 1.0, 1.0)),
                         colour("disso_color_2", (1.0, 1.0, 0.0)))


def shader_controls(read, path: str) -> list[ShaderControl]:
    """The ShaderCtrl nodes of an effect that are understood (ShaderControl.known)."""
    root = load_effect(read, path)
    found = [ShaderControl(node) for node in root.iter("ShaderCtrl") if not ignored(node)] if root is not None else []
    return [control for control in found if control.known]


def follow_material(part: MeshPart, material_mode) -> None:
    """
    A Model node with TransparentMode 0 draws as its material says (assumed). The material's mode is read as the
    material's own (MATERIAL_GLOWS), not as a node's.
    """
    if part.mode == "0" and material_mode is not None:
        part.additive = str(material_mode) in MATERIAL_GLOWS
        part.solid = str(material_mode) == SOLID_MODE


def load_effect(read, path: str, depth: int = 0):
    """
    The root element of an effect file, or None (missing, unreadable, or nested deeper than MAX_DEPTH).
    Every reader of effects starts here.
    """
    if depth > MAX_DEPTH:
        return None
    data = read(path.replace("/", "\\"))
    if not data:
        return None
    try:
        return parse(data)
    except ET.ParseError:
        return None


def ignored(element) -> bool:
    """Whether the game leaves a node out (FxIgnore), with all it holds."""
    return element.get("FxIgnore") in ("1", "true")


def plays_on(root) -> bool:
    """Whether an effect plays on until it is stopped (its root's EndLessPlay)."""
    return root.get("EndLessPlay") in ("1", "true")


def beside(path: str, name: str | None) -> str | None:
    """A file an effect names (a texture, a nested effect): a bare name lies next to the effect. None for none."""
    name = (name or "").replace("/", "\\")
    if not name:
        return None
    return ntpath.join(ntpath.dirname(path), name) if not ntpath.dirname(name) else name


def held_life(read, path: str, depth: int = 0) -> float:
    """How long an effect's nodes play (_held_life of its root): a ParticleRes playing it once lives that long."""
    root = load_effect(read, path, depth)
    return _held_life(root) if root is not None else 0.0


def nested_effect(path: str, element) -> str | None:
    """The file a ParticleRes node plays (its SfxName, .sfx added), or None."""
    name = element.get("SfxName") if element.tag == "ParticleRes" else None
    if not name:
        return None
    return beside(path, name if name.lower().endswith(".sfx") else name + ".sfx")


_OWN_CLIPS: dict = Bounded(4097)


def own_clips(read, gim: str) -> tuple:
    """
    The clips a skinned model lists in its own .animconfig (lower case), or (). An effect's Model node may play one
    of them whatever the pose.
    """
    key = gim.lower()
    if key in _OWN_CLIPS:
        return _OWN_CLIPS[key]
    found = ()
    try:
        data = read(gim)
        node = ET.fromstring(data) if data else None
        skeleton = node.find("SkeletonFile/FileName") if node is not None else None
        config = node.find("AnimationConfigFile/FileName") if node is not None else None
        if skeleton is not None and skeleton.get("Value") and config is not None and config.get("Value"):
            named = ntpath.normpath(ntpath.join(ntpath.dirname(gim), config.get("Value").replace("/", "\\")))
            listed = read(named)
            if listed:
                found = tuple(a.get("Name").lower() for a in ET.fromstring(listed).iter("Animation") if a.get("Name"))
    except ET.ParseError:
        found = ()
    _OWN_CLIPS[key] = found
    return found


_OBJECTS: dict = Bounded(4097)


def lit_object(read, gim: str) -> bool:
    """Whether a model is shaded as a thing in the scene (a chair, books, a bottle), not as an effect."""
    from core.npk.effect_shading import read_material

    key = gim.lower()
    if key not in _OBJECTS:
        found = read_material(read, gim)
        technique = found[0].lower() if found else ""
        _OBJECTS[key] = any(word in technique for word in ("cartoon", "noshader", "lightmap_base"))
    return _OBJECTS[key]


def posed_model(read, gim: str, pose: str | None = None) -> bool:
    """
    An animated model of an effect (its .gim in fx, or a lit_object, with a clip list) that plays the pose's clip
    (any, without pose).
    """
    gim = gim.lower()
    if not gim.endswith(".gim") or not (gim.startswith("fx\\") or lit_object(read, gim)):
        return False
    clips = own_clips(read, gim)
    return bool(clips) and (pose is None or pose_clip(read, gim, pose) is not None)


def pose_clip(read, gim: str, pose: str) -> str | None:
    """The clip an effect's own model plays with a pose: the pose's own, else its only clip named after the pose."""
    clips = own_clips(read, gim)
    pose = pose.lower()
    if pose in clips:
        return pose
    named = [clip for clip in clips if clip.startswith(pose + "_")]
    return named[0] if len(named) == 1 else None


def model_clip(read, gim: str, anim: str | None, pose: str | None) -> tuple[bool, str | None]:
    """
    How a Model node's .gim moves: (True, clip) as a prop of the pose, or (False, clip) as an effect mesh, skinned by
    one of its own clips or still (None). A clip the model does not list counts as not named.
    """
    clips, anim, pose = own_clips(read, gim), (anim or "").strip().lower(), (pose or "").lower()
    if anim and (anim in clips or anim == pose):
        return True, anim
    if not anim and pose and posed_model(read, gim, pose):
        return True, pose_clip(read, gim, pose)
    own = pose_clip(read, gim, pose) if pose else None
    return False, own or (clips[0] if len(clips) == 1 else None)


PICTURE_ENDS = (".png", ".tga", ".dds", ".jpg", ".ktx", ".pvr", ".astc")


def node_look(element, path: str) -> tuple:
    """
    How a Model node draws its model, over the model's own material: (TransparentMode, ((picture name, path), ...),
    ((value name, number or RGBA 0..1), ...), opacity, fade). Keyframed values are read at the middle of the node's life
    (approximate). fade: (start, life, ((phase, AlphaMtl), ...)) or None; a keyframed _Opacity counts as one too.
    """
    part = MeshPart(element, [], path)
    moving = lambda curve: bool(curve) and len(curve.values) > 1  # noqa: E731
    shown = part.alpha
    if not moving(shown) and moving(part.curves.get("_Opacity")):
        shown = part.curves["_Opacity"]
    pictures = tuple(sorted((name, value.replace("/", "\\")) for name, value in part.strings.items()
                            if str(value).lower().endswith(PICTURE_ENDS)))
    values = []
    for name, curve in sorted(part.curves.items()):
        if name == "AlphaMtl" or not curve:
            continue
        found = np.ones(1) if curve is shown else curve.at(0.5)
        if len(found) >= 4:
            values.append((name, tuple(float(v) for v in (found[1] / 255, found[2] / 255, found[3] / 255, found[0] / 255))))
        elif len(found):
            values.append((name, float(found[0])))
    opacity = float(np.clip(part.alpha.at(0.5)[0], 0.0, 1.0)) if part.alpha else 1.0
    node = part.chain[-1]
    fade = None
    if moving(shown) and node.life > 0:
        keys = tuple((float(t), float(v[0])) for t, v in zip(shown.times, shown.values))
        fade = (float(node.start), float(node.life), keys)
    return (str(part.mode), pictures, tuple(values), opacity, fade)


def _animated_nodes(read, path: str, depth: int = 0):
    """
    (.gim, clip, its Model node, the effect holding it) of each animated model in an effect and its nested ones; clip
    "" when only its clip list names one (posed_model).
    """
    root = load_effect(read, path, depth)

    def walk(element):
        for child in element:
            if ignored(child):
                continue
            if child.tag == "Model":
                model = str(child.get("ModelName") or "").replace("/", "\\")
                if model.lower().endswith(".gim") and (child.get("AnimName") or posed_model(read, model)):
                    yield model, child.get("AnimName") or "", child, path
            nested = nested_effect(path, child)
            if nested is not None:
                yield from _animated_nodes(read, nested, depth + 1)
            yield from walk(child)

    if root is not None:
        yield from walk(root)


def model_looks(read, path: str, depth: int = 0) -> dict[str, tuple]:
    """
    {.gim (lower case): (node_look, ...)} of the models animated_models finds in an effect and its nested ones: one look
    for each Model node showing it.
    """
    found: dict[str, dict] = {}
    for model, _clip, node, holder in _animated_nodes(read, path, depth):
        found.setdefault(model.lower(), {})[node_look(node, holder)] = None
    return {model: tuple(looks) for model, looks in found.items()}


def animated_models(read, path: str, depth: int = 0) -> list[tuple[str, str]]:
    """
    [(.gim, clip)] of the animated models in an effect and its nested ones, shown as props of the pose. One with a
    clip list but no AnimName (posed_model) has clip "": it plays the pose's clip, if it has one.
    """
    return list(dict.fromkeys((model, clip) for model, clip, _node, _holder in _animated_nodes(read, path, depth)))
