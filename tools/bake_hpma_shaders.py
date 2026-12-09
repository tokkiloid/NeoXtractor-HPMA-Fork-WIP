"""
Bake the 3D view's shaders for Metal, Vulkan and OpenGL (gui.widgets.portable_shaders): each HLSL shader translated
to GLSL and run through Qt's qsb into data/shaders/hpma/<name>.qsb, with a manifest of what each was made from.

    python tools/bake_hpma_shaders.py [path to qsb]        (in the patch folder: _tools/)

qsb comes with PySide6 (any 6.x: the files are written for Qt 6.9, the build's). Without a path it is looked for
beside the PySide6 of each Python on the PATH and in QSB.
"""

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
QSB_VERSION = "65"  # a format Qt 6.9 (the build's) reads; qsb 6.11 writes newer by default
TARGETS = ["--glsl", "330,300 es", "--hlsl", "50", "--msl", "12"]


def find_qsb() -> str:
    if len(sys.argv) > 1:
        return sys.argv[1]
    if os.environ.get("QSB"):
        return os.environ["QSB"]
    found = shutil.which("qsb") or shutil.which("pyside6-qsb")
    if found:
        return found
    for pattern in (r"~\AppData\Local\Programs\Python\Python3*\Lib\site-packages\PySide6\qsb.exe",
                    r"~\AppData\Local\Python\*\Lib\site-packages\PySide6\qsb.exe"):
        hits = sorted(glob.glob(os.path.expanduser(pattern)))
        if hits:
            return hits[-1]
    raise SystemExit("qsb not found: pass its path (it comes with PySide6)")


_SIZES = {"float": 1, "float2": 2, "float3": 3, "float4": 4, "int": 1, "uint": 1, "float4x4": 16, "float3x3": 12}


def hlsl_layout(hlsl: str) -> dict:
    """{(cbuffer, register): {member: byte offset}} by Direct3D's packing (no vector across a 16-byte row)."""
    import re

    found = {}
    for name, slot, body in re.findall(r"cbuffer\s+(\w+)\s*:\s*register\(b(\d+)\)\s*\{(.*?)\};", hlsl, re.S):
        body = re.sub(r"//[^\n]*", "", body)
        offsets, at = {}, 0
        for kind, member, count in re.findall(r"(?:row_major\s+)?(\w+)\s+(\w+)\s*(?:\[(\d+)\])?\s*;", body):
            floats = _SIZES[kind]
            if count or floats > 4:  # arrays and matrices start on a row; each element takes whole rows
                at = (at + 15) // 16 * 16
                offsets[member] = at
                rows = (floats + 3) // 4
                at += (int(count or 1) - 1) * 16 * rows + 16 * (rows - 1) + 4 * min(floats, 4)
                continue
            if at // 16 != (at + 4 * floats - 1) // 16:
                at = (at + 15) // 16 * 16
            offsets[member] = at
            at += 4 * floats
        found[(name + "Block", int(slot))] = offsets
    return found


def check_layout(qsb: str, target: str, hlsl: str) -> list[str]:
    """What differs between the baked shader's buffers and bindings and the HLSL's (empty: none)."""
    import re

    report = subprocess.run([qsb, "-d", target], capture_output=True, text=True).stdout
    start = report.index("Reflection info: ") + len("Reflection info: ")
    info, _end = json.JSONDecoder().raw_decode(report[start:])
    wanted, problems = hlsl_layout(hlsl), []
    for block in info.get("uniformBlocks", []):
        offsets = wanted.get((block["blockName"], block["binding"]))
        if offsets is None:
            problems.append(f"buffer {block['blockName']} at binding {block['binding']} is not in the HLSL")
            continue
        for member in block["members"]:
            if offsets.get(member["name"]) != member["offset"]:
                problems.append(f"{block['blockName']}.{member['name']}: {member['offset']} here, "
                                f"{offsets.get(member['name'])} in Direct3D")
    textures = {name: int(slot) for name, slot in re.findall(r"Texture2D\s+(\w+)\s*:\s*register\(t(\d+)\)", hlsl)}
    for sampler in info.get("combinedImageSamplers", []):
        if textures.get(sampler["name"]) != sampler["binding"]:
            problems.append(f"texture {sampler['name']} at binding {sampler['binding']}, t{textures.get(sampler['name'])}")
    return problems


def main() -> int:
    try:
        from tests import harness  # the patch folder: the built app's Qt
        harness.install()
    except ImportError:
        pass  # the source tree: its own PySide6
    from gui.widgets import portable_shaders as ps

    qsb = find_qsb()
    out = os.path.join(HERE, *ps.QSB_FOLDER)
    os.makedirs(out, exist_ok=True)
    manifest, failed = {}, []
    with tempfile.TemporaryDirectory() as scratch:
        for name, (stage, hlsl) in ps.sources().items():
            source = os.path.join(scratch, name)
            with open(source, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(ps.translate(hlsl, stage))
            target = os.path.join(out, f"{name}.qsb")
            done = subprocess.run([qsb, *TARGETS, "--qsbversion", QSB_VERSION, "-o", target, source],
                                  capture_output=True, text=True)
            if done.returncode:
                failed.append(name)
                print(f"{name}: FAILED\n{done.stdout}{done.stderr}")
                numbered = ps.translate(hlsl, stage).splitlines()
                print("\n".join(f"{n + 1:4}: {line}" for n, line in enumerate(numbered)))
                continue
            problems = check_layout(qsb, target, hlsl)
            if problems:
                failed.append(name)
                print(f"{name}: does not match Direct3D:\n  " + "\n  ".join(problems))
                continue
            manifest[name] = ps.fingerprint(hlsl)
            print(f"{name}: {os.path.getsize(target)} bytes")
    with open(os.path.join(out, ps.MANIFEST), "w", encoding="utf-8", newline="\n") as stream:
        json.dump(manifest, stream, indent=1, sort_keys=True)
        stream.write("\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
