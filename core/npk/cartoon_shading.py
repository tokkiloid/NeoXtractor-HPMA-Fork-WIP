"""
Harry Potter: Magic Awakened's cartoon materials (clothes, hair, skin, eyes, pets): the switches, numbers and textures a
material gives its shader. The shading itself is in gui/widgets/cartoon_render.py.
"""

from __future__ import annotations

import re

from core.npk.sfx_effects import ADDITIVE_MODES, SOLID_MODE

# The shaders that share one lighting model, and the switches only some of them have. Ice (simple_ice) has its own
# (ICE_DEFAULTS), and so has fur (FUR_DEFAULTS); the rest are not ported.
FACE_SHADERS = ("cartoon_face", "cartoon_eye", "cartoon_eyebrow")
# cartoon_cloth_ice (a second ice layer) and cartoon_cloth_aniso (a rainbow sparkle; no emission switch) are
# cartoon_cloth's lighting with something over it: only the lighting is ported
CLOTH_SHADERS = ("cartoon_cloth", "cartoon_cloth_v2", "cartoon_cloth_ice", "cartoon_cloth_aniso")
PET_SHADERS = ("cartoon_monster", "simple_cartoon")  # lit exactly as cartoon
SHADERS = ("cartoon", "cartoon_hair", *PET_SHADERS, *CLOTH_SHADERS, *FACE_SHADERS)
SWITCH_SHADERS = {
    "FLOW_LIGHT_ENABLE": ("cartoon", "cartoon_hair", *PET_SHADERS, *CLOTH_SHADERS),
    "EMISSION_ENABLE": tuple(shader for shader in CLOTH_SHADERS if shader != "cartoon_cloth_aniso"),
    "ENABLE_FRESNEL_LIGHTING": ("cartoon",),
    "SHADOWMASK_ENABLE": FACE_SHADERS,
}

# What a material leaves out (the same in all of them)
DEFAULTS = {
    "MainColor": (1.0, 1.0, 1.0, 1.0),
    "BaseColor": (1.0, 1.0, 1.0, 1.0),
    "LightColor": (0.96, 0.96, 0.96, 0.0),
    "LightDirOffset": 1.0,
    "DiffuseColor": (0.42, 0.4, 0.43, 1.0),
    "DiffuseSmooth": 0.01,
    "DiffuseWidth": 0.5,
    "EdgelightSmooth": 0.7,
    "EdgeLightWidth": 0.4,
    "EdgelightIntensity": 1.0,
    "SpecularPower": 1.0,
    "SpecularIntensity": 1.0,
    "SpecularColorTint": (1.0, 1.0, 1.0, 1.0),
    "MaskAreaControl": 1.0,
    "FlowLightSpeedU": 0.1,
    "FlowLightSpeedV": 0.1,
    "FlowLightNoiseTilling": 2.0,
    "FlowLightColor": (1.0, 1.0, 1.0, 1.0),
    "FlowLightIntensity": 1.0,
    "FlowMaskTexSpeedU": 0.0,
    "FlowMaskTexSpeedV": 0.0,
    "FlowMaskTexNoiseIntensity": 0.0,
    "FlowMaskTexTiling": 1.0,
    "FresnelPower": 1.0,
    "FresnelIntensity": 1.0,
    "FresnelColor": (1.0, 1.0, 1.0, 1.0),
    "FaceShadowColor": (0.9, 0.9, 0.9, 1.0),
    "FaceShadowU": 0.41,
    "FaceShadowV": 0.602,
    "FaceShadowPow": 10.0,
    "FaceShadowFactor": 30.0,
    "FaceShadowOffset": 0.0,
    "FaceShadowSolf": 0.005,
    "IsHightLevelModel": 0.0,
    "EarShadowUV": (0.3688, 0.5, 0.54, 0.739),
    "NeckShadowUV": (0.71, 0.85, 0.004, 0.1),
    "NeckShadow_Male": 0.0,
}
for _channel, _intensity in zip("RGBA", (1.0, 0.0, 0.0, 0.0)):
    DEFAULTS[f"Emission{_channel}UVScale"] = 1.0
    DEFAULTS[f"Emission{_channel}Intensity"] = _intensity
    DEFAULTS[f"Emission{_channel}Color"] = (1.0, 1.0, 1.0, 1.0)

# Each texture and the switch that turns it on. Without its first three a part would look wrong, so it keeps the
# plain look; the others are only added light.
SWITCHES = {
    "ShadowTex": "AO_MAP_ENABLE",
    "MaskTex": "MASK_MAP_ENABLE",
    "RampTex": "RAMP_MAP_ENABLE",
    "FlowLightMaskTex": "FLOW_LIGHT_ENABLE",
    "FlowLightNoiseTex": "FLOW_LIGHT_ENABLE",
    "EmissionTex": "EMISSION_ENABLE",
}
REQUIRED = ("ShadowTex", "MaskTex", "RampTex")

# The ice shader (simple_ice): its defaults, and its textures with the cartoon slot each borrows and the game's own
# default (without the first two, REQUIRED ones, the ice keeps the plain look)
ICE = "simple_ice"
ICE_DEFAULTS = {
    "u_main_color": (1.0, 1.0, 1.0, 1.0),
    "_ScaleX": 1.0,
    "_ScaleY": 1.0,
    "_SpeedX": 0.0,
    "_SpeedY": 0.0,
    "_AlphaMul": 1.0,
    "IceSocketPosition": (0.0, 0.0, 0.0, 0.0),
    "IceRadius": 5.0,
    "IceSoftness": 0.2,
    "Tex1Tilling": 1.0,
    "MatCapAlpha": 0.1,
    "MatCapBrightness": 1.0,
    "MatCapSaturation": 1.0,
    "MatCapMapPower": 0.6,
    "MatCapMipMap": 0.0,
    "RimWidth": 1.0,
    "RimColor": (1.0, 1.0, 1.0, 1.0),
    "OutlineStrength": 0.6,
    "TotalAlpha": 0.2,
    "MinAlpha": 0.0,
    "ColorGradingIntensity": 1.0,
}
ICE_TEXTURES = {
    "Tex2": ("ShadowTex", "shader\\texture\\lut_gamma2_2_ice.png"),  # the colour grading table
    "Tex3": ("MaskTex", "shader\\texture\\matcap_06.tga"),  # the shine
    "Tex1": ("FlowLightNoiseTex", "shader\\texture\\normal_crystal.tga"),  # the bumps (a wrapping slot)
}
# The fur shader (cartoon_fur): shells over the surface, pushed out along the normal and thinned by a noise texture
# (no default; it borrows a wrapping cartoon slot). The colour is the part's own.
FUR = "cartoon_fur"
FUR_SHELLS = 6
FUR_DEFAULTS = {
    "FurClipEnable": 0.0,
    "FurClipBlendZEnable": 1.0,
    "FurAlphaBlendZCut": 0.5,
    "FurAlphaCut": 0.5,
    "FurDensity": 0.2,
    "FurSharp": 0.2,
    "FurLengthGap": 0.15,
    "FurDirX": 0.0,
    "FurDirY": -1.0,
    "FurDirZ": 0.0,
    "FurWeight": 1.0,
    "FurMask": 1.0,
    "FurAlpha": 1.0,
    "AOColor": (0.5, 0.5, 0.5, 1.0),
    "SHoffset": 0.15,
    "SHadd": 0.45,
    "FurAO": 1.0,
    "FresnelPow": 1.0,
    "FresnelLV": 1.0,
    "NearDistance": 8.0,
    "NearFurdensity": 1.0,
    "NearFurSharpScale": 1.0,
    "NearFurLengthGapScale": 1.0,
    "LightDirOffset": 1.0,
    "DiffuseSmooth": 0.01,
    "DiffuseWidth": 0.5,
    "DiffuseColor": (0.42, 0.4, 0.43, 1.0),
    "LightColor": (0.96, 0.96, 0.96, 0.0),
    "ManualLightmapIntensity": 0.0,
}
FUR_TEXTURES = {"NoiseTex": ("FlowLightNoiseTex", None)}

# The effect shaders some pieces use, one kind each: their defaults and pictures, with the cartoon slot each borrows.
# Tex0 is bound again in a wrapping slot, as these pictures scroll. Unbound slots are white.
FX = "fx"
FX_NOISE, FX_MASK, FX_FRESNEL, FX_FIRE, FX_ALPHA_MASK, FX_DISSOLVE, FX_GHOST, FX_FIREWORK, \
    FX_FLOW, FX_ADVANCED, FX_TEXT, FX_PAINT, FX_CLAMP = range(1, 14)
FX_KINDS = {
    "harry_tex_noise": FX_NOISE,
    "harry_tex_noise_q": FX_NOISE,  # the same sums
    "harry_masktex": FX_MASK,
    "harry_fresnel": FX_FRESNEL,
    "harry_fire_common": FX_FIRE,
    "alpha_mask": FX_ALPHA_MASK,
    "simple_dissolve": FX_DISSOLVE,
    "fx_ghost_fade": FX_GHOST,
    "harry_firework": FX_FIREWORK,
    "fx_flow_anim": FX_FLOW,
    "fx_advanced": FX_ADVANCED,
    "fx_text_anim": FX_TEXT,
    "harry_firework_paint": FX_PAINT,
    "harry_uv_clamp": FX_CLAMP,  # one tinted picture (Soaring Magic Summit's paper plane)
}
_WHITE = (1.0, 1.0, 1.0, 1.0)
FX_DEFAULTS = {
    FX_NOISE: {
        "tex_speedx": 0.0, "tex_speedy": 0.0, "tex_noise_str": 0.0, "tex_scalar_u": 1.0, "tex_scalar_v": 1.0,
        "tex_noise_speedx": 0.0, "tex_noise_speedy": 0.0, "brightness": 1.0, "tex_offset_u": 0.0,
        "tex_offset_v": 0.0, "noise_scalar_u": 1.0, "noise_scalar_v": 1.0, "color": _WHITE,
    },
    FX_CLAMP: {
        "uv_offset_u": 0.0, "uv_offset_v": 0.0, "uv_scalar_u": 1.0, "uv_scalar_v": 1.0, "brightness": 1.0,
        "color": _WHITE,
    },
    FX_MASK: {
        "a_mask_scale_u": 1.0, "a_mask_scale_v": 1.0, "a_mask_offset_u": 0.0, "a_mask_offset_v": 0.0,
        "a_mask_speed_u": 0.0, "a_mask_speed_v": 0.0, "a_brightness": 1.0, "a_tex_scale_u": 1.0,
        "a_tex_scale_v": 1.0, "a_tex_offset_u": 0.0, "a_tex_offset_v": 0.0, "a_tex_speed_u": 0.0,
        "a_tex_speed_v": 0.0, "a_color": _WHITE,
    },
    FX_FRESNEL: {
        "a_fresnel_exponent": 1.0, "a_vertex_alpha_value": 0.0, "a_brightness": 1.0, "a_speed_u": 0.0,
        "a_speed_v": 0.0, "a_scalar_u": 1.0, "a_scalar_v": 1.0, "a_fresnel_basereflectfraction": 0.04,
        "a_fresnel_invert": 0.0, "a_color": _WHITE,
    },
    FX_FIRE: {
        "fre_x": 0.0, "fre_y": 0.0, "fre_exponent": 2.0, "fre_tile_u": 1.0, "fre_tile_v": 1.0,
        "fre_color": (1.0, 0.4125426, 0.0, 1.0), "color": _WHITE,
    },
    FX_ALPHA_MASK: {
        "emissive": 1.0, "u_speed": 0.0, "v_speed": 0.0, "u_offset": 0.0, "v_offset": 0.0, "u_speed1": 0.0,
        "v_speed1": 0.0, "u_scale": 1.0, "v_scale": 1.0, "u_scale1": 1.0, "v_scale1": 1.0, "alpha": 1.0,
        "tint_color": _WHITE, "change_color_bright": 0.0, "threshold": 2.0,
    },
    FX_DISSOLVE: {
        "MainColor": _WHITE, "ColorIntensity": 1.0, "dissolving": 1.0, "disso_range": 0.0,
        "disso_color": _WHITE, "disso_color_2": (1.0, 1.0, 0.0, 1.0), "DissolveTexTrans": 1.0,
    },
    FX_GHOST: {
        "_MainColor": _WHITE, "_RimColor": _WHITE, "_Power": 1.0, "_Intensity": 1.0,
        "_FadeDistanceIntensity": 1.0, "_FadePower": 1.0, "_Opacity": 1.0, "_StaticHeight": 0.0,
    },
    FX_FIREWORK: {
        "colorstep": 5.0, "speedx": 0.0, "speedy": -0.5, "tint": 4.0, "steplength": 0.15, "firestep": 6.0,
        "firespeed": 2.0, "brightness": 1.0, "subFre": 0.5, "color": (1.0, 0.1620294, 0.1620294, 1.0),
    },
    FX_FLOW: {
        "MainColor": _WHITE, "FlowLightSpeedU": 0.1, "FlowLightSpeedV": 0.1, "FlowLightNoiseTillingU": 1.0,
        "FlowLightNoiseTillingV": 1.0, "FlowLightIntensity": 1.0, "_RimColor": _WHITE, "_Power": 1.0,
        "_Intensity": 1.0, "_FadeDistanceIntensity": 1.0, "_FadePower": 1.0, "_Opacity": 1.0, "_StaticHeight": 0.0,
    },
    # Its main parts, as on an effect's meshes (core.npk.effect_shading.ADVANCED); its second picture, fresnel and
    # dissolve are left out (a prop's dissolve does nothing at the values the materials have)
    FX_ADVANCED: {
        "tint_color": _WHITE, "emissive": 1.0, "base_tex_tile_u": 1.0, "base_tex_tile_v": 1.0,
        "base_tex_offset_u": 0.0, "base_tex_offset_v": 0.0, "base_tex_rotation": 0.0, "u_speed": 0.0,
        "v_speed": 0.0, "alpha": 1.0, "mask_tex_scale_u": 1.0, "mask_tex_scale_v": 1.0, "mask_tex_offset_u": 0.0,
        "mask_tex_offset_v": 0.0, "u_speed1": 0.0, "v_speed1": 0.0, "threshold": 2.0,
        "noise_scalar_u": 1.0, "noise_scalar_v": 1.0, "tex_noise_speedx": 0.0, "tex_noise_speedy": 0.0,
        "tex_noise_str": 0.0, "distortion_base_str": 1.0,
    },
    # Writing in the air (the papers of Botanist's Overcoat): a sheet of words, each turning a little in its cell
    FX_TEXT: {
        "GridRowNum": 6.0, "GridColNum": 6.0, "TextScale": 0.8, "RotateAngle": 20.0, "RotateSpeed": 0.5,
        "WaveScale": 0.01, "ColorLerp": 0.8, "NoiseTiling": 1.0, "NoiseScale": 0.01, "NoiseSpeed": 0.1,
        "TextAlpha": 1.0, "TrailingAlpha": 0.2, "ShowUpSolfScale": 0.01, "ShowUpScale": 1.0, "RotateRandSeed": 1.0,
        "MainColor": _WHITE, "SecondColor": (1.0, 0.0, 0.0, 1.0),
    },
}
FX_DEFAULTS[FX_PAINT] = FX_DEFAULTS[FX_MASK]
FX_TEXTURES = {
    FX_NOISE: {"Tex0": "FlowLightMaskTex", "Tex1": "FlowLightNoiseTex", "Tex2": "EmissionTex"},
    FX_MASK: {"Tex0": "FlowLightMaskTex", "Tex1": "FlowLightNoiseTex"},
    FX_FRESNEL: {"Tex0": "FlowLightMaskTex"},
    FX_FIRE: {"Tex0": "FlowLightMaskTex", "Tex_fre": "FlowLightNoiseTex"},
    FX_ALPHA_MASK: {"Tex0": "FlowLightMaskTex", "TexFadeout": "ShadowTex", "LightMapADD": "MaskTex"},
    FX_DISSOLVE: {"Tex0": "FlowLightMaskTex", "TexDissolveShape": "FlowLightNoiseTex"},
    FX_GHOST: {"Tex0": "FlowLightMaskTex"},
    FX_FIREWORK: {"Tex0": "FlowLightMaskTex"},
    FX_FLOW: {"Tex0": "FlowLightMaskTex", "FlowLightNoiseTex": "FlowLightNoiseTex", "FlowLightMaskTex": "EmissionTex"},
    FX_ADVANCED: {"BaseTex": "FlowLightMaskTex", "DistortionNoiseTex": "FlowLightNoiseTex", "MaskTex": "EmissionTex"},
    FX_TEXT: {"Tex0": "FlowLightMaskTex", "NoiseTex": "FlowLightNoiseTex"},
    FX_PAINT: {"Tex0": "FlowLightMaskTex", "Tex1": "FlowLightNoiseTex"},
    FX_CLAMP: {"Tex0": "FlowLightMaskTex"},
}
# TransparentMode of the clothes that fade by their picture (one outfit has 4 for girls and 6 for boys: 65_youling)
FADING_MODES = ("4", "6")
# TransparentMode of the effect pieces: 5 adds light, 1 is solid. The edge shader stays a glow in mode 1, as its middle
# is empty (approximate)
FX_GLOW_MODES = ("5",)
FX_SOLID_MODES = ("1", SOLID_MODE)
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def _value(name: str, value):
    """A setting as its default's type (a number or a tuple of numbers), or None when it is not one."""
    default = DEFAULTS[name]
    if isinstance(value, (int, float)):
        numbers = [float(value)]
    elif isinstance(value, (list, tuple)):
        try:
            numbers = [float(v) for v in value]
        except (TypeError, ValueError):
            return None
    else:
        numbers = [float(v) for v in _NUMBER.findall(str(value))]
    if isinstance(default, tuple):
        return tuple(numbers) if len(numbers) == len(default) else None
    return numbers[0] if len(numbers) == 1 else None


def with_look(shading: dict | None, look) -> dict | None:
    """
    An effect-shaded part as an effect's Model node draws it (sfx_effects.node_look): the node's pictures, values,
    TransparentMode (5 adds light, 0 keeps the material's, others blend), opacity and fade over the material's.
    """
    if shading is None or shading["shader"] != FX or not look:
        return shading
    mode, pictures, values, opacity, fade = look
    kind = shading["kind"]
    textures = dict(shading["textures"])
    textures.update((name, path) for name, path in pictures if name in FX_TEXTURES[kind])
    own = dict(shading["values"])
    for name, value in values:
        default = FX_DEFAULTS[kind].get(name)
        if default is None:
            continue
        if isinstance(default, tuple) and isinstance(value, tuple) and len(value) == len(default):
            own[name] = value
        elif not isinstance(default, tuple) and not isinstance(value, tuple):
            own[name] = float(value)

    # as an effect mesh's node (sfx_effects.follow_material): mode 0 keeps the material's, 5 adds light, 2 blends
    glows = shading.get("glows", False) if mode == "0" else mode in ADDITIVE_MODES
    solid = shading.get("solid", False) if mode == "0" else mode == SOLID_MODE
    return dict(shading, textures=textures, values=own, glows=glows, solid=solid, opacity=float(opacity), fade=fade)


def with_settings(shading: dict | None, settings: dict) -> dict | None:
    """A copy of a material's shading with other settings or textures ({name: value}, as a recolour gives them)."""
    if shading is None:
        return None
    values, textures = dict(shading["values"]), dict(shading["textures"])
    for name, value in settings.items():
        if name in DEFAULTS:
            parsed = _value(name, value)
            if parsed is not None:
                values[name] = parsed
        elif name in SWITCHES and isinstance(value, str) and value:
            textures[name] = value.replace("/", "\\")
    return dict(shading, values=values, textures=textures)


# The game's plain material (<ModelNormalTech>::TNoShader) on character props gets the clothes' lighting without
# textures (approximate)


def plain_lit(material) -> dict | None:
    """The clothes' lighting for a material of the game's plain technique, or None for any other."""
    technique = material.find("Technique")
    name = ((technique.get("TechName") or "") if technique is not None else "").lower()
    if "modelnormaltech" not in name or "tnoshader" not in name:
        return None
    mode = material.find("RenderStates/TransparentMode")
    fades = mode is not None and mode.get("TransparentMode") in FADING_MODES
    return {"shader": "cartoon", "switches": frozenset(), "values": {}, "textures": {}, "fades": fades}


# The shaders that show a prop's picture as it is, times a colour, and that colour's name. Left out: male_258_lblg's
# desk reflection and corner colours, male_293_sjzhq's hourglass tint.
UNLIT_SHADERS = {"lightmap_base": "u_main_color", "manual_lightmap": "u_main_color", "only_texture": "MainColor",
                 "centerdissolve": None}
BAKED = "MANUAL_LIGHT_MAP"

# cartoon_alpha (the leaves of Ministerial Magic) is lit as cartoon, with an edge light of its own
CARTOON_ALPHA = {"EdgelightSmooth": 1.0, "EdgeLightWidth": 0.3, "EdgelightIntensity": 0.7}


def _numbers(value) -> list[float]:
    return [float(v) for v in _NUMBER.findall(str(value or ""))]


def _unlit(material, shader: str) -> dict | None:
    """The shading of one of the UNLIT_SHADERS, or None where a baked light is used."""
    if any(m.get("Key") == BAKED and str(m.get("Val")).lower() in ("1", "true") for m in material.iter()):
        return None
    table = material.find("ParamTable")
    settings = {element.tag: element.get("Value") for element in table} if table is not None else {}
    colour = _numbers(settings.get(UNLIT_SHADERS[shader]))
    colour = colour if len(colour) == 4 else [1.0, 1.0, 1.0, 1.0]
    alpha = 1.0
    if shader == "only_texture":  # it tints the picture as stored, the others (and our shader) its light
        power = (_numbers(settings.get("u_color_intensity")) or [1.0])[0]
        colour, alpha = [(c * power) ** 2 for c in colour[:3]], colour[3]
    values = {"MainColor": (*colour[:3], 1.0), "BaseColor": (1.0, 1.0, 1.0, alpha)}
    mode = material.find("RenderStates/TransparentMode")
    return {"shader": "cartoon", "switches": frozenset({"LIGHTING_DISABLE"}), "values": values, "textures": {},
            "fades": mode is not None and mode.get("TransparentMode") in FADING_MODES}


def read_shading(material, lit_plain: bool = False) -> dict | None:
    """
    A .mtg <Material>'s shading: {"shader", "switches", "values", "textures", "fades"}, or None for other shaders.
    fades: see-through by its texture's alpha, not cut out. lit_plain: for character pieces, not stages. Parts share it:
    with_settings makes a changed copy.
    """
    if lit_plain:
        found = plain_lit(material)
        if found is not None:
            return found
    technique = material.find("Technique")
    name = (technique.get("TechName") or "") if technique is not None else ""
    shader = name.split("::")[0].replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[0].lower()
    if shader == ICE:
        return _read_own(material, ICE, ICE_DEFAULTS, ICE_TEXTURES)
    if shader == FUR:
        return _read_own(material, FUR, FUR_DEFAULTS, FUR_TEXTURES)
    if shader in FX_KINDS:
        kind = FX_KINDS[shader]
        # An empty Tex0 is white, as any unbound slot (Frosted Plumes' branch: a mint fill under a mask, an edge glow)
        shading = _read_own(material, FX, FX_DEFAULTS[kind], FX_TEXTURES[kind])
        mode = material.find("RenderStates/TransparentMode")
        mode = mode.get("TransparentMode") if mode is not None else None
        switches = {macro.get("Key") for macro in material.iter() if str(macro.get("Val")).lower() in ("1", "true")}
        glows = mode in FX_GLOW_MODES or (mode == "1" and kind == FX_FRESNEL)
        return {**shading, "kind": kind, "glows": glows, "solid": mode in FX_SOLID_MODES and not glows,
                "switches": frozenset(switches & {"DISTORTION_ENABLE"})}
    if lit_plain and shader in UNLIT_SHADERS:
        return _unlit(material, shader)
    own = {}
    if shader == "cartoon_alpha":
        shader, own = "cartoon", dict(CARTOON_ALPHA)
    if shader not in SHADERS:
        return None
    switches = set()
    macros = material.find("ShaderMacro")
    for macro in macros if macros is not None else ():
        if str(macro.get("Val")).lower() in ("1", "true"):
            switches.add(macro.get("Key"))
    switches = {switch for switch in switches if shader in SWITCH_SHADERS.get(switch, SHADERS)}
    mode = material.find("RenderStates/TransparentMode")
    fades = mode is not None and mode.get("TransparentMode") in FADING_MODES
    shading = {"shader": shader, "switches": frozenset(switches), "values": own, "textures": {}, "fades": fades}
    table = material.find("ParamTable")
    settings = {element.tag: element.get("Value") for element in table} if table is not None else {}
    shading = with_settings(shading, settings)
    if shader in ("cartoon_eye", "cartoon_eyebrow") and "AO_MAP_ENABLE" in switches:
        if "ShadowTex" not in shading["textures"]:  # blank: the one the other eyes name (eye_ao) is all white
            shading["values"]["DiffuseColor"] = (1.0, 1.0, 1.0, 1.0)
    return shading


def _read_own(material, shader, defaults, texture_names) -> dict:
    """
    The shading of a material with a shader of its own (ice, fur): its numbers (as defaults gives them) and textures
    (texture_names' names).
    """
    table = material.find("ParamTable")
    values, textures = {}, {}
    for element in table if table is not None else ():
        name, value = element.tag, element.get("Value")
        if name in texture_names and value:
            textures[name] = value.replace("/", "\\")
        elif name in defaults and value is not None:
            numbers = [float(v) for v in _NUMBER.findall(str(value))]
            default = defaults[name]
            if isinstance(default, tuple) and len(numbers) == len(default):
                values[name] = tuple(numbers)
            elif not isinstance(default, tuple) and len(numbers) == 1:
                values[name] = numbers[0]
    return {"shader": shader, "switches": frozenset(), "values": values, "textures": textures, "fades": True}


# A moving lens (MakeupLibrary.lens_layers) on an eye: its pattern and ring pictures from the game, and the iris
# without the pattern, which is not a game file (a picture in shading["images"])
LENS_TEXTURES = ("LensPatternTex", "LensRingTex")
LENS_BASE = "LensBaseTex"


def with_lens(shading: dict, lens: dict, base) -> dict:
    """The eye's shading with its lens moving over base (the iris baked without the lens's pattern, PIL)."""
    textures = {**shading["textures"], LENS_TEXTURES[0]: lens["pattern"]}
    if lens["ring"]:
        textures[LENS_TEXTURES[1]] = lens["ring"]
    return {**shading, "textures": textures, "lens": lens["layers"], "images": {LENS_BASE: base}}


def wanted_textures(shading: dict) -> dict[str, str]:
    """{name: path} of the textures the shading's switches turn on."""
    textures = shading["textures"]
    if shading["shader"] == FX:
        names = FX_TEXTURES[shading["kind"]]
        return {slot: shading["textures"][name] for name, slot in names.items() if shading["textures"].get(name)}
    if shading["shader"] in (ICE, FUR):
        names = ICE_TEXTURES if shading["shader"] == ICE else FUR_TEXTURES
        found = {slot: textures.get(name) or default for name, (slot, default) in names.items()}
        return {slot: path for slot, path in found.items() if path}
    on = shading["switches"]
    found = {name: textures[name] for name, switch in SWITCHES.items() if switch in on and name in textures}
    if shading.get("lens"):
        found.update((name, textures[name]) for name in LENS_TEXTURES if textures.get(name))
    return found
