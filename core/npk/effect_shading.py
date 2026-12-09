"""
How an effect's mesh parts (core.npk.sfx_effects.MeshPart) are shaded, after the game's effect shaders: the
technique in the part's .mtg picks one; our own short versions of them are gui.widgets.effect_render's
MESH_PIXEL_SHADER. Here: which one a part uses, its pictures and its values at a time, packed for that shader.

A value is the effect node's own (a keyframe over the node's life) when it has one, else the material's ParamTable,
else the shader's default. Those shaders also move pictures by the game's clock: here the effect's own time.
Read from the shader files (the summaries below), not guessed; vertex colours are not read (taken as white).

- harry_trail02: a mask (TrailTexture2D) slides along the mesh's V by TrailOffset, so a ribbon sweeps out over its
  node's life; the main picture is bent by two noise pictures and tinted (MainColor x ColorIntensity).
- harry_tex_noise: the main picture scrolls, wobbled by a noise picture, faded by a mask (Tex2).
- harry_uv_clamp: one picture, not repeating, tinted.
- harry_masktex: a scrolling picture faded by a scrolling mask (its blue).
- harry_fresnel: shows towards its edges (or away from them, inverted); the edge is worked out per corner from the
  mesh's normals (effect_render puts it in the corner's alpha, as these meshes carry no normals to the GPU).
- harry_firework: a picture laid over the screen (not the mesh: Tex0 at the pixel's screen place, repeated tint by
  tint/2 times, scrolled by speedx/speedy), hopping firestep times a cycle firespeed times a second; it shows where
  its picture's red, squared, passes steplength, in colorstep steps, towards the mesh's edges (less subFre). Read
  from its compiled shader and the table of what feeds each value (shd/shader_dump); the one step of speedx's
  value not decoded is taken as plain (speedx is 0 in the effects seen).
- simple_dissolve: a tinted picture (Tex0 x MainColor x ColorIntensity) shown where its dissolve picture's red
  (TexDissolveShape, its UV times DissolveTexTrans) is below dissolving, edged by disso_color / disso_color_2 over
  disso_range: Serpent's Sovereign's red paper-cut (a 20 x 20 plane dissolving to mask_22's pattern), a solid red
  square when drawn plain. Its alpha is the effect node's "alpha" (the model's, fed in as the vertex alpha).
- fx_advanced (the newer effects): a picture moved and turned, a mask, a second picture blended in, both wobbled
  by a noise picture (DISTORTION_ENABLE, BASE_TEX2_ENABLE in the material's ShaderMacro). Its dissolve, fresnel,
  vertex wobble, normal map and colour shifts are left out (with their default values the dissolve changes nothing).
"""

from __future__ import annotations

import ntpath
import re
import xml.etree.ElementTree as ET

import numpy as np

PLAIN, TRAIL, NOISE, CLAMP, MASK, ADVANCED, FRESNEL, FIREWORK, DISSOLVE = range(9)
TECHNIQUES = {
    "harry_trail02": TRAIL,
    "harry_tex_noise": NOISE,
    "harry_uv_clamp": CLAMP,
    "harry_masktex": MASK,
    "fx_advanced": ADVANCED,
    "harry_fresnel": FRESNEL,
    "harry_firework": FIREWORK,
    "simple_dissolve": DISSOLVE,
}
# Effect shaders not ported whose look a plain picture can't stand in for (drawn plain they would be solid sheets,
# as harry_firework turned Frosted Plumes' branch white before it was ported): their parts are left out
UNSHOWN: set = set()
ROWS = 16  # float4 rows in the shader's values (MESH_PIXEL_SHADER's cbuffer)

WHITE = (1.0, 1.0, 1.0, 1.0)
DEFAULTS = {
    TRAIL: {
        "TrailLength": 0.5, "TrailOffset": 0.7, "TrailIntensity_U": 0.0, "TrailIntensity_V": 0.0,
        "DistortionIntensity": 0.2, "ColorIntensity": 1.5, "AlphaIntensity": 1.0,
        "DistortionTiling_U": 1.0, "DistortionTiling_V": 1.0, "DistortionOffset_U": 0.0, "DistortionOffset_V": 0.0,
        "DistortionSpeed_U": 0.0, "DistortionSpeed_V": 0.0, "MainTiling": 1.0, "MainOffset": 0.0, "MainSpeed": 0.0,
        "MainColor": WHITE,
    },
    NOISE: {
        "tex_speedx": 0.0, "tex_speedy": 0.0, "tex_noise_str": 0.0, "tex_scalar_u": 1.0, "tex_scalar_v": 1.0,
        "tex_noise_speedx": 0.0, "tex_noise_speedy": 0.0, "brightness": 1.0, "tex_offset_u": 0.0,
        "tex_offset_v": 0.0, "noise_scalar_u": 1.0, "noise_scalar_v": 1.0, "color": WHITE,
    },
    CLAMP: {
        "uv_offset_u": 0.0, "uv_offset_v": 0.0, "uv_scalar_u": 1.0, "uv_scalar_v": 1.0, "brightness": 1.0,
        "color": WHITE,
    },
    MASK: {
        "a_mask_scale_u": 1.0, "a_mask_scale_v": 1.0, "a_mask_offset_u": 0.0, "a_mask_offset_v": 0.0,
        "a_mask_speed_u": 0.0, "a_mask_speed_v": 0.0, "a_brightness": 1.0, "a_tex_scale_u": 1.0,
        "a_tex_scale_v": 1.0, "a_tex_offset_u": 0.0, "a_tex_offset_v": 0.0, "a_tex_speed_u": 0.0,
        "a_tex_speed_v": 0.0, "a_color": WHITE,
    },
    ADVANCED: {
        "tint_color": WHITE, "emissive": 1.0, "base_tex_tile_u": 1.0, "base_tex_tile_v": 1.0,
        "base_tex_offset_u": 0.0, "base_tex_offset_v": 0.0, "base_tex_rotation": 0.0, "u_speed": 0.0,
        "v_speed": 0.0, "alpha": 1.0, "mask_tex_scale_u": 1.0, "mask_tex_scale_v": 1.0, "mask_tex_offset_u": 0.0,
        "mask_tex_offset_v": 0.0, "mask_tex_rotation": 0.0, "u_speed1": 0.0, "v_speed1": 0.0, "threshold": 2.0,
        "noise_scalar_u": 1.0, "noise_scalar_v": 1.0, "tex_noise_speedx": 0.0, "tex_noise_speedy": 0.0,
        "tex_noise_str": 0.0, "distortion_base_str": 1.0, "distortion_mask_str": 1.0,
        "distortion_tex_rotation": 0.0, "distortion_mask_scale_u": 1.0, "distortion_mask_scale_v": 1.0,
        "distortion_mask_speed_u": 0.0, "distortion_mask_speed_v": 0.0, "distortion_mask_rotation": 0.0,
        "base2_blend_mode": 0.0, "base2_blend_strength": 1.0, "base2_tex_rotation": 0.0, "base2_tex_tile_u": 1.0,
        "base2_tex_tile_v": 1.0, "base2_offset_u": 0.0, "base2_offset_v": 0.0, "base2_u_speed": 0.0,
        "base2_v_speed": 0.0, "tint_color_2": WHITE, "uv_clamp_u": 0.0, "uv_clamp_v": 0.0,
    },
    FRESNEL: {
        "a_fresnel_exponent": 1.0, "a_vertex_alpha_value": 0.0, "a_brightness": 1.0, "a_speed_u": 0.0,
        "a_speed_v": 0.0, "a_scalar_u": 1.0, "a_scalar_v": 1.0, "a_fresnel_basereflectfraction": 0.04,
        "a_fresnel_invert": 0.0, "a_color": WHITE,
    },
    FIREWORK: {
        "colorstep": 5.0, "speedx": 0.0, "speedy": -0.5, "tint": 4.0, "steplength": 0.15, "firestep": 6.0,
        "firespeed": 2.0, "brightness": 1.0, "subFre": 0.5, "color": (1.0, 0.1620294, 0.1620294, 1.0),
    },
    DISSOLVE: {
        "MainColor": WHITE, "ColorIntensity": 1.0, "dissolving": 1.0, "disso_range": 0.0,
        "disso_color": WHITE, "disso_color_2": (1.0, 1.0, 0.0, 1.0), "DissolveTexTrans": 1.0, "alpha": 1.0,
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
               ("BaseTex2", True)),
    FRESNEL: (("Tex0", True),),
    FIREWORK: (("Tex0", True),),
    DISSOLVE: (("Tex0", True), ("TexDissolveShape", True)),
}
SWITCHES = ("DISTORTION_ENABLE", "BASE_TEX2_ENABLE", "UV_CLAMP_ENABLE")  # fx_advanced's macros used here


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

    def __init__(self, kind: int, part, params: dict | None = None, macros: dict | None = None):
        self.kind = kind
        self.opacity = 1.0  # the material's AlphaVal / 255 (set by the caller that reads the model's material)
        params, macros = dict(params or {}), dict(macros or {})
        macros.update(getattr(part, "macros", {}) or {})
        strings = dict(getattr(part, "strings", {}) or {})
        self.curves = dict(getattr(part, "curves", {}) or {})
        self.alpha_curve = getattr(part, "alpha", None)
        self.textures = []
        for name, repeats in TEXTURES[kind]:
            path = strings.get(name) or params.get(name)
            self.textures.append(((path or "").replace("/", "\\") or None, repeats))
        self.fixed = {}
        for name, default in DEFAULTS.get(kind, {}).items():
            values = _floats(params.get(name)) if name in params else []
            if isinstance(default, tuple):
                self.fixed[name] = np.array(values[:4], float) if len(values) >= 4 else np.array(default, float)
            else:
                self.fixed[name] = values[0] if values else float(default)
        self.switches = [1.0 if str(macros.get(name, "0")) not in ("0", "", "false", "False") else 0.0
                         for name in SWITCHES]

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

    def uniforms(self, phase: float, time: float) -> np.ndarray:
        rows = np.zeros((ROWS, 4), np.float32)
        v = lambda name: self.value(name, phase)  # noqa: E731
        alpha_mtl = float(np.clip(self.alpha_curve.at(phase)[0], 0.0, 1.0)) if self.alpha_curve else 1.0
        alpha_mtl *= self.opacity
        rows[0] = (self.kind, *self.switches)
        if self.kind == TRAIL:
            rows[1] = (v("TrailLength"), v("TrailOffset"), v("TrailIntensity_U"), v("TrailIntensity_V"))
            rows[2] = (v("DistortionIntensity"), v("ColorIntensity"), v("AlphaIntensity"), alpha_mtl)
            rows[3] = (v("DistortionTiling_U"), v("DistortionTiling_V"),
                       v("DistortionOffset_U") + v("DistortionSpeed_U") * time,
                       v("DistortionOffset_V") + v("DistortionSpeed_V") * time)
            main = v("MainOffset") + v("MainSpeed") * time
            rows[4] = (v("MainTiling"), v("MainTiling"), main, main)
            rows[5] = _colour(v("MainColor"))
        elif self.kind == NOISE:
            colour = _colour(v("color"))
            rows[1] = (v("tex_noise_str"), v("brightness"), colour[3], alpha_mtl)
            rows[2] = (v("tex_scalar_u"), v("tex_scalar_v"), v("noise_scalar_u"), v("noise_scalar_v"))
            rows[3] = (v("tex_noise_speedx") * time, v("tex_noise_speedy") * time,
                       v("tex_speedx") * time + v("tex_offset_u"), v("tex_speedy") * time + v("tex_offset_v"))
            rows[5] = colour
        elif self.kind == CLAMP:
            colour = _colour(v("color"))
            rows[1] = (v("brightness"), colour[3], alpha_mtl, 0.0)
            rows[2] = (v("uv_scalar_u"), v("uv_scalar_v"), v("uv_offset_u"), v("uv_offset_v"))
            rows[5] = colour
        elif self.kind == MASK:
            rows[1] = (v("a_brightness"), alpha_mtl, 0.0, 0.0)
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
            rows[12] = (v("uv_clamp_u"), v("uv_clamp_v"), 0.0, 0.0)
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
        return rows


def for_part(read, part) -> EffectShading | None:
    """The shading of a mesh part from its model's material, or None when its shader isn't one ported here."""
    found = read_material(read, part.gim)
    if found is None:
        return None
    technique, params, macros = found
    kind = kind_of(technique)
    return EffectShading(kind, part, params, macros) if kind != PLAIN else None


__all__ = ["EffectShading", "for_part", "kind_of", "read_material", "technique_stem", "unshown", "UNSHOWN", "TECHNIQUES", "TEXTURES", "ROWS",
           "PLAIN", "TRAIL", "NOISE", "CLAMP", "MASK", "ADVANCED", "FRESNEL", "FIREWORK", "DISSOLVE"]
