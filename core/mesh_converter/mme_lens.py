"""
A ray-mmd material that moves a lens's pattern over an eye in MikuMikuDance, as the 3D view does
(cartoon_render.PIXEL_SHADER's lens layers): the iris without its pattern, then each pattern layer where it is at
MME's clock (TIME), with ray's lighting. Our own shader code, written for MME's fx_2_0 effects (shader model 3).

The material goes on the eye materials only (ray's MaterialMap tab), so a model keeps whatever material it has
elsewhere.
"""

from __future__ import annotations

# The lens's moving pattern: LensLayers(colour, uv, seconds) puts
# each pattern layer over the iris's colour (linear) where it is at that time.
LENS_CODE = r"""// Per layer: kind (0 spins, 1 rings, 2 scrolls, 3 pulses), tiling, tiling 2, speed
static const float4 LensMotion[4] = { %(motion)s };
// Per layer: offset x, y, ring channel (1-4, 0 none), blend (0 hard light, 1 multiply, 2 replace)
static const float4 LensPlace[4] = { %(place)s };
// Per layer: colour (linear), on
static const float4 LensColour[4] = { %(colour)s };

texture LensPatternTex < string ResourceName = "%(pattern)s"; >;
sampler LensPatternSampler = sampler_state
{
    texture = <LensPatternTex>; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = NONE;
    AddressU = WRAP; AddressV = WRAP;
};
texture LensRingTex < string ResourceName = "%(ring)s"; >;
sampler LensRingSampler = sampler_state
{
    texture = <LensRingTex>; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = NONE;
    AddressU = CLAMP; AddressV = CLAMP;
};

float2 LensLayerUV(float2 uv, float4 a, float2 offset, float t)
{
    float2 pivot = 0.5 + offset;
    if (a.x < 0.5)
    {
        float s, k;
        sincos(a.w * t, s, k);
        float2 d = uv - pivot;
        d = float2(d.x * k + d.y * s, d.y * k - d.x * s);
        return saturate(d * a.y + 0.5);
    }
    if (a.x < 1.5)
    {
        float2 p = (uv + offset) * 2.0 - 1.0;
        float r = frac(saturate(length(p)) * a.y + a.w * t);
        return float2(frac((atan2(p.y, p.x) / 6.2831853 + 0.5) * a.z), r);
    }
    if (a.x < 2.5)
        return frac((uv + t * a.w * offset) * a.y);
    float tiling = lerp(a.y, a.z, sin(a.w * 10.0 * t) * 0.5 + 0.5);
    return saturate((uv - pivot) * tiling + 0.5);
}

float3 LensLayers(float3 albedo, float2 uv, float t)
{
    float4 ring = tex2Dlod(LensRingSampler, float4(uv, 0.0, 0.0));
    [unroll] for (int k = 0; k < 4; k++)
    {
        float4 a = LensMotion[k], o = LensPlace[k], colour = LensColour[k];
        if (colour.w < 0.5)
            continue;
        float4 pattern = tex2Dlod(LensPatternSampler, float4(LensLayerUV(uv, a, o.xy, t), 0.0, 0.0));
        float amount = k == 0 ? pattern.r : (k == 1 ? pattern.g : (k == 2 ? pattern.b : pattern.a));
        float donut = o.z < 0.5 ? 1.0 : (o.z < 1.5 ? ring.r : (o.z < 2.5 ? ring.g : (o.z < 3.5 ? ring.b : ring.a)));
        float3 hard = lerp(2.0 * albedo * colour.rgb, 1.0 - 2.0 * (1.0 - albedo) * (1.0 - colour.rgb),
                           step(0.5, colour.rgb));
        float3 target = o.w < 0.5 ? hard : (o.w < 1.5 ? albedo * colour.rgb : colour.rgb);
        albedo = lerp(albedo, target, amount * donut);
    }
    return albedo;
}
"""

# A ray-mmd material (ray-mmd 1.5's material settings), loading NeoXtractor's copy of ray's shared code beside it
# (ray_common), whose hooks the code part fills in: worked out in the shader with ray's lighting, as ray material
# mods do. The rest is ray's plain material.
RAY_TEMPLATE = """%(title)s

#define ALBEDO_MAP_FROM %(albedo_from)s
#define ALBEDO_MAP_UV_FLIP 0
#define ALBEDO_MAP_APPLY_SCALE 0
#define ALBEDO_MAP_APPLY_DIFFUSE 1
#define ALBEDO_MAP_APPLY_MORPH_COLOR 0
#define ALBEDO_MAP_FILE "%(albedo_file)s"
const float3 albedo = 1.0;
const float2 albedoMapLoopNum = 1.0;

#define ALBEDO_SUB_ENABLE 0
#define ALBEDO_SUB_MAP_FROM 0
#define ALBEDO_SUB_MAP_UV_FLIP 0
#define ALBEDO_SUB_MAP_APPLY_SCALE 0
#define ALBEDO_SUB_MAP_FILE "albedo.png"
const float3 albedoSub = 1.0;
const float2 albedoSubMapLoopNum = 1.0;

#define ALPHA_MAP_FROM 3
#define ALPHA_MAP_UV_FLIP 0
#define ALPHA_MAP_SWIZZLE 3
#define ALPHA_MAP_FILE "alpha.png"
const float alpha = 1.0;
const float alphaMapLoopNum = 1.0;

#define NORMAL_MAP_FROM 0
#define NORMAL_MAP_TYPE 0
#define NORMAL_MAP_UV_FLIP 0
#define NORMAL_MAP_FILE "normal.png"
const float normalMapScale = 1.0;
const float normalMapLoopNum = 1.0;

#define NORMAL_SUB_MAP_FROM 0
#define NORMAL_SUB_MAP_TYPE 0
#define NORMAL_SUB_MAP_UV_FLIP 0
#define NORMAL_SUB_MAP_FILE "normal.png"
const float normalSubMapScale = 1.0;
const float normalSubMapLoopNum = 1.0;

#define SMOOTHNESS_MAP_FROM 9
#define SMOOTHNESS_MAP_TYPE 0
#define SMOOTHNESS_MAP_UV_FLIP 0
#define SMOOTHNESS_MAP_SWIZZLE 0
#define SMOOTHNESS_MAP_APPLY_SCALE 0
#define SMOOTHNESS_MAP_FILE "smoothness.png"
const float smoothness = 0.0;
const float smoothnessMapLoopNum = 1.0;

#define METALNESS_MAP_FROM 0
#define METALNESS_MAP_UV_FLIP 0
#define METALNESS_MAP_SWIZZLE 0
#define METALNESS_MAP_APPLY_SCALE 0
#define METALNESS_MAP_FILE "metalness.png"
const float metalness = 0.0;
const float metalnessMapLoopNum = 1.0;

#define SPECULAR_MAP_FROM 0
#define SPECULAR_MAP_TYPE 0
#define SPECULAR_MAP_UV_FLIP 0
#define SPECULAR_MAP_SWIZZLE 0
#define SPECULAR_MAP_APPLY_SCALE 0
#define SPECULAR_MAP_FILE "specular.png"
const float3 specular = 0.5;
const float2 specularMapLoopNum = 1.0;

#define OCCLUSION_MAP_FROM 0
#define OCCLUSION_MAP_TYPE 0
#define OCCLUSION_MAP_UV_FLIP 0
#define OCCLUSION_MAP_SWIZZLE 0
#define OCCLUSION_MAP_APPLY_SCALE 0
#define OCCLUSION_MAP_FILE "occlusion.png"
const float occlusion = 1.0;
const float occlusionMapLoopNum = 1.0;

#define PARALLAX_MAP_FROM 0
#define PARALLAX_MAP_TYPE 0
#define PARALLAX_MAP_UV_FLIP 0
#define PARALLAX_MAP_SWIZZLE 0
#define PARALLAX_MAP_FILE "height.png"
const float parallaxMapScale = 1.0;
const float parallaxMapLoopNum = 1.0;

#define EMISSIVE_ENABLE %(emissive)s
#define EMISSIVE_MAP_FROM 0
#define EMISSIVE_MAP_UV_FLIP 0
#define EMISSIVE_MAP_APPLY_SCALE 0
#define EMISSIVE_MAP_APPLY_MORPH_COLOR 0
#define EMISSIVE_MAP_APPLY_MORPH_INTENSITY 0
#define EMISSIVE_MAP_APPLY_BLINK 0
#define EMISSIVE_MAP_FILE "emissive.png"
const float3 emissive = 1.0;
const float3 emissiveBlink = 1.0;
const float  emissiveIntensity = 1.0;
const float2 emissiveMapLoopNum = 1.0;

#define CUSTOM_ENABLE 0

#define CUSTOM_A_MAP_FROM 0
#define CUSTOM_A_MAP_UV_FLIP 0
#define CUSTOM_A_MAP_COLOR_FLIP 0
#define CUSTOM_A_MAP_SWIZZLE 0
#define CUSTOM_A_MAP_APPLY_SCALE 0
#define CUSTOM_A_MAP_FILE "custom.png"
const float customA = 0.0;
const float customAMapLoopNum = 1.0;

#define CUSTOM_B_MAP_FROM 0
#define CUSTOM_B_MAP_UV_FLIP 0
#define CUSTOM_B_MAP_COLOR_FLIP 0
#define CUSTOM_B_MAP_APPLY_SCALE 0
#define CUSTOM_B_MAP_FILE "custom.png"
const float3 customB = 0.0;
const float2 customBMapLoopNum = 1.0;

// NeoXtractor's part: what moves, worked out with ray's clock
float NeoxClock : TIME;
%(code)s
#include "material_common_2.0.fxsub"
"""


def ray_text(title: str, albedo_from: int, albedo_file: str, emissive: bool, code: str) -> str:
    """A ray material: albedo from a file (1) or the model's texture (3); code defines NEOX_ALBEDO / NEOX_EMISSIVE."""
    return RAY_TEMPLATE % {
        "title": title,
        "albedo_from": albedo_from,
        "albedo_file": albedo_file,
        "emissive": int(emissive),
        "code": code,
    }


RAY_LENS = """#define NEOX_ALBEDO
%(lens)s
float3 NeoxAlbedo(float3 albedo, float2 coord)
{
    return LensLayers(albedo, coord, fmod(NeoxClock, 100.0));
}
"""


def ray_material(layers, iris: str, pattern: str, ring: str) -> str:
    """
    The ray material of a moving lens: its colour the iris without its pattern (iris, beside it), the pattern's
    layers put over it in the shader. layers: MakeupLibrary.lens_layers's (motion, place, colour or None) for each
    of four; iris, pattern, ring: the pictures' file names, beside the material (ring "" for none).
    """
    title = (
        "// Moving lens for ray-mmd, made by NeoXtractor. Keep this folder together (it has its own copy of ray's\n"
        "// shared material code), then give the eye material this file in ray's MaterialMap tab."
    )
    return ray_text(title, 1, iris, False, RAY_LENS % {"lens": _lens_code(layers, pattern, ring, iris)})


def _rows(values) -> str:
    return ", ".join("float4(%s)" % ", ".join(f"{float(v):.9g}" for v in row) for row in values)


def _lens_code(layers, pattern: str, ring: str, fallback: str) -> str:
    motion, place, colour = [], [], []
    for number in range(4):
        layer = layers[number] if number < len(layers) else None
        if layer is None or layer[2] is None:
            motion.append((0, 1, 1, 0))
            place.append((0, 0, 0, 0))
            colour.append((0, 0, 0, 0))
            continue
        motion.append(layer[0])
        place.append(layer[1] if ring else (*layer[1][:2], 0, layer[1][3]))
        colour.append((*layer[2], 1))
    return LENS_CODE % {
        "motion": _rows(motion),
        "place": _rows(place),
        "colour": _rows(colour),
        "pattern": pattern,
        "ring": ring or fallback,
    }
