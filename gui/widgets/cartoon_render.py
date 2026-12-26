"""
The cartoon shading of the game's characters for the 3D view: its shaders, how a material's settings (cartoon_shading)
reach them, and loading its textures. The light follows the character, not the camera. Colours are lit squared, as in
the game.

See-through parts are drawn twice: their solid pixels with the opaque parts, so that they hide each other in any
order, then the rest blended, from far to near. Ice, fur and effect pieces (FX_PIXEL_SHADER) have their own shaders,
drawn with the blended ones.
"""

from __future__ import annotations

import threading

import numpy as np
from PySide6 import QtCore, QtGui
from core.logger import get_logger
from core.npk.cartoon_shading import (
    CLOTH_SHADERS,
    DEFAULTS,
    FACE_SHADERS,
    FUR,
    FUR_DEFAULTS,
    FX,
    FX_CLAMP,
    FX_DEFAULTS,
    FX_FIREWORK,
    FX_FLOW,
    FX_GHOST,
    FX_NOISE,
    FX_MASK,
    FX_FRESNEL,
    FX_FIRE,
    FX_ADVANCED,
    FX_ALPHA_MASK,
    FX_DISSOLVE,
    FX_PAINT,
    FX_TEXT,
    FUR_SHELLS,  # noqa: F401  (tests read it here)
    LENS_BASE,
    LENS_TEXTURES,
    FUR_TEXTURES,
    ICE,
    ICE_DEFAULTS,
    ICE_TEXTURES,
    REQUIRED,
    wanted_textures,
)

SETTING = "creator.hpma_shading"

# The scene's ambient light. The wardrobe's own is not known; the game's scenes use 136 most, which its shaders
# (times 1.875) turn into a full light.
AMBIENT = (136 / 255,) * 3

TEXTURE_SIZE = 2048  # larger textures are shrunk to it

DISSOLVE_TEXTURE = "TexDissolveShape"  # an effect's dissolve on the whole piece (faded_material)
UNLIT = {"shader": "", "values": {}, "textures": {}, "switches": {"LIGHTING_DISABLE"}, "fades": False}  # its picture as is

# Each texture's shader register (the colour texture is 1; the buffers are 0, 2, 9 and 10)
SLOTS = {
    "ShadowTex": 3,
    "MaskTex": 4,
    "RampTex": 5,
    "FlowLightMaskTex": 6,
    "FlowLightNoiseTex": 7,
    "EmissionTex": 8,
    LENS_BASE: 11,
    LENS_TEXTURES[0]: 12,
    LENS_TEXTURES[1]: 13,
    DISSOLVE_TEXTURE: 14,
}
WRAPPED = ("FlowLightMaskTex", "FlowLightNoiseTex", "EmissionTex", LENS_TEXTURES[0])  # the others stop at their edges
MATERIAL_SLOT, FRAME_SLOT = 9, 10
LENS_ROWS = 13  # on, then three rows for each of the lens's four layers
FADE_ROW = 22 + LENS_ROWS  # the first of the Material buffer's last three rows (faded_material)
MATERIAL_BYTES, FRAME_BYTES = (FADE_ROW + 3) * 16, 2 * 16

_BUFFERS = """
cbuffer Camera : register(b0) { row_major float4x4 view_proj; float4 light_dir; };
cbuffer Draw : register(b2) { row_major float4x4 model; float4 base_color; float4 params; };
cbuffer Frame : register(b10) { float4 eye; float4 ambient; };  // eye.w = time in seconds
struct VSOut
{
    float4 position : SV_Position;
    float3 nrm : TEXCOORD0;
    float2 uv : TEXCOORD1;
    float3 world : TEXCOORD2;
    float3 local : TEXCOORD3;  // in the model's own space, as the game has it (the ice's reach)
};
"""

VERTEX_SHADER = (
    _BUFFERS
    + """
struct VSIn { float3 pos : TEXCOORD0; float3 nrm : TEXCOORD1; float2 uv : TEXCOORD2; };
VSOut main(VSIn i)
{
    VSOut o;
    float4 world = mul(float4(i.pos, 1.0), model);
    o.position = mul(world, view_proj);
    o.nrm = mul(float4(i.nrm, 0.0), model).xyz;
    o.uv = i.uv;
    o.world = world.xyz;
    o.local = i.pos * float3(-1.0, 1.0, 1.0);
    return o;
}
"""
)

PIXEL_SHADER = (
    _BUFFERS
    + """
cbuffer Material : register(b9)
{
    float4 tint;
    float4 light_color;     // w = how far the light stands to the side
    float4 shadow_color;    // w = softness of the light's edge (without a ramp)
    float4 edge;            // softness, width, strength; w = where the light's edge is (without a ramp)
    float4 highlight;       // w = strength
    float4 extra;           // whether the edge light's strength (x) and width (z) follow the light; y = shine's power;
                            // w = fades (see-through, not cut out)
    float4 flow_color;      // w = strength
    float4 flow_speed;      // xy = the noise's, zw = the mask's
    float4 flow_scale;      // the noise's, the mask's, how far the noise bends the mask
    float4 rim_color;       // w = power
    float4 glow_scale;
    float4 glow_r;          // each colour times its strength
    float4 glow_g;
    float4 glow_b;
    float4 glow_a;
    float4 on;              // the shadow texture, the mask, the ramp, highlights
    float4 more;            // moving lights, glows, the rim's strength, unlit
    float4 face_color;      // the face's shadow; w = on
    float4 face_area;       // where it is in the texture (0 to x, 0 to y), then how it curves along y: power, factor
    float4 face_edge;       // offset, softness, whether the mask's alpha shades too, whether the neck fades along y
    float4 ear_area;        // x from, to, y from, to
    float4 neck_area;
    float4 lens;            // x = a moving lens on the eye
    float4 lens_layer[12];  // per layer: kind, tiling, tiling 2, speed; offset, ring channel, blend; colour, on
    float4 whole;           // an effect on the whole piece: 1 = playing, opacity, 1 = dissolves, the picture's cut-off
    float4 burn_near;       // the dissolve's edge colours; w = its width
    float4 burn_far;        // w = 1: cut out, so what stays is solid under the opacity
};
Texture2D tex : register(t1);               SamplerState tex_s : register(s1);
Texture2D shadow_tex : register(t3);        SamplerState shadow_s : register(s3);
Texture2D mask_tex : register(t4);          SamplerState mask_s : register(s4);
Texture2D ramp_tex : register(t5);          SamplerState ramp_s : register(s5);
Texture2D flow_mask_tex : register(t6);     SamplerState flow_mask_s : register(s6);
Texture2D flow_noise_tex : register(t7);    SamplerState flow_noise_s : register(s7);
Texture2D glow_tex : register(t8);          SamplerState glow_s : register(s8);
Texture2D lens_base_tex : register(t11);    SamplerState lens_base_s : register(s11);
Texture2D lens_pattern_tex : register(t12); SamplerState lens_pattern_s : register(s12);
Texture2D lens_ring_tex : register(t13);    SamplerState lens_ring_s : register(s13);
Texture2D dissolve_tex : register(t14);     SamplerState dissolve_s : register(s14);

// Where a lens layer reads its pattern at time t (seconds, as the game's, starting again every 100)
float2 lens_uv(float2 uv, float4 a, float2 offset, float t)
{
    float2 pivot = 0.5 + offset;
    if (a.x < 0.5)  // spins about the pivot
    {
        float s, k;
        sincos(a.w * t, s, k);
        float2 d = uv - pivot;
        d = float2(d.x * k + d.y * s, d.y * k - d.x * s) + pivot;
        return saturate((d - pivot) * a.y + 0.5);
    }
    if (a.x < 1.5)  // rings spreading out from the middle
    {
        float2 p = (uv + offset) * 2.0 - 1.0;
        float r = frac(saturate(length(p)) * a.y + a.w * t);
        return float2(frac((atan2(p.y, p.x) / 6.2831853 + 0.5) * a.z), r);
    }
    if (a.x < 2.5)  // scrolls along the offset
        return frac((uv + t * a.w * offset) * a.y);
    float tiling = lerp(a.y, a.z, sin(a.w * 10.0 * t) * 0.5 + 0.5);  // grows and shrinks
    return saturate((uv - pivot) * tiling + 0.5);
}

float3 lens_layers(float3 albedo, float2 uv)
{
    float t = fmod(eye.w, 100.0);
    float4 ring = lens_ring_tex.Sample(lens_ring_s, uv);
    [unroll] for (int k = 0; k < 4; k++)
    {
        float4 a = lens_layer[k * 3], o = lens_layer[k * 3 + 1], colour = lens_layer[k * 3 + 2];
        if (colour.w < 0.5)
            continue;
        float amount = lens_pattern_tex.SampleLevel(lens_pattern_s, lens_uv(uv, a, o.xy, t), 0)[k];
        float donut = o.z > 0.5 && o.z < 4.5 ? dot(ring, float4(o.z < 1.5, o.z > 1.5 && o.z < 2.5,
                                                                 o.z > 2.5 && o.z < 3.5, o.z > 3.5)) : 1.0;
        float3 hard = lerp(2.0 * albedo * colour.rgb, 1.0 - 2.0 * (1.0 - albedo) * (1.0 - colour.rgb),
                           step(0.5, colour.rgb));
        float3 target = o.w < 0.5 ? hard : (o.w < 1.5 ? albedo * colour.rgb : colour.rgb);
        albedo = lerp(albedo, target, amount * donut * colour.w);
    }
    return albedo;
}

float4 main(VSOut i) : SV_Target
{
    float4 c = tex.Sample(tex_s, i.uv);
    float4 shade = shadow_tex.Sample(shadow_s, i.uv);
    float4 mask = mask_tex.Sample(mask_s, i.uv);
    float alpha = c.a * tint.a;
    float3 albedo = c.rgb * c.rgb * tint.rgb;
    if (lens.x > 0.5)  // the iris without its pattern, then the pattern's layers where they are now
    {
        float3 iris = lens_base_tex.Sample(lens_base_s, i.uv).rgb;
        albedo = lens_layers(iris * iris, i.uv) * tint.rgb;
    }
    float3 shadow = on.x > 0.5 ? shade.rgb * shade.rgb : shadow_color.rgb;
    float open = on.x > 0.5 ? shade.a : 1.0;
    float3 masks = on.y > 0.5 ? mask.rgb : float3(1.0, 1.0, 1.0);

    float3 n = i.nrm / max(length(i.nrm), 1e-5);
    float3 view = normalize(eye.xyz - i.world);
    // The character faces +z; the light stands in front of it, to its left (+x)
    float3 to_light = normalize(float3(light_color.w, 0.0, 1.0));
    float facing_light = dot(n, to_light) * 0.5 + 0.5;
    float facing = max(dot(n, view), 0.0);

    float face = 1.0, neck = 1.0;  // 1 = out of the face's shadow; 1 = where edge light may show
    if (face_color.w > 0.5)
    {
        float mask_a = on.y > 0.5 ? mask.a : 1.0;
        face = lerp(1.0, smoothstep(0.0, 0.05, mask_a), face_edge.z);
        bool ear = i.uv.x > ear_area.x && i.uv.x < ear_area.y && i.uv.y > ear_area.z && i.uv.y < ear_area.w;
        if ((i.uv.x < face_area.x && i.uv.y < face_area.y) || ear)
        {
            // Both halves of a face share one half of the texture: the normal tells them apart (the game's x is
            // the other way round)
            float side = (light_color.w >= 0.0 ? 1.0 : -1.0) * (-i.nrm.x >= 0.0001 ? -1.0 : 1.0);
            float across = 0.5 + side * 0.4 / face_area.x * i.uv.x;
            across += face_edge.x - pow(saturate(i.uv.y), face_area.z) * face_area.w;
            float open_side = saturate(smoothstep(0.333, 1.0, across) / max(face_edge.y, 0.001));
            face *= smoothstep(1.0 - to_light.z, 1.0, open_side);
            face = mask_a >= 0.99 ? 1.0 : face;
        }
        if (i.uv.x > neck_area.x && i.uv.x < neck_area.y && i.uv.y > neck_area.z && i.uv.y < neck_area.w)
        {
            neck = 0.0;  // the shadow fades towards the body's skin, which has none
            float2 along = (i.uv - neck_area.xz) / (neck_area.yw - neck_area.xz);
            face += smoothstep(0.0, 1.0, face_edge.w >= 1.0 ? along.y : 1.0 - along.x);
        }
    }

    float2 ramp = ramp_tex.Sample(ramp_s, float2(facing_light, lerp(0.95, 0.05, masks.b))).rg;
    if (on.z < 0.5)
        ramp = float2(smoothstep(0.0, max(shadow_color.w, 1e-5), facing_light - edge.w), 1.0);
    if (alpha < (extra.w > 0.5 ? 0.004 : params.y))
        discard;
    if (burn_far.w > 0.5)
        alpha = 1.0;

    float3 lit = lerp(shadow, light_color.rgb, ramp.x * open);
    lit = face_color.w > 0.5 ? float3(1.0, 1.0, 1.0) : lerp(shadow * shadow, lit, ramp.y);
    float3 result = saturate(lit * ambient.rgb * 1.875 * albedo);
    if (on.w > 0.5)
    {
        float shine = pow(max(facing, 0.01), extra.y) * masks.r * highlight.w;
        result += albedo * light_color.rgb * highlight.rgb * shine * ramp.x * open;
    }
    if ((ambient.r + ambient.g + ambient.b) * 0.3333 > 0.3)
    {
        float outline = (1.0 - facing) * lerp(1.0, facing_light, extra.z);
        float band = smoothstep(0.0, max(edge.x * 0.01, 1e-5), outline - (1.0 - edge.y));
        result += albedo * ramp.x * band * masks.g * edge.z * lerp(1.0, facing_light, extra.x) * face * neck;
    }
    if (more.w > 0.5)
        result = albedo;
    if (more.x > 0.5)
    {
        float4 noise = flow_noise_tex.SampleLevel(flow_noise_s, (i.uv + eye.w * flow_speed.xy) * flow_scale.x, 0);
        float2 at = (i.uv + (noise.r * 2.0 - 1.0) * flow_scale.z + eye.w * flow_speed.zw) * flow_scale.y;
        result += noise.rgb * flow_color.rgb * flow_color.w * flow_mask_tex.SampleLevel(flow_mask_s, at, 0).r;
    }
    if (more.y > 0.5)
    {
        result += glow_tex.SampleLevel(glow_s, i.uv * glow_scale.x, 0).r * glow_r.rgb;
        result += glow_tex.SampleLevel(glow_s, i.uv * glow_scale.y, 0).g * glow_g.rgb;
        result += glow_tex.SampleLevel(glow_s, i.uv * glow_scale.z, 0).b * glow_b.rgb;
        result += glow_tex.SampleLevel(glow_s, i.uv * glow_scale.w, 0).a * glow_a.rgb;
    }
    if (more.z > 0.0)
    {
        float rim = saturate(pow(max(1.0 - facing, 1e-5), rim_color.w)) * more.z;
        result += rim_color.rgb * rim;
        alpha = saturate(alpha + rim);
    }
#ifdef SOLID_ONLY
    if (alpha < 0.95)
        discard;
#endif
    if (face_color.w > 0.5 && more.w < 0.5)
        result *= lerp(face_color.rgb * face_color.rgb, 1.0, face);
    result = saturate(sqrt(max(result, 0.0)));
    result = lerp(result, float3(1.0, 0.62, 0.15), params.z * 0.35);
    if (whole.x > 0.5)
    {
        if (whole.z > 0.5)  // cartoon_simple_dissolve: gone where the picture is past the cut-off, with a coloured edge
        {
            float t = dissolve_tex.SampleLevel(dissolve_s, i.uv, 0).r - whole.w;
            t = clamp(t / max(burn_near.w, 0.0001), -1.0, 1.0);
            float left = 0.5 - 0.5 * t;
            float edge_a = t < -0.5 ? (t + 1.0) * 2.0 : (t > 0.5 ? (1.0 - t) * 2.0 : 1.0);
            float3 burn = lerp(burn_near.rgb, burn_far.rgb, saturate(t + 0.5));
            result = burn * edge_a + result * left * (1.0 - edge_a);
            alpha = saturate(alpha * left + edge_a);
        }
        alpha *= whole.y;
        if (alpha < 0.004)  // it hides what is behind it: not where nothing is left of it
            discard;
    }
    return float4(result, alpha);
}
"""
)


SOLID_PIXEL_SHADER = "#define SOLID_ONLY\n" + PIXEL_SHADER  # the first pass of the parts that fade


# The game's ice (simple_ice), shorter: its colour slides and is graded by a table, a shine picture is looked up from
# bumps turned by the camera, and its edge glows; it is as see-through as it is dark. Drawn blended.
ICE_PIXEL_SHADER = (
    _BUFFERS
    + """
cbuffer Material : register(b9)
{
    float4 main_color;
    float4 uv_move;     // xy = the colour's tiling, zw = how fast it slides
    float4 ice;         // xyz = the ice's middle (the model's own space), w = how far it reaches
    float4 ice_more;    // x = its soft edge, y = alpha times, z = the bumps' tiling, w = how much colour shows through
    float4 shine;       // brightness, saturation, power, blur (a mip level)
    float4 rim_color;   // w = strength
    float4 rim;         // width, where the full edge glow starts, its alpha, the alpha elsewhere
    float4 has;         // x = the grading's strength; y = a grading table, z = bumps
    float4 unused[14];
};
Texture2D tex : register(t1);           SamplerState tex_s : register(s1);
Texture2D grade_tex : register(t3);     SamplerState grade_s : register(s3);
Texture2D shine_tex : register(t4);     SamplerState shine_s : register(s4);
Texture2D bump_tex : register(t7);      SamplerState bump_s : register(s7);

float4 main(VSOut i) : SV_Target
{
    float2 uv = i.uv * uv_move.xy - uv_move.zw * (eye.w / 20.0);
    float4 c = tex.SampleGrad(tex_s, frac(uv), ddx(uv), ddy(uv)) * main_color;  // its sampler stops at the edges
    float reach = 1.0 - saturate(length(i.local - ice.xyz) / max(ice.w, 1e-5));
    float inside = smoothstep(0.0, max(ice_more.x, 1e-5), reach);

    float3 colour = c.rgb;
    if (has.y > 0.5)  // a 1024 x 32 table: 32 squares of red by green, one for each step of blue
    {
        float blue = saturate(colour.b) * 31.0, below = floor(blue);
        float2 at = saturate(colour.rg) * float2(0.0302734375, 0.96875) + float2(0.00048828125 + below / 32.0, 0.015625);
        float3 graded = lerp(grade_tex.SampleLevel(grade_s, at, 0).rgb,
                             grade_tex.SampleLevel(grade_s, at + float2(1.0 / 32.0, 0.0), 0).rgb, blue - below);
        colour = lerp(colour, graded, inside * has.x);
    }

    float3 bump = has.z > 0.5 ? bump_tex.Sample(bump_s, uv * ice_more.z).xyz * 2.0 - 1.0 : float3(0.0, 0.0, 1.0);
    float3 turned = normalize(mul(bump, (float3x3)view_proj));
    float3 lit = shine_tex.SampleLevel(shine_s, float2(turned.x, -turned.y) * 0.5 + 0.5, shine.w).rgb * shine.x;
    lit = pow(max(lerp(dot(lit, float3(0.2125, 0.7154, 0.0721)).xxx, lit, shine.y), 0.0), shine.z);

    float3 n = i.nrm / max(length(i.nrm), 1e-5);
    float edge = 1.0 - abs(dot(n, normalize(eye.xyz - i.world)));
    float from = 1.0 - rim.x;
    float t = saturate((edge - from) / max(1.0 - from, 1e-5));
    t = t * t * (3.0 - 2.0 * t);
    float3 glow = edge > rim.y ? rim_color.rgb * rim_color.w * rim.z
                               : rim_color.rgb * rim_color.w * t * (rim.z * t * (1.0 - rim.w) + rim.w);
    glow = saturate(glow);

    float3 result = lerp(colour, lit + glow, inside * (1.0 - ice_more.w * (1.0 - glow.r)));
    float alpha = saturate(max(c.a, dot(result, float3(0.299, 0.587, 0.114))) * ice_more.y);
    result = lerp(result, float3(1.0, 0.62, 0.15), params.z * 0.35);
    return float4(result, alpha);
}
"""
)


def ice_data(shading: dict, ready) -> np.ndarray:
    """The Material buffer of an ice part (ICE_PIXEL_SHADER); ready: the names of its loaded textures."""
    values = {**ICE_DEFAULTS, **shading["values"]}
    rows = [
        values["u_main_color"],
        [values[name] for name in ("_ScaleX", "_ScaleY", "_SpeedX", "_SpeedY")],
        [*values["IceSocketPosition"][:3], values["IceRadius"]],
        [values[name] for name in ("IceSoftness", "_AlphaMul", "Tex1Tilling", "MatCapAlpha")],
        [values[name] for name in ("MatCapBrightness", "MatCapSaturation", "MatCapMapPower", "MatCapMipMap")],
        values["RimColor"],
        [values[name] for name in ("RimWidth", "OutlineStrength", "TotalAlpha", "MinAlpha")],
        [
            values["ColorGradingIntensity"],
            float(ICE_TEXTURES["Tex2"][0] in ready),
            float(ICE_TEXTURES["Tex1"][0] in ready),
            0.0,
        ],
    ]
    rows += [[0.0] * 4] * (MATERIAL_BYTES // 16 - len(rows))
    return np.array(rows, np.float32)


# The game's fur (cartoon_fur), shorter: FUR_SHELLS copies (instances), each pushed further out. The first is solid;
# the others show only where the noise is bright enough. Unlike the others it does not square its colours.
_FUR_BUFFERS = """
cbuffer Camera : register(b0) { row_major float4x4 view_proj; float4 light_dir; };
cbuffer Draw : register(b2) { row_major float4x4 model; float4 base_color; float4 params; };
cbuffer Frame : register(b10) { float4 eye; float4 ambient; };
cbuffer Material : register(b9)
{
    float4 fur;         // the noise's tiling, how fast the fur thins out, how far apart the shells are, how soon it bends
    float4 fur_dir;     // where it bends to (the view's space); w = how much less the outer shells show
    float4 fur_alpha;   // strength, whether it is cut out, whether faint shell pixels are dropped, how faint
    float4 fur_cut;     // how faint (cut out), whether there is a noise texture
    float4 ao_color;    // w = its strength
    float4 sh;          // the shade's tilt and lift, the edge light's power and strength
    float4 near;        // closer than x the fur is finer: the noise's tiling, the thinning, the gaps times y, z, w
    float4 light_color; // w = how far the light stands to the side
    float4 dark_color;  // w = softness of the light's edge
    float4 more;        // where the light's edge is, how much a dim scene is lifted
    float4 unused[12];
};
struct FurOut
{
    float4 position : SV_Position;
    float3 nrm : TEXCOORD0;
    float2 uv : TEXCOORD1;
    float3 world : TEXCOORD2;
    float4 shell : TEXCOORD3;  // how far out (thins it), how far from the camera (0 near, 1 far), which shell
};
"""

FUR_VERTEX_SHADER = (
    _FUR_BUFFERS
    + """
struct VSIn { float3 pos : TEXCOORD0; float3 nrm : TEXCOORD1; float2 uv : TEXCOORD2; };
FurOut main(VSIn i, uint copy : SV_InstanceID)
{
    FurOut o;
    float index = (float)copy;
    float4 world = mul(float4(i.pos, 1.0), model);
    float far_ = saturate(mul(world, view_proj).w / max(near.x, 1e-3));
    float gap = lerp(fur.z * near.w, fur.z, far_);
    float thin = lerp(fur.y * near.z, fur.y, far_);
    float scatter = frac(sin(dot(i.uv, float2(12.9898, 78.233))) * 43758.5453);
    float3 n = normalize(mul(float4(i.nrm, 0.0), model).xyz + 1e-6);
    float3 scale = float3(length(model[0].xyz), length(model[1].xyz), length(model[2].xyz));
    float3 out_dir = lerp(n, fur_dir.xyz, pow(max(index * 0.01, 1e-6), fur.w));
    world.xyz += out_dir * (gap * index * 0.1 - pow(index * 0.02, 5.0)) * scale;
    o.position = mul(world, view_proj);
    o.nrm = n;
    o.uv = i.uv;
    o.world = world.xyz;
    o.shell = float4(0.1 * thin * index * (1.0 + scatter), far_, index, 0.0);
    return o;
}
"""
)

FUR_PIXEL_SHADER = (
    _FUR_BUFFERS
    + """
Texture2D tex : register(t1);               SamplerState tex_s : register(s1);
Texture2D noise_tex : register(t7);         SamplerState noise_s : register(s7);

float4 main(FurOut i) : SV_Target
{
    float index = i.shell.z, out_ = i.shell.x;
    float4 c = tex.SampleLevel(tex_s, i.uv, 0.0);
    float noise = 0.0;
    if (fur_cut.y > 0.5)
        noise = lerp(noise_tex.Sample(noise_s, i.uv * fur.x * near.y).r, noise_tex.Sample(noise_s, i.uv * fur.x).r,
                     i.shell.y);

    float3 n = normalize(i.nrm);
    float3 to_light = normalize(float3(light_color.w, 0.0, 1.0));
    float lit = saturate(dot(n, to_light));
    float facing = saturate(dot(n, normalize(eye.xyz - i.world)));
    float shade = saturate(n.y * sh.x + sh.y);
    float rim = pow(max(1.0 - facing, 1e-5), sh.z) * (out_ * out_ + 0.04) * shade * sh.w * (lit * 0.5 + 0.5);
    float3 shaded = (ao_color.rgb * (shade + index * 0.02) + rim) * ao_color.w;
    float3 albedo = lerp(c.rgb, c.rgb * shaded, c.a);

    float edge = smoothstep(0.0, max(dark_color.w, 1e-5), saturate(lit - more.x));
    float grey = dot(ambient.rgb, float3(0.333, 0.333, 0.333));
    grey += more.y * (1.0 - grey) * (1.0 - grey);
    float3 colour = lerp(dark_color.rgb, light_color.rgb, edge) * lerp(ambient.rgb, grey.xxx, 0.5) * 1.875 * albedo;

    float alpha = saturate(noise * 2.0 - (out_ * out_ + out_ * fur_dir.w * 5.0)) * fur_alpha.x;
    if (fur_alpha.y > 0.5)
    {
        if (alpha - fur_cut.x * index * 0.1 * c.a < 0.0)
            discard;
        alpha = 1.0;
    }
    else
    {
        alpha = index < 0.5 ? 1.0 : alpha;
        if (fur_alpha.z > 0.5 && alpha - fur_alpha.w * index * 0.1 * c.a < 0.0)
            discard;
    }
    colour = lerp(saturate(colour), float3(1.0, 0.62, 0.15), params.z * 0.35);
    return float4(colour, alpha);
}
"""
)


def fur_data(shading: dict, ready) -> np.ndarray:
    """The Material buffer of a fur part (FUR_PIXEL_SHADER); ready: the names of its loaded textures."""
    values = {**FUR_DEFAULTS, **shading["values"]}
    rows = [
        [values[name] for name in ("FurDensity", "FurSharp", "FurLengthGap", "FurWeight")],
        [-values["FurDirX"], values["FurDirY"], values["FurDirZ"], values["FurMask"]],  # the view's x is mirrored
        [
            values["FurAlpha"],
            float(values["FurClipEnable"] == 1.0),
            float(values["FurClipBlendZEnable"] == 1.0),
            values["FurAlphaBlendZCut"],
        ],
        [values["FurAlphaCut"], float(FUR_TEXTURES["NoiseTex"][0] in ready), 0.0, 0.0],
        [*values["AOColor"][:3], values["FurAO"]],
        [values[name] for name in ("SHoffset", "SHadd", "FresnelPow", "FresnelLV")],
        [values[name] for name in ("NearDistance", "NearFurdensity", "NearFurSharpScale", "NearFurLengthGapScale")],
        [*values["LightColor"][:3], values["LightDirOffset"]],
        [*values["DiffuseColor"][:3], values["DiffuseSmooth"]],
        [values["DiffuseWidth"], values["ManualLightmapIntensity"], 0.0, 0.0],
    ]
    rows += [[0.0] * 4] * (MATERIAL_BYTES // 16 - len(rows))
    return np.array(rows, np.float32)


# The effect shaders of some pieces, shorter; p[0].x picks one (cartoon_shading.FX_KINDS). Most give their colour as a
# square root, as the game's do; alpha_mask, dissolve and ghost fade do not.
FX_PIXEL_SHADER = (
    _BUFFERS
    + """
cbuffer Material : register(b9) { float4 p[22]; };
Texture2D fade_tex : register(t3);      SamplerState fade_s : register(s3);
Texture2D light_tex : register(t4);     SamplerState light_s : register(s4);
Texture2D main_tex : register(t6);      SamplerState main_s : register(s6);
Texture2D second_tex : register(t7);    SamplerState second_s : register(s7);
Texture2D third_tex : register(t8);     SamplerState third_s : register(s8);

float edge_term(float3 n, float3 view, float power)
{
    return pow(max(abs(1.0 - max(0.0, dot(n, view))), 1e-6), power);
}

float4 main(VSOut i) : SV_Target
{
    float kind = p[0].x, time = eye.w;
    float2 uv = i.uv;
    float3 n = i.nrm / max(length(i.nrm), 1e-5);
    float3 view = normalize(eye.xyz - i.world);
    float4 result = float4(0.0, 0.0, 0.0, 0.0);
    [branch] if (kind < 1.5)  // harry_tex_noise: scrolling, wobbled by a noise picture, faded by a mask
    {
        float3 wobble = second_tex.Sample(second_s, uv * p[2].zw + p[3].xy * time).rgb;
        float4 c = main_tex.Sample(main_s, uv * p[2].xy + wobble.xy * wobble.xy * p[1].x + p[4].xy + p[3].zw * time);
        float m = third_tex.Sample(third_s, uv).r;
        result = float4(sqrt(max(p[5].rgb * c.rgb * c.rgb * p[1].y, 0.0)), saturate(p[1].y * p[1].z * c.a * m * m));
    }
    else if (kind < 2.5 || kind > 11.5)  // harry_masktex: a scrolling picture faded by a scrolling mask's blue
    {
        float4 c = main_tex.Sample(main_s, uv * p[2].xy + p[4].xy + p[2].zw * time);
        float4 m = second_tex.Sample(second_s, uv * p[3].xy + p[4].zw + p[3].zw * time);
        bool paint = kind > 11.5;  // harry_firework_paint: the second picture's own colours and alpha
        float3 tint = paint ? m.rgb * m.rgb : float3(1.0, 1.0, 1.0);
        result = float4(sqrt(max(c.rgb * c.rgb * p[5].rgb * tint * p[1].x, 0.0)),
                        saturate((paint ? m.a : m.b * m.b) * c.a * p[1].x));
    }
    else if (kind < 3.5)  // harry_fresnel: shows towards its edges (or away from them, inverted)
    {
        float edge = abs(p[2].y - (edge_term(n, view, p[1].z) * p[1].w + p[2].x)) * (1.0 + p[2].z);
        float4 c = main_tex.Sample(main_s, uv * p[3].xy + p[3].zw * time);
        result = float4(sqrt(max(p[5].rgb * c.rgb * c.rgb * p[1].x, 0.0)),
                        saturate(p[1].x * p[1].y * c.a * edge * edge));
    }
    else if (kind < 4.5)  // harry_fire_common: a scrolling glow towards the edges over the picture
    {
        float edge = edge_term(n, view, p[1].x) * 0.96 + 0.04;
        float3 glow = second_tex.Sample(second_s, uv * p[2].xy + p[2].zw * time).rgb;
        float3 c = main_tex.Sample(main_s, uv).rgb;
        result = float4(sqrt(max(p[5].rgb * (glow * glow * edge + edge) + c * c * p[6].rgb, 0.0)), saturate(p[1].y));
    }
    else if (kind < 5.5)  // alpha_mask: tinted, cut by a fading mask, lit by a picture looked up from the normal
    {
        float4 c = main_tex.Sample(main_s, uv * p[2].xy + p[2].zw * time + p[3].xy);
        float m = fade_tex.Sample(fade_s, uv * p[4].xy + p[4].zw * time).r;
        float a = p[1].z > 1.0 ? c.a * m * p[1].y : (p[1].z + m <= 0.99 ? 0.0 : c.a);
        float3 turned = normalize(mul(n, (float3x3)view_proj));
        float4 light = light_tex.Sample(light_s, turned.xy * float2(-0.5, 0.5) + 0.5);
        result = float4(c.rgb * p[5].rgb * p[1].x + light.rgb * p[1].w, a * light.a);
    }
    else if (kind < 6.5)  // simple_dissolve: eaten away by a shape picture, two colours along the edge
    {
        float4 c = main_tex.Sample(main_s, uv) * p[5] * p[1].x;
        float shape = second_tex.Sample(second_s, uv * p[1].w).r;
        float t = clamp((shape - p[1].y) / max(p[1].z, 1e-4), -1.0, 1.0);
        float4 rim = t < -0.5 ? float4(p[6].rgb, (t + 1.0) * 2.0)
                   : t > 0.5 ? float4(p[7].rgb, (1.0 - t) * 2.0)
                   : float4(lerp(p[6].rgb, p[7].rgb, t + 0.5), 1.0);
        float4 left = lerp(c, float4(0.0, 0.0, 0.0, 0.0), (t + 1.0) * 0.5);
        result = float4(rim.rgb * rim.a + left.rgb * (1.0 - rim.a), saturate((left.a + rim.a) * c.a));
    }
    else if (kind < 7.5)  // fx_ghost_fade: fades out downwards, with an edge glow
    {
        float4 c = main_tex.Sample(main_s, uv) * p[5];
        float low = pow(saturate(i.world.y / max(p[1].z, 1e-4)), p[1].w);
        float lifted = pow(saturate((i.world.y - model[3].y) / max(p[1].z, 1e-4)), p[1].w);
        float rim = saturate(pow(saturate(1.0 - abs(dot(n, view))), p[1].x));
        result = float4(c.rgb + saturate(p[6].rgb * rim * p[1].y), saturate(c.a * lerp(low, lifted, p[2].y) * p[2].x));
    }
    else if (kind > 10.5)  // fx_text_anim: words in cells, each turning, waving and stirred by a noise picture
    {
        float2 cells = float2(p[1].y, p[1].x), cell = floor(uv * cells), middle = (cell + 0.5) / cells;
        float random = frac(sin(floor(cell.x * cell.x * cell.x + p[4].z + cell.y) * 12345.58) * 7658.76);
        float swing = lerp(sin(time) * cos(time * p[2].x), -sin(time) * cos(time * p[2].x), random);
        float s, k;
        sincos(radians(p[1].w * swing), s, k);
        float2 d = (uv - middle) * p[1].z;
        float2 at = float2(k * d.x + s * d.y, k * d.y - s * d.x) + middle;
        float noise = second_tex.Sample(second_s, uv * p[2].w + time * p[3].y).r;
        at += noise * p[3].x + float2(sin(time * random) * cos(time), -sin(time) * cos(time * random)) * p[2].y;
        float word = main_tex.Sample(main_s, at).r;
        float trail = main_tex.Sample(main_s, at + noise * p[3].x).r * 2.0 * noise;
        float order = saturate((cells.x * cell.y + cell.x) / (cells.x * cells.y));
        float shown = smoothstep(1.0 - p[4].y, 1.0, 1.0 - order) / max(p[4].x, 1e-5);
        shown = saturate(shown * (1.0 - frac(uv.x * cells.x)));
        result = float4(lerp(p[5].rgb, p[6].rgb, smoothstep(p[2].z, 1.0, trail)),
                        saturate((word * p[3].z + trail * p[3].w) * shown));
    }
    else if (kind > 9.5)  // fx_advanced: a moved, turned picture under a mask, both maybe wobbled by a noise picture
    {
        float2 wobble = p[6].x * second_tex.Sample(second_s, uv * p[4].xy + p[4].zw * time).xy;
        float s, k;
        sincos(radians(p[3].x), s, k);
        float2 at = uv * p[2].xy + p[2].zw - 0.5;
        at = float2(at.x * k - at.y * s, at.x * s + at.y * k) + 0.5 + p[3].yz * time + wobble * p[6].y;
        float4 c = main_tex.Sample(main_s, at);
        float m = third_tex.Sample(third_s, uv * p[7].xy + p[7].zw + p[6].zw * time + wobble).r;
        float a = p[1].x > 1.0 ? c.a * m * p[3].w : (p[1].x + m <= 0.99 ? 0.0 : c.a);
        result = float4(c.rgb * p[5].rgb * p[1].y, saturate(a));
    }
    else if (kind > 8.5)  // fx_flow_anim: a light running over a masked place, an edge glow, fading out downwards
    {
        float4 c = main_tex.Sample(main_s, uv);
        float3 flow = second_tex.Sample(second_s, (uv + p[3].xy * time) * p[3].zw).rgb * p[5].rgb;
        flow *= third_tex.Sample(third_s, uv).r * p[2].z;
        float low = pow(saturate(i.world.y / max(p[1].z, 1e-4)), p[1].w);
        float lifted = pow(saturate((i.world.y - model[3].y) / max(p[1].z, 1e-4)), p[1].w);
        float rim = saturate(pow(saturate(1.0 - abs(dot(n, view))), p[1].x));
        result = float4(c.rgb + flow + saturate(p[6].rgb * rim * p[1].y),
                        saturate(c.a * lerp(low, lifted, p[2].y) * p[2].x));
    }
    else  // harry_firework: a picture over the screen, hopping, shown past a cut-off in steps towards the edges
    {
        float4 placed = mul(float4(i.world, 1.0), view_proj);
        float2 screen = placed.xy / placed.w * float2(0.5, -0.5) + 0.5;
        float steps = max(p[1].y, 1e-4);
        float hop = floor(frac(time * p[1].x) * steps) / steps;
        float4 c = main_tex.Sample(main_s, frac(screen + hop) * p[3].xy + p[3].zw * time);
        float3 lit = c.rgb * c.rgb;
        float edge = edge_term(n, view, 1.0) * 0.96 + 0.04 - p[1].w;
        float levels = max(p[2].y, 1e-4);
        float shown = ceil((lit.r - p[2].x) * levels) / levels * p[1].z * p[2].z;
        result = float4(sqrt(max(lit * p[5].rgb * p[1].z, 0.0)), saturate(edge * shown));
    }
    result.a *= p[0].w;  // an effect node's AlphaMtl
    if (result.a <= 0.002)
        discard;
    result.rgb = lerp(saturate(result.rgb), float3(1.0, 0.62, 0.15), params.z * 0.35);
    return result;
}
"""
)


def fx_data(shading: dict) -> np.ndarray:
    """The Material buffer of an effect-shaded part (FX_PIXEL_SHADER)."""
    kind = shading["kind"]
    v = {**FX_DEFAULTS[kind], **shading["values"]}

    def colour(name):
        value = tuple(v[name]) + (1.0,) * (4 - len(v[name]))
        return list(value[:4])

    # opacity: an effect node's AlphaMtl (sfx_effects.node_look)
    rows = [[float(kind), float(shading.get("glows", False)), 0.0, float(shading.get("opacity", 1.0))]]
    if kind == FX_NOISE:
        c = colour("color")
        rows += [
            [v["tex_noise_str"], v["brightness"], c[3], 1.0],
            [v["tex_scalar_u"], v["tex_scalar_v"], v["noise_scalar_u"], v["noise_scalar_v"]],
            [v["tex_noise_speedx"], v["tex_noise_speedy"], v["tex_speedx"], v["tex_speedy"]],
            [v["tex_offset_u"], v["tex_offset_v"], 0.0, 0.0],
            c,
        ]
    elif kind == FX_CLAMP:  # harry_tex_noise's sums with nothing moving
        c = colour("color")
        rows[0][0] = float(FX_NOISE)
        rows += [
            [0.0, v["brightness"], c[3], 1.0],
            [v["uv_scalar_u"], v["uv_scalar_v"], 1.0, 1.0],
            [0.0] * 4,
            [v["uv_offset_u"], v["uv_offset_v"], 0.0, 0.0],
            c,
        ]
    elif kind in (FX_MASK, FX_PAINT):
        rows += [
            [v["a_brightness"], 0.0, 0.0, 0.0],
            [v["a_tex_scale_u"], v["a_tex_scale_v"], v["a_tex_speed_u"], v["a_tex_speed_v"]],
            [v["a_mask_scale_u"], v["a_mask_scale_v"], v["a_mask_speed_u"], v["a_mask_speed_v"]],
            [v["a_tex_offset_u"], v["a_tex_offset_v"], v["a_mask_offset_u"], v["a_mask_offset_v"]],
            colour("a_color"),
        ]
    elif kind == FX_FRESNEL:
        c, base = colour("a_color"), v["a_fresnel_basereflectfraction"]
        rows += [
            [v["a_brightness"], c[3], v["a_fresnel_exponent"], 1.0 - base],
            [base, v["a_fresnel_invert"], v["a_vertex_alpha_value"], 0.0],
            [v["a_scalar_u"], v["a_scalar_v"], v["a_speed_u"], v["a_speed_v"]],
            [0.0] * 4,
            c,
        ]
    elif kind == FX_FIRE:
        rows += [
            [v["fre_exponent"], colour("color")[3], 0.0, 0.0],
            [v["fre_tile_u"], v["fre_tile_v"], v["fre_x"], v["fre_y"]],
            [0.0] * 4,
            [0.0] * 4,
            colour("fre_color"),
            colour("color"),
        ]
    elif kind == FX_ALPHA_MASK:
        rows += [
            [v["emissive"], v["alpha"], v["threshold"], v["change_color_bright"]],
            [v["u_scale"], v["v_scale"], v["u_speed"], v["v_speed"]],
            [v["u_offset"], v["v_offset"], 0.0, 0.0],
            [v["u_scale1"], v["v_scale1"], v["u_speed1"], v["v_speed1"]],
            colour("tint_color"),
        ]
    elif kind == FX_DISSOLVE:
        rows += [
            [v["ColorIntensity"], v["dissolving"], v["disso_range"], v["DissolveTexTrans"]],
            [0.0] * 4,
            [0.0] * 4,
            [0.0] * 4,
            colour("MainColor"),
            colour("disso_color"),
            colour("disso_color_2"),
        ]
    elif kind == FX_FIREWORK:
        c = colour("color")
        rows += [
            [v["firespeed"], v["firestep"], v["brightness"], v["subFre"]],
            [v["steplength"], v["colorstep"], c[3], 0.0],
            [v["tint"], v["tint"] * 0.5, v["speedx"], v["speedy"]],
            [0.0] * 4,
            c,
        ]
    elif kind == FX_FLOW:
        # Without both its pictures no light runs (approximate: what the game puts in an empty slot isn't known)
        runs = all(shading["textures"].get(name) for name in ("FlowLightNoiseTex", "FlowLightMaskTex"))
        rows += [
            [v["_Power"], v["_Intensity"], v["_FadeDistanceIntensity"], v["_FadePower"]],
            [v["_Opacity"], v["_StaticHeight"], v["FlowLightIntensity"] if runs else 0.0, 0.0],
            [v["FlowLightSpeedU"], v["FlowLightSpeedV"], v["FlowLightNoiseTillingU"], v["FlowLightNoiseTillingV"]],
            [0.0] * 4,
            colour("MainColor"),
            colour("_RimColor"),
        ]
    elif kind == FX_ADVANCED:
        wobbles = v["tex_noise_str"] if "DISTORTION_ENABLE" in shading.get("switches", ()) else 0.0
        rows += [
            [v["threshold"], v["emissive"], 0.0, 0.0],
            [v["base_tex_tile_u"], v["base_tex_tile_v"], v["base_tex_offset_u"], v["base_tex_offset_v"]],
            [v["base_tex_rotation"], v["u_speed"], v["v_speed"], v["alpha"]],
            [v["noise_scalar_u"], v["noise_scalar_v"], v["tex_noise_speedx"], v["tex_noise_speedy"]],
            colour("tint_color"),
            [wobbles, v["distortion_base_str"], v["u_speed1"], v["v_speed1"]],
            [v["mask_tex_scale_u"], v["mask_tex_scale_v"], v["mask_tex_offset_u"], v["mask_tex_offset_v"]],
        ]
    elif kind == FX_TEXT:
        rows += [
            [v[name] for name in ("GridRowNum", "GridColNum", "TextScale", "RotateAngle")],
            [v[name] for name in ("RotateSpeed", "WaveScale", "ColorLerp", "NoiseTiling")],
            [v[name] for name in ("NoiseScale", "NoiseSpeed", "TextAlpha", "TrailingAlpha")],
            [v["ShowUpSolfScale"], v["ShowUpScale"], v["RotateRandSeed"], 0.0],
            colour("MainColor"),
            colour("SecondColor"),
        ]
    elif kind == FX_GHOST:
        rows += [
            [v["_Power"], v["_Intensity"], v["_FadeDistanceIntensity"], v["_FadePower"]],
            [v["_Opacity"], v["_StaticHeight"], 0.0, 0.0],
            [0.0] * 4,
            [0.0] * 4,
            colour("_MainColor"),
            colour("_RimColor"),
        ]
    rows += [[0.0] * 4] * (MATERIAL_BYTES // 16 - len(rows))
    return np.array(rows, np.float32)


FX_SPEEDS = ("tex_speedx", "tex_speedy", "tex_noise_speedx", "tex_noise_speedy", "a_tex_speed_u", "a_tex_speed_v",
             "a_mask_speed_u", "a_mask_speed_v", "a_speed_u", "a_speed_v", "fre_x", "fre_y", "u_speed", "v_speed",
             "u_speed1", "v_speed1")


def material_data(shading: dict, ready, fades=False) -> np.ndarray:
    """
    The Material buffer for a part; ready: the names of its loaded textures (what needs another is off), fades:
    whether the part is see-through rather than cut out.
    """
    if shading["shader"] == ICE:
        return ice_data(shading, ready)
    if shading["shader"] == FUR:
        return fur_data(shading, ready)
    if shading["shader"] == FX:
        return fx_data(shading)
    values = {**DEFAULTS, **shading["values"]}
    switches, shader = shading["switches"], shading["shader"]
    highlight, strength = (1.0, 1.0, 1.0), values["SpecularIntensity"]
    if shader == "cartoon_cloth_v2":
        highlight = values["SpecularColorTint"][:3]
        if "MaskTex" in ready:  # it can limit the strength
            strength += (min(max(strength, 0.0), 1.0) - strength) * values["MaskAreaControl"]
    flow = "FLOW_LIGHT_ENABLE" in switches and "FlowLightMaskTex" in ready and "FlowLightNoiseTex" in ready
    glow = "EMISSION_ENABLE" in switches and "EmissionTex" in ready
    rim = values["FresnelIntensity"] if "ENABLE_FRESNEL_LIGHTING" in switches else 0.0
    main, base = values["MainColor"], values["BaseColor"]
    glows = []
    for channel in "RGBA":
        colour, power = values[f"Emission{channel}Color"], values[f"Emission{channel}Intensity"]
        glows.append([*(part * power for part in colour[:3]), 0.0])
    rows = [
        [main[0] * base[0], main[1] * base[1], main[2] * base[2], base[3]],
        [*values["LightColor"][:3], values["LightDirOffset"]],
        [*values["DiffuseColor"][:3], values["DiffuseSmooth"]],
        [values[name] for name in ("EdgelightSmooth", "EdgeLightWidth", "EdgelightIntensity", "DiffuseWidth")],
        [*highlight, strength],
        [
            float(shader in CLOTH_SHADERS or shader in FACE_SHADERS),
            values["SpecularPower"],
            float(shader in FACE_SHADERS),
            float(fades),
        ],
        [*values["FlowLightColor"][:3], values["FlowLightIntensity"]],
        [values[name] for name in FLOW_SPEEDS],
        [values["FlowLightNoiseTilling"], values["FlowMaskTexTiling"], values["FlowMaskTexNoiseIntensity"], 0.0],
        [*values["FresnelColor"][:3], values["FresnelPower"]],
        [values[f"Emission{channel}UVScale"] for channel in "RGBA"],
        *glows,
        [*(float(name in ready) for name in REQUIRED), float("HIGH_LIGHT_ENABLE" in switches)],
        [float(flow), float(glow), rim, float("LIGHTING_DISABLE" in switches)],
        [*values["FaceShadowColor"][:3], float("SHADOWMASK_ENABLE" in switches)],
        [values[f"FaceShadow{name}"] for name in ("U", "V", "Pow", "Factor")],
        [values[name] for name in ("FaceShadowOffset", "FaceShadowSolf", "IsHightLevelModel", "NeckShadow_Male")],
        values["EarShadowUV"],
        values["NeckShadowUV"],
        *lens_data(shading.get("lens"), ready),
        *([[0.0] * 4] * 3),  # faded_material's
    ]
    return np.array(rows, np.float32)


def faded_material(rows: np.ndarray, shader, look, solid: bool, ready) -> np.ndarray:
    """
    A part's Material buffer while an effect plays on the whole piece. look: (opacity, dissolve), as
    sfx_effects.ShaderControl.look gives it; solid: the part is cut out or opaque, not see-through by its picture.
    """
    opacity, dissolve = look
    rows = rows.copy()
    if shader == FX:
        rows[0, 3] *= opacity
    elif shader == ICE:
        rows[3, 1] *= opacity
    elif shader != FUR:  # fur has no opacity of its own: the view leaves it out when it is mostly gone
        rows[FADE_ROW] = (1.0, opacity, 0.0, 0.0)
        rows[FADE_ROW + 2, 3] = float(solid)
        if dissolve is not None and DISSOLVE_TEXTURE in ready:
            cut_off, width, near, far = dissolve
            rows[FADE_ROW, 2:] = (1.0, cut_off)
            rows[FADE_ROW + 1] = (*near, width)
            rows[FADE_ROW + 2, :3] = far
    return rows


def lens_data(layers, ready) -> list:
    """The Material buffer's rows for a moving lens (cartoon_shading.with_lens); all zero without one."""
    rows = [[0.0] * 4 for _ in range(LENS_ROWS)]
    if not layers or LENS_BASE not in ready or LENS_TEXTURES[0] not in ready:
        return rows
    rows[0][0] = 1.0
    for number, (motion, place, colour) in enumerate(layers[:4]):
        if colour is None:
            continue
        rows[1 + number * 3] = list(motion)
        rows[2 + number * 3] = list(place) if LENS_TEXTURES[1] in ready else [*place[:2], 0.0, place[3]]
        rows[3 + number * 3] = [*colour, 1.0]
    return rows


def lens_moves(layers) -> bool:
    """Whether a lens's layers move by themselves."""
    return any(
        colour is not None and motion[3] != 0 and (int(motion[0]) != 2 or place[0] != 0 or place[1] != 0)
        for motion, place, colour in layers or ()
    )


FLOW_SPEEDS = ("FlowLightSpeedU", "FlowLightSpeedV", "FlowMaskTexSpeedU", "FlowMaskTexSpeedV")


def is_moving(shading: dict, ready) -> bool:
    """Whether the part's lights move, so the view has to keep drawing."""
    if shading["shader"] == ICE:
        values = {**ICE_DEFAULTS, **shading["values"]}
        return bool(values["_SpeedX"] or values["_SpeedY"])
    if shading["shader"] == FUR:
        return False
    if shading["shader"] == FX:
        values = {**FX_DEFAULTS[shading["kind"]], **shading["values"]}
        if shading["kind"] == FX_FIREWORK:  # it hops by the clock
            return bool(values.get("firespeed"))
        if shading["kind"] == FX_TEXT:
            return True
        if shading["kind"] == FX_FLOW:  # only with something to run over it
            return bool(shading["textures"].get("FlowLightNoiseTex") and shading["textures"].get("FlowLightMaskTex"))
        return any(values.get(name) for name in FX_SPEEDS)
    if shading.get("lens") and LENS_BASE in ready and LENS_TEXTURES[0] in ready and lens_moves(shading["lens"]):
        return True
    if "FLOW_LIGHT_ENABLE" not in shading["switches"] or not {"FlowLightMaskTex", "FlowLightNoiseTex"} <= set(ready):
        return False
    values = {**DEFAULTS, **shading["values"]}
    return any(values[name] for name in FLOW_SPEEDS)


def _load(index, paths, loaded):
    """On a thread: each texture as a QImage (None when it can't be read)."""
    from core.npk.stage_export import decode_texture

    images = {}
    for path in paths:
        images[path] = None
        try:
            found = index.read(path)
            if found is None:
                get_logger().warning("Shading texture not found: %s", path)
                continue
            image = decode_texture(found[0])
            if max(image.size) > TEXTURE_SIZE:
                image.thumbnail((TEXTURE_SIZE, TEXTURE_SIZE))
            image = image.convert("RGBA")
            data, (width, height) = image.tobytes(), image.size
            images[path] = QtGui.QImage(data, width, height, width * 4, QtGui.QImage.Format.Format_RGBA8888).copy()
        except Exception:
            get_logger().exception("Could not load the shading texture %s", path)
    try:
        loaded.emit(images)
    except RuntimeError:  # the window closed meanwhile
        pass


class Shading(QtCore.QObject):
    """
    Gives a 3D view's parts the cartoon shading. A part keeps the plain look until its textures are loaded (on a
    thread), and for good when one it can't do without is missing.
    """

    loaded = QtCore.Signal(object)
    changed = QtCore.Signal()  # more textures are ready: apply() again

    def __init__(self, parent=None):
        super().__init__(parent)
        self._images: dict[str, QtGui.QImage] = {}  # loaded, not yet handed to the view
        self._missing: set[str] = set()
        self._loading: set[str] = set()
        self.waiting = False  # whether apply() left a part plain until its textures are loaded
        self._own: dict[int, tuple[str, object]] = {}  # id of a picture a shading brings (PIL) -> (its path, it)
        self._own_count = 0
        self.loaded.connect(self._loaded)

    def _loaded(self, images):
        self._loading.difference_update(images)
        for path, image in images.items():
            if image is None:
                self._missing.add(path)
            else:
                self._images[path] = image
        self.changed.emit()

    def apply(self, view, index, shadings):
        """
        Shade the view's objects: (object, its parts' shading: dicts or None) pairs. Leave out a part, or pass
        nothing at all, and it gets its plain look back.
        """
        plan, paths, own = [], set(), {}
        for obj, parts in shadings:
            for part, shading in zip(obj.parts, parts):
                dissolve = getattr(obj, "dissolve_picture", None)
                if dissolve and shading is None:
                    shading = UNLIT  # the plain look can't dissolve
                wanted = wanted_textures(shading) if shading is not None else {}
                if dissolve and shading["shader"] not in (ICE, FUR, FX):
                    wanted[DISSOLVE_TEXTURE] = dissolve
                for name, image in ((shading or {}).get("images") or {}).items():
                    if id(image) not in self._own:  # held, so that ids stay unique
                        self._own_count += 1
                        self._own[id(image)] = (f"image:{self._own_count}", image)
                    path = self._own[id(image)][0]
                    own[path] = image
                    wanted[name] = path
                # an effect piece without its own picture would be a white sheet over the outfit
                needed = REQUIRED + ("FlowLightMaskTex",) if shading is not None and shading["shader"] == FX else REQUIRED
                if any(wanted.get(name) in self._missing for name in needed):
                    shading = None
                wanted = {name: path for name, path in wanted.items() if path not in self._missing}
                if shading is not None:
                    paths.update(wanted.values())
                    plan.append((part, shading, wanted))
        self._images = {path: image for path, image in self._images.items() if path in paths}
        for path in list(self._images):
            view.set_texture(_key(path), self._images.pop(path), path)
        from gui.widgets.scene_render import pil_to_qimage

        for path, image in own.items():
            if _key(path) not in view.textures:
                view.set_texture(_key(path), pil_to_qimage(image), path)
        self._own = {key: value for key, value in self._own.items() if value[0] in own}
        view.kept_textures = {_key(path) for path in paths}  # not dropped between one colour of a piece and the next
        shaded = set()
        for part, shading, wanted in plan:
            if all(_key(path) in view.textures for path in wanted.values()):
                shaded.add(part)
                part.set_shading(shading, {name: _key(path) for name, path in wanted.items()})
        for obj in view.objects:
            for part in obj.parts:
                if part not in shaded:
                    part.set_shading(None, {})
        view.drop_unused_textures()
        absent = [path for path in paths if _key(path) not in view.textures]
        self.waiting = bool(absent)
        load = sorted(path for path in absent if path not in self._loading)
        if load:
            self._loading.update(load)
            threading.Thread(target=_load, args=(index, load, self.loaded), daemon=True).start()
        view.update()


def _key(path: str) -> str:
    return f"shading:{path.lower()}"
