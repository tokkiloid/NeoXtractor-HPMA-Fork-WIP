"""
Drawing effect particles (core.npk.sfx_particles) in the Scene Viewer: each particle is a picture facing the camera,
tinted by its colour, after the meshes, tested against their depth but not hiding what is behind it. See-through
particles are drawn far to near; glowing ones add their light, in any order. An effect's mesh parts (rings, rays:
core.npk.sfx_effects.MeshEmitter) are drawn the same way, their pictures repeating (MESH_KEY textures); those with
one of the game's effect shaders (core.npk.effect_shading) by MESH_PIXEL_SHADER, our own short version of them,
with up to five pictures and that shader's values (a MeshLook key).
"""

from __future__ import annotations

import numpy as np
from PySide6 import QtGui

VERTEX_BYTES = 36  # position (3 floats), picture place (2), colour (4)

VERTEX_SHADER = """
cbuffer Camera : register(b0) { row_major float4x4 view_proj; float4 light_dir; };
struct VSIn { float3 pos : TEXCOORD0; float2 uv : TEXCOORD1; float4 color : TEXCOORD2; };
struct VSOut { float4 position : SV_Position; float2 uv : TEXCOORD0; float4 color : TEXCOORD1; };
VSOut main(VSIn i)
{
    VSOut o;
    o.position = mul(float4(i.pos, 1.0), view_proj);
    o.uv = i.uv;
    o.color = i.color;
    return o;
}
"""

PIXEL_SHADER = """
Texture2D tex : register(t1);
SamplerState samp : register(s1);
struct VSOut { float4 position : SV_Position; float2 uv : TEXCOORD0; float4 color : TEXCOORD1; };
float4 main(VSOut i) : SV_Target
{
    float4 c = tex.Sample(samp, i.uv) * i.color;
    if (c.a <= 0.002)
        discard;
    return c;
}
"""

MESH_KEY = "effectmesh|"  # the start of a mesh part's texture key: its picture repeats (it scrolls)

# The game's effect shaders for mesh parts, in our own words (core.npk.effect_shading packs p[] and says which
# picture is which): harry_trail02, harry_tex_noise, harry_uv_clamp, harry_masktex, fx_advanced's main parts and
# harry_fresnel and harry_firework (their edge comes in the corner's alpha, worked out by effect_vertices from the
# mesh's normals; the corner's own alpha moves to its red, which neither reads)
MESH_PIXEL_SHADER = """
cbuffer Look : register(b2) { float4 p[16]; };
Texture2D t0 : register(t3);  SamplerState s0 : register(s3);
Texture2D t1 : register(t4);  SamplerState s1 : register(s4);
Texture2D t2 : register(t5);  SamplerState s2 : register(s5);
Texture2D t3 : register(t6);  SamplerState s3 : register(s6);
Texture2D t4 : register(t7);  SamplerState s4 : register(s7);
struct VSOut { float4 position : SV_Position; float2 uv : TEXCOORD0; float4 color : TEXCOORD1; };

float2 turn(float2 uv, float degrees)  // about the picture's middle
{
    float s, c;
    sincos(radians(degrees), s, c);
    float2 d = uv - 0.5;
    return float2(d.x * c - d.y * s, d.x * s + d.y * c) + 0.5;
}

float4 trail(float2 uv, float4 vc)  // a mask sliding along V sweeps the ribbon out
{
    float len = p[1].x, side = sign(len);
    float shift = p[1].y * (len + side) - saturate(side);
    float2 along = float2(uv.x, uv.y * len - shift);
    float4 bend = t1.Sample(s1, along);
    float2 bent = saturate(lerp(along, float2(uv.x * 10.0 - 4.5, 1.0 - bend.y), float2(bend.x * p[1].z, p[1].w)));
    float4 mask = t2.Sample(s2, along);
    float wobble = t3.Sample(s3, uv * p[3].xy + p[3].zw).r;
    float2 at = bent + float2(0.0, shift) + p[2].x * wobble * wobble * (1.0 - mask.y);
    float4 c = t0.Sample(s0, at * p[4].xy + p[4].zw);
    float3 rgb = sqrt(max(c.rgb * c.rgb * p[5].rgb * mask.x * vc.rgb * p[2].y, 0.0));
    return float4(rgb, saturate(c.a * p[5].a * mask.x * vc.a * p[2].z) * p[2].w);
}

float4 noisy(float2 uv, float4 vc)  // scrolling, wobbled by a noise picture, faded by a mask
{
    float3 n = t1.Sample(s1, uv * p[2].zw + p[3].xy).rgb;
    float4 c = t0.Sample(s0, uv * p[2].xy + n.xy * n.xy * p[1].x + p[3].zw);
    float m = t2.Sample(s2, uv).r;
    float3 rgb = sqrt(max(p[5].rgb * c.rgb * c.rgb * p[1].y, 0.0));
    return float4(rgb, saturate(p[1].y * p[1].z * c.a * vc.a * m * m) * p[1].w);
}

float4 clamped(float2 uv, float4 vc)  // one picture, not repeating
{
    float4 c = t0.Sample(s0, uv * p[2].xy + p[2].zw);
    float3 rgb = sqrt(max(p[1].x * p[5].rgb * c.rgb * c.rgb, 0.0));
    return float4(rgb, saturate(p[1].x * p[1].y * c.a * vc.a) * p[1].z);
}

float4 masked(float2 uv, float4 vc)  // a scrolling picture faded by a scrolling mask
{
    float4 c = t0.Sample(s0, uv * p[2].xy + p[2].zw);
    float m = t1.Sample(s1, uv * p[3].xy + p[3].zw).b;
    float3 rgb = sqrt(max(c.rgb * c.rgb * p[5].rgb * p[1].x, 0.0));
    return float4(rgb, saturate(m * m * c.a * p[1].x * vc.a) * p[1].y);
}

float4 advanced(float2 uv, float4 vc)
{
    float2 wobble = 0.0;
    if (p[0].y > 0.5)
    {
        float2 n = t2.Sample(s2, turn(uv * p[6].xy + p[6].zw, p[7].w)).xy;
        float m = t3.Sample(s3, turn(uv * p[8].xy + p[8].zw, p[9].x)).r;
        wobble = n * p[7].x * m;
    }
    float2 at = turn(uv * p[2].xy + p[2].zw, p[3].x) + p[3].yz + wobble * p[7].y;
    float inside = 1.0;
    if (p[0].w > 0.5)
    {
        if (p[12].x > 0.5) { inside *= step(abs(at.x - 0.5), 0.5); at.x = saturate(at.x); }
        if (p[12].y > 0.5) { inside *= step(abs(at.y - 0.5), 0.5); at.y = saturate(at.y); }
    }
    float4 base = t0.Sample(s0, at);
    float a = base.a * inside;
    float4 mask = t1.Sample(s1, turn(uv * p[4].xy + p[4].zw, p[5].x) + p[5].yz + wobble * p[7].z);
    float3 rgb = base.rgb * p[1].rgb;
    if (p[0].z > 0.5)
    {
        float4 second = t4.Sample(s4, turn(uv * p[10].xy + p[10].zw, p[9].w));
        float3 tinted = second.rgb * p[11].rgb;
        float a2 = second.a * mask.x;
        float multiply = saturate(p[9].y);
        float3 mixed = saturate(lerp(lerp(rgb, tinted, a2), lerp(rgb, rgb * tinted, a2), multiply));
        float mixed_a = lerp(max(a, a2), a * a2, multiply);
        rgb = lerp(rgb, mixed, p[9].z);
        a = lerp(a, mixed_a, p[9].z);
    }
    rgb *= p[1].w;
    if (p[5].w > 1.0)
        a *= mask.x * p[3].w;
    else if (p[5].w + mask.x <= 0.99)
        a = 0.0;
    return float4(rgb, saturate(a * vc.a));
}

float4 fresnel(float2 uv, float4 vc)  // shows towards its edges (or away from them, inverted)
{
    float edge = abs(p[2].y - (pow(max(vc.a, 1e-6), p[1].z) * p[1].w + p[2].x)) * (vc.r + p[2].z);
    float4 c = t0.Sample(s0, uv * p[3].xy + p[3].zw);
    float3 rgb = sqrt(max(p[5].rgb * c.rgb * c.rgb * p[1].x, 0.0));
    return float4(rgb, saturate(p[1].x * p[1].y * c.a * edge * edge) * p[2].w);
}

float4 firework(float2 pixel, float4 vc)  // a picture over the screen, hopping, shown past a cut-off in steps
{
    float2 screen = pixel / max(p[15].xy, 1.0);
    float4 c = t0.Sample(s0, frac(screen + p[1].x) * p[3].xy + p[3].zw);
    float3 lit = c.rgb * c.rgb;
    float edge = vc.a * 0.96 + 0.04 - p[1].z;
    float steps = max(p[2].x, 1e-4);
    float shown = ceil((lit.r - p[1].w) * steps) / steps * p[1].y * p[2].y;
    return float4(sqrt(max(lit * p[5].rgb * p[1].y, 0.0)), saturate(edge * shown) * p[2].z);
}

float4 dissolved(float2 uv, float4 vc)  // a tinted picture shown where its dissolve picture is below the cut-off
{
    float4 c = t0.Sample(s0, uv) * p[5] * p[1].z;
    float t = clamp((t1.Sample(s1, uv * p[2].x).r - p[1].x) / max(p[1].y, 0.0001), -1.0, 1.0);
    float4 edge = t < -0.5 ? float4(p[3].rgb, (t + 1.0) * 2.0)
                : t > 0.5 ? float4(p[4].rgb, (1.0 - t) * 2.0)
                : float4(lerp(p[3].rgb, p[4].rgb, t + 0.5), 1.0);
    float4 left = lerp(c, 0.0, (t + 1.0) * 0.5);
    float3 rgb = edge.rgb * edge.a + left.rgb * (1.0 - edge.a);
    return float4(rgb, saturate((left.a + edge.a) * c.a * vc.a) * p[1].w);
}

float4 main(VSOut i) : SV_Target
{
    float kind = p[0].x;
    float4 c;
    [branch] if (kind < 1.5)
        c = trail(i.uv, i.color);
    else if (kind < 2.5)
        c = noisy(i.uv, i.color);
    else if (kind < 3.5)
        c = clamped(i.uv, i.color);
    else if (kind < 4.5)
        c = masked(i.uv, i.color);
    else if (kind < 5.5)
        c = advanced(i.uv, i.color);
    else if (kind < 6.5)
        c = fresnel(i.uv, i.color);
    else if (kind < 7.5)
        c = firework(i.position.xy, i.color);
    else
        c = dissolved(i.uv, i.color);
    if (c.a <= 0.002)
        discard;
    return c;
}
"""
MESH_SLOTS = 5  # pictures MESH_PIXEL_SHADER takes (t3 to t7)
MESH_FRESNEL = 6  # core.npk.effect_shading.FRESNEL: its corners' alpha carries the edge (edge_terms)
MESH_FIREWORK = 7  # core.npk.effect_shading.FIREWORK: the same edge; rows[15] gets the view's size in pixels
EDGED = (MESH_FRESNEL, MESH_FIREWORK)
LOOK_BYTES = 256  # its values: 16 float4


class MeshLook(str):
    """
    The texture key of a shaded mesh part's draw (a MESH_KEY key, its main picture), with what MESH_PIXEL_SHADER
    needs: keys (each picture's texture key, None: white), repeats (each picture's) and values ((16, 4) float32).
    """

    keys: tuple = ()
    repeats: tuple = ()
    values = None

    @classmethod
    def make(cls, key, keys, repeats, values):
        look = cls(key or "")
        look.keys, look.repeats, look.values = tuple(keys), tuple(repeats), values
        return look

CORNERS = np.array([[-0.5, 0.5], [0.5, 0.5], [0.5, -0.5], [-0.5, 0.5], [0.5, -0.5], [-0.5, -0.5]])
CORNER_UV = np.array([[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]], float)  # 0: the frame's left/top


class EffectInstance:
    """
    An effect playing in the view: its emitters, each emitter's texture key in the view's textures (None: none) and
    place(time) -> the 4x4 column-vector matrix from the effect's space (NeoX) to the view's, or None while hidden.
    start: the view's time the effect began at (its particles' time runs from then; the place's from the view's).
    clock(time) -> the effect's own time at the view's time, or None while it isn't playing (default: from start).
    """

    def __init__(self, emitters, textures, place, name="", start=0.0, clock=None):
        self.emitters, self.textures, self.place, self.name = list(emitters), list(textures), place, name
        self.start = start
        self.clock = clock or (lambda time: max(0.0, time - self.start))

    def texture_keys(self) -> set:
        """Every texture key it draws with: its emitters' and the other pictures of its shaded mesh parts."""
        keys = {key for key in self.textures if key}
        for emitter in self.emitters:
            shading = getattr(emitter, "shading", None)
            keys.update(key for key in (shading_keys(shading) if shading is not None else ()) if key)
        return keys


def shading_keys(shading) -> list:
    """The texture keys of a shaded mesh part's pictures (core.npk.effect_shading), None where it has none."""
    return [f"{MESH_KEY}{path.lower()}" if path else None for path, _repeats in shading.textures]


def billboards(particles: dict, frames, to_view: np.ndarray, right: np.ndarray, up: np.ndarray) -> np.ndarray:
    """(6N, 9) float32 vertices: two triangles per particle facing the camera (right and up in the view's space)."""
    count = len(particles["position"])
    if not count:
        return np.zeros((0, 9), np.float32)
    points = np.hstack([particles["position"], np.ones((count, 1))]) @ to_view.T
    grow = abs(np.linalg.det(to_view[:3, :3])) ** (1 / 3)
    size = particles["size"] * grow
    cos, sin = np.cos(particles["angle"]), np.sin(particles["angle"])
    across = CORNERS[None, :, 0] * size[:, None, 0]  # (N, 6)
    down = CORNERS[None, :, 1] * size[:, None, 1]
    along_right = across * cos[:, None] - down * sin[:, None]
    along_up = across * sin[:, None] + down * cos[:, None]
    places = points[:, None, :3] + along_right[..., None] * right + along_up[..., None] * up  # (N, 6, 3)
    rects = np.asarray(frames, float)[np.clip(particles["frame"], 0, len(frames) - 1)]  # (N, 4)
    uv = rects[:, None, :2] + CORNER_UV[None] * (rects[:, None, 2:] - rects[:, None, :2])
    color = np.repeat(particles["color"][:, None, :], 6, 1)
    return np.concatenate([places, uv, color], 2).reshape(-1, 9).astype(np.float32)


TRAIL_STEP = 1.0 / 40.0  # seconds between the points of a streak


def trail_vertices(trail, effect, time: float, eye, places: dict) -> np.ndarray:
    """
    (6N, 9) float32 vertices of a streak (sfx_particles.Trail): a ribbon facing the camera through where its head was
    over its last SectionLifespan seconds, in the view (the effect's place then, so it follows the bone it is on).
    places caches effect.place(view time) for this frame.
    """
    points, widths, ages, phases = [], [], [], []
    for step in range(int(np.ceil(trail.life / TRAIL_STEP)) + 1):
        age = min(step * TRAIL_STEP, trail.life)
        when = time - age
        local = effect.clock(when)
        if local is None:
            break
        if when not in places:
            places[when] = effect.place(when)
        to_view = places[when]
        head = trail.head(local) if to_view is not None else None
        if head is None:
            if points:
                break  # what came before was another run of it
            continue
        to_view = np.asarray(to_view, float)
        position, width, phase = head
        points.append(to_view[:3, :3] @ position + to_view[:3, 3])
        widths.append(width * abs(np.linalg.det(to_view[:3, :3])) ** (1 / 3))
        ages.append(age)
        phases.append(phase)
    if len(points) < 2:
        return np.zeros((0, 9), np.float32)
    points = np.array(points)
    gaps = np.linalg.norm(np.diff(points, axis=0), axis=1)
    run = np.concatenate([[0.0], np.cumsum(gaps)])
    if trail.longest > 0:
        keep = int(np.searchsorted(run, trail.longest * (widths[0] / max(trail.width, 1e-6)), "right"))
        points, run = points[: max(keep, 2)], run[: max(keep, 2)]
    if run[-1] < 1e-4:  # it stayed where it was: no streak
        return np.zeros((0, 9), np.float32)
    count = len(points)
    ages, phases = np.array(ages[:count]), np.array(phases[:count])
    taper, color = trail.look(ages, phases)
    width = np.array(widths[:count]) * taper
    tangent = np.gradient(points, axis=0)
    side = np.cross(tangent, eye - points)
    length = np.linalg.norm(side, axis=1, keepdims=True)
    side = np.where(length > 1e-9, side / np.maximum(length, 1e-9), 0.0) * (width[:, None] / 2)
    along = ages / trail.life
    edges = [(points - side, trail.picture(along, 0.0)), (points + side, trail.picture(along, 1.0))]
    vertices = []
    for i in range(count - 1):
        corners = [(0, i), (1, i), (1, i + 1), (0, i), (1, i + 1), (0, i + 1)]
        for edge, at in corners:
            place, uv = edges[edge]
            vertices.append([*place[at], *uv[at], *color[at]])
    return np.array(vertices, np.float32)


def facing_terms(normals, to_view, places, eye) -> np.ndarray | None:
    """
    n . v at each corner (1 facing the eye, below 0 turned away), or None without normals: normals in the effect's
    space, turned as the effect is placed (to_view, column vectors); places: the corners in the view's space.
    """
    if normals is None or len(normals) != len(places):
        return None
    turned = normals @ np.linalg.inv(to_view[:3, :3])
    turned /= np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-9)
    view = np.asarray(eye, float) - places
    view /= np.maximum(np.linalg.norm(view, axis=1, keepdims=True), 1e-9)
    return np.sum(turned * view, axis=1)


def edge_terms(normals, to_view, places, eye) -> np.ndarray:
    """1 - max(0, n . v) at each corner (the fresnel shader's edge, before its power; faces turned away are all edge)."""
    facing = facing_terms(normals, to_view, places, eye)
    return np.ones(len(places)) if facing is None else 1.0 - np.maximum(facing, 0.0)


def front_faces(vertices: np.ndarray, facing) -> np.ndarray:
    """
    The triangles of a one-sided piece (its material's CullMode 2) that face the eye: the game draws no back faces
    (Frosted Plumes' edge-glow shell would be solid white, its far side all edge). facing: n . v per corner.
    """
    if facing is None:
        return vertices
    shown = np.repeat(np.asarray(facing).reshape(-1, 3).max(axis=1) > 0.0, 3)
    return vertices[shown]


def effect_vertices(effects, time: float, right, up, eye) -> list[tuple[str | None, bool, np.ndarray]]:
    """
    Every visible particle's vertices at a time, one entry per emitter: (texture key, glows, vertices); see-through
    emitters first, their particles far to near, then the glowing ones.
    """
    plain, glowing = [], []
    for effect in effects:
        local = effect.clock(time)
        to_view = effect.place(time) if local is not None else None
        if to_view is None:
            continue
        to_view = np.asarray(to_view, float)
        places = {time: to_view}
        for emitter, key in zip(effect.emitters, effect.textures):
            if hasattr(emitter, "head"):  # a streak
                vertices = trail_vertices(emitter, effect, time, eye, places)
                if len(vertices):
                    (glowing if emitter.additive else plain).append((key, emitter.additive, vertices))
                continue
            shading = getattr(emitter, "shading", None)
            if shading is not None and hasattr(emitter, "pieces"):  # a mesh part with one of the game's shaders
                keys = shading_keys(shading)
                repeats = [repeats for _path, repeats in shading.textures]
                normals = hasattr(emitter, "normals_at")
                edged = getattr(shading, "kind", None) in EDGED and normals
                one_sided = getattr(emitter, "one_sided", False) and normals
                for vertices, values in emitter.pieces(local):
                    if not len(vertices) or values is None:
                        continue
                    vertices = vertices.copy()
                    vertices[:, :3] = (np.hstack([vertices[:, :3], np.ones((len(vertices), 1))]) @ to_view.T)[:, :3]
                    facing = facing_terms(emitter.normals_at(local), to_view, vertices[:, :3], eye) if (
                        edged or one_sided) else None
                    if edged:
                        vertices[:, 5] = vertices[:, 8]  # the corner's own alpha, for the shader
                        vertices[:, 8] = np.ones(len(vertices)) if facing is None else 1.0 - np.maximum(facing, 0.0)
                    if one_sided:
                        vertices = front_faces(vertices, facing)
                        if not len(vertices):
                            continue
                    look = MeshLook.make(key, keys, repeats, values)
                    (glowing if emitter.additive else plain).append((look, emitter.additive, vertices))
                continue
            if hasattr(emitter, "triangles"):  # a mesh part
                vertices = emitter.triangles(local)
                if len(vertices):
                    vertices = vertices.copy()
                    vertices[:, :3] = (np.hstack([vertices[:, :3], np.ones((len(vertices), 1))]) @ to_view.T)[:, :3]
                    (glowing if emitter.additive else plain).append((key, emitter.additive, vertices))
                continue
            particles = emitter.particles(local)
            if not len(particles["position"]):
                continue
            facing = getattr(emitter, "facing", None)
            across, upward = right, up
            if facing is not None:
                axis = to_view[:3, :3] @ facing[1]
                axis = axis / (np.linalg.norm(axis) or 1.0)
                if facing[0] == "flat":  # lying across its normal
                    helper = right if abs(float(np.dot(right, axis))) < 0.9 else up
                    across = np.cross(axis, helper)
                    upward = np.cross(across / (np.linalg.norm(across) or 1.0), axis)
                else:  # upright round its axis, turned to the camera
                    upward = axis
                    across = np.cross(axis, eye - to_view[:3, 3])
                    if np.linalg.norm(across) < 1e-9:
                        across = right
                across = across / (np.linalg.norm(across) or 1.0)
                upward = upward / (np.linalg.norm(upward) or 1.0)
            if not emitter.additive:  # far to near
                points = np.hstack([particles["position"], np.ones((len(particles["position"]), 1))]) @ to_view.T
                order = np.argsort(-np.linalg.norm(points[:, :3] - eye, axis=1))
                particles = {name: values[order] for name, values in particles.items()}
            vertices = billboards(particles, emitter.frames, to_view, across, upward)
            (glowing if emitter.additive else plain).append((key, emitter.additive, vertices))
    return plain + glowing


class EffectLayer:
    """
    The GPU side: see-through and glowing pipelines for pictures and for shaded mesh parts ("look"), one vertex
    buffer, a binding per texture and, for each shaded draw, a values buffer.
    """

    def __init__(self):
        self.pipelines = None
        self.vbuf = None
        self.capacity = 0
        self.sampler = self.repeating = None
        self.bindings: dict = {}  # (texture object id, repeats) -> (texture, srb)
        self.draws: list = []
        self.looks: list = []  # one values buffer per shaded mesh draw of a frame, kept for the next ones
        self.look_bindings: dict = {}  # (look number, texture ids, repeats) -> (textures, srb)

    def release(self):
        for resource in [*(srb for _tex, srb in self.bindings.values()),
                         *(srb for _tex, srb in self.look_bindings.values()), *self.looks]:
            resource.destroy()
        for resource in (*(self.pipelines or {}).values(), self.vbuf, self.sampler, self.repeating):
            if resource is not None:
                resource.destroy()
        self.__init__()

    def _start(self, widget, hlsl):
        rhi = widget._rhi
        self.sampler = rhi.newSampler(
            QtGui.QRhiSampler.Filter.Linear, QtGui.QRhiSampler.Filter.Linear, QtGui.QRhiSampler.Filter.Linear,
            QtGui.QRhiSampler.AddressMode.ClampToEdge, QtGui.QRhiSampler.AddressMode.ClampToEdge,
        )
        self.sampler.create()
        self.repeating = rhi.newSampler(
            QtGui.QRhiSampler.Filter.Linear, QtGui.QRhiSampler.Filter.Linear, QtGui.QRhiSampler.Filter.Linear,
            QtGui.QRhiSampler.AddressMode.Repeat, QtGui.QRhiSampler.AddressMode.Repeat,
        )
        self.repeating.create()
        Fmt = QtGui.QRhiVertexInputAttribute.Format
        layout = QtGui.QRhiVertexInputLayout()
        layout.setBindings([QtGui.QRhiVertexInputBinding(VERTEX_BYTES)])
        layout.setAttributes([
            QtGui.QRhiVertexInputAttribute(0, 0, Fmt.Float3, 0),
            QtGui.QRhiVertexInputAttribute(0, 1, Fmt.Float2, 12),
            QtGui.QRhiVertexInputAttribute(0, 2, Fmt.Float4, 20),
        ])
        Kind, Stage = QtGui.QRhiShaderStage.Type, QtGui.QShader.Stage
        stages = [QtGui.QRhiShaderStage(Kind.Vertex, hlsl(Stage.VertexStage, VERTEX_SHADER)),
                  QtGui.QRhiShaderStage(Kind.Fragment, hlsl(Stage.FragmentStage, PIXEL_SHADER))]
        template = self._srb(widget, widget._white)
        self.pipelines = {}
        for glows in (False, True):
            self.pipelines[glows] = _pipeline(widget, stages, layout, template, glows)
        self.bindings[(id(widget._white), False)] = (widget._white, template)
        # shaded mesh parts: the same corners, MESH_PIXEL_SHADER and its values
        self._look_buffer(rhi)
        whites, repeats = [widget._white] * MESH_SLOTS, (True,) * MESH_SLOTS
        look_template = self._look_srb(widget, 0, whites, repeats)
        look_stages = [stages[0], QtGui.QRhiShaderStage(Kind.Fragment, hlsl(Stage.FragmentStage, MESH_PIXEL_SHADER))]
        for glows in (False, True):
            self.pipelines[("look", glows)] = _pipeline(widget, look_stages, layout, look_template, glows)
        self.look_bindings[(0, tuple(id(texture) for texture in whites), repeats)] = (whites, look_template)

    def _look_buffer(self, rhi):
        Usage = QtGui.QRhiBuffer.UsageFlag
        buffer = rhi.newBuffer(QtGui.QRhiBuffer.Type.Dynamic, Usage.UniformBuffer, LOOK_BYTES)
        buffer.create()
        self.looks.append(buffer)
        return buffer

    def _look_srb(self, widget, number, textures, repeats):
        Stage = QtGui.QRhiShaderResourceBinding.StageFlag
        Binding = QtGui.QRhiShaderResourceBinding
        srb = widget._rhi.newShaderResourceBindings()
        srb.setBindings([
            Binding.uniformBuffer(0, Stage.VertexStage, widget._camera_ubuf),
            Binding.uniformBuffer(2, Stage.FragmentStage, self.looks[number]),
            *(Binding.sampledTexture(3 + slot, Stage.FragmentStage, texture,
                                     self.repeating if repeat else self.sampler)
              for slot, (texture, repeat) in enumerate(zip(textures, repeats))),
        ])
        srb.create()
        return srb

    def _srb(self, widget, texture, repeats=False):
        Stage = QtGui.QRhiShaderResourceBinding.StageFlag
        srb = widget._rhi.newShaderResourceBindings()
        sampler = self.repeating if repeats else self.sampler
        srb.setBindings([
            QtGui.QRhiShaderResourceBinding.uniformBuffer(0, Stage.VertexStage, widget._camera_ubuf),
            QtGui.QRhiShaderResourceBinding.sampledTexture(1, Stage.FragmentStage, texture, sampler),
        ])
        srb.create()
        return srb

    def prepare(self, widget, updates, entries, hlsl, blob) -> bool:
        """Upload this frame's particles (effect_vertices) and note the draws; False when there is nothing."""
        self.draws = []
        entries = [entry for entry in entries if len(entry[2])]
        if not entries:
            return False
        if self.pipelines is None:
            self._start(widget, hlsl)
        data = np.concatenate([vertices for _key, _glows, vertices in entries])
        if data.nbytes > self.capacity:
            if self.vbuf is not None:
                self.vbuf.destroy()
            self.capacity = max(data.nbytes, 2 * self.capacity, 64 * 1024)
            Usage = QtGui.QRhiBuffer.UsageFlag
            self.vbuf = widget._rhi.newBuffer(QtGui.QRhiBuffer.Type.Dynamic, Usage.VertexBuffer, self.capacity)
            self.vbuf.create()
        updates.updateDynamicBuffer(self.vbuf, 0, data.nbytes, blob(data))
        first, looks = 0, 0
        for key, glows, vertices in entries:
            if isinstance(key, MeshLook):  # a shaded mesh part
                if looks >= len(self.looks):
                    self._look_buffer(widget._rhi)
                textures = [(widget._texture_for(k, updates) if k else None) or widget._white
                            for k in (*key.keys, *[None] * MESH_SLOTS)[:MESH_SLOTS]]
                repeats = (*key.repeats, *[True] * MESH_SLOTS)[:MESH_SLOTS]
                place = (looks, tuple(id(texture) for texture in textures), repeats)
                binding = self.look_bindings.get(place)
                if binding is None or any(a is not b for a, b in zip(binding[0], textures)):
                    if binding is not None:
                        binding[1].destroy()
                    binding = self.look_bindings[place] = (textures, self._look_srb(widget, looks, textures, repeats))
                values = np.array(key.values, np.float32)
                if values[0, 0] == MESH_FIREWORK:  # laid over the screen: the view's size in pixels
                    values[15, :2] = _pixel_size(widget)
                updates.updateDynamicBuffer(self.looks[looks], 0, values.nbytes, blob(values))
                self.draws.append((("look", glows), binding[1], first, len(vertices)))
                first += len(vertices)
                looks += 1
                continue
            texture = widget._texture_for(key, updates) or widget._white
            repeats = bool(key) and key.startswith(MESH_KEY)
            binding = self.bindings.get((id(texture), repeats))
            if binding is None or binding[0] is not texture:
                binding = self.bindings[(id(texture), repeats)] = (texture, self._srb(widget, texture, repeats))
            self.draws.append((glows, binding[1], first, len(vertices)))
            first += len(vertices)
        return True

    def forget_textures(self, alive):
        """Drop the bindings of textures no longer in the view (alive: the textures still there)."""
        keep = {id(texture) for texture in alive}
        for key in [key for key in self.bindings if key[0] not in keep]:
            self.bindings.pop(key)[1].destroy()
        for key in [key for key in self.look_bindings if not set(key[1]) <= keep]:
            self.look_bindings.pop(key)[1].destroy()

    def draw(self, cb, viewport):
        current = None
        for glows, srb, first, count in self.draws:
            if glows != current:
                cb.setGraphicsPipeline(self.pipelines[glows])
                cb.setViewport(viewport)
                cb.setVertexInput(0, [(self.vbuf, 0)])
                current = glows
            cb.setShaderResources(srb)
            cb.draw(count, 1, first)


def _pixel_size(widget) -> tuple[float, float]:
    """The size of what the view draws into, in pixels (the window's size where it can't say)."""
    try:
        size = widget.renderTarget().pixelSize()
        if size.width() > 0 and size.height() > 0:
            return float(size.width()), float(size.height())
    except Exception:  # pylint: disable=broad-except
        pass
    ratio = float(widget.devicePixelRatioF()) if hasattr(widget, "devicePixelRatioF") else 1.0
    return max(1.0, widget.width() * ratio), max(1.0, widget.height() * ratio)


def _pipeline(widget, stages, layout, srb, glows: bool):
    pipeline = widget._rhi.newGraphicsPipeline()
    pipeline.setShaderStages(stages)
    pipeline.setVertexInputLayout(layout)
    pipeline.setShaderResourceBindings(srb)
    pipeline.setRenderPassDescriptor(widget.renderTarget().renderPassDescriptor())
    pipeline.setSampleCount(widget.renderTarget().sampleCount())
    pipeline.setCullMode(QtGui.QRhiGraphicsPipeline.CullMode.None_)
    pipeline.setDepthTest(True)
    pipeline.setDepthWrite(False)
    pipeline.setTargetBlends([_blend(glows)])
    if not pipeline.create():
        raise RuntimeError("Could not create an effect pipeline")
    return pipeline


def _blend(glows: bool):
    """See-through (over what is behind) or glowing (adding its light)."""
    Factor = QtGui.QRhiGraphicsPipeline.BlendFactor
    target = QtGui.QRhiGraphicsPipeline.TargetBlend()
    target.enable = True
    target.srcColor = Factor.SrcAlpha
    target.dstColor = Factor.One if glows else Factor.OneMinusSrcAlpha
    target.srcAlpha = Factor.Zero if glows else Factor.One
    target.dstAlpha = Factor.One if glows else Factor.OneMinusSrcAlpha
    return target
