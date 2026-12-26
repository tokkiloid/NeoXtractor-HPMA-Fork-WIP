"""
Drawing effects in the 3D view, after the meshes, tested against their depth: particles as pictures facing the camera
(see-through ones far to near, glowing ones adding light), and mesh parts (sfx_effects.MeshEmitter) with repeating
pictures (MESH_KEY) or the game's effect shaders (MESH_PIXEL_SHADER, a MeshLook key).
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

# The game's effect shaders for mesh parts, in our own words; core.npk.effect_shading lists them and packs p[]. What
# needs the mesh's normals comes in the corner's colour (effect_vertices): the edge of EDGED kinds in its alpha (the
# corner's own alpha moves to its red), the way LIT kinds face on the screen in its red and green, how high RAISED kinds
# are over the floor and over the model's origin in its green and blue
MESH_PIXEL_SHADER = """
cbuffer Camera : register(b0) { row_major float4x4 view_proj; float4 light_dir; };
cbuffer Look : register(b2) { float4 p[20]; };
Texture2D t0 : register(t3);  SamplerState s0 : register(s3);
Texture2D t1 : register(t4);  SamplerState s1 : register(s4);
Texture2D t2 : register(t5);  SamplerState s2 : register(s5);
Texture2D t3 : register(t6);  SamplerState s3 : register(s6);
Texture2D t4 : register(t7);  SamplerState s4 : register(s7);
Texture2D t5 : register(t8);  SamplerState s5 : register(s8);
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

float4 clamped(float2 uv, float4 vc)  // one picture, not repeating, its place maybe wobbled
{
    float2 n = t1.Sample(s1, uv * p[3].xy + p[3].zw).xy;
    float4 c = t0.Sample(s0, uv * p[2].xy + p[2].zw + n * n * p[1].w);
    float3 rgb = sqrt(max(p[1].x * p[5].rgb * c.rgb * c.rgb, 0.0));
    return float4(rgb, saturate(p[1].x * p[1].y * c.a * vc.a) * p[1].z);
}

float4 masked(float2 uv, float4 vc)  // a scrolling picture faded by a scrolling mask
{
    float4 c = t0.Sample(s0, uv * p[2].xy + p[2].zw);
    float4 mask = t1.Sample(s1, uv * p[3].xy + p[3].zw);
    bool paints = p[1].z > 0.5;  // the mask tints it and its alpha cuts, not its blue
    float3 tint = paints ? mask.rgb * mask.rgb : float3(1.0, 1.0, 1.0);
    float m = paints ? mask.a : mask.b * mask.b;
    float3 rgb = sqrt(max(c.rgb * c.rgb * p[5].rgb * tint * p[1].x, 0.0));
    return float4(rgb, saturate(m * c.a * p[1].x * vc.a) * p[1].y);
}

float ramp(float from, float to, float x)  // a smoothstep that turns into a plain step when its ends meet
{
    float wide = abs(to - from) < 0.0001 ? 0.0001 : to - from;
    float t = saturate((x - from) / wide);
    return t * t * (3.0 - 2.0 * t);
}

float speck(float2 cell)
{
    float3 q = frac(float3(cell.x, cell.y, cell.x) * 0.1031);
    q += dot(q, q.yzx + 33.33);
    return frac((q.x + q.y) * q.z);
}

float grain(float2 uv)  // smooth noise
{
    float2 cell = floor(uv), f = frac(uv);
    f = f * f * (3.0 - 2.0 * f);
    return lerp(lerp(speck(cell), speck(cell + float2(1.0, 0.0)), f.x),
                lerp(speck(cell + float2(0.0, 1.0)), speck(cell + float2(1.0, 1.0)), f.x), f.y);
}

float4 eaten(float4 c, float2 uv, float2 wobble)  // fx_advanced's dissolve: a jittered, two-coloured edge
{
    float2 at = turn(uv * p[17].xy + p[17].zw, p[12].w);
    float shape = t5.Sample(s5, at + wobble * p[16].y).r;
    float reach = p[13].z;
    float gone = (1.0 - p[13].x) * (1.0 + 2.0 * reach) - reach;
    float left = ramp(max(0.0, gone - reach), min(1.0, gone + reach), shape);
    float2 spot = at + p[16].zw;
    float n = grain(spot * 5.0);
    float shade = ramp(0.0, max(p[13].y, 0.0001), saturate(left - (1.0 - n) * (1.0 - left) / max(n, 0.0001)));
    float jitter = (grain(spot * 1.6 + float2(0.3, 0.237)) * 2.0 - 1.0) * p[14].w * 0.5;
    float shift = p[15].w - 0.5, lost = 1.0 - shade;
    float3 rgb = lerp(c.rgb, p[14].rgb, ramp(0.0, 0.5, lost));
    rgb = lerp(rgb, p[15].rgb, ramp(saturate(0.5 - shift + jitter), saturate(1.0 - shift + jitter), lost));
    float a = max(abs(shade + (shade - step(1.0, shade)) * p[13].w), 1e-6);
    a = pow(a, clamp((1.0 - p[16].x) * 5.0, 0.001, 5.0));
    return float4(rgb, c.a * saturate(a));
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
    float4 c = float4(rgb, a);
    if (p[12].z > 0.5)
        c = eaten(c, uv, wobble);
    return float4(c.rgb, saturate(c.a * vc.a));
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

float4 cut(float4 c, float over, float3 near, float3 far)  // shown where over (picture less cut-off) is below 0
{
    float t = clamp(over, -1.0, 1.0);
    float4 edge = t < -0.5 ? float4(near, (t + 1.0) * 2.0)
                : t > 0.5 ? float4(far, (1.0 - t) * 2.0)
                : float4(lerp(near, far, t + 0.5), 1.0);
    float4 left = lerp(c, 0.0, (t + 1.0) * 0.5);
    return float4(edge.rgb * edge.a + left.rgb * (1.0 - edge.a), (left.a + edge.a) * c.a);
}

float4 dissolved(float2 uv, float4 vc)  // a tinted picture shown where its dissolve picture is below the cut-off
{
    float4 c = t0.Sample(s0, uv) * p[5] * p[1].z;
    c = cut(c, (t1.Sample(s1, uv * p[2].x).r - p[1].x) / max(p[1].y, 0.0001), p[3].rgb, p[4].rgb);
    return float4(c.rgb, saturate(c.a * vc.a) * p[1].w);
}

float4 revealed(float2 uv, float4 vc)  // a picture shown up to a wobbled front along its U or V, the front coloured
{
    float2 n = t1.Sample(s1, uv * p[2].xy + p[2].zw).xy;
    float2 at = uv + n * n * p[1].x;
    float along = lerp(at.y, at.x, p[1].y);
    float4 c = t0.Sample(s0, uv);
    float3 rgb = lerp(p[3].rgb, p[5].rgb * c.rgb * c.rgb, step(along, p[1].z - p[1].w)) * p[4].x;
    return float4(sqrt(max(rgb, 0.0)), saturate(p[4].x * p[5].a * c.a * step(along, p[1].z) * vc.a) * p[4].y);
}

float4 complexed(float2 uv, float4 vc)  // fx_complex and alpha_mask
{
    float2 wobble = p[7].x * t4.Sample(s4, uv * p[6].xy + p[6].zw).xy;
    float4 c = t0.Sample(s0, uv * p[2].xy + p[2].zw + wobble);
    float m = t1.Sample(s1, uv * p[3].xy + p[3].zw + wobble).r;
    float4 light = t2.Sample(s2, vc.rg * p[5].xy + 0.5);
    float a = p[4].y > 1.0 ? c.a * m * p[4].x : (p[4].y + m <= 0.99 ? 0.0 : c.a);
    c = float4(c.rgb * p[1].rgb * p[1].w + light.rgb * p[4].z, a * light.a);
    if (p[7].w > 0.5)
    {
        float shape = t3.Sample(s3, uv * p[8].xy + p[8].zw + wobble * p[9].w).r;
        c = cut(c, (shape - p[7].y) / max(p[7].z, 0.0001), p[9].rgb, p[10].rgb);
    }
    return float4(c.rgb, saturate(c.a * vc.a));
}

float4 flipbook(float2 uv, float4 vc, bool noisy)  // one cell of a sprite sheet, its place maybe wobbled
{
    float2 wobble = 0.0;
    if (noisy)
    {
        float3 n = t1.Sample(s1, uv * p[3].xy + p[3].zw).rgb;
        wobble = n.xy * n.xy * p[2].x;
    }
    float4 c = t0.Sample(s0, uv * p[1].xy + p[1].zw + wobble);
    float3 rgb = sqrt(max(p[5].rgb * c.rgb * c.rgb * p[2].y, 0.0));
    return float4(rgb, saturate(p[2].y * p[2].z * c.a * vc.a) * p[2].w);
}

float4 trail01(float2 uv, float4 vc)  // the older trail: a sliding mask, the main picture bent by powers
{
    float len = p[2].y, side = sign(len);
    float along = uv.y * len + p[2].z * (-len - side) + saturate(side);
    float narrow = smoothstep(p[3].x, p[3].y, abs(along - p[2].w));
    float x = saturate(lerp(uv.x, (uv.x - 0.5) * p[2].x, narrow) + narrow * 0.5);
    float y = min(pow(max(abs(along), 1e-6), p[3].z), pow(max(abs(1.0 - along), 1e-6), -p[3].z));
    float2 at = float2(x, y * p[3].w * sign(p[3].z) + p[6].x);
    float n = t1.Sample(s1, uv * p[4].xy + p[4].zw).r;
    float m = t2.Sample(s2, float2(uv.x, along)).r;
    m *= m;
    float4 c = t0.Sample(s0, at + n * n * p[1].x * (1.0 - m));
    float cut = saturate(pow(max(m, 1e-6), p[1].y));
    float4 col = float4(c.rgb * c.rgb, c.a) * p[5] * (step(p[1].z, cut) * cut) * vc * p[1].w;
    return float4(sqrt(max(col.rgb, 0.0)), saturate(col.a) * p[6].y);
}

float4 frozen(float2 uv, float4 vc)  // simple_ice; the corner's red is its alpha, green how far inside the ice it is
{
    float2 at = uv * p[2].xy + p[2].zw;
    float4 c = t0.Sample(s0, at) * p[1];
    float inside = smoothstep(0.0, max(p[4].x, 1e-5), saturate(vc.g));
    float blue = saturate(c.b) * 31.0, below = floor(blue);  // a 1024 x 32 grading table
    float2 cell = saturate(c.rg) * float2(0.0302734375, 0.96875) + float2(0.00048828125 + below / 32.0, 0.015625);
    float3 graded = lerp(t1.SampleLevel(s1, cell, 0).rgb, t1.SampleLevel(s1, cell + float2(1.0 / 32.0, 0.0), 0).rgb,
                         blue - below);
    float3 colour = lerp(c.rgb, graded, inside * p[8].x);
    float3 bump = t3.Sample(s3, at * p[4].z).xyz * 2.0 - 1.0;
    float3 turned = normalize(mul(bump, (float3x3)view_proj));
    float3 lit = t2.SampleLevel(s2, float2(turned.x, -turned.y) * 0.5 + 0.5, p[5].w).rgb * p[5].x;
    lit = pow(max(lerp(dot(lit, float3(0.2125, 0.7154, 0.0721)).xxx, lit, p[5].y), 0.0), p[5].z);
    float from = 1.0 - p[7].x, t = saturate((vc.a - from) / max(1.0 - from, 1e-5));
    t = t * t * (3.0 - 2.0 * t);
    float3 glow = p[6].rgb * p[6].w * (vc.a > p[7].y ? p[7].z : t * (p[7].z * t * (1.0 - p[7].w) + p[7].w));
    glow = saturate(glow);
    float3 rgb = lerp(colour, lit + glow, inside * (1.0 - p[4].w * (1.0 - glow.r)));
    return float4(rgb, saturate(max(c.a, dot(rgb, float3(0.299, 0.587, 0.114))) * p[4].y * vc.r));
}

float4 burning(float2 uv, float4 vc)  // harry_fire_common: a scrolling glow towards the edges over the picture
{
    float edge = pow(max(vc.a, 1e-6), p[1].x) * 0.96 + 0.04;
    float3 glow = t1.Sample(s1, uv * p[2].xy + p[2].zw).rgb;
    float3 c = t0.Sample(s0, uv).rgb;
    return float4(sqrt(max(p[5].rgb * (glow * glow * edge + edge) + c * c * p[3].rgb, 0.0)), saturate(p[1].y * vc.r));
}

float4 ghostly(float2 uv, float4 vc, bool flows)  // fx_ghost_fade and fx_flow_anim: fading out downwards, edges aglow
{
    float4 c = t0.Sample(s0, uv);
    if (flows)
        c.rgb += t1.Sample(s1, (uv + p[3].xy) * p[3].zw).rgb * p[5].rgb * t2.Sample(s2, uv).r * p[2].z;
    else
        c *= p[5];
    float2 high = pow(max(saturate(vc.gb / max(p[1].z, 1e-4)), 1e-6), p[1].w);
    float rim = saturate(pow(max(saturate(vc.a), 1e-6), p[1].x));
    float shown = lerp(high.x, high.y, p[2].y) * p[2].x * vc.r;
    return float4(c.rgb + saturate(p[6].rgb * rim * p[1].y), saturate(c.a * shown));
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
    else if (kind < 8.5)
        c = dissolved(i.uv, i.color);
    else if (kind < 10.5)
        c = flipbook(i.uv, i.color, kind > 9.5);
    else if (kind < 11.5)
        c = trail01(i.uv, i.color);
    else if (kind < 12.5)
        c = masked(i.uv, i.color);
    else if (kind < 13.5)
        c = clamped(i.uv, i.color);
    else if (kind < 14.5)
        c = revealed(i.uv, i.color);
    else if (kind < 16.5)
        c = complexed(i.uv, i.color);
    else if (kind < 17.5)
        c = frozen(i.uv, i.color);
    else if (kind < 18.5)
        c = burning(i.uv, i.color);
    else
        c = ghostly(i.uv, i.color, kind > 19.5);
    if (c.a <= 0.002)
        discard;
    return c;
}
"""
MESH_SLOTS = 6  # pictures MESH_PIXEL_SHADER takes (t3 to t8)
MESH_FRESNEL = 6  # core.npk.effect_shading.FRESNEL: its corners' alpha carries the edge (edge_terms)
MESH_FIREWORK = 7  # core.npk.effect_shading.FIREWORK: the same edge; rows[15] gets the view's size in pixels
MESH_ICE = 17  # core.npk.effect_shading.ICE: an edge both ways round, and how far inside the ice each corner is
RAISED = (19, 20)  # core.npk.effect_shading.GHOST and FLOW: they fade by height, with an edge both ways round
EDGED = (MESH_FRESNEL, MESH_FIREWORK, MESH_ICE, 18, *RAISED)  # 18: core.npk.effect_shading.FIRE
LIT = (15, 16)  # core.npk.effect_shading.ALPHA_MASK and COMPLEX: a light picture looked up from the normal
LOOK_BYTES = 320  # its values: 20 float4


class MeshLook(str):
    """
    The texture key of a shaded mesh part's draw (a MESH_KEY key, its main picture), with what MESH_PIXEL_SHADER
    needs: keys (each picture's texture key, None: white), repeats (each picture's) and values ((20, 4) float32).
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
    An effect playing in the view: its emitters, their texture keys (None: none) and place(time) -> the 4x4
    column-vector matrix from the effect's space to the view's, or None while hidden. start: the view's time it began
    at. clock(time) -> its own time, or None while it isn't playing (default: from start).
    """

    def __init__(self, emitters, textures, place, name="", start=0.0, clock=None):
        self.emitters, self.textures, self.place, self.name = list(emitters), list(textures), place, name
        self.start = start
        self.clock = clock or (lambda time: max(0.0, time - self.start))
        self.past = {}  # trail_vertices' points by streak and step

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
    points = in_view(particles["position"], to_view)
    grow = abs(np.linalg.det(to_view[:3, :3])) ** (1 / 3)
    size = particles["size"] * grow
    cos, sin = np.cos(particles["angle"]), np.sin(particles["angle"])
    across = CORNERS[None, :, 0] * size[:, None, 0]  # (N, 6)
    down = CORNERS[None, :, 1] * size[:, None, 1]
    along_right = across * cos[:, None] - down * sin[:, None]
    along_up = across * sin[:, None] + down * cos[:, None]
    places = points[:, None] + along_right[..., None] * right + along_up[..., None] * up  # (N, 6, 3)
    rects = np.asarray(frames, float)[np.clip(particles["frame"], 0, len(frames) - 1)]  # (N, 4)
    uv = rects[:, None, :2] + CORNER_UV[None] * (rects[:, None, 2:] - rects[:, None, :2])
    color = np.repeat(particles["color"][:, None, :], 6, 1)
    return np.concatenate([places, uv, color], 2).reshape(-1, 9).astype(np.float32)


TRAIL_STEP = 1.0 / 40.0  # seconds between the points of a streak, at whole steps of the view's time


def in_view(points: np.ndarray, to_view: np.ndarray) -> np.ndarray:
    """Points of an effect's space in the view's."""
    return points[:, :3] @ to_view[:3, :3].T + to_view[:3, 3]


def trail_vertices(trail, effect, time: float, eye, places: dict) -> np.ndarray:
    """
    (6N, 9) float32 vertices of a streak (sfx_particles.Trail): a ribbon facing the camera through where its head was
    in the view, so it follows the bone it is on. places caches effect.place(view time) for this frame; the points at
    whole steps are kept on the effect (effect.past) until the streak leaves them.
    """
    def point(when):
        """(place in the view, width, life phase) of its head then, None while it is off, False: the effect was."""
        local = effect.clock(when)
        if local is None:
            return False
        if when not in places:
            places[when] = effect.place(when)
        to_view = places[when]
        head = trail.head(local) if to_view is not None else None
        if head is None:
            return None
        to_view = np.asarray(to_view, float)
        position, width, phase = head
        return (to_view[:3, :3] @ position + to_view[:3, 3],
                width * abs(np.linalg.det(to_view[:3, :3])) ** (1 / 3), phase)

    past = effect.past.get(id(trail), {})
    kept = effect.past[id(trail)] = {}
    points, widths, ages, phases = [], [], [], []
    last = int(np.ceil(time / TRAIL_STEP - 1e-6)) - 1
    first = int(np.floor((time - trail.life) / TRAIL_STEP + 1e-6)) + 1
    for step in (None, *range(last, first - 1, -1), "end"):
        when = time if step is None else time - trail.life if step == "end" else step * TRAIL_STEP
        if isinstance(step, int):
            found = kept[step] = past[step] if step in past else point(when)
        else:
            found = point(when)
        if found is False:
            break
        if found is None:
            if points:
                break  # what came before was another run of it
            continue
        points.append(found[0])
        widths.append(found[1])
        ages.append(time - when)
        phases.append(found[2])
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
    along = ages / trail.life
    places_of = (trail.picture(along, 0.0), trail.picture(along, 1.0))
    return ribbon(points, np.array(widths[:count]) * taper, places_of, color, eye)


def ribbon(points, widths, uvs, colors, eye) -> np.ndarray:
    """(6 (N - 1), 9) float32 vertices of a strip through N points, facing the camera; uvs: of its two edges."""
    tangent = np.gradient(points, axis=0)
    side = np.cross(tangent, eye - points)
    length = np.linalg.norm(side, axis=1, keepdims=True)
    side = np.where(length > 1e-9, side / np.maximum(length, 1e-9), 0.0) * (np.asarray(widths)[:, None] / 2)
    edges = np.stack([np.hstack([points - side, uvs[0], colors]), np.hstack([points + side, uvs[1], colors])])
    first = np.arange(len(points) - 1)
    corners = [(0, first), (1, first), (1, first + 1), (0, first), (1, first + 1), (0, first + 1)]
    return np.stack([edges[edge, at] for edge, at in corners], 1).reshape(-1, 9).astype(np.float32)


def strip_vertices(strips, to_view, eye) -> np.ndarray:
    """The vertices of an emitter's streaks (sfx_particles.Ribbons, CopiedStreaks), far to near."""
    grow = abs(np.linalg.det(to_view[:3, :3])) ** (1 / 3)
    made = []
    for points, widths, uvs, colors in strips:
        points = points @ to_view[:3, :3].T + to_view[:3, 3]
        if len(points) > 1 and np.ptp(points, axis=0).max() > 1e-4:  # one that hasn't moved has no streak
            made.append((float(np.linalg.norm(points[0] - eye)), ribbon(points, widths * grow, uvs, colors, eye)))
    made.sort(key=lambda one: -one[0])
    return np.concatenate([vertices for _far, vertices in made]) if made else np.zeros((0, 9), np.float32)


def view_normals(normals, to_view) -> np.ndarray:
    """Normals in the effect's space, turned as the effect is placed (to_view, column vectors) and made one long."""
    turned = normals @ np.linalg.inv(to_view[:3, :3])
    return turned / np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-9)


def facing_terms(normals, to_view, places, eye) -> np.ndarray | None:
    """
    n . v at each corner (1 facing the eye, below 0 turned away), or None without normals: normals in the effect's
    space (view_normals); places: the corners in the view's space.
    """
    if normals is None or len(normals) != len(places):
        return None
    turned = view_normals(normals, to_view)
    view = np.asarray(eye, float) - places
    view /= np.maximum(np.linalg.norm(view, axis=1, keepdims=True), 1e-9)
    return np.sum(turned * view, axis=1)


def ice_reach(emitter, values, count: int) -> np.ndarray:
    """1 in the ice's middle to 0 where it ends, at each corner (values: effect_shading's rows; [3]: middle, radius)."""
    while hasattr(emitter, "inner"):
        emitter = emitter.inner
    places = np.asarray(getattr(emitter, "positions", ()))
    if len(places) != count:
        return np.ones(count)
    return 1.0 - np.clip(np.linalg.norm(places[:, :3] - values[3, :3], axis=1) / max(values[3, 3], 1e-5), 0.0, 1.0)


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


def far_to_near(vertices: np.ndarray, eye) -> np.ndarray:
    """A piece's triangles in the order that lets its near side hide its far side."""
    middles = vertices[:, :3].reshape(-1, 3, 3).mean(axis=1)
    order = np.argsort(-np.linalg.norm(middles - np.asarray(eye, float), axis=1), kind="stable")
    return vertices.reshape(len(order), 3, -1)[order].reshape(len(vertices), -1)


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
            shown = glowing if emitter.additive else plain
            if hasattr(emitter, "head"):  # a streak
                vertices = trail_vertices(emitter, effect, time, eye, places)
                if len(vertices):
                    shown.append((key, emitter.additive, vertices))
                continue
            if hasattr(emitter, "strips"):  # particles drawn as streaks
                vertices = strip_vertices(emitter.strips(local), to_view, eye)
                if len(vertices):
                    shown.append((key, emitter.additive, vertices))
                continue
            solid = getattr(emitter, "solid", False) and not emitter.additive
            shading = getattr(emitter, "shading", None)
            if shading is not None and hasattr(emitter, "pieces"):  # a mesh part with one of the game's shaders
                keys = shading_keys(shading)
                repeats = [repeats for _path, repeats in shading.textures]
                normals = hasattr(emitter, "faced_pieces")
                edged = getattr(shading, "kind", None) in EDGED and normals
                lit = getattr(shading, "kind", None) in LIT and normals
                one_sided = getattr(emitter, "one_sided", False) and normals
                faced = edged or lit or one_sided
                for vertices, values, *own in emitter.faced_pieces(local) if faced else emitter.pieces(local):
                    if not len(vertices) or values is None:
                        continue
                    own = own[0] if own else None
                    vertices = vertices.copy()
                    vertices[:, :3] = in_view(vertices, to_view)
                    facing = facing_terms(own, to_view, vertices[:, :3], eye) if (
                        edged or one_sided) else None
                    if edged:
                        vertices[:, 5] = vertices[:, 8]  # the corner's own alpha, for the shader
                        both = shading.kind == MESH_ICE or shading.kind in RAISED
                        vertices[:, 8] = np.ones(len(vertices)) if facing is None else (
                            1.0 - (np.abs(facing) if both else np.maximum(facing, 0.0)))
                        if shading.kind == MESH_ICE:
                            vertices[:, 6] = ice_reach(emitter, values, len(vertices))
                    if getattr(shading, "kind", None) in RAISED:
                        vertices[:, 6] = vertices[:, 1]
                        vertices[:, 7] = vertices[:, 1] - (to_view @ emitter.origin(local))[1]
                    if lit:
                        vertices[:, 5:7] = 0.0 if own is None or len(own) != len(vertices) else (
                            view_normals(own, to_view) @ np.column_stack([right, up]))
                    if one_sided:
                        vertices = front_faces(vertices, facing)
                        if not len(vertices):
                            continue
                    if solid:
                        vertices = far_to_near(vertices, eye)
                    look = MeshLook.make(key, keys, repeats, values)
                    shown.append((look, emitter.additive, vertices))
                continue
            if hasattr(emitter, "triangles"):  # a mesh part
                vertices = emitter.triangles(local)
                if len(vertices):
                    vertices = vertices.copy()
                    vertices[:, :3] = in_view(vertices, to_view)
                    if solid:
                        vertices = far_to_near(vertices, eye)
                    shown.append((key, emitter.additive, vertices))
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
                order = np.argsort(-np.linalg.norm(in_view(particles["position"], to_view) - eye, axis=1))
                particles = {name: values[order] for name, values in particles.items()}
            vertices = billboards(particles, emitter.frames, to_view, across, upward)
            shown.append((key, emitter.additive, vertices))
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
            Binding.uniformBuffer(0, Stage.VertexStage | Stage.FragmentStage, widget._camera_ubuf),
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
