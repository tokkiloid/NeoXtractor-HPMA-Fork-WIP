"""
The particles of NeoX effects (.sfx ParticleSystem nodes and the like). What is alive at a time, and where, follows
from the time alone (a particle's random numbers come from its number), so a pose always looks the same.

The format is not documented: meanings are read from the settings' names and values and judged by eye, except where a
particle is born and flies (EmissionType), read from the game's engine (Emitter._launch).
- ParticlesPerSecond are born while the emitter plays; each lives Min to MaxSpriteLifespan seconds.
- Gravity pulls against AccelForward, Friction slows, RandomSum is a drift picked again every RandomSumInterval.
- Width: Min to MaxRadius x SpriteScale over its life (and its nodes' scale). Height: that x SpriteHeight; with
  ScaleStyle 1, SpriteHeight alone; without a radius, SpriteHeight x SpriteScale, frames keeping their shape.
- ColorFramePar: its colour over its life ([A, R, G, B]); ColorFrame over the emitter's life when ColorType is 0.
- BlendMode 0 is see-through; the others add light.
- .spr: a sheet of frames; SprWorkMode 0 plays them over a life, 1 keeps one (random with SprStartRandom).
- DirType 2 lies flat, facing Direction (a Sprite) or PlaneDir; 1 stays upright round that axis; others face the
  camera.
- Sprite: one picture at its node, Radius wide, coloured by ColorFrame over the node's life.
- ParticleRes: emits copies of a whole effect (SfxName), each playing from its own birth.
- PolyTube: a streak TrailWidth wide through where its node was over the last SectionLifespan seconds, at most
  TrailLength long. TextureClockRotate: how the picture lies (0 across, 1 down from the top, 2 and 3 the other way).
  ColorStyle 0 colours each piece by when it was laid, the others along the streak (0 at the tail). Left out:
  Allignment, MidIntrpSum, NodeLen, TexStyle.
- PolyTubeEx: the newer streak, its colours counted from the head. Left out: Centrifuge, SpeedFalloff, WindStrength,
  LenUvScale (unknown unit).
- ParticlePolyTube: particles as short streaks (Ribbons) over the last Steps x StepFrameCount seconds. Told by the
  files: WidthScale runs over the particle's life, ColorType 2 from the head, the picture lies the other way than a
  PolyTube's.

Positions are in the effect's space (NeoX, row-vector matrices, as sfx_effects).
"""

from __future__ import annotations

import math

import numpy as np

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
LOOKS = (1, 3, 7, 8, 9)  # slots of the random numbers a particle's life and look take (_random)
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


def _random(seed: int, numbers: np.ndarray, slot) -> np.ndarray:
    """
    A random number in [0, 1) for each particle number, the same every time (splitmix64 of seed, number, slot); a
    list of slots gives a column for each.
    """
    x = np.asarray(numbers, np.int64).astype(np.uint64) * np.uint64(0xBF58476D1CE4E5B9)
    if not isinstance(slot, int):
        x = x[:, None] + np.asarray(slot, np.uint64) * np.uint64(0x94D049BB133111EB)
        slot = 0
    x += np.uint64(((seed & 0xFFFFFFFF) * 0x9E3779B97F4A7C15 + slot * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF)
    x ^= x >> np.uint64(30)
    x *= np.uint64(0xBF58476D1CE4E5B9)
    x ^= x >> np.uint64(27)
    x *= np.uint64(0x94D049BB133111EB)
    x ^= x >> np.uint64(31)
    return (x >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def _cycled(curve: Curve, phases) -> np.ndarray:
    """Phases past 1 (an endless node's later lives) looped, or held at 1 for a fade-in (Curve.at)."""
    phases = np.asarray(phases, float)
    if not phases.size or phases.max() <= 1.0:
        return phases
    return np.where(phases > 1.0, 1.0 if curve.holds else np.mod(phases, 1.0), phases)


def _curves_at(curve: Curve, phases: np.ndarray) -> np.ndarray:
    """A one-value curve read at many phases."""
    if not curve:
        return np.full(len(phases), float(curve.default[0]))
    if curve.level:
        return np.full(len(phases), curve.singles[0])
    return np.interp(np.maximum(_cycled(curve, phases), 0.0), curve.times, curve.singles)


def _colors_at(curve: Curve, phases: np.ndarray) -> np.ndarray:
    """An [A, R, G, B] curve read at many phases, as RGBA 0..1."""
    if not curve:
        return np.ones((len(phases), 4))
    if curve.plain:
        argb = np.repeat(curve.colors[:1], len(phases), 0)
    else:
        phases = np.maximum(_cycled(curve, phases), 0.0)
        argb = np.stack([np.interp(phases, curve.times, curve.colors[:, i]) for i in range(4)], 1)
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
        self.thick = _number(element, "RefThickerLen", 0.0)
        self.inside = element.get("Inside", "1") not in ("0", "false")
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
        self.axis, self.side, self.across = _emission_axes(element, curve("EmissionDirDegreeFrame", 0.0))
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
        self._flights = _Flights(self)
        self._picks = (None, None)  # _alive's particle numbers and their random numbers (LOOKS)
        self._last_alive = None  # (time, _alive's answer): a launcher is asked once per copied piece each frame
        self._last_matrix = None  # (time, _matrix's answer), for the same reason

    def _matrix(self, time: float) -> np.ndarray | None:
        """The emitter's matrix in the effect's space at a time (as sfx_effects.MeshPart.at), None when it is off."""
        last = self._last_matrix
        if last is None or last[0] != time:
            placed = _chain_matrix(self.chain, time)
            last = self._last_matrix = (time, None if placed is None else placed[0])
        return last[1]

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
            radius = self.radii[0] + (self.radii[1] - self.radii[0]) * self._picked(numbers, 3)
            scale = _curves_at(self.scale, phases)
            if self.scale_style == "1":  # each on its own: a flame narrowing as it grows taller
                width, height = radius * scale, radius * _curves_at(self.sprite_height, phases)
            else:  # together, SpriteHeight making it taller than wide
                width = radius * scale / np.maximum(_curves_at(self.ratio, phases), 1e-6)
                height = radius * scale * _curves_at(self.sprite_height, phases)
        turn = self.turn[0] + (self.turn[1] * (self._picked(numbers, 7) - 0.5) if self.random_turn else 0.0)
        spin = _curves_at(self.spin, phases) + self.spin_random * (2 * self._picked(numbers, 8) - 1)
        angle = np.radians(turn + spin * ages)
        if self.own_color:
            color = _colors_at(self.color, phases)
        else:
            color = np.repeat(_colors_at(self.emitter_color, np.array([self._phase(time)])), len(numbers), 0)
        count = len(self.frames)
        if self.frame_mode == "0" and count > 1:
            frame = np.floor(phases * count * max(self.frame_rate, 1e-6)).astype(int) % count
        elif self.random_frame:
            frame = np.minimum((self._picked(numbers, 9) * count).astype(int), count - 1)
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

    def _picked(self, numbers, slot: int) -> np.ndarray:
        """_random for _alive's own numbers, picked together with their lives."""
        known, picks = self._picks
        return picks[:, LOOKS.index(slot)] if known is numbers else _random(self.seed, numbers, slot)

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
        low = max(0, math.ceil((time - longest - self.first) * self.rate))
        high = math.floor((time - self.first) * self.rate)
        if self.last is not None:
            high = min(high, math.ceil((self.last - self.first) * self.rate) - 1)
        if high < low:
            return None
        numbers = np.arange(max(low, high - MAX_ALIVE + 1), high + 1)
        births = self.first + numbers / self.rate
        picks = _random(self.seed, numbers, LOOKS)
        lives = self.lives[0] + (self.lives[1] - self.lives[0]) * picks[:, 0]
        ages = time - births
        alive = (ages >= 0) & (ages < lives)
        numbers, births, lives, ages, picks = (values[alive] for values in (numbers, births, lives, ages, picks))
        keep = self._flights.launch(numbers, births, lives)
        if not keep.any():
            return None
        numbers, lives, ages = numbers[keep], lives[keep], ages[keep]
        self._picks = (numbers, picks[keep])
        return numbers, lives, ages, self._flights.places(numbers, ages, lives)

    def _flown(self, numbers, ages, lives) -> np.ndarray:
        """Where particles alive at the last asked time (_alive) are at other ages, in the effect's space."""
        return self._flights.places(numbers, ages, lives)

    def _launch(self, number: int, phase: float) -> tuple[np.ndarray, np.ndarray]:
        """
        Where a particle starts (in its emitter's space) and its velocity, by EmissionType, as the game's engine does
        it. A is the axis (PlaneDir), U and W the directions across it; R the radius now, H EmissionHight, T
        RefThickerLen; distances run T to R (Inside, the default) or R to R + T:
        0 a ball, outwards; 1 (and 7, the bones' own, not read) from the middle, every way; 2 a disc across A, flying
        along A;
        3 a cone H long, R wide at its end; 4 a cylinder H long up A, flying along A; 5 the same, flying out from A;
        6 a fan in the plane of A and U, up to atan(R / H) either side; 8 a box (R, H, T each way) falling down its y;
        9 (used by no effect) a point; 10 half a ball on A's side.
        """
        r = _random(self.seed, np.array([number]), range(10, 17))[0].tolist()
        low, high = (float(curve.at(phase)[0]) for curve in self.speeds)
        speed = low + (high - low) * r[6]
        radius = float(self.radius.at(phase)[0])
        axis, side, across = self.axis, self.side, self.across
        shape = self.shape

        def unit(vector):
            length = float(np.linalg.norm(vector))
            return vector / length if length > 0 else vector

        def distance(u):  # the engine's helper: T to R inside, R to R + T as a shell
            return self.thick + (radius - self.thick) * u if self.inside else radius + self.thick * u

        def random_way():  # a point of the [-1, 1] cube, made unit (as the engine does)
            return unit(np.array([2 * r[0] - 1, 2 * r[1] - 1, 2 * r[2] - 1]))

        if shape in ("1", "7", "9"):
            return np.zeros(3), random_way() * speed
        if shape == "0":
            way = random_way()
            return way * distance(r[3]), way * speed
        if shape in ("2", "4", "5"):
            way = unit(np.cross(axis, random_way()))
            place = way * distance(r[3])
            if shape != "2":
                place = place + axis * self.height * r[4]
            return place, (way if shape == "5" else axis) * speed
        if shape == "3":
            way = unit((2 * r[1] - 1) * side + (2 * r[0] - 1) * across)
            if self.inside:
                part = r[3]
                point = way * radius * part * r[4] + axis * self.height * part
            else:
                point = way * radius + axis * self.height
            if np.abs(point).sum() < 1e-4:
                return point, point
            return np.zeros(3), unit(point) * speed
        if shape == "6":
            limit = float(np.arctan2(radius, self.height))
            angle = -limit + 2 * limit * r[0]
            way = np.cos(angle) * axis + np.sin(angle) * side
            reach = self.height if self.inside else self.height + self.thick * r[1]
            return way * reach, way * speed
        if shape == "8":
            place = np.array([(2 * r[0] - 1) * radius, (2 * r[1] - 1) * self.height, (2 * r[2] - 1) * self.thick])
            return place, np.array([0.0, -speed, 0.0])
        if shape == "10":
            angle = 2 * np.pi * r[0]
            turned = _turned(side, axis, angle)
            way = unit(r[1] * axis + r[2] * turned)
            return way * distance(r[3]), way * speed
        way = random_way()  # a type the engine does not have: a ball
        return way * distance(r[3]), way * speed

    def _steady(self) -> bool:
        """Whether its particles fly under a steady pull and nothing else."""
        values = [float(v[0]) for v in self.gravity.values] or [0.0]
        return not self.friction and not self.drift.any() and max(values) == min(values)

    def _fly(self, numbers, start, velocity, ages, lives) -> np.ndarray:
        """Positions after each particle's age of flight, in steps of STEP seconds."""
        position, velocity = start.copy(), velocity.copy()
        down = -self.forward / (np.linalg.norm(self.forward) or 1.0)
        values = [float(v[0]) for v in self.gravity.values] or [float(self.gravity.default[0])]
        if Emitter._steady(self):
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


class _Flights:
    """
    The flights of an emitter's particles, worked out once each. A particle has the row (number % rows); more rows than
    can be alive at once, so those of one moment never meet.
    """

    def __init__(self, emitter: Emitter):
        self.emitter = emitter
        self.rows = 0
        self.owner = None  # each row's particle number (-1: none); the arrays are made when first needed
        self.steps = 0  # of a flight in the arrays below, 0 when it is steady (_fly adds it up at once)

    def _make(self):
        emitter = self.emitter
        alive = min(MAX_ALIVE, int(max(emitter.lives) * emitter.rate) + 2)
        every = np.inf if emitter.last is None else max(1.0, (emitter.last - emitter.first) * emitter.rate + 2)
        # More than are alive, as copies of an effect each ask for their own moment
        rows = self.rows = int(max(alive, min(every, 4 * alive, 200)))
        self.owner = np.full(rows, -1, np.int64)
        self.shown = np.zeros(rows, bool)
        self.start, self.velocity = np.zeros((rows, 3)), np.zeros((rows, 3))
        if not emitter._steady():
            self.steps = max(1, int(np.ceil(max(emitter.lives) / STEP)))
            self.at = np.zeros((rows, self.steps + 1, 3))  # where it is as each step begins, and how fast
            self.speed = np.zeros((rows, self.steps + 1, 3))
            periods = (np.arange(self.steps) * STEP / emitter.drift_every).astype(int)
            self.period = periods if emitter.drift.any() else None
            self.drift = np.zeros((rows, int(periods[-1]) + 1, 3)) if emitter.drift.any() else None

    def launch(self, numbers, births, lives) -> np.ndarray:
        """Make sure of these particles' flights; which of them there are (False: the emitter was off then)."""
        if self.owner is None:
            self._make()
        emitter, rows = self.emitter, numbers % self.rows
        new = np.flatnonzero(self.owner[rows] != numbers)
        for i in new:
            row, birth = rows[i], float(births[i])
            matrix = emitter._matrix(birth)
            self.shown[row] = matrix is not None
            if matrix is not None:
                place, heading = emitter._launch(int(numbers[i]), emitter._phase(birth))
                self.start[row] = (np.append(place, 1.0) @ matrix)[:3]
                self.velocity[row] = (np.append(heading, 0.0) @ matrix)[:3]
        if self.steps and len(new):
            self._follow(numbers[new], rows[new], lives[new])
        self.owner[rows] = numbers
        return self.shown[rows]

    def _follow(self, numbers, rows, lives):
        """Fly particles through every whole step of the longest life."""
        emitter = self.emitter
        if self.drift is not None:
            picked = _random(emitter.seed, numbers, range(100, 100 + 3 * self.drift.shape[1]))
            self.drift[rows] = (2 * picked.reshape(len(rows), -1, 3) - 1) * emitter.drift
        position, velocity = self.start[rows], self.velocity[rows]
        whole = np.full(len(rows), STEP)
        for step in range(self.steps + 1):
            self.at[rows, step], self.speed[rows, step] = position, velocity
            if step < self.steps:
                position, velocity = self._step(rows, np.full(len(rows), step), lives, position, velocity, whole)

    def _step(self, rows, step, lives, position, velocity, seconds):
        """(position, velocity) after some seconds (at most STEP) of each particle's step of that number."""
        emitter, seconds = self.emitter, seconds[:, None]
        down = -emitter.forward / (np.linalg.norm(emitter.forward) or 1.0)
        pull = _curves_at(emitter.gravity, step * STEP / np.maximum(lives, 1e-6))[:, None]
        velocity = velocity + down * pull * seconds
        if emitter.friction:
            velocity = velocity * np.exp(-emitter.friction * seconds)
        drift = self.drift[rows, self.period[step]] if self.drift is not None else 0.0
        return position + (velocity + drift) * seconds, velocity

    def places(self, numbers, ages, lives) -> np.ndarray:
        rows = np.asarray(numbers) % self.rows
        if not self.steps:
            return self.emitter._fly(numbers, self.start[rows], self.velocity[rows], ages, lives)
        step = np.clip((ages / STEP).astype(int), 0, self.steps - 1)
        rest = np.clip(ages - step * STEP, 0.0, STEP)
        return self._step(rows, step, lives, self.at[rows, step], self.speed[rows, step], rest)[0]


def _turned(vector: np.ndarray, axis: np.ndarray, angle: float) -> np.ndarray:
    """A vector turned round a unit axis by an angle in radians (right-handed)."""
    c, s = np.cos(angle), np.sin(angle)
    return vector * c + np.cross(axis, vector) * s + axis * float(np.dot(axis, vector)) * (1 - c)


def _emission_axes(element, turn_curve) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    An emitter's axis and the two directions across it, as the engine sets them up: PlaneDir made unit (straight up
    when zero); U is axis x X when that is straight up or down, else axis x Y (not made unit), turned by
    EmissionDirDegree at the middle of its curve; W is axis x U.
    """
    axis = _vector(element, "PlaneDir", (0.0, 1.0, 0.0))
    length = float(np.linalg.norm(axis))
    axis = axis / length if length > 1e-9 else np.array([0.0, 1.0, 0.0])
    side = np.cross(axis, (1.0, 0.0, 0.0) if axis[1] in (1.0, -1.0) else (0.0, 1.0, 0.0))
    side = _turned(side, axis, float(turn_curve.at(0.5)[0]) * np.pi / 180.0)
    return axis, side, np.cross(axis, side)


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
        return _picture_places(along * self.uv_length, side, self.turn, self.frames[0])


class TrailEx(Trail):
    """A PolyTubeEx node: a Trail with its own names for the width, its colours along it from the head."""

    def __init__(self, element, chain: list[Node], source: str, endless: bool):
        super().__init__(element, chain, source, endless)
        self.width = _number(element, "Width", 1.0)

    def look(self, ages: np.ndarray, phases: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        along = np.clip(ages / self.life, 0.0, 1.0)
        return np.ones(len(along)), _colors_at(self.color, along if self.along_trail else phases)


class Ribbons(Emitter):
    """
    A ParticlePolyTube node: particles drawn as short streaks (the module's notes). strips(time) gives them, each
    (points from head to tail in the effect's space, widths, picture places of both edges, colours).
    """

    def __init__(self, element, chain: list[Node], source: str, endless: bool, seed: int):
        super().__init__(element, chain, source, endless, seed)
        found = {child.tag: child for child in element}
        self.color = Curve(found.get("ColorFrame"), (255, 255, 255, 255))
        self.scale = Curve(found.get("WidthScaleFrame"), 1.0)
        self.along = element.get("ColorType") == "2"
        self.steps = int(min(max(_number(element, "Steps", 5.0), 1.0), 32.0))
        self.step = max(_number(element, "StepFrameCount", 0.02), 1e-3)
        self.turn_picture = element.get("TextClockRotate", "0")

    def strips(self, time: float) -> list:
        alive = self._alive(time)
        if alive is None:
            return []
        numbers, lives, ages, _positions = alive
        looks = self.particles(time)
        count = self.steps + 1
        back = np.maximum(ages[:, None] - np.arange(count) * self.step, 0.0)  # (N, points): their ages there
        points = self._flown(np.repeat(numbers, count), back.reshape(-1), np.repeat(lives, count)).reshape(-1, count, 3)
        along = np.linspace(0.0, 1.0, count)
        tail = np.repeat(_colors_at(self.color, along)[None], len(numbers), 0) if self.along else None
        strips = []
        for i in range(len(numbers)):
            colors = tail[i] if self.along else np.repeat(looks["color"][i][None], count, 0)
            frame = self.frames[int(np.clip(looks["frame"][i], 0, len(self.frames) - 1))]
            strips.append((points[i], np.full(count, looks["size"][i, 0]), self._places(along, frame), colors))
        return strips

    def _places(self, along, frame) -> tuple[np.ndarray, np.ndarray]:
        turn = {"0": "2", "1": "3", "2": "0", "3": "1"}.get(self.turn_picture, "2")  # the other way round
        return tuple(_picture_places(along, side, turn, frame) for side in (0.0, 1.0))


def _picture_places(along: np.ndarray, side: float, turn: str, frame) -> np.ndarray:
    """(N, 2) picture places of points along a streak (0 head .. 1 tail) on one edge (side 0 or 1)."""
    edge = np.full_like(along, side)
    u, v = {"1": (edge, along), "2": (1.0 - along, edge), "3": (edge, 1.0 - along)}.get(turn, (along, edge))
    x0, y0, x1, y1 = frame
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


class CopiedStreaks:
    """
    A streak (Trail) or the streaks (Ribbons) of an effect a ParticleRes copies about, one set per copy alive. A
    Trail's lies through where its copy and its head in it were: a copy flying off draws a line behind it.
    """

    facing = None
    STEP = 1.0 / 40.0  # seconds between a Trail's points

    def __init__(self, launcher: Emitter, inner, scale: float = 1.0):
        self.launcher, self.inner, self.scale = launcher, inner, scale
        self.name = f"{launcher.name}/{inner.name}"
        self.source, self.texture, self.additive = inner.source, inner.texture, inner.additive

    frames = CopiedEmitter.frames
    frame_size = CopiedEmitter.frame_size
    aspects = CopiedEmitter.aspects

    def strips(self, time: float) -> list:
        alive = self.launcher._alive(time)
        if alive is None:
            return []
        numbers, lives, ages, places = (values[-MAX_COPIES:] for values in alive)
        scale = _copy_scale(self.launcher, self.scale, time)
        strips = []
        for number, life, age, place in zip(numbers, lives, ages, places):
            if hasattr(self.inner, "strips"):
                strips += [(points * scale + place, widths * scale, uvs, colors)
                           for points, widths, uvs, colors in self.inner.strips(float(age))]
            else:
                strips += self._trail(int(number), float(life), float(age), scale)
        return strips

    def _trail(self, number: int, life: float, age: float, scale: float) -> list:
        trail = self.inner
        back = np.arange(0.0, min(trail.life, age) + self.STEP, self.STEP).clip(max=min(trail.life, age))
        heads = [trail.head(age - float(past)) for past in back]
        shown = [i for i, head in enumerate(heads) if head is not None]
        if len(shown) < 2:
            return []
        back, heads = back[shown], [heads[i] for i in shown]
        carried = self.launcher._flown(np.full(len(back), number), age - back, np.full(len(back), life))
        points = np.array([head[0] for head in heads]) * scale + carried
        taper, colors = trail.look(back, np.array([head[2] for head in heads]))
        widths = np.array([head[1] for head in heads]) * scale * taper
        along = back / trail.life
        return [(points, widths, (trail.picture(along, 0.0), trail.picture(along, 1.0)), colors)]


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
        self.solid = getattr(inner, "solid", False)
        self.shading = getattr(inner, "shading", None)
        self.one_sided = getattr(inner, "one_sided", False)

    def triangles(self, time: float) -> np.ndarray:
        parts = [triangles for triangles, _values in self.pieces(time)]
        return np.concatenate(parts) if parts else np.zeros((0, 9), np.float32)

    def origin(self, _time: float) -> np.ndarray:
        """The effect's own origin (MeshEmitter.origin): the copies are not told apart."""
        return np.array([0.0, 0.0, 0.0, 1.0])

    def pieces(self, time: float) -> list:
        """[(triangles, shader values)] of every copy alive: each copy is at its own point of its life."""
        return [piece[:2] for piece in self._copies(time, self.inner.pieces)]

    def faced_pieces(self, time: float) -> list:
        """pieces with each one's normals, turned as its copy is (MeshEmitter.faced_pieces)."""
        return self._copies(time, self.inner.faced_pieces)

    def _copies(self, time: float, pieces) -> list:
        launcher = self.launcher
        alive = launcher._alive(time)
        if alive is None:
            return []
        numbers, lives, ages, places = alive
        phases = np.clip(ages / np.maximum(lives, 1e-6), 0.0, 1.0)
        turn = launcher.turn[0] + (launcher.turn[1] * (launcher._picked(numbers, 7) - 0.5)
                                   if launcher.random_turn else 0.0)
        spin = _curves_at(launcher.spin, phases) + launcher.spin_random * (2 * launcher._picked(numbers, 8) - 1)
        turns = np.broadcast_to(turn + spin * ages, ages.shape)
        scale = _copy_scale(launcher, self.scale, time)
        parts = []
        for age, place, degrees in list(zip(ages, places, turns))[-MAX_COPIES:]:
            turned = _axis_rotation((0.0, 1.0, 0.0), float(degrees))[:3, :3] if degrees else None
            for one, values, *normals in pieces(float(age)):
                one = one.copy()
                sized = one[:, :3] * scale
                one[:, :3] = (sized if turned is None else sized @ turned) + place
                parts.append((one, values, *(n if n is None or turned is None else n @ turned for n in normals)))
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


def copied_model(read, path: str, gim: str) -> bool:
    """Whether an effect launches copies of a model (Final Edict's letters): several at once, so not one prop."""
    found = read_meshes(read, path, lambda part: part if part.gim.lower() == gim.lower() else None)
    return any(isinstance(part, CopiedMesh) for part in found)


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
            elif child.tag == "ParticlePolyTube" and child.get("Texture"):
                seed = (hash_text(path) * 31 + len(emitters)) & 0xFFFFFFFF
                emitters.append(Ribbons(child, above, path, endless, seed))
            elif child.tag in ("PolyTube", "PolyTubeEx"):
                if child.get("Texture"):
                    emitters.append((Trail if child.tag == "PolyTube" else TrailEx)(child, above, path, endless))
                walk(child, above + [Node(child, endless)])  # its sparks ride on its head
            elif nested is not None:
                launcher = Emitter(child, above, path, endless, _launcher_seed(path, child))
                if launcher.rate <= 0:  # no emission: the nested effect plays once, at the node
                    held = held_life(read, nested, depth + 1)
                    under = above + [Node(child, endless, held)]
                    emitters.extend(read_emitters(read, nested, under, depth + 1, endless))
                    continue
                scale = _number(child, "MaxScale", 1.0) or 1.0
                streaks = (Trail, Ribbons, CopiedStreaks)
                emitters.extend((CopiedStreaks if isinstance(inner, streaks) else CopiedEmitter)(launcher, inner, scale)
                                for inner in read_emitters(read, nested, [], depth + 1, endless))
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


def sheet_picture(read, path: str, sheet: str | None) -> str | None:
    """
    Where the picture of a .spr sheet is: next to it or a full path, else next to the sheet under the sheet's name. None
    when there is none.
    """
    if not sheet:
        return None
    named = beside(path, sheet)
    stems = (named.rsplit(".", 1)[0], path.rsplit(".", 1)[0])
    places = [named] + [stem + end for stem in stems for end in (".dds", ".png", ".tga")]
    return next((place for place in places if read(place)), None)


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
    picture = sheet_picture(read, texture, picture)
    if not picture or not frames:
        return None
    emitter.frames = frames
    emitter.frame_size = "pixels"
    return picture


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


__all__ = ["Emitter", "SpriteNode", "Trail", "TrailEx", "Ribbons", "CopiedStreaks", "CopiedEmitter", "CopiedMesh",
           "read_emitters", "read_meshes", "load_frames", "normalise_frames", "sprite_frames", "_floats"]
