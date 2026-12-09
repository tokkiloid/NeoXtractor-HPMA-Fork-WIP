"""
The moving light some outfits carry (the game's flow light: a pattern scrolled over the cloth and bent by a noise
picture), and their still glow pictures, for MikuMikuDance as ray-mmd materials: ray's plain material with the
same moving light added to the cloth's colour, as the 3D view does it (cartoon_render.PIXEL_SHADER's flow light and
glow). Our own shader code, written for MME's fx_2_0 effects.

They go on the outfit's own materials only, so the rest of the model keeps whatever material it has.
"""

from __future__ import annotations

# The light itself: the flow light (noise scrolled, then the pattern scrolled and bent by it) and
# the glow picture's four channels, each with its own colour and tiling. Added to the lit colour, as the game does.
LIGHT_CODE = r"""// Flow light: colour (r, g, b, strength); speeds (noise u, v, pattern u, v);
// tiling (noise, pattern, bend)
static const float4 FlowColour = float4(%(flow_colour)s);
static const float4 FlowSpeed = float4(%(flow_speed)s);
static const float3 FlowScale = float3(%(flow_scale)s);
// Still glow: each channel's tiling, then each channel's colour (times its strength)
static const float4 GlowScale = float4(%(glow_scale)s);
static const float3 GlowColour[4] = { %(glow_colour)s };

float FlowClock : TIME;
texture FlowPatternTex < string ResourceName = "%(pattern)s"; >;
sampler FlowPatternSampler = sampler_state
{
    texture = <FlowPatternTex>; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = NONE;
    AddressU = WRAP; AddressV = WRAP;
};
texture FlowNoiseTex < string ResourceName = "%(noise)s"; >;
sampler FlowNoiseSampler = sampler_state
{
    texture = <FlowNoiseTex>; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = NONE;
    AddressU = WRAP; AddressV = WRAP;
};
texture GlowTex < string ResourceName = "%(glow)s"; >;
sampler GlowSampler = sampler_state
{
    texture = <GlowTex>; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = NONE;
    AddressU = WRAP; AddressV = WRAP;
};

float3 OutfitLight(float2 uv)
{
    float t = FlowClock;
    float3 light = 0.0;
#if %(has_flow)s
    float4 noise = tex2Dlod(FlowNoiseSampler, float4((uv + t * FlowSpeed.xy) * FlowScale.x, 0.0, 0.0));
    float2 at = (uv + (noise.r * 2.0 - 1.0) * FlowScale.z + t * FlowSpeed.zw) * FlowScale.y;
    light += noise.rgb * FlowColour.rgb * FlowColour.w * tex2Dlod(FlowPatternSampler, float4(at, 0.0, 0.0)).r;
#endif
#if %(has_glow)s
    light += tex2Dlod(GlowSampler, float4(uv * GlowScale.x, 0.0, 0.0)).r * GlowColour[0];
    light += tex2Dlod(GlowSampler, float4(uv * GlowScale.y, 0.0, 0.0)).g * GlowColour[1];
    light += tex2Dlod(GlowSampler, float4(uv * GlowScale.z, 0.0, 0.0)).b * GlowColour[2];
    light += tex2Dlod(GlowSampler, float4(uv * GlowScale.w, 0.0, 0.0)).a * GlowColour[3];
#endif
    return light;
}
"""

# The ray material's part: the outfit's light added to its colour (NeoXtractor's hook in its copy of ray's shared
# code), as ray material mods add theirs, so the rest is ray's plain material_2.0 look. Not ray's emissive light:
# any of it turns a pixel to ray's emissive shading, which drops the cloth's own lighting. Dimmed to full strength at
# most, keeping its colour (clipping each channel would turn a strong blue glow white): the game's reach 100.
RAY_LIGHT = """#define NEOX_ALBEDO
%(light)s
float3 NeoxAlbedo(float3 albedo, float2 coord)
{
    float3 light = max(OutfitLight(coord), 0.0);
    return saturate(albedo + light / max(1.0, max(light.r, max(light.g, light.b))));
}
"""


def _numbers(values) -> str:
    return ", ".join(f"{float(v):.9g}" for v in values)


def light_code(values: dict, pattern: str, noise: str, glow: str) -> str:
    """
    LIGHT_CODE for a part's shader settings (cartoon_shading.DEFAULTS and the part's own); pattern, noise: the flow
    light's pictures ("" for none: no flow light), glow: the glow picture ("" for none).
    """
    flow = bool(pattern and noise)
    return LIGHT_CODE % {
        "flow_colour": _numbers([*values["FlowLightColor"][:3], values["FlowLightIntensity"]]),
        "flow_speed": _numbers(
            values[name] for name in ("FlowLightSpeedU", "FlowLightSpeedV", "FlowMaskTexSpeedU", "FlowMaskTexSpeedV")
        ),
        "flow_scale": _numbers(
            (values["FlowLightNoiseTilling"], values["FlowMaskTexTiling"], values["FlowMaskTexNoiseIntensity"])
        ),
        "glow_scale": _numbers(values[f"Emission{channel}UVScale"] for channel in "RGBA"),
        "glow_colour": ", ".join(
            "float3(%s)" % _numbers(part * values[f"Emission{c}Intensity"] for part in values[f"Emission{c}Color"][:3])
            for c in "RGBA"
        ),
        "pattern": pattern if flow else glow,
        "noise": noise if flow else glow,
        "glow": glow or pattern,
        "has_flow": int(flow),
        "has_glow": int(bool(glow)),
    }


def flow_ray_material(material: str, values: dict, pattern: str, noise: str, glow: str) -> str:
    """
    The ray-mmd material's text: ray's plain material (material_2.0's settings) with the model's own texture as its
    colour and the outfit's light added to it, worked out in the shader. Its pictures and ray_common's file sit
    beside it.
    """
    from core.mesh_converter.mme_lens import ray_text

    title = (
        "// Moving outfit light for ray-mmd, made by NeoXtractor. Keep this folder together (it has its own copy of\n"
        f"// ray's shared material code), then give the material {material} this file in ray's MaterialMap tab."
    )
    return ray_text(title, 3, "albedo.png", False, RAY_LIGHT % {"light": light_code(values, pattern, noise, glow)})
