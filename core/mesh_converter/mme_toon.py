"""
The game's cartoon shading for MikuMikuDance: one MME effect for a whole PMX, with a technique for each material. The
lighting is cartoon_render.PIXEL_SHADER's, for DirectX 9; the light and the face's shadow follow the model's bones.
"""

from __future__ import annotations

# The bones the light and the face turn with (as bone_names has them)
BODY_BONE, HEAD_BONE = "上半身2", "頭"
ENCODING = "cp932"  # MMD compares bone names in it
PLAIN_COLOUR = 0.72  # a material without a picture, as the 3D view draws it

# The settings of a material, in the order of cartoon_render.material_data's rows
FIELDS = (
    "tint", "light", "shadow", "edge", "highlight", "extra", "flowColour", "flowSpeed", "flowScale", "rim",
    "glowScale", "glowR", "glowG", "glowB", "glowA", "on", "more", "faceShadow", "faceArea", "faceEdge", "earArea",
    "neckArea",
)
LENS_START = len(FIELDS)  # then whether a lens moves, and three rows for each of its four layers

# What a material's textures are called in the effect, and whether they repeat
SAMPLERS = {
    "ShadowTex": False,
    "MaskTex": False,
    "RampTex": False,
    "FlowLightMaskTex": True,
    "FlowLightNoiseTex": True,
    "EmissionTex": True,
    "LensBaseTex": False,
    "LensPatternTex": True,
    "LensRingTex": False,
}
LIT = tuple(SAMPLERS)[:6]
LENS = tuple(SAMPLERS)[6:]

HEAD = """// The outfit's cartoon shading for MikuMikuDance (MME), made by NeoXtractor.
// In MMEffect > Effect Assignment, Main tab: give this file to the whole model. Keep it beside the model, with the
// model's _textures folder. Materials it has nothing for keep MMD's own look.

// Where the light comes from. 0: in front of the character and to one side, turning with the body, as in the game.
// 1: MMD's own light.
#define LIGHT_FROM_MMD 0

// 1: MMD's light colour tints the model (MMD's default colour changes nothing).
#define USE_MMD_LIGHT_COLOUR 0

// How bright the lit colours are.
#define BRIGHTNESS 1.0

////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////

"""

SHADING = r"""float4x4 WorldViewProjection : WORLDVIEWPROJECTION;
float4x4 World : WORLD;
float3 CameraPosition : POSITION < string Object = "Camera"; >;
float3 LightDirection : DIRECTION < string Object = "Light"; >;
float3 LightColour : AMBIENT < string Object = "Light"; >;
float4 MaterialDiffuse : DIFFUSE < string Object = "Geometry"; >;
float Clock : TIME;
float4x4 BodyBone : CONTROLOBJECT < string name = "(self)"; string item = "%(body)s"; >;
float4x4 HeadBone : CONTROLOBJECT < string name = "(self)"; string item = "%(head)s"; >;

texture ColourTex : MATERIALTEXTURE;
sampler ColourSampler = sampler_state
{
    texture = <ColourTex>;
    MinFilter = ANISOTROPIC; MagFilter = LINEAR; MipFilter = LINEAR; MaxAnisotropy = 8;
    AddressU = WRAP; AddressV = WRAP;
};

struct Look
{
    float4 tint;
    float4 light;       // colour; w = how far it stands to the side
    float4 shadow;      // colour; w = softness of the light's edge (without a ramp)
    float4 edge;        // softness, width, strength; w = where the light's edge is (without a ramp)
    float4 highlight;   // colour, strength
    float4 extra;       // whether the edge light's strength (x) and width (z) follow the light; y = shine's power
    float4 flowColour;  // colour, strength
    float4 flowSpeed;   // the noise's, the pattern's
    float4 flowScale;   // the noise's, the pattern's, how far the noise bends the pattern
    float4 rim;         // colour, power
    float4 glowScale;   // for each channel of the glow's picture
    float4 glowR, glowG, glowB, glowA;
    float4 on;          // the shadow picture, the mask, the ramp, highlights
    float4 more;        // moving light, glow, the rim's strength, unlit
    float4 faceShadow;  // colour; w = on
    float4 faceArea;    // where it is in the picture, then how it curves
    float4 faceEdge;    // offset, softness, whether the mask's alpha shades too, how the neck fades
    float4 earArea;     // x from, to, y from, to
    float4 neckArea;
    float4 own;         // x = has a picture, y = cut out below this alpha, z = see-through, w = turns with the head
};

struct Corner
{
    float4 position : POSITION;
    float2 uv : TEXCOORD0;
    float3 normal : TEXCOORD1;
    float3 world : TEXCOORD2;
};

Corner CornerVS(float4 position : POSITION, float3 normal : NORMAL, float2 uv : TEXCOORD0)
{
    Corner o;
    o.position = mul(position, WorldViewProjection);
    o.uv = uv;
    o.normal = mul(normal, (float3x3)World);
    o.world = mul(position, World).xyz;
    return o;
}

// A bone's side or front in the world; the model's own at rest, or without that bone
float3 Axis(float3 row, float3 rest)
{
    return dot(row, row) > 0.01 ? normalize(row) : rest;
}

float2 LensUV(float2 uv, float4 a, float2 offset, float t)
{
    float2 pivot = 0.5 + offset;
    if (a.x < 0.5)  // spins about the pivot
    {
        float s, k;
        sincos(a.w * t, s, k);
        float2 d = uv - pivot;
        return saturate(float2(d.x * k + d.y * s, d.y * k - d.x * s) * a.y + 0.5);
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

// A moving lens's pattern over the iris; layers: kind, tiling, tiling 2, speed; offset, ring channel, blend; colour, on
float3 LensLayers(float4 layers[12], float2 uv, sampler2D baseMap, sampler2D patternMap, sampler2D ringMap)
{
    float t = fmod(Clock, 100.0);
    float3 colour = tex2D(baseMap, uv).rgb;
    colour *= colour;
    float4 ring = tex2D(ringMap, uv);
    [unroll] for (int k = 0; k < 4; k++)
    {
        float4 a = layers[k * 3], o = layers[k * 3 + 1], c = layers[k * 3 + 2];
        float amount = tex2Dlod(patternMap, float4(LensUV(uv, a, o.xy, t), 0.0, 0.0))[k];
        float donut = o.z > 0.5 && o.z < 4.5 ? dot(ring, float4(o.z < 1.5, o.z > 1.5 && o.z < 2.5,
                                                                 o.z > 2.5 && o.z < 3.5, o.z > 3.5)) : 1.0;
        float3 hard = lerp(2.0 * colour * c.rgb, 1.0 - 2.0 * (1.0 - colour) * (1.0 - c.rgb), step(0.5, c.rgb));
        float3 target = o.w < 0.5 ? hard : (o.w < 1.5 ? colour * c.rgb : c.rgb);
        colour = lerp(colour, target, amount * donut * c.w);
    }
    return colour;
}

float3 Picture(float2 uv)
{
    float3 colour = tex2D(ColourSampler, uv).rgb;
    return colour * colour;
}

// solid: the first of a see-through material's two passes, its solid pixels
float4 Shade(Corner i, Look m, float3 albedo, bool solid, sampler2D shadowMap, sampler2D maskMap, sampler2D rampMap,
             sampler2D flowMap, sampler2D noiseMap, sampler2D glowMap)
{
    float alpha = (m.own.x > 0.5 ? tex2D(ColourSampler, i.uv).a : 1.0) * m.tint.a;
    if (m.own.x < 0.5)
        albedo = %(plain)s;
    albedo *= m.tint.rgb;
    float4 shade = tex2D(shadowMap, i.uv);
    float4 mask = tex2D(maskMap, i.uv);
    float3 shadow = m.on.x > 0.5 ? shade.rgb * shade.rgb : m.shadow.rgb;
    float open = m.on.x > 0.5 ? shade.a : 1.0;
    float3 masks = m.on.y > 0.5 ? mask.rgb : 1.0;

    float3 n = i.normal / max(length(i.normal), 1e-5);
    float3 view = normalize(CameraPosition - i.world);
    // MMD's models face -z, with their left side on +x
    float3 bodyLeft = Axis(BodyBone[0].xyz, float3(1.0, 0.0, 0.0));
    float3 bodyFront = Axis(-BodyBone[2].xyz, float3(0.0, 0.0, -1.0));
#if LIGHT_FROM_MMD
    float3 toLight = normalize(-LightDirection);
#else
    float3 toLight = normalize(bodyFront + bodyLeft * m.light.w);
#endif
    float facingLight = dot(n, toLight) * 0.5 + 0.5;
    float facing = max(dot(n, view), 0.0);

    float face = 1.0, neck = 1.0;  // 1 = out of the face's shadow; 1 = where edge light may show
    if (m.faceShadow.w > 0.5)
    {
        float maskA = m.on.y > 0.5 ? mask.a : 1.0;
        face = lerp(1.0, smoothstep(0.0, 0.05, maskA), m.faceEdge.z);
        float3 left = m.own.w > 0.5 ? Axis(HeadBone[0].xyz, float3(1.0, 0.0, 0.0)) : bodyLeft;
        float3 front = m.own.w > 0.5 ? Axis(-HeadBone[2].xyz, float3(0.0, 0.0, -1.0)) : bodyFront;
        float2 around = float2(dot(toLight, left), dot(toLight, front));  // the light, seen from above the head
        around /= max(length(around), 1e-4);
        bool ear = i.uv.x > m.earArea.x && i.uv.x < m.earArea.y && i.uv.y > m.earArea.z && i.uv.y < m.earArea.w;
        if ((i.uv.x < m.faceArea.x && i.uv.y < m.faceArea.y) || ear)
        {
            // Both halves of a face share one half of the picture: the normal tells them apart
            float side = (around.x >= 0.0 ? 1.0 : -1.0) * (dot(n, left) <= -0.0001 ? -1.0 : 1.0);
            float across = 0.5 + side * 0.4 / m.faceArea.x * i.uv.x;
            across += m.faceEdge.x - pow(saturate(i.uv.y), m.faceArea.z) * m.faceArea.w;
            float openSide = saturate(smoothstep(0.333, 1.0, across) / max(m.faceEdge.y, 0.001));
            face *= smoothstep(1.0 - clamp(around.y, 0.001, 1.0), 1.0, openSide);
            face = maskA >= 0.99 ? 1.0 : face;
        }
        if (i.uv.x > m.neckArea.x && i.uv.x < m.neckArea.y && i.uv.y > m.neckArea.z && i.uv.y < m.neckArea.w)
        {
            neck = 0.0;  // the shadow fades towards the body's skin, which has none
            float2 along = (i.uv - m.neckArea.xz) / (m.neckArea.yw - m.neckArea.xz);
            face += smoothstep(0.0, 1.0, m.faceEdge.w >= 1.0 ? along.y : 1.0 - along.x);
        }
    }

    float2 ramp = tex2D(rampMap, float2(facingLight, lerp(0.95, 0.05, masks.b))).rg;
    if (m.on.z < 0.5)
        ramp = float2(smoothstep(0.0, max(m.shadow.w, 1e-5), facingLight - m.edge.w), 1.0);
    if (m.own.y > 0.0)
        clip(alpha - m.own.y);

    float3 lit = lerp(shadow, m.light.rgb, ramp.x * open);
    lit = m.faceShadow.w > 0.5 ? 1.0 : lerp(shadow * shadow, lit, ramp.y);
    float3 result = saturate(lit * BRIGHTNESS * albedo);
    if (m.on.w > 0.5)
    {
        float shine = pow(max(facing, 0.01), m.extra.y) * masks.r * m.highlight.w;
        result += albedo * m.light.rgb * m.highlight.rgb * shine * ramp.x * open;
    }
    float outline = (1.0 - facing) * lerp(1.0, facingLight, m.extra.z);
    float band = smoothstep(0.0, max(m.edge.x * 0.01, 1e-5), outline - (1.0 - m.edge.y));
    result += albedo * ramp.x * band * masks.g * m.edge.z * lerp(1.0, facingLight, m.extra.x) * face * neck;
    if (m.more.w > 0.5)
        result = albedo;
    if (m.more.x > 0.5)
    {
        float4 noise = tex2Dlod(noiseMap, float4((i.uv + Clock * m.flowSpeed.xy) * m.flowScale.x, 0.0, 0.0));
        float2 at = (i.uv + (noise.r * 2.0 - 1.0) * m.flowScale.z + Clock * m.flowSpeed.zw) * m.flowScale.y;
        result += noise.rgb * m.flowColour.rgb * m.flowColour.w * tex2Dlod(flowMap, float4(at, 0.0, 0.0)).r;
    }
    if (m.more.y > 0.5)
    {
        result += tex2Dlod(glowMap, float4(i.uv * m.glowScale.x, 0.0, 0.0)).r * m.glowR.rgb;
        result += tex2Dlod(glowMap, float4(i.uv * m.glowScale.y, 0.0, 0.0)).g * m.glowG.rgb;
        result += tex2Dlod(glowMap, float4(i.uv * m.glowScale.z, 0.0, 0.0)).b * m.glowB.rgb;
        result += tex2Dlod(glowMap, float4(i.uv * m.glowScale.w, 0.0, 0.0)).a * m.glowA.rgb;
    }
    if (m.more.z > 0.0)
    {
        float rim = saturate(pow(max(1.0 - facing, 1e-5), m.rim.w)) * m.more.z;
        result += m.rim.rgb * rim;
        alpha = saturate(alpha + rim);
    }
    if (m.faceShadow.w > 0.5 && m.more.w < 0.5)
        result *= lerp(m.faceShadow.rgb * m.faceShadow.rgb, 1.0, face);
    result = saturate(sqrt(max(result, 0.0)));
#if USE_MMD_LIGHT_COLOUR
    result = saturate(result * LightColour * (255.0 / 154.0));
#endif
    if (solid)
        clip(alpha - 0.95);
    return float4(result, (m.own.z > 0.5 && !solid ? alpha : 1.0) * MaterialDiffuse.a);
}
"""

TEXTURE = """
texture Map%(number)d < string ResourceName = "%(file)s"; int MipLevels = 0; >;
sampler Map%(number)dSampler = sampler_state
{
    texture = <Map%(number)d>; MinFilter = LINEAR; MagFilter = LINEAR; MipFilter = LINEAR;
    AddressU = %(address)s; AddressV = %(address)s;
};
"""

PASS = """    pass %(name)s
    {
        AlphaTestEnable = FALSE; ZWriteEnable = TRUE;
        AlphaBlendEnable = TRUE; SrcBlend = SRCALPHA; DestBlend = INVSRCALPHA;
        VertexShader = compile vs_3_0 CornerVS();
        PixelShader = compile ps_3_0 Material%(number)dPS(%(solid)s);
    }
"""


def _row(values) -> str:
    return "{ " + ", ".join(f"{float(v):.9g}" for v in values) + " }"


def _comment(text) -> str:
    return str(text).encode("ascii", "replace").decode("ascii").replace("\n", " ").rstrip("\\")


def effect_text(looks: list[dict], bones=(BODY_BONE, HEAD_BONE)) -> str:
    """
    The effect's text. looks: a dict for each shaded material: number (in the PMX), name, rows (material_data's),
    pictures ({texture name: file from the effect's folder}), textured, cutoff, fades and head (whether it turns with
    the head). bones: the names of the body's and the head's bone.
    """
    maps: dict[tuple, int] = {}

    def sampler(look, name) -> str:
        file = look["pictures"].get(name)
        if not file:
            return "ColourSampler"  # its switch is off
        return f"Map{maps.setdefault((file, SAMPLERS[name]), len(maps))}Sampler"

    blocks = []
    for look in looks:
        number, rows = look["number"], [list(row) for row in look["rows"]]
        own = [look["textured"], look["cutoff"], look["fades"], look["head"]]
        lines = [f"    {_row(row)},  // {name}" for name, row in zip(FIELDS, rows)]
        text = [f"\n// {_comment(look['name'])}", f"static const Look Look{number} =", "{", *lines]
        text += [f"    {_row(own)}  // own", "};"]
        colour = "Picture(i.uv)"
        if rows[LENS_START][0] > 0.5:
            layers = ",\n".join(f"    {_row(row)}" for row in rows[LENS_START + 1 : LENS_START + 13])
            text += [f"static const float4 Lens{number}[12] =", "{", layers, "};"]
            colour = f"LensLayers(Lens{number}, i.uv, {', '.join(sampler(look, name) for name in LENS)})"
        text += [
            f"float4 Material{number}PS(Corner i, uniform bool solid) : COLOR0",
            "{",
            f"    return Shade(i, Look{number}, {colour}, solid,",
            f"                 {', '.join(sampler(look, name) for name in LIT)});",
            "}",
        ]
        passes = [("Solid", "true"), ("Soft", "false")] if look["fades"] else [("Solid", "false")]
        drawn = "".join(PASS % {"name": name, "number": number, "solid": solid} for name, solid in passes)
        for suffix, kind in (("", "object"), ("Shadowed", "object_ss")):
            text += [
                f'technique Material{number}{suffix} < string MMDPass = "{kind}"; string Subset = "{number}"; >',
                "{",
                drawn.rstrip("\n"),
                "}",
            ]
        blocks.append("\n".join(text) + "\n")
    names = {"body": bones[0], "head": bones[1], "plain": f"{PLAIN_COLOUR ** 2:.6g}"}
    shading = SHADING
    for name, value in names.items():
        shading = shading.replace(f"%({name})s", value)
    textures = "".join(
        TEXTURE % {"number": number, "file": file, "address": "WRAP" if repeats else "CLAMP"}
        for (file, repeats), number in maps.items()
    )
    return HEAD + shading + textures + "".join(blocks)
