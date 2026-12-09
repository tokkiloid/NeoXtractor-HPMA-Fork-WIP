"""
The 3D view's shaders off Direct3D (Metal on a Mac, Vulkan, OpenGL). The shaders are written once, in HLSL (in
scene_render, cartoon_render, effect_render and flat_stage); translate() turns each into Vulkan GLSL, which Qt's shader
tool (qsb) bakes into data/shaders/hpma/<name>.qsb with Metal, SPIR-V and GLSL versions (tools/bake_hpma_shaders.py).
Direct3D keeps the HLSL itself; shader() picks which one a backend takes.

The translation keeps each shader's own main as hlsl_main and calls it from a GLSL main that fills its input struct
from the stage's inputs and writes its output struct out. A register's number is its GLSL binding (b2 -> binding 2,
t3 -> binding 3: the textures are combined with their sampler, as the view binds them), a TEXCOORDn its location.
"""

from __future__ import annotations

import hashlib
import json
import os
import re

QSB_FOLDER = ("data", "shaders", "hpma")
MANIFEST = "manifest.json"

# GLSL for HLSL's helpers that GLSL lacks or names differently
_HELPERS = """
#define saturate(x) clamp(x, 0.0, 1.0)
float fmod(float a, float b) { return a - b * trunc(a / b); }
vec2 fmod(vec2 a, vec2 b) { return a - b * trunc(a / b); }
vec3 fmod(vec3 a, vec3 b) { return a - b * trunc(a / b); }
vec4 fmod(vec4 a, vec4 b) { return a - b * trunc(a / b); }
void sincos(float x, out float s, out float c) { s = sin(x); c = cos(x); }
void sincos(vec2 x, out vec2 s, out vec2 c) { s = sin(x); c = cos(x); }
void sincos(vec3 x, out vec3 s, out vec3 c) { s = sin(x); c = cos(x); }
""" + "".join(
    # HLSL widens a number to the vector it is used with (lerp(colour, 1.0, t), pow(colour, 2.2)); GLSL does not
    f"{v} hlsl_lerp({a} x, {b} y, {t} t) {{ return mix({v}(x), {v}(y), {v}(t)); }}\n"
    for v in ("vec2", "vec3", "vec4")
    for a, b, t in [(p, q, r) for p in (v, "float") for q in (v, "float") for r in (v, "float")][:-1]
) + "float hlsl_lerp(float x, float y, float t) { return mix(x, y, t); }\n" + "".join(
    f"{v} hlsl_pow({a} x, {b} y) {{ return pow({v}(x), {v}(y)); }}\n"
    for v in ("vec2", "vec3", "vec4")
    for a, b in ((v, v), (v, "float"), ("float", v))
) + "float hlsl_pow(float x, float y) { return pow(x, y); }\n"

_TYPES = {
    "float4x4": "mat4", "float3x3": "mat3", "float2x2": "mat2",
    "float4": "vec4", "float3": "vec3", "float2": "vec2",
    "int4": "ivec4", "int3": "ivec3", "int2": "ivec2",
    "uint4": "uvec4", "uint3": "uvec3", "uint2": "uvec2",
    "bool4": "bvec4", "bool3": "bvec3", "bool2": "bvec2",
    "half4": "vec4", "half3": "vec3", "half2": "vec2", "half": "float",
}
_CALLS = {"lerp": "hlsl_lerp", "pow": "hlsl_pow", "frac": "fract", "ddx": "dFdx", "ddy": "dFdy", "atan2": "atan", "rsqrt": "inversesqrt"}


def sources() -> dict[str, tuple[str, str]]:
    """{name: (stage "vert" or "frag", HLSL source)} of every shader the 3D view uses."""
    from gui.widgets import cartoon_render as cartoon, effect_render as effect, flat_stage, scene_render as scene

    return {
        "plain.vert": ("vert", scene.VERTEX_SHADER),
        "plain.frag": ("frag", scene.PIXEL_SHADER),
        "cartoon.vert": ("vert", cartoon.VERTEX_SHADER),
        "cartoon.frag": ("frag", cartoon.PIXEL_SHADER),
        "cartoon_solid.frag": ("frag", cartoon.SOLID_PIXEL_SHADER),
        "ice.frag": ("frag", cartoon.ICE_PIXEL_SHADER),
        "fur.vert": ("vert", cartoon.FUR_VERTEX_SHADER),
        "fur.frag": ("frag", cartoon.FUR_PIXEL_SHADER),
        "fx.frag": ("frag", cartoon.FX_PIXEL_SHADER),
        "effect.vert": ("vert", effect.VERTEX_SHADER),
        "effect.frag": ("frag", effect.PIXEL_SHADER),
        "effect_mesh.frag": ("frag", effect.MESH_PIXEL_SHADER),
        "shadow.vert": ("vert", flat_stage.SHADOW_VERTEX_SHADER),
        "shadow.frag": ("frag", flat_stage.SHADOW_PIXEL_SHADER),
    }


def fingerprint(hlsl: str) -> str:
    """What a baked shader was made from: a stale .qsb (its HLSL changed since) is not used."""
    return hashlib.sha256(hlsl.encode()).hexdigest()[:16]


def _calls(text: str, name: str, rewrite) -> str:
    """Every call name(...) in text, its top-level arguments given to rewrite(args) -> its replacement."""
    out, at = [], 0
    pattern = re.compile(rf"\b{name}\s*\(")
    while True:
        found = pattern.search(text, at)
        if not found:
            out.append(text[at:])
            return "".join(out)
        depth, start, args, index = 1, found.end(), [], found.end()
        piece = start
        while depth:
            char = text[index]
            if char in "([":
                depth += 1
            elif char in ")]":
                depth -= 1
            elif char == "," and depth == 1:
                args.append(text[piece:index])
                piece = index + 1
            index += 1
        args.append(text[piece : index - 1])
        out.append(text[at : found.start()])
        out.append(rewrite([_calls(arg, name, rewrite) for arg in args]))
        at = index


def _scalar_swizzles(text: str) -> str:
    """dot(a, b).xxx (HLSL repeats a number into a vector) as vec3(dot(a, b))."""
    out, at = [], 0
    for found in re.finditer(r"\b(dot|length|distance)\s*\(", text):
        if found.start() < at:
            continue
        depth, index = 1, found.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(text[index], 0)
            index += 1
        swizzle = re.match(r"\.(x{2,4})\b", text[index:])
        if swizzle:
            out.append(text[at : found.start()])
            out.append(f"vec{len(swizzle.group(1))}({text[found.start():index]})")
            at = index + swizzle.end()
    out.append(text[at:])
    return "".join(out)


def _fields(body: str) -> list[tuple[str, str, str]]:
    """(type, name, semantic) of a struct's fields."""
    return [
        (kind, field, semantic)
        for kind, field, semantic in re.findall(r"(\w+)\s+(\w+)\s*:\s*(\w+)\s*;", re.sub(r"//[^\n]*", "", body))
    ]


def _location(semantic: str) -> int:
    found = re.fullmatch(r"TEXCOORD(\d+)", semantic)
    if not found:
        raise ValueError(f"semantic {semantic} has no GLSL place")
    return int(found.group(1))


def translate(hlsl: str, stage: str) -> str:
    """Vulkan GLSL (#version 440) doing what the HLSL shader does."""
    text = re.sub(r"\[(unroll|loop|branch|flatten)\]\s*", "", hlsl)
    text = re.sub(r"\bstatic\s+const\b", "const", text)
    structs = {name: _fields(body) for name, body in re.findall(r"struct\s+(\w+)\s*\{(.*?)\};", text, re.S)}
    text = re.sub(r"(struct\s+\w+\s*\{.*?\};)", lambda m: re.sub(r"\s*:\s*\w+\s*;", ";", m.group(1)), text, flags=re.S)

    def block(match):
        name, slot, body = match.group(1), match.group(2), match.group(3)
        body = re.sub(r"\brow_major\s+", "layout(row_major) ", body)
        return f"layout(std140, binding = {slot}) uniform {name}Block {{{body}}};"

    text = re.sub(r"cbuffer\s+(\w+)\s*:\s*register\(b(\d+)\)\s*\{(.*?)\};", block, text, flags=re.S)
    text = re.sub(r"Texture2D\s+(\w+)\s*:\s*register\(t(\d+)\)\s*;", r"layout(binding = \2) uniform sampler2D \1;", text)
    text = re.sub(r"SamplerState\s+\w+\s*:\s*register\(s\d+\)\s*;\n?", "", text)
    text = re.sub(r"\b(\w+)\.SampleLevel\(\s*\w+\s*,", r"textureLod(\1,", text)
    text = re.sub(r"\b(\w+)\.SampleGrad\(\s*\w+\s*,", r"textureGrad(\1,", text)
    text = re.sub(r"\b(\w+)\.Sample\(\s*\w+\s*,", r"texture(\1,", text)
    text = _calls(text, "mul", lambda args: f"(({args[0].strip()}) * ({args[1].strip()}))")

    # main's signature: its input struct, any system values, what it returns
    signature = re.search(r"(\w+)\s+main\s*\(([^)]*)\)\s*(:\s*SV_Target\d*)?", text)
    if signature is None:
        raise ValueError("no main")
    returns, params = signature.group(1), [p.strip() for p in signature.group(2).split(",") if p.strip()]
    text = text[: signature.start()] + f"{returns} hlsl_main({', '.join(re.sub(r'\s*:\s*\w+$', '', p) for p in params)})" + \
        text[signature.end():]
    for word, glsl in _TYPES.items():
        text = re.sub(rf"\b{word}\b", glsl, text)
    for word, glsl in _CALLS.items():
        text = re.sub(rf"\b{word}\s*\(", f"{glsl}(", text)
    text = re.sub(r"\((mat[234]|vec[234]|float|int|uint)\)\s*(\w+(?:\.\w+)?)", r"\1(\2)", text)  # C casts
    text = re.sub(r"\b(vec[234])(\s+\w+\s*=\s*)(-?[\d.]+(?:e-?\d+)?)\s*;", r"\1\2\1(\3);", text)  # vec2 w = 0.0;
    text = _scalar_swizzles(text)

    declarations, body, arguments = [], [], []
    for param in params:
        kind, name, *semantic = re.split(r"\s*:\s*|\s+", param)
        kind = _TYPES.get(kind, kind)
        if semantic and semantic[0] == "SV_InstanceID":
            arguments.append(f"{kind}(gl_InstanceIndex)")
            continue
        if kind not in structs:
            raise ValueError(f"main takes {param}")
        body.append(f"    {kind} {name};")
        for field_kind, field, semantic in structs[kind]:
            if semantic == "SV_Position":
                body.append(f"    {name}.{field} = gl_FragCoord;")
                continue
            place = f"in_{field}" if stage == "vert" else f"v_{field}"
            declarations.append(f"layout(location = {_location(semantic)}) in {_TYPES.get(field_kind, field_kind)} {place};")
            body.append(f"    {name}.{field} = {place};")
        arguments.append(name)
    call = f"hlsl_main({', '.join(arguments)})"
    if stage == "vert":
        body.append(f"    {returns} o = {call};")
        for field_kind, field, semantic in structs[returns]:
            if semantic == "SV_Position":
                body.append(f"    gl_Position = o.{field};")
                continue
            declarations.append(f"layout(location = {_location(semantic)}) out {_TYPES.get(field_kind, field_kind)} v_{field};")
            body.append(f"    v_{field} = o.{field};")
    else:
        declarations.append("layout(location = 0) out vec4 frag_color;")
        body.append(f"    frag_color = {call};")
    defines = "".join(line + "\n" for line in text.splitlines() if line.startswith("#define"))
    rest = "\n".join(line for line in text.splitlines() if not line.startswith("#define"))
    return (
        "#version 440\n" + defines + _HELPERS + rest + "\n" + "\n".join(declarations) + "\nvoid main()\n{\n"
        + "\n".join(body) + "\n}\n"
    )


def _folder() -> str:
    from core.utils import get_application_path

    return os.path.join(get_application_path(), *QSB_FOLDER)


def _hlsl(stage, source: str):
    from PySide6 import QtCore, QtGui

    shader = QtGui.QShader()
    shader.setStage(stage)
    shader.setShader(
        QtGui.QShaderKey(QtGui.QShader.Source.HlslShader, QtGui.QShaderVersion(50)),
        QtGui.QShaderCode(QtCore.QByteArray(source.encode()), QtCore.QByteArray(b"main")),
    )
    return shader


_baked: dict[str, object] = {}


def baked(name: str):
    """The baked QShader of a shader (sources()), or None: not baked, or baked from an older HLSL."""
    if name not in _baked:
        from PySide6 import QtGui

        shader = None
        try:
            with open(os.path.join(_folder(), MANIFEST), encoding="utf-8") as stream:
                made_from = json.load(stream).get(name)
            if made_from == fingerprint(sources()[name][1]):
                with open(os.path.join(_folder(), f"{name}.qsb"), "rb") as stream:
                    shader = QtGui.QShader.fromSerialized(stream.read())
                shader = shader if shader.isValid() else None
        except (OSError, ValueError, KeyError):
            shader = None
        _baked[name] = shader
    return _baked[name]


def all_baked() -> bool:
    """Whether every shader has a baked version made from its current HLSL."""
    return all(baked(name) is not None for name in sources())


def is_direct3d(rhi) -> bool:
    from PySide6 import QtGui

    return rhi.backend() in (QtGui.QRhi.Implementation.D3D11, QtGui.QRhi.Implementation.D3D12)


def shader(rhi, stage, source: str):
    """
    The shader a backend takes for an HLSL source of sources(): Direct3D the HLSL itself, the others its baked
    version (RuntimeError if there is none).
    """
    if is_direct3d(rhi):
        return _hlsl(stage, source)
    name = next((key for key, (_stage, hlsl) in sources().items() if hlsl == source), None)
    if name is None:
        raise RuntimeError("This shader is not one of portable_shaders.sources()")
    found = baked(name)
    if found is None:
        raise RuntimeError(f"The {name} shader is not baked for {rhi.backendName()} (run tools/bake_hpma_shaders.py)")
    return found
