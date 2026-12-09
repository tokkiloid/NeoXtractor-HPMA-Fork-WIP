"""
The particles of NeoX effects (.sfx ParticleSystem nodes): the stars, feathers and glows an outfit's effect scatters
round the character. Each emitter is read from its node's settings and simulated the same way every time: what is
alive at a time, and where, follows from the time alone (each particle's random numbers come from its number), so a
pose or a scrub through it always looks the same.

The format is not documented; the meaning of these settings is read from their names and values and judged by eye
against the game:
- particles are born ParticlesPerSecond times a second while their emitter plays, and live between Min and
  MaxSpriteLifespan seconds;
- EmissionType 4 scatters them in an upright cylinder (EmissionRadius wide, EmissionHight tall), the others in a
  ball EmissionRadius wide; they leave along ParticleDir, spread by EmissionDirDegree, at Min to MaxSpriteVelocity;
- Gravity pulls against AccelForward, Friction slows them, and RandomSum is a drift picked again every
  RandomSumInterval seconds;
- each particle is MinRadius to MaxRadius wide times SpriteScale over its life (and its nodes' scale, as a Sprite
  or a PolyTube is), and as tall times SpriteHeight
  too (ScaleStyle 1: SpriteHeight alone; the picture is stretched to fit); without those, SpriteHeight times
  SpriteScale is its height and frames keep their shape; ColorFramePar their colour over their
  life ([A, R, G, B] 0..255; ColorFrame over the emitter's life when ColorType is 0);
- BlendMode 0 is a see-through blend and the others glow (add light);
- a .spr texture is a sheet of frames: SprWorkMode 0 plays them over a particle's life, 1 keeps one (a random one
  with SprStartRandom);
- a Sprite node is one picture facing the camera at its node's place, Radius wide (times its scale track), coloured
  by ColorFrame over its node's life;
- DirType 2 lays a picture flat, facing Direction (a Sprite) or PlaneDir (a ParticleSystem): the glows on the floor;
  DirType 1 keeps it upright round that axis, turned to the camera; the others face the camera;
- a ParticleRes node emits copies of a whole nested effect (SfxName) the way a ParticleSystem emits particles: each
  copy plays from its birth, where it was born, for its life;
- a PolyTube node is a streak: a ribbon TrailWidth wide through where its node was over the last SectionLifespan
  seconds (so one that stays still in its effect streaks only as the bone it sits on moves), facing the camera,
  never longer than TrailLength. Its picture runs along it as TextureClockRotate says (0: across the picture,
  1: down it from the top, 2 and 3 the other way round); ColorStyle 0 colours each piece by its node's life when it
  was laid, the others along the streak (0 at its tail, 1 at its head); PolyTubeWidthScale narrows it towards the
  tail and LenUvScale shows that much of the picture. Allignment (all faced to the camera here), MidIntrpSum, NodeLen
  and TexStyle are left out; its Sprite and ParticleSystem children ride on its head.

Positions are in the effect's space (NeoX, row-vector matrices, like core.npk.sfx_effects).
"""

from __future__ import annotations

import ntpath

import numpy as np

from core.caches import Bounded
from core.npk import sfx_effects
from core.npk.sfx_effects import (
    Curve,
    MeshPart,
    Node,
    _axis_rotation,
    _floats,
    _number,
    _vector,
    beside,
    held_life,
    ignored,
    load_effect,
    nested_effect,
    plays_on,
)

STEP = 1.0 / 30.0  # seconds per step of a particle's flight
MAX_ALIVE = 400  # particles of one emitter at once, at most
MAX_COPIES = 24  # copies of a nested effect one ParticleRes shows at once, at most


def _empty() -> dict:
    return {"position": np.zeros((0, 3)), "size": np.zeros((0, 2)), "angle": np.zeros(0),
            "color": np.zeros((0, 4)), "frame": np.zeros(0, int)}


def _facing(element, direction: str):
    """How a picture faces: None (the camera), ("flat", normal) or ("upright", axis), in the effect's space."""
    kind = element.get("DirType", "0")
    if kind not in ("1", "2"):
        return None
    axis = _vector(element, direction, (0.0, 1.0, 0.0))
    if not np.linalg.norm(axis):
        axis = np.array([0.0, 1.0, 0.0])
    return ("flat" if kind == "2" else "upright", axis / np.linalg.norm(axis))


def _random(seed: int, numbers: np.ndarray, slot: int) -> np.ndarray:
    """A random number in [0, 1) for each particle number, the same every time (splitmix64 of seed, number, slot)."""
    with np.errstate(over="ignore"):
        x = (
            np.uint64(seed & 0xFFFFFFFF) * np.uint64(0x9E3779B97F4A7C15)
            + np.asarray(numbers, np.int64).astype(np.uint64) * np.uint64(0xBF58476D1CE4E5B9)
            + np.uint64(slot) * np.uint64(0x94D049BB133111EB)
        )
        x ^= x >> np.uint64(30)
        x *= np.uint64(0xBF58476D1CE4E5B9)
        x ^= x >> np.uint64(27)
        x *= np.uint64(0x94D049BB133111EB)
        x ^= x >> np.uint64(31)
    return (x >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def _cycled(curve: Curve, phases) -> np.ndarray:
    """Phases past 1 (an endless node's later lives) looped, or held at 1 for a fade-in (Curve.at)."""
    phases = np.asarray(phases, float)
    return np.where(phases > 1.0, 1.0 if curve.holds else np.mod(phases, 1.0), phases)


def _curves_at(curve: Curve, phases: np.ndarray) -> np.ndarray:
    """A one-value curve read at many phases."""
    if not curve:
        return np.full(len(phases), float(curve.default[0]))
    phases = _cycled(curve, phases)
    values = np.array([float(v[0]) for v in curve.values])
    return np.interp(np.clip(phases, 0.0, 1.0), curve.times, values)


def _colors_at(curve: Curve, phases: np.ndarray) -> np.ndarray:
    """An [A, R, G, B] curve read at many phases, as RGBA 0..1."""
    if not curve:
        return np.ones((len(phases), 4))
    phases = _cycled(curve, phases)
    values = np.array([np.resize(v, 4) for v in curve.values], float)
    argb = np.stack([np.interp(np.clip(phases, 0.0, 1.0), curve.times, values[:, i]) for i in range(4)], 1)
    return np.clip(argb[:, [1, 2, 3, 0]] / 255.0, 0.0, 1.0)


def sprite_frames(text: str) -> tuple[str | None, list[tuple[float, float, float, float]]]:
    """
    A .spr sheet: (its picture's file name, each frame's (x0, y0, x1, y1) in pixels). The text is a version, the
    number of frames, a frame time, then one "picture x0 y0 x1 y1" line per frame.
    """
    lines = [line.split() for line in text.splitlines() if line.strip()]
    frames, picture = [], None
    for parts in lines[3:]:
        if len(parts) >= 5:
            picture = picture or parts[0]
            try:
                frames.append(tuple(float(v) for v in parts[1:5]))
            except ValueError:
                continue
    return picture, frames


class Emitter:
    """One ParticleSystem node: where and when it emits, and how its particles fly, grow, turn and fade."""

    def __init__(self, element, chain: list[Node], source: str, endless: bool, seed: int):
        self.name = element.get("Name", "") or "particles"
        self.source = source
        self.seed = seed
        self.chain = chain + [Node(element, endless)]
        self.texture = beside(source, element.get("Texture"))
        self.additive = element.get("BlendMode", "0") != "0"
        self.facing = _facing(element, "PlaneDir")
        self.rate = max(0.0, _number(element, "ParticlesPerSecond", 0.0))
        self.lives = (_number(element, "MinSpriteLifespan", 1.0), _number(element, "MaxSpriteLifespan", 1.0))
        self.shape = element.get("EmissionType", "0")
        self.height = _number(element, "EmissionHight", 0.0)
        self.direction = _vector(element, "ParticleDir", (0.0, 1.0, 0.0))
        self.forward = _vector(element, "AccelForward", (0.0, 1.0, 0.0))
        self.friction = max(0.0, _number(element, "Friction", 0.0))
        self.drift = _vector(element, "RandomSum")
        self.drift_every = max(0.05, _number(element, "RandomSumInterval", 1.0))
        self.turn = (_number(element, "OrigDegree"), _number(element, "OrigDegreeRandom"))
        self.random_turn = element.get("RandomOrigRotate") in ("1", "true")
        self.spin_random = _number(element, "RotDegreeSpeedRandom")
        self.own_color = element.get("ColorType", "1") != "0"
        self.frame_mode = element.get("SprWorkMode", "0")
        self.frame_rate = _number(element, "SprSpeedRate", 1.0)
        self.random_frame = element.get("SprStartRandom") in ("1", "true")
        found = {child.tag: child for child in element}

        def curve(name, default):
            return Curve(found.get(name), default)

        self.radius = curve("EmissionRadiusFrame", 0.0)
        self.spread = curve("EmissionDirDegreeFrame", 0.0)
        self.speeds = (curve("MinSpriteVelocityFrame", 0.0), curve("MaxSpriteVelocityFrame", 0.0))
        self.gravity = curve("GravityFrame", 0.0)
        self.spin = curve("RotDegreeSpeedFrame", 0.0)
        self.scale = curve("SpriteScaleFrame", 1.0)
        self.sprite_height = curve("SpriteHeightFrame", 1.0)
        self.ratio = curve("HWRatioFrame", 1.0)
        if element.get("MinRadius") is not None or element.get("MaxRadius") is not None:
            low = _number(element, "MinRadius", 1.0)
            self.radii = (low, _number(element, "MaxRadius", low))
        else:
            self.radii = None
        self.scale_style = element.get("ScaleStyle", "0")
        self.color = curve("ColorFramePar", (255, 255, 255, 255))
        self.emitter_color = curve("ColorFrame", (255, 255, 255, 255))
        self.frames: list[tuple[float, float, float, float]] = [(0.0, 0.0, 1.0, 1.0)]  # set by the caller (.spr)
        self.frame_size = None  # the sheet's picture size in pixels, when frames are in pixels
        self.aspects = None  # each frame's width / height (normalise_frames)
        starts = np.maximum.accumulate([node.start for node in self.chain])  # from the effect's start (MeshPart._ages)
        self.first = float(starts[-1])
        ends = [node.start + node.life for node in self.chain if not node.endless and node.life > 0]
        self.last = min(ends) if ends else None  # it stops emitting then (None: it plays on)
        self._launched: dict[int, object] = Bounded(4 * MAX_ALIVE + 1)  # particle number -> (start, velocity) in the effect, or False
        self._last_alive = None  # (time, _alive's answer): a launcher is asked once per copied piece each frame

    def _matrix(self, time: float) -> np.ndarray | None:
        """The emitter's matrix in the effect's space at a time (as sfx_effects.MeshPart.at), None when it is off."""
        placed = _chain_matrix(self.chain, time)
        return None if placed is None else placed[0]

    def _phase(self, time: float) -> float:
        node = self.chain[-1]
        return node.phase(max(0.0, time - self.first))

    def particles(self, time: float) -> dict:
        """
        The particles alive at a time: position (N, 3) in the effect's space, size (N, 2) width and height, angle
        (N,) in radians, color (N, 4) RGBA 0..1 and frame (N,) numbers into self.frames.
        """
        alive = self._alive(time)
        if alive is None:
            return _empty()
        numbers, lives, ages, position = alive
        phases = ages / np.maximum(lives, 1e-6)
        height = _curves_at(self.sprite_height, phases) * _curves_at(self.scale, phases)
        width = height / np.maximum(_curves_at(self.ratio, phases), 1e-6)
        if self.radii is not None:  # the game's star of 0.3 to 0.5, grown up to 4.2 times: not 17 tall
            radius = self.radii[0] + (self.radii[1] - self.radii[0]) * _random(self.seed, numbers, 3)
            scale = _curves_at(self.scale, phases)
            if self.scale_style == "1":  # each on its own: a flame narrowing as it grows taller
                width, height = radius * scale, radius * _curves_at(self.sprite_height, phases)
            else:  # together, SpriteHeight making it taller than wide
                width = radius * scale / np.maximum(_curves_at(self.ratio, phases), 1e-6)
                height = radius * scale * _curves_at(self.sprite_height, phases)
        turn = self.turn[0] + (self.turn[1] * (_random(self.seed, numbers, 7) - 0.5) if self.random_turn else 0.0)
        spin = _curves_at(self.spin, phases) + self.spin_random * (2 * _random(self.seed, numbers, 8) - 1)
        angle = np.radians(turn + spin * ages)
        if self.own_color:
            color = _colors_at(self.color, phases)
        else:
            color = np.repeat(_colors_at(self.emitter_color, np.array([self._phase(time)])), len(numbers), 0)
        count = len(self.frames)
        if self.frame_mode == "0" and count > 1:
            frame = np.floor(phases * count * max(self.frame_rate, 1e-6)).astype(int) % count
        elif self.random_frame:
            frame = np.minimum((_random(self.seed, numbers, 9) * count).astype(int), count - 1)
        else:
            frame = np.zeros(len(numbers), int)
        if self.aspects is not None and self.radii is None:  # sized by the file: the frame fills it
            width = width * self.aspects[np.clip(frame, 0, len(self.aspects) - 1)]
        matrix = self._matrix(time)
        if matrix is not None:  # its nodes' scale (a TrackScale of 0.05 above Phantom's Tear's flames), as a Sprite's
            width = width * float(np.linalg.norm(matrix[0, :3]))
            height = height * float(np.linalg.norm(matrix[1, :3]))
        return {"position": position, "size": np.stack([width, height], 1), "angle": angle, "color": color,
                "frame": frame}

    def _alive(self, time: float):
        """
        (numbers, lives, ages, positions in the effect's space) of the particles alive at a time, or None. The last
        answer is kept, as a ParticleRes asks once per copied piece. Don't modify the returned arrays.
        """
        last = self._last_alive
        if last is None or last[0] != time:
            last = self._last_alive = (time, self._find_alive(time))
        return last[1]

    def _find_alive(self, time: float):
        if self.rate <= 0 or time < self.first:
            return None
        longest = max(self.lives)
        low = max(0, int(np.ceil((time - longest - self.first) * self.rate)))
        high = int(np.floor((time - self.first) * self.rate))
        if self.last is not None:
            high = min(high, int(np.ceil((self.last - self.first) * self.rate)) - 1)
        if high < low:
            return None
        numbers = np.arange(max(low, high - MAX_ALIVE + 1), high + 1)
        births = self.first + numbers / self.rate
        lives = self.lives[0] + (self.lives[1] - self.lives[0]) * _random(self.seed, numbers, 1)
        ages = time - births
        alive = (ages >= 0) & (ages < lives)
        numbers, births, lives, ages = numbers[alive], births[alive], lives[alive], ages[alive]
        keep, start, velocity = [], [], []
        for number, birth in zip(numbers, births):
            launched = self._launched.get(int(number))
            if launched is None:
                matrix = self._matrix(float(birth))
                if matrix is None:
                    launched = False
                else:
                    place, heading = self._launch(int(number), self._phase(float(birth)))
                    launched = (np.append(place, 1.0) @ matrix, np.append(heading, 0.0) @ matrix)
                self._launched[int(number)] = launched
            keep.append(launched is not False)
            if launched is not False:
                start.append(launched[0])
                velocity.append(launched[1])
        keep = np.array(keep, bool)
        if not keep.any():
            return None
        numbers, lives, ages = numbers[keep], lives[keep], ages[keep]
        return numbers, lives, ages, self._fly(numbers, np.array(start)[:, :3], np.array(velocity)[:, :3], ages, lives)

    def _launch(self, number: int, phase: float) -> tuple[np.ndarray, np.ndarray]:
        """Where a particle starts (in its emitter's space) and its velocity."""
        one = np.array([number])
        r = [float(_random(self.seed, one, slot)[0]) for slot in range(10, 16)]
        radius = float(self.radius.at(phase)[0])
        if self.shape == "4":  # an upright cylinder
            angle, distance = 2 * np.pi * r[0], radius * np.sqrt(r[1])
            place = np.array([distance * np.cos(angle), self.height * r[2], distance * np.sin(angle)])
        else:  # a ball
            direction = np.array([2 * r[0] - 1, 2 * r[1] - 1, 2 * r[2] - 1])
            length = np.linalg.norm(direction)
            place = direction / length * radius * r[3] ** (1 / 3) if length > 1e-9 else np.zeros(3)
        axis = self.direction / (np.linalg.norm(self.direction) or 1.0)
        spread = np.radians(float(self.spread.at(phase)[0]))
        tilt, around = spread * np.sqrt(r[4]), 2 * np.pi * r[5]
        helper = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 0.0, 1.0])
        first = np.cross(axis, helper)
        first /= np.linalg.norm(first)
        second = np.cross(axis, first)
        heading = np.cos(tilt) * axis + np.sin(tilt) * (np.cos(around) * first + np.sin(around) * second)
        low, high = (float(curve.at(phase)[0]) for curve in self.speeds)
        speed = low + (high - low) * float(_random(self.seed, one, 16)[0])
        return place, heading * speed

    def _fly(self, numbers, start, velocity, ages, lives) -> np.ndarray:
        """Positions after each particle's age of flight, in steps of STEP seconds."""
        position, velocity = start.copy(), velocity.copy()
        down = -self.forward / (np.linalg.norm(self.forward) or 1.0)
        values = [float(v[0]) for v in self.gravity.values] or [float(self.gravity.default[0])]
        if not self.friction and not self.drift.any() and max(values) == min(values):
            # steady pull, nothing else: the steps below added up at once (the same sums), not one by one: with
            # particles seconds old that loop was most of a frame
            whole = np.floor(ages / STEP + 1e-9)
            rest = np.clip(ages - whole * STEP, 0.0, STEP)
            pulled = STEP * STEP * whole * (whole + 1) / 2 + (whole * STEP + rest) * rest
            return position + velocity * ages[:, None] + down * values[0] * pulled[:, None]
        steps = int(np.ceil(ages.max() / STEP)) if len(ages) else 0
        drifts = None  # each drift period's drift of each particle, picked once
        if self.drift.any() and steps:
            periods = int(steps * STEP / self.drift_every) + 1
            drifts = np.array([np.stack([(2 * _random(self.seed, numbers, 100 + 3 * period + axis) - 1)
                                         * self.drift[axis] for axis in range(3)], 1) for period in range(periods)])
        for step in range(steps):
            done = step * STEP
            dt = np.clip(ages - done, 0.0, STEP)[:, None]
            if not dt.any():
                break
            pull = _curves_at(self.gravity, done / np.maximum(lives, 1e-6))[:, None]
            velocity = velocity + down * pull * dt
            if self.friction:
                velocity = velocity * np.exp(-self.friction * dt)
            drift = drifts[int(done / self.drift_every)] if drifts is not None else 0.0
            position = position + (velocity + drift) * dt
        return position


def _chain_matrix(chain: list[Node], time: float):
    """(matrix in the effect's space, the last node's age) at a time, or None while a node of the chain is off."""
    matrix = np.eye(4)
    for node in chain:
        age = node.age(time)  # its start counts from the effect's start, as sfx_effects.MeshPart._ages
        if age is None:
            return None
        matrix = node.matrix(age) @ matrix
    return matrix, age


class SpriteNode:
    """A Sprite node: one picture facing the camera where its node is, as particles() gives it (one particle)."""

    def __init__(self, element, chain: list[Node], source: str, endless: bool):
        self.name = element.get("Name", "") or "sprite"
        self.source = source
        self.chain = chain + [Node(element, endless)]
        self.texture = beside(source, element.get("Texture"))
        self.additive = element.get("BlendMode", "0") != "0"
        self.facing = _facing(element, "Direction")
        self.radius = _number(element, "Radius", 1.0)
        self.color = Curve(element.find("ColorFrame"), (255, 255, 255, 255))
        self.frame_rate = _number(element, "SprSpeedRate", 1.0)
        self.frames: list[tuple[float, float, float, float]] = [(0.0, 0.0, 1.0, 1.0)]
        self.frame_size = None
        self.aspects = None

    def particles(self, time: float) -> dict:
        placed = _chain_matrix(self.chain, time)
        if placed is None:
            return _empty()
        matrix, age = placed
        phase = self.chain[-1].phase(age)
        width, height = (self.radius * float(np.linalg.norm(matrix[axis, :3])) for axis in (0, 1))
        count = len(self.frames)
        frame = int(phase * count * max(self.frame_rate, 1e-6)) % count if count > 1 else 0
        if self.aspects is not None:
            width *= float(self.aspects[min(frame, len(self.aspects) - 1)])
        return {"position": matrix[3:4, :3].copy(), "size": np.array([[width, height]]), "angle": np.zeros(1),
                "color": _colors_at(self.color, np.array([phase])), "frame": np.array([frame])}


class Trail:
    """
    A PolyTube node: where its head was over the last SectionLifespan seconds (head(), in the effect's space). The view
    lays the ribbon (effect_render), since a streak follows the bone it sits on, which only the view knows.
    """

    def __init__(self, element, chain: list[Node], source: str, endless: bool):
        self.name = element.get("Name", "") or "trail"
        self.source = source
        self.chain = chain + [Node(element, endless)]
        self.texture = beside(source, element.get("Texture"))
        self.additive = element.get("BlendMode", "0") != "0"
        self.width = _number(element, "TrailWidth", 1.0)
        self.life = max(STEP, _number(element, "SectionLifespan", 0.3))
        self.longest = _number(element, "TrailLength", 0.0)
        self.along_trail = element.get("ColorStyle", "0") != "0"
        self.turn = element.get("TextureClockRotate", "0")
        found = {child.tag: child for child in element}
        self.color = Curve(found.get("ColorFrame"), (255, 255, 255, 255))
        self.taper = Curve(found.get("PolyTubeWidthScale"), 1.0)
        self.grow = Curve(found.get("ScaleKeyFrame"), 1.0)
        self.uv_length = float(Curve(found.get("LenUvScale"), 1.0).at(0.0)[0]) or 1.0
        self.frames: list[tuple[float, float, float, float]] = [(0.0, 0.0, 1.0, 1.0)]
        self.frame_size = None
        self.aspects = None

    def head(self, time: float):
        """(position (3,) in the effect's space, width there, its node's life phase), or None while it is off."""
        placed = _chain_matrix(self.chain, time)
        if placed is None:
            return None
        matrix, age = placed
        phase = self.chain[-1].phase(age)
        size = float(np.linalg.norm(matrix[0, :3]) + np.linalg.norm(matrix[1, :3])) / 2
        return matrix[3, :3].copy(), self.width * size * float(self.grow.at(phase)[0]), phase

    def look(self, ages: np.ndarray, phases: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(width scale (N,), colour (N, 4) RGBA 0..1) of the pieces laid ages seconds ago, at those life phases."""
        along = np.clip(ages / self.life, 0.0, 1.0)
        color = _colors_at(self.color, 1.0 - along if self.along_trail else phases)
        return _curves_at(self.taper, along), color

    def picture(self, along: np.ndarray, side: float) -> np.ndarray:
        """(N, 2) picture places of points along the streak (0 head .. 1 tail) on one edge (side 0 or 1)."""
        along = along * self.uv_length
        edge = np.full_like(along, side)
        u, v = {"1": (edge, along), "2": (1.0 - along, edge), "3": (edge, 1.0 - along)}.get(self.turn, (along, edge))
        x0, y0, x1, y1 = self.frames[0]
        return np.stack([x0 + u * (x1 - x0), y0 + v * (y1 - y0)], 1)


def _copy_scale(launcher, scale: float, time: float) -> float:
    """How big a ParticleRes's copies are: its MaxScale times its nodes' scale (as a particle's, Emitter.particles)."""
    matrix = launcher._matrix(time)
    return scale * (abs(float(np.linalg.det(matrix[:3, :3]))) ** (1.0 / 3.0) if matrix is not None else 1.0)


class CopiedEmitter:
    """
    One emitter of an effect a ParticleRes node copies about: its particles in every copy alive, each copy playing
    from its own birth where the ParticleRes launched it (MaxScale times its nodes' scale, _copy_scale).
    """

    def __init__(self, launcher: Emitter, inner, scale: float = 1.0):
        self.launcher, self.inner, self.scale = launcher, inner, scale
        self.name = f"{launcher.name}/{inner.name}"
        self.source, self.texture = inner.source, inner.texture
        self.additive, self.facing = inner.additive, getattr(inner, "facing", None)

    # The frames belong to the copied emitter (load_frames and normalise_frames fill them through here).
    frames = property(lambda self: self.inner.frames, lambda self, value: setattr(self.inner, "frames", value))
    frame_size = property(lambda self: self.inner.frame_size,
                          lambda self, value: setattr(self.inner, "frame_size", value))
    aspects = property(lambda self: self.inner.aspects, lambda self, value: setattr(self.inner, "aspects", value))

    def particles(self, time: float) -> dict:
        alive = self.launcher._alive(time)
        if alive is None:
            return _empty()
        _numbers, _lives, ages, places = alive
        scale = _copy_scale(self.launcher, self.scale, time)
        parts = []
        for age, place in list(zip(ages, places))[-MAX_COPIES:]:
            one = self.inner.particles(float(age))
            if len(one["position"]):
                one = dict(one)
                one["position"] = one["position"] * scale + place
                one["size"] = one["size"] * scale
                parts.append(one)
        if not parts:
            return _empty()
        return {name: np.concatenate([part[name] for part in parts]) for name in parts[0]}


class CopiedMesh:
    """
    A mesh part (sfx_effects.MeshEmitter) of an effect a ParticleRes copies about, as CopiedEmitter: its triangles in
    every copy alive, each playing from its own birth, as big as _copy_scale and turned as the copy's particle is.
    """

    frames = ((0.0, 0.0, 1.0, 1.0),)
    facing = None

    def __init__(self, launcher: Emitter, inner, scale: float = 1.0):
        self.launcher, self.inner, self.scale = launcher, inner, scale
        self.name = f"{launcher.name}/{inner.name}"
        self.additive = inner.additive
        self.shading = getattr(inner, "shading", None)

    def triangles(self, time: float) -> np.ndarray:
        parts = [triangles for triangles, _values in self.pieces(time)]
        return np.concatenate(parts) if parts else np.zeros((0, 9), np.float32)

    def pieces(self, time: float) -> list:
        """[(triangles, shader values)] of every copy alive: each copy is at its own point of its life."""
        launcher = self.launcher
        alive = launcher._alive(time)
        if alive is None:
            return []
        numbers, lives, ages, places = alive
        phases = np.clip(ages / np.maximum(lives, 1e-6), 0.0, 1.0)
        turn = launcher.turn[0] + (launcher.turn[1] * (_random(launcher.seed, numbers, 7) - 0.5)
                                   if launcher.random_turn else 0.0)
        spin = _curves_at(launcher.spin, phases) + launcher.spin_random * (2 * _random(launcher.seed, numbers, 8) - 1)
        turns = np.broadcast_to(turn + spin * ages, ages.shape)
        scale = _copy_scale(launcher, self.scale, time)
        parts = []
        for age, place, degrees in list(zip(ages, places, turns))[-MAX_COPIES:]:
            for one, values in self.inner.pieces(float(age)):
                one = one.copy()
                points = np.hstack([one[:, :3] * scale, np.ones((len(one), 1))])
                one[:, :3] = (points @ _axis_rotation((0.0, 1.0, 0.0), float(degrees)))[:, :3] + place
                parts.append((one, values))
        return parts


def read_meshes(read, path: str, make, chain: list[Node] | None = None, depth: int = 0, endless=None) -> list:
    """
    The mesh parts of an effect and the effects it nests, walked as read_emitters walks its particles: make(MeshPart)
    gives each one's MeshEmitter (None: left out); those a ParticleRes copies about come as CopiedMesh.
    """
    root = load_effect(read, path, depth)
    if root is None:
        return []
    sfx_effects.use_reader(read)  # for the recorded paths (.trk) its nodes name
    if endless is None:
        endless = plays_on(root)
    found: list = []

    def walk(element, above):
        for child in element:
            if ignored(child):
                continue
            nested = nested_effect(path, child)
            if child.tag == "Model" and child.get("ModelName"):
                made = make(MeshPart(child, above, path, endless))
                if made is not None:
                    found.append(made)
            elif nested is not None:
                launcher = Emitter(child, above, path, endless, _launcher_seed(path, child))
                if launcher.rate <= 0:
                    held = held_life(read, nested, depth + 1)
                    under = above + [Node(child, endless, held)]
                    found.extend(read_meshes(read, nested, make, under, depth + 1, endless))
                    continue
                scale = _number(child, "MaxScale", 1.0) or 1.0
                # each copy plays its effect as that file says (the fan's ribbons: once, then gone)
                found.extend(CopiedMesh(launcher, inner, scale)
                             for inner in read_meshes(read, nested, make, [], depth + 1))
            elif child.tag == "Dummy":
                walk(child, above + [Node(child, endless)])

    walk(root, list(chain or []))
    return found


def effect_endless(read, path: str) -> bool:
    """Whether an effect plays on until it is stopped (its root's EndLessPlay)."""
    data = read(path.replace("/", "\\")) or b""
    head = data[: data.find(b">") + 1] if b">" in data else b""
    return b'EndLessPlay="1"' in head or b'EndLessPlay="true"' in head


def read_emitters(read, path: str, chain: list[Node] | None = None, depth: int = 0, endless=None) -> list[Emitter]:
    """
    The particle emitters of an effect file and the effects it nests, as sfx_effects.read_effect reads its meshes.
    read(path) -> bytes or None.
    """
    root = load_effect(read, path, depth)
    if root is None:
        return []
    if endless is None:
        endless = plays_on(root)
    sfx_effects.use_reader(read)  # for the recorded paths (.trk) its nodes name
    emitters: list[Emitter] = []

    def walk(element, above):
        for child in element:
            if ignored(child):
                continue
            nested = nested_effect(path, child)
            if child.tag == "ParticleSystem":
                seed = (hash_text(path) * 31 + len(emitters)) & 0xFFFFFFFF
                emitters.append(Emitter(child, above, path, endless, seed))
            elif child.tag == "Sprite" and child.get("Texture"):
                emitters.append(SpriteNode(child, above, path, endless))
            elif child.tag == "PolyTube":
                if child.get("Texture"):
                    emitters.append(Trail(child, above, path, endless))
                walk(child, above + [Node(child, endless)])  # its sparks ride on its head
            elif nested is not None:
                launcher = Emitter(child, above, path, endless, _launcher_seed(path, child))
                if launcher.rate <= 0:  # no emission: the nested effect plays once, at the node
                    held = held_life(read, nested, depth + 1)
                    under = above + [Node(child, endless, held)]
                    emitters.extend(read_emitters(read, nested, under, depth + 1, endless))
                    continue
                scale = _number(child, "MaxScale", 1.0) or 1.0
                emitters.extend(CopiedEmitter(launcher, inner, scale)
                                for inner in read_emitters(read, nested, [], depth + 1, endless)
                                if not isinstance(inner, Trail))  # copies of a streak: left out
            elif child.tag == "Dummy":
                walk(child, above + [Node(child, endless)])

    walk(root, list(chain or []))
    return emitters


def _launcher_seed(path: str, element) -> int:
    """A ParticleRes's own random numbers: the same for its particles and its meshes (read_emitters, read_meshes)."""
    return hash_text(f"{path}|{element.get('Name', '')}|{element.get('SfxName', '')}|{element.get('PosOffset', '')}")


def hash_text(text: str) -> int:
    """A stable number for a text (Python's hash() changes between runs)."""
    value = 2166136261
    for byte in text.lower().encode("utf8"):
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value


def load_frames(read, emitter: Emitter) -> str | None:
    """
    Fill an emitter's frames from its .spr sheet; returns the picture's path (the texture itself for a plain
    picture), or None when there is none.
    """
    texture = emitter.texture
    if not texture:
        return None
    if not texture.lower().endswith(".spr"):
        return texture
    data = read(texture)
    if not data:
        return None
    picture, frames = sprite_frames(data.decode("utf8", "replace"))
    if not picture or not frames:
        return None
    emitter.frames = frames
    emitter.frame_size = "pixels"
    return ntpath.join(ntpath.dirname(texture), picture)


def normalise_frames(emitter: Emitter, width: int, height: int):
    """
    Frames in pixels -> 0..1 (once the sheet's picture size is known), and each frame's shape (width / height):
    particles keep it, so a sheet of tall flames gives tall flames.
    """
    if emitter.frame_size == "pixels" and width and height:
        emitter.frames = [(x0 / width, y0 / height, x1 / width, y1 / height) for x0, y0, x1, y1 in emitter.frames]
        emitter.frame_size = None
    if width and height:
        emitter.aspects = np.array([max(x1 - x0, 1e-6) * width / max(y1 - y0, 1e-6) / height
                                    for x0, y0, x1, y1 in emitter.frames])


__all__ = ["Emitter", "SpriteNode", "Trail", "CopiedEmitter", "CopiedMesh", "read_emitters", "read_meshes", "load_frames", "normalise_frames", "sprite_frames", "_floats"]
