"""
How an effect's mesh parts (sfx_effects.MeshPart) are shaded, after the game's effect shaders: which one a part's .mtg
picks, its pictures, and its values at a time, packed for effect_render.MESH_PIXEL_SHADER (our short versions).

A value is the effect node's own (a keyframe over its life), else the material's, else the shader's default. Pictures
move by the effect's own time. Follows the shader files; vertex colours are not read (white).

- harry_trail02: a mask slides along V by TrailOffset, so a ribbon sweeps out; two noise pictures bend the main one.
  fx_trail: the same, with mask length 1 / TrailLength, tiling and scroll only along V, and an alpha of its own.
- harry_trail01: an older trail: the picture's V bent by powers (PowerU, PowerV values), cut by the mask raised to
  DissoloveSmooth__. The game works the places out per corner, here per pixel.
- harry_tex_noise: a scrolling picture, wobbled by a noise picture, faded by a mask.
- harry_masktex: a scrolling picture faded by a scrolling mask's blue. harry_firework_paint: the mask's colour tints
  it and its alpha cuts it.
- harry_uv_clamp: one picture, not repeating, tinted. harry_uv_clamp_noise: wobbled by a noise picture.
- harry_fresnel: shows towards its edges (or away, inverted), worked out per corner by effect_render.
- harry_firework: a picture laid over the screen, not the mesh, hopping firestep times a cycle; shown past steplength
  in colorstep steps, towards the edges. One step of speedx's value is not decoded (0 in the effects seen).
- harry_sequence: a flipbook of u x v cells; sequence_fps is the cell's number despite its name. harry_sequence_noise:
  also run by time_scale x time, wobbled by a noise picture.
- simple_dissolve: shown where its dissolve picture's red is below dissolving, edged by two colours over disso_range.
- dissolve_uv_diraction: revealed along U or V (a_direction 1: U) up to a_dissolve, its front wobbled and coloured.
- fx_advanced: a moved, turned picture, a mask, a second picture, a wobble, a dissolve and moving corners (wobble, on
  the CPU). Its fresnel, normal map, colour shifts and dissolve mask are left out.
- alpha_mask: a picture and a mask, with a light picture looked up from the normal. fx_complex: the same, wobbled,
  then simple_dissolve's cut.
- simple_ice: the props' ice (cartoon_render.ICE_PIXEL_SHADER).
- harry_fire_common: a scrolling glow towards the edges over the picture.
- fx_ghost_fade: fades out downwards, with an edge glow; its height is from the floor, or (_StaticHeight 1) from the
  model's own origin. fx_flow_anim: the same from the floor, with a light running over a masked place.
"""

from __future__ import annotations

import ntpath
import re
import xml.etree.ElementTree as ET

import numpy as np

from core.npk.cartoon_shading import (
    FX_ADVANCED,
    FX_ALPHA_MASK,
    FX_DEFAULTS,
    FX_DISSOLVE,
    FX_FIRE,
    FX_FIREWORK,
    FX_FLOW,
    FX_FRESNEL,
    FX_GHOST,
    FX_MASK,
    FX_NOISE,
    ICE_DEFAULTS,
    ICE_TEXTURES,
)

PLAIN, TRAIL, NOISE, CLAMP, MASK, ADVANCED, FRESNEL, FIREWORK, DISSOLVE, SEQUENCE, SEQUENCE_NOISE, TRAIL01, \
    PAINT, CLAMP_NOISE, DISSOLVE_UV, ALPHA_MASK, COMPLEX, ICE, FIRE, GHOST, FLOW = range(21)
TECHNIQUES = {
    "harry_trail02": TRAIL,
    "harry_tex_noise": NOISE,
    "harry_uv_clamp": CLAMP,
    "harry_masktex": MASK,
    "fx_advanced": ADVANCED,
    "harry_fresnel": FRESNEL,
    "harry_firework": FIREWORK,
    "simple_dissolve": DISSOLVE,
    "harry_sequence": SEQUENCE,
    "harry_sequence_noise": SEQUENCE_NOISE,
    "harry_trail01": TRAIL01,
    "harry_firework_paint": PAINT,
    "harry_uv_clamp_noise": CLAMP_NOISE,
    "dissolve_uv_diraction": DISSOLVE_UV,
    "alpha_mask": ALPHA_MASK,
    "fx_complex": COMPLEX,
    "simple_ice": ICE,
    "harry_fire_common": FIRE,
    "fx_ghost_fade": GHOST,
    "fx_flow_anim": FLOW,
    "fx_trail": TRAIL,  # harry_trail02's shader, its values packed as INVERTED_TRAILS says
}
INVERTED_TRAILS = {"fx_trail"}  # mask length 1 / TrailLength, main picture tiled and scrolled only along V
# Effect shaders not ported whose look a plain picture can't stand in for (drawn plain they would be solid sheets,
# as harry_firework turned Frosted Plumes' branch white before it was ported): their parts are left out
UNSHOWN: set = set()
ROWS = 20  # float4 rows in the shader's values (MESH_PIXEL_SHADER's cbuffer)

WHITE = (1.0, 1.0, 1.0, 1.0)
WHOLE = (1.0, 1.0, 0.0, 0.0)  # a picture's scale and offset, as it is
DEFAULTS = {  # those of the shaders props use too are cartoon_shading's
    NOISE: FX_DEFAULTS[FX_NOISE],
    MASK: FX_DEFAULTS[FX_MASK],
    PAINT: FX_DEFAULTS[FX_MASK],
    FRESNEL: FX_DEFAULTS[FX_FRESNEL],
    FIREWORK: FX_DEFAULTS[FX_FIREWORK],
    DISSOLVE: {**FX_DEFAULTS[FX_DISSOLVE], "alpha": 1.0},
    ALPHA_MASK: FX_DEFAULTS[FX_ALPHA_MASK],
    ICE: ICE_DEFAULTS,
    FIRE: FX_DEFAULTS[FX_FIRE],
    GHOST: FX_DEFAULTS[FX_GHOST],
    FLOW: FX_DEFAULTS[FX_FLOW],
    TRAIL: {
        "TrailLength": 0.5, "TrailOffset": 0.7, "TrailIntensity_U": 0.0, "TrailIntensity_V": 0.0,
        "DistortionIntensity": 0.2, "ColorIntensity": 1.5, "AlphaIntensity": 1.0,
        "DistortionTiling_U": 1.0, "DistortionTiling_V": 1.0, "DistortionOffset_U": 0.0, "DistortionOffset_V": 0.0,
        "DistortionSpeed_U": 0.0, "DistortionSpeed_V": 0.0, "MainTiling": 1.0, "MainOffset": 0.0, "MainSpeed": 0.0,
        "MainColor": WHITE, "alpha": 1.0,
    },
    CLAMP: {
        "uv_offset_u": 0.0, "uv_offset_v": 0.0, "uv_scalar_u": 1.0, "uv_scalar_v": 1.0, "brightness": 1.0,
        "color": WHITE,
    },
    ADVANCED: {
        **FX_DEFAULTS[FX_ADVANCED],
        "mask_tex_rotation": 0.0, "distortion_mask_str": 1.0, "distortion_tex_rotation": 0.0,
        "distortion_mask_scale_u": 1.0, "distortion_mask_scale_v": 1.0, "distortion_mask_speed_u": 0.0,
        "distortion_mask_speed_v": 0.0, "distortion_mask_rotation": 0.0, "base2_blend_mode": 0.0,
        "base2_blend_strength": 1.0, "base2_tex_rotation": 0.0, "base2_tex_tile_u": 1.0, "base2_tex_tile_v": 1.0,
        "base2_offset_u": 0.0, "base2_offset_v": 0.0, "base2_u_speed": 0.0, "base2_v_speed": 0.0,
        "tint_color_2": WHITE, "uv_clamp_u": 0.0, "uv_clamp_v": 0.0, "dissolving": 1.0, "disso_range": 0.0,
        "disso_dissolve_range": 0.2, "disso_hardness": 1.0, "disso_color": WHITE,
        "disso_color_2": (1.0, 1.0, 0.0, 1.0), "disso_exposure": 1.0, "disso_color_offset": 0.5,
        "disso_noise_intensity": 0.5, "disso_alpha_fade": 0.2, "disso_noise_speed_u": 0.0, "disso_noise_speed_v": 0.0,
        "disso_distortion_str": 1.0, "dissolve_tex_scale_u": 1.0, "dissolve_tex_scale_v": 1.0,
        "dissolve_tex_offset_u": 0.0, "dissolve_tex_offset_v": 0.0, "dissolve_tex_speed_u": 0.0,
        "dissolve_tex_speed_v": 0.0, "dissolve_tex_rotation": 0.0, "vtx_anim_strength": 1.0, "vtx_anim_speed_u": 0.0,
        "vtx_anim_speed_v": 0.0, "vtx_anim_scale_u": 1.0, "vtx_anim_scale_v": 1.0, "vtx_anim_rotation": 0.0,
        "vtx_anim_x": 0.0, "vtx_anim_y": 0.0, "vtx_anim_z": 0.0, "vtx_mask_scale_u": 1.0, "vtx_mask_scale_v": 1.0,
        "vtx_mask_speed_u": 0.0, "vtx_mask_speed_v": 0.0, "vtx_mask_rotation": 0.0,
    },
    SEQUENCE: {"u": 1.0, "v": 1.0, "brightness": 1.0, "sequence_fps": 0.0, "color": WHITE},
    SEQUENCE_NOISE: {
        "u": 3.0, "v": 3.0, "brightness": 1.0, "sequence_fps": 0.0, "noise_speed_U": 0.0, "noise_speed_V": 0.0,
        "noise_tilling_U": 1.0, "noise_tilling_V": 1.0, "tex_noise_str": 0.01, "time_scale": 0.0, "color": WHITE,
    },
    TRAIL01: {  # the defaults in its compiled value table
        "DistortionIntensity__0_0p25_1": 0.25, "DissoloveSmooth__0_1_10": 1.0, "DissolveRIntensity__0_0p2_1": 0.0,
        "AlphaIntensity": 1.0, "PowerVIntensity__0_0p5_1": 0.5, "TrailTiling": 3.0, "TrailOffset__0_0p5_1": 0.5,
        "PowerVOffset__m1_m0p5_1": -0.5, "PowerVStep__0_0_1": 0.0, "PowerVSmooth__0_2p5_10": 2.5,
        "PowerUOffset__m1_0p5_1": 0.5, "MainTiling": 3.0, "MainOffset": 0.0, "MainSpeed": 0.0,
        "DistortionTilingU": 1.0, "DistortionTilingV": 1.0, "DistortionSpeedU": 0.0, "DistortionSpeedV": 0.0,
        "DistortionOffsetU": 0.0, "DistortionOffsetV": 0.0, "MainColor": WHITE,
    },
    CLAMP_NOISE: {
        "uv_offset_u": 0.0, "uv_offset_v": 0.0, "uv_scalar_u": 1.0, "uv_scalar_v": 1.0, "brightness": 1.0,
        "tex_noise_str": 0.01, "noise_tilling_U": 1.0, "noise_tilling_V": 1.0, "noise_speed_U": 0.0,
        "noise_speed_V": 0.0, "color": (0.381326, 0.381326, 0.381326, 1.0),
    },
    DISSOLVE_UV: {
        "a_dissolve_str": 0.2, "a_direction": 0.0, "a_dissolve": 0.7, "a_dissolve_edge": 0.1, "a_brightness": 1.0,
        "a_dissolve_scalar_u": 1.0, "a_dissolve_scalar_v": 1.0, "a_dissolve_speed_u": 0.0, "a_dissolve_speed_v": 0.0,
        "a_main_color": WHITE, "a_edge_color": (0.830770, 0.0802198, 0.0802198, 0.0),
    },
    COMPLEX: {
        "tint_color": WHITE, "emissive": 1.0, "BaseTexTrans": WHOLE, "MaskTexTrans": WHOLE, "alpha": 1.0,
        "change_color_bright": 0.0, "threshold": 2.0, "u_speed": 0.0, "v_speed": 0.0, "u_speed1": 0.0,
        "v_speed1": 0.0, "dissolving": 1.0, "disso_range": 0.0, "disso_color": WHITE,
        "disso_color_2": (1.0, 1.0, 0.0, 1.0), "disso_distortion_str": 1.0, "DissolveTexTrans": WHOLE,
        "noise_scalar_u": 1.0, "noise_scalar_v": 1.0, "tex_noise_speedx": 0.0, "tex_noise_speedy": 0.0,
        "tex_noise_str": 0.0,
    },
}
# Each shader's pictures in the order MESH_PIXEL_SHADER takes them, and whether each repeats (else clamps)
TEXTURES = {
    PLAIN: (("Tex0", True),),
    TRAIL: (("MainTexture2D", True), ("TrailDistortionTexture2D", False), ("TrailTexture2D", False),
            ("DistortionTexture2D", True)),
    NOISE: (("Tex0", True), ("Tex1", True), ("Tex2", True)),
    CLAMP: (("Tex0", False),),
    MASK: (("Tex0", True), ("Tex1", True)),
    ADVANCED: (("BaseTex", True), ("MaskTex", True), ("DistortionNoiseTex", True), ("DistortionMaskTex", True),
               ("BaseTex2", True), ("DissolveShapeTex", True)),
    FRESNEL: (("Tex0", True),),
    FIREWORK: (("Tex0", True),),
    DISSOLVE: (("Tex0", True), ("TexDissolveShape", True)),
    SEQUENCE: (("Tex0", True),),
    SEQUENCE_NOISE: (("Tex0", True), ("Tex1", True)),
    TRAIL01: (("MainTexture2D", True), ("DistortionTexture2D", True), ("MaskTexture2D", False)),
    PAINT: (("Tex0", True), ("Tex1", True)),
    CLAMP_NOISE: (("Tex0", False), ("Tex1", True)),
    DISSOLVE_UV: (("Tex0", True), ("Tex1", True)),
    ALPHA_MASK: (("Tex0", True), ("TexFadeout", True), ("LightMapADD", True)),
    COMPLEX: (("BaseTex", True), ("MaskTex", True), ("LightMapADDTex", True), ("DissolveShapeTex", True),
              ("DistortionNoiseTex", True)),
    ICE: (("Tex0", True), ("Tex2", True), ("Tex3", False), ("Tex1", True)),
    FIRE: (("Tex0", True), ("Tex_fre", True)),
    GHOST: (("Tex0", True),),
    FLOW: (("Tex0", True), ("FlowLightNoiseTex", True), ("FlowLightMaskTex", True)),
}
SWITCHES = ("DISTORTION_ENABLE", "BASE_TEX2_ENABLE", "UV_CLAMP_ENABLE")  # fx_advanced's macros used here
DISSOLVES = "DISSOLVE_ENABLE"  # fx_advanced's dissolve
WOBBLES = "VERTEX_ANIM_ENABLE"  # fx_advanced's moving corners (EffectShading.wobble), and their two pictures
WOBBLE_TEXTURES = (("VertexAnimTex", "vtx_anim"), ("VertexAnimMaskTex", "vtx_mask"))


def _floats(text) -> list[float]:
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text or "")]


def read_material(read, gim_path: str):
    """
    (technique name, ParamTable {name: text}, macros {name: text}) of a model's first material, or None.
    read(path) -> bytes or None.
    """
    data = read(gim_path)
    if not data:
        return None
    try:
        gim = ET.fromstring(data)
    except ET.ParseError:
        return None
    pointer = gim.find("MtgFile")
    mtg = pointer.get("MtgPath") if pointer is not None and pointer.get("MtgPath") else gim_path[:-4] + ".mtg"
    data = read(mtg.replace("/", "\\"))
    if not data:
        return None
    try:
        material = next(ET.fromstring(data).iter("Material"), None)
    except ET.ParseError:
        return None
    if material is None:
        return None
    technique = material.find("Technique")
    name = technique.get("TechName", "") if technique is not None else ""
    table = material.find("ParamTable")
    params = {e.tag: e.get("Value") for e in table} if table is not None else {}
    macros = {m.get("Key"): m.get("Val") for m in material.iter() if m.get("Key") is not None}
    return name, params, macros


def red_of(image) -> np.ndarray:
    """A picture's red, 0 to 1, rows by columns (EffectShading.wobble_pictures)."""
    return np.asarray(image.convert("RGBA"), np.float32)[:, :, 0] / 255.0


def _red_at(picture, uvs) -> np.ndarray:
    """A repeating picture's red at texture places, between its pixels as the GPU reads it; 1 without a picture."""
    if picture is None:
        return np.ones(len(uvs))
    high, wide = picture.shape
    x, y = uvs[:, 0] * wide - 0.5, uvs[:, 1] * high - 0.5
    left, top = np.floor(x).astype(int), np.floor(y).astype(int)
    across, down = x - left, y - top
    rows, columns = (top % high, (top + 1) % high), (left % wide, (left + 1) % wide)
    upper = picture[rows[0], columns[0]] * (1 - across) + picture[rows[0], columns[1]] * across
    lower = picture[rows[1], columns[0]] * (1 - across) + picture[rows[1], columns[1]] * across
    return upper * (1 - down) + lower * down


def technique_stem(technique: str) -> str:
    """The shader's file name without folder or extension, lower case ("harry_trail02")."""
    return ntpath.basename((technique or "").split("::")[0].replace("/", chr(92))).rsplit(".", 1)[0].lower()


def unshown(read, gim_path: str) -> bool:
    """Whether a model's material uses one of the UNSHOWN shaders (its part is not drawn)."""
    found = read_material(read, gim_path)
    return found is not None and technique_stem(found[0]) in UNSHOWN


def kind_of(technique: str) -> int:
    """The shader for a technique ("shader\\fx\\harry_trail02.spx::TShader"); PLAIN for ones not ported."""
    return TECHNIQUES.get(technique_stem(technique), PLAIN)


def _colour(value) -> np.ndarray:
    """RGBA from 0 to 1: a keyframed [A, R, G, B] from 0 to 255, or a material's (R, G, B, A)."""
    values = np.atleast_1d(np.asarray(value, float))
    if len(values) < 4:
        return np.array([*values[:1].repeat(3), 1.0]) if len(values) else np.ones(4)
    return values[:4]


class EffectShading:
    """
    One mesh part's shader: kind, pictures (paths, None where it has none: drawn white) and how they repeat, and
    uniforms(phase, time) -> (ROWS, 4) float32 values for MESH_PIXEL_SHADER.
    """

    def __init__(self, kind: int, part, params: dict | None = None, macros: dict | None = None,
                 inverted: bool = False):
        self.kind = kind
        self.inverted = inverted  # an fx_trail (INVERTED_TRAILS)
        self.opacity = 1.0  # the material's AlphaVal / 255 (set by the caller that reads the model's material)
        params, macros = dict(params or {}), dict(macros or {})
        macros.update(getattr(part, "macros", {}) or {})
        strings = dict(getattr(part, "strings", {}) or {})
        self.curves = dict(getattr(part, "curves", {}) or {})
        self.alpha_curve = getattr(part, "alpha", None)
        self.textures = []
        for name, repeats in TEXTURES[kind]:
            path = strings.get(name) or params.get(name)
            if not path and kind == ICE:  # its own pictures (the grading table, the shine, the bumps)
                path = ICE_TEXTURES.get(name, (None, None))[1]
            self.textures.append(((path or "").replace("/", "\\") or None, repeats))
        self.fixed = {}
        for name, default in DEFAULTS.get(kind, {}).items():
            values = _floats(params.get(name)) if name in params else []
            if isinstance(default, tuple):
                self.fixed[name] = np.array(values[:4], float) if len(values) >= 4 else np.array(default, float)
            else:
                self.fixed[name] = values[0] if values else float(default)
        on = lambda name: 1.0 if str(macros.get(name, "0")) not in ("0", "", "false", "False") else 0.0  # noqa: E731
        self.switches = [on(name) for name in SWITCHES]
        self.dissolves = on(DISSOLVES)
        # What moves its corners: {name: path}, and {name: its red, 0 to 1, rows by columns} once the caller read them
        self.wobble_textures = {}
        self.wobble_pictures: dict[str, np.ndarray] = {}
        self.wobbles = kind == ADVANCED and bool(on(WOBBLES))
        if self.wobbles:
            named = {name: strings.get(name) or params.get(name) for name, _values in WOBBLE_TEXTURES}
            self.wobble_textures = {name: path.replace("/", "\\") for name, path in named.items() if path}

    def value(self, name: str, phase: float):
        curve = self.curves.get(name)
        fixed = self.fixed.get(name, 0.0)
        if curve:
            found = curve.at(phase)
            if isinstance(fixed, np.ndarray):
                if len(found) >= 4:  # keyframes: [A, R, G, B] from 0 to 255
                    return np.array([found[1], found[2], found[3], found[0]], float) / 255.0
                return fixed
            return float(found[0])
        return fixed

    def wobble(self, uvs, normals, phase: float, time: float) -> np.ndarray:
        """
        How far fx_advanced's vertex animation moves each corner, in the model's space: along its normal, by the red
        of two scrolling pictures (VertexAnimTex x VertexAnimMaskTex; white without one).
        """
        amount = np.full(len(uvs), float(self.value("vtx_anim_strength", phase)))
        for name, start in WOBBLE_TEXTURES:
            picture = self.wobble_pictures.get(name)
            if picture is None:
                continue
            scale, speed = ([self.value(f"{start}_{what}_{axis}", phase) for axis in "uv"] for what in ("scale", "speed"))
            places = uvs * scale + np.array(speed) * time
            turn = np.radians(self.value(f"{start}_rotation", phase))
            if turn:
                c, s = np.cos(turn), np.sin(turn)
                places = (places - 0.5) @ np.array([[c, s], [-s, c]]) + 0.5
            amount = amount * _red_at(picture, places)
        return normals * [self.value(f"vtx_anim_{axis}", phase) for axis in "xyz"] * amount[:, None]

    def uniforms(self, phase: float, time: float) -> np.ndarray:
        rows = np.zeros((ROWS, 4), np.float32)
        v = lambda name: self.value(name, phase)  # noqa: E731
        alpha_mtl = float(np.clip(self.alpha_curve.at(phase)[0], 0.0, 1.0)) if self.alpha_curve else 1.0
        alpha_mtl *= self.opacity
        rows[0] = (self.kind, *self.switches)
        if self.kind == TRAIL:
            length = v("TrailLength")
            if self.inverted:
                length = 1.0 / length if abs(length) > 1e-6 else 1e6
                alpha_mtl *= v("alpha")
            rows[1] = (length, v("TrailOffset"), v("TrailIntensity_U"), v("TrailIntensity_V"))
            rows[2] = (v("DistortionIntensity"), v("ColorIntensity"), v("AlphaIntensity"), alpha_mtl)
            rows[3] = (v("DistortionTiling_U"), v("DistortionTiling_V"),
                       v("DistortionOffset_U") + v("DistortionSpeed_U") * time,
                       v("DistortionOffset_V") + v("DistortionSpeed_V") * time)
            main = v("MainOffset") + v("MainSpeed") * time
            tiling = v("MainTiling")
            rows[4] = (1.0, tiling, 0.0, main) if self.inverted else (tiling, tiling, main, main)
            rows[5] = _colour(v("MainColor"))
        elif self.kind in (SEQUENCE, SEQUENCE_NOISE):
            colour = _colour(v("color"))
            across, down = (value if abs(value) > 1e-6 else 1.0 for value in (v("u"), v("v")))
            cell = v("sequence_fps")
            if self.kind == SEQUENCE_NOISE:
                cell += v("time_scale") * time
            cell = np.floor(cell)
            rows[1] = (1.0 / across, 1.0 / down, cell / across, np.floor(cell / across) / down)
            if self.kind == SEQUENCE:
                rows[2] = (0.0, v("brightness"), colour[3], alpha_mtl)
            else:
                rows[2] = (v("tex_noise_str"), v("brightness"), colour[3], alpha_mtl)
                rows[3] = (v("noise_tilling_U"), v("noise_tilling_V"), (v("noise_speed_U") * time) % 1.0,
                           (v("noise_speed_V") * time) % 1.0)
            rows[5] = colour
        elif self.kind == TRAIL01:
            clock = 100.0 * ((0.01 * time) % 1.0)  # the game's time, wrapped every 100 s
            rows[1] = (v("DistortionIntensity__0_0p25_1"), v("DissoloveSmooth__0_1_10"),
                       v("DissolveRIntensity__0_0p2_1") * 0.1, v("AlphaIntensity"))
            rows[2] = ((v("PowerVIntensity__0_0p5_1") + 0.01) * 100.0, v("TrailTiling"), v("TrailOffset__0_0p5_1"),
                       v("PowerVOffset__m1_m0p5_1") + 0.5)
            step = v("PowerVStep__0_0_1")
            rows[3] = (step, step + v("PowerVSmooth__0_2p5_10"), v("PowerUOffset__m1_0p5_1"), v("MainTiling"))
            rows[4] = (v("DistortionTilingU"), v("DistortionTilingV"),
                       v("DistortionOffsetU") + clock * v("DistortionSpeedU"),
                       v("DistortionOffsetV") + clock * v("DistortionSpeedV"))
            rows[5] = _colour(v("MainColor"))
            rows[6] = (v("MainOffset") + (v("MainSpeed") * clock) % 1.0, alpha_mtl, 0.0, 0.0)
        elif self.kind == NOISE:
            colour = _colour(v("color"))
            rows[1] = (v("tex_noise_str"), v("brightness"), colour[3], alpha_mtl)
            rows[2] = (v("tex_scalar_u"), v("tex_scalar_v"), v("noise_scalar_u"), v("noise_scalar_v"))
            rows[3] = (v("tex_noise_speedx") * time, v("tex_noise_speedy") * time,
                       v("tex_speedx") * time + v("tex_offset_u"), v("tex_speedy") * time + v("tex_offset_v"))
            rows[5] = colour
        elif self.kind in (CLAMP, CLAMP_NOISE):
            colour = _colour(v("color"))
            rows[1] = (v("brightness"), colour[3], alpha_mtl, 0.0)
            rows[2] = (v("uv_scalar_u"), v("uv_scalar_v"), v("uv_offset_u"), v("uv_offset_v"))
            if self.kind == CLAMP_NOISE:
                rows[1, 3] = v("tex_noise_str")
                rows[3] = (v("noise_tilling_U"), v("noise_tilling_V"), (v("noise_speed_U") * time) % 1.0,
                           (v("noise_speed_V") * time) % 1.0)
            rows[5] = colour
        elif self.kind in (MASK, PAINT):
            rows[1] = (v("a_brightness"), alpha_mtl, float(self.kind == PAINT), 0.0)
            rows[2] = (v("a_tex_scale_u"), v("a_tex_scale_v"), v("a_tex_offset_u") + v("a_tex_speed_u") * time,
                       v("a_tex_offset_v") + v("a_tex_speed_v") * time)
            rows[3] = (v("a_mask_scale_u"), v("a_mask_scale_v"), v("a_mask_offset_u") + v("a_mask_speed_u") * time,
                       v("a_mask_offset_v") + v("a_mask_speed_v") * time)
            rows[5] = _colour(v("a_color"))
        elif self.kind == ADVANCED:
            tint = _colour(v("tint_color"))
            rows[1] = (*tint[:3], v("emissive"))
            rows[2] = (v("base_tex_tile_u"), v("base_tex_tile_v"), v("base_tex_offset_u"), v("base_tex_offset_v"))
            rows[3] = (v("base_tex_rotation"), v("u_speed") * time, v("v_speed") * time, v("alpha") * alpha_mtl)
            rows[4] = (v("mask_tex_scale_u"), v("mask_tex_scale_v"), v("mask_tex_offset_u"), v("mask_tex_offset_v"))
            rows[5] = (v("mask_tex_rotation"), v("u_speed1") * time, v("v_speed1") * time, v("threshold"))
            rows[6] = (v("noise_scalar_u"), v("noise_scalar_v"), v("tex_noise_speedx") * time,
                       v("tex_noise_speedy") * time)
            rows[7] = (v("tex_noise_str"), v("distortion_base_str"), v("distortion_mask_str"),
                       v("distortion_tex_rotation"))
            rows[8] = (v("distortion_mask_scale_u"), v("distortion_mask_scale_v"),
                       v("distortion_mask_speed_u") * time, v("distortion_mask_speed_v") * time)
            rows[9] = (v("distortion_mask_rotation"), v("base2_blend_mode"), v("base2_blend_strength"),
                       v("base2_tex_rotation"))
            rows[10] = (v("base2_tex_tile_u"), v("base2_tex_tile_v"), v("base2_offset_u") + v("base2_u_speed") * time,
                        v("base2_offset_v") + v("base2_v_speed") * time)
            rows[11] = (*_colour(v("tint_color_2"))[:3], 0.0)
            rows[12] = (v("uv_clamp_u"), v("uv_clamp_v"), self.dissolves, v("dissolve_tex_rotation"))
            if self.dissolves:
                rows[13] = (v("dissolving"), v("disso_range"), v("disso_dissolve_range"), v("disso_hardness"))
                rows[14] = (*_colour(v("disso_color"))[:3] * v("disso_exposure"), v("disso_noise_intensity"))
                rows[15] = (*_colour(v("disso_color_2"))[:3] * v("disso_exposure"), v("disso_color_offset"))
                rows[16] = (v("disso_alpha_fade"), v("disso_distortion_str"), v("disso_noise_speed_u") * time,
                            v("disso_noise_speed_v") * time)
                rows[17] = (v("dissolve_tex_scale_u"), v("dissolve_tex_scale_v"),
                            v("dissolve_tex_offset_u") + v("dissolve_tex_speed_u") * time,
                            v("dissolve_tex_offset_v") + v("dissolve_tex_speed_v") * time)
        elif self.kind == FRESNEL:
            colour, base = _colour(v("a_color")), v("a_fresnel_basereflectfraction")
            rows[1] = (v("a_brightness"), colour[3], v("a_fresnel_exponent"), 1.0 - base)
            rows[2] = (base, v("a_fresnel_invert"), v("a_vertex_alpha_value"), alpha_mtl)
            rows[3] = (v("a_scalar_u"), v("a_scalar_v"), v("a_speed_u") * time, v("a_speed_v") * time)
            rows[5] = colour
        elif self.kind == FIREWORK:
            colour, steps = _colour(v("color")), max(v("firestep"), 1e-4)
            hop = np.floor((v("firespeed") * time) % 1.0 * steps) / steps
            rows[1] = (hop, v("brightness"), v("subFre"), v("steplength"))
            rows[2] = (v("colorstep"), colour[3], alpha_mtl, 0.0)
            rows[3] = (v("tint"), v("tint") * 0.5, v("speedx") * time, v("speedy") * time)
            rows[5] = colour  # rows[15]: the view's size in pixels, set when drawn (effect_render)
        elif self.kind == DISSOLVE:
            rows[1] = (v("dissolving"), v("disso_range"), v("ColorIntensity"), v("alpha") * alpha_mtl)
            rows[2] = (v("DissolveTexTrans"), 0.0, 0.0, 0.0)
            rows[3] = _colour(v("disso_color"))
            rows[4] = _colour(v("disso_color_2"))
            rows[5] = _colour(v("MainColor"))
        elif self.kind == DISSOLVE_UV:
            rows[1] = (v("a_dissolve_str"), v("a_direction"), v("a_dissolve"), v("a_dissolve_edge"))
            rows[2] = (v("a_dissolve_scalar_u"), v("a_dissolve_scalar_v"), (v("a_dissolve_speed_u") * time) % 1.0,
                       (v("a_dissolve_speed_v") * time) % 1.0)
            rows[3] = _colour(v("a_edge_color"))
            rows[4] = (v("a_brightness"), alpha_mtl, 0.0, 0.0)
            rows[5] = _colour(v("a_main_color"))
        elif self.kind in (ALPHA_MASK, COMPLEX):
            slid = (v("u_speed") * time, v("v_speed") * time)
            slid_mask = (v("u_speed1") * time, v("v_speed1") * time)
            if self.kind == ALPHA_MASK:
                base = (v("u_scale"), v("v_scale"), v("u_offset"), v("v_offset"))
                mask, light = (v("u_scale1"), v("v_scale1"), 0.0, 0.0), (-0.5, 0.5)
            else:
                base, mask, light = v("BaseTexTrans"), v("MaskTexTrans"), (0.5, -0.5)
                rows[6] = (v("noise_scalar_u"), v("noise_scalar_v"), v("tex_noise_speedx") * time,
                           v("tex_noise_speedy") * time)
                # without a dissolve picture there is nothing to cut by
                rows[7] = (v("tex_noise_str"), v("dissolving"), v("disso_range"), float(self.textures[3][0] is not None))
                rows[8] = v("DissolveTexTrans")
                rows[9] = (*_colour(v("disso_color"))[:3], v("disso_distortion_str"))
                rows[10] = _colour(v("disso_color_2"))
            rows[1] = (*_colour(v("tint_color"))[:3], v("emissive"))
            rows[2] = (base[0], base[1], base[2] + slid[0], base[3] + slid[1])
            rows[3] = (mask[0], mask[1], mask[2] + slid_mask[0], mask[3] + slid_mask[1])
            rows[4] = (v("alpha") * alpha_mtl, v("threshold"), v("change_color_bright"), 0.0)
            rows[5] = (*light, 0.0, 0.0)  # which way the light picture is looked up from the normal
        elif self.kind == ICE:
            slid = time / 20.0
            rows[1] = v("u_main_color")
            rows[2] = (v("_ScaleX"), v("_ScaleY"), -v("_SpeedX") * slid, -v("_SpeedY") * slid)
            rows[3] = (*v("IceSocketPosition")[:3], v("IceRadius"))  # read per corner (effect_render)
            rows[4] = (v("IceSoftness"), v("_AlphaMul") * alpha_mtl, v("Tex1Tilling"), v("MatCapAlpha"))
            rows[5] = (v("MatCapBrightness"), v("MatCapSaturation"), v("MatCapMapPower"), v("MatCapMipMap"))
            rows[6] = v("RimColor")
            rows[7] = (v("RimWidth"), v("OutlineStrength"), v("TotalAlpha"), v("MinAlpha"))
            rows[8] = (v("ColorGradingIntensity"), 0.0, 0.0, 0.0)
        elif self.kind == FIRE:
            colour = _colour(v("color"))
            rows[1] = (v("fre_exponent"), colour[3] * alpha_mtl, 0.0, 0.0)
            rows[2] = (v("fre_tile_u"), v("fre_tile_v"), v("fre_x") * time, v("fre_y") * time)
            rows[3] = colour
            rows[5] = _colour(v("fre_color"))
        elif self.kind in (GHOST, FLOW):
            rows[1] = (v("_Power"), v("_Intensity"), v("_FadeDistanceIntensity"), v("_FadePower"))
            rows[6] = _colour(v("_RimColor"))
            if self.kind == GHOST:
                rows[2] = (v("_Opacity") * alpha_mtl, v("_StaticHeight"), 0.0, 0.0)
                rows[5] = _colour(v("_MainColor"))
            else:  # it reads no AlphaMtl; without both pictures no light runs (an estimate, as on props: fx_data)
                runs = all(path for path, _repeats in self.textures[1:])
                rows[2] = (v("_Opacity"), 0.0, v("FlowLightIntensity") if runs else 0.0, 0.0)
                rows[3] = (v("FlowLightSpeedU") * time, v("FlowLightSpeedV") * time, v("FlowLightNoiseTillingU"),
                           v("FlowLightNoiseTillingV"))
                rows[5] = _colour(v("MainColor"))
        return rows


def for_part(read, part) -> EffectShading | None:
    """The shading of a mesh part from its model's material, or None when its shader isn't one ported here."""
    found = read_material(read, part.gim)
    if found is None:
        return None
    technique, params, macros = found
    kind = kind_of(technique)
    if kind == PLAIN:
        return None
    return EffectShading(kind, part, params, macros, technique_stem(technique) in INVERTED_TRAILS)


__all__ = ["EffectShading", "for_part", "kind_of", "read_material", "technique_stem", "unshown", "UNSHOWN",
           "TECHNIQUES", "TEXTURES", "ROWS", "PLAIN", "TRAIL", "NOISE", "CLAMP", "MASK", "ADVANCED", "FRESNEL", "FIREWORK", "DISSOLVE", "SEQUENCE",
           "SEQUENCE_NOISE", "TRAIL01", "PAINT", "CLAMP_NOISE", "DISSOLVE_UV", "ALPHA_MASK", "COMPLEX", "ICE",
           "INVERTED_TRAILS"]
