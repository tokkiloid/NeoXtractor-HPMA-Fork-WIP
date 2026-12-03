"""Import a sampled NeoX VFX clip into Blender 4.5+.

Install this file as an add-on, or run:
    blender --background --python tools/blender_neox_fx.py -- input.neox-fx.json output.blend
"""
import base64
import json
import math
from pathlib import Path
import sys
import tempfile

import bpy
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix

bl_info = {
    "name": "NeoX Sampled Effects",
    "author": "NeoXtractor contributors",
    "version": (0, 1, 0),
    "blender": (4, 5, 0),
    "location": "File > Import",
    "category": "Import-Export",
}

# Match Blender's glTF importer: Three.js Y-up becomes Blender Z-up.
Y_UP_TO_Z_UP = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
COLOR_LAYER = "NeoX Color"


def packed_images(textures):
    images = []
    with tempfile.TemporaryDirectory(prefix="neox_fx_") as directory:
        for number, encoded in enumerate(textures):
            path = Path(directory) / f"NeoX FX {number + 1}.png"
            path.write_bytes(base64.b64decode(encoded, validate=True))
            image = bpy.data.images.load(str(path))
            image.pack()
            images.append(image)
    return images


def make_material(number, settings, images):
    material = bpy.data.materials.new(f"NeoX FX {number + 1}")
    material.use_nodes = True
    material.surface_render_method = 'BLENDED'
    material["neox_additive"] = settings["additive"]
    tree = material.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
    emission = tree.nodes.new("ShaderNodeEmission")
    vertex = tree.nodes.new("ShaderNodeVertexColor")
    vertex.layer_name = COLOR_LAYER
    color, alpha = vertex.outputs["Color"], vertex.outputs["Alpha"]
    if settings["texture"] is not None:
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = images[settings["texture"]]
        tex.interpolation = 'Linear'
        multiply = tree.nodes.new("ShaderNodeMixRGB")
        multiply.blend_type = 'MULTIPLY'
        multiply.inputs[0].default_value = 1
        tree.links.new(color, multiply.inputs[1])
        tree.links.new(tex.outputs["Color"], multiply.inputs[2])
        opacity = tree.nodes.new("ShaderNodeMath")
        opacity.operation = 'MULTIPLY'
        opacity.use_clamp = True
        tree.links.new(alpha, opacity.inputs[0])
        tree.links.new(tex.outputs["Alpha"], opacity.inputs[1])
        color, alpha = multiply.outputs["Color"], opacity.outputs[0]
    tree.links.new(color, emission.inputs["Color"])
    # Keep usable alpha when rendering to transparent film. The original additive
    # flag stays on the material for artists who want an additive compositor pass.
    blend = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(alpha, blend.inputs[0])
    tree.links.new(transparent.outputs[0], blend.inputs[1])
    tree.links.new(emission.outputs[0], blend.inputs[2])
    tree.links.new(blend.outputs[0], out.inputs["Surface"])
    return material


def frame_mesh(name, meshes, materials):
    vertices, faces, uvs, colors, face_materials = [], [], [], [], []
    for part in meshes:
        offset = len(vertices)
        coords = part["positions"]
        for x, y, z in zip(coords[::3], coords[1::3], coords[2::3]):
            vertices.append((x, -z, y))
        indices = part["indices"]
        for a, b, c in zip(indices[::3], indices[1::3], indices[2::3]):
            faces.append((offset + a, offset + b, offset + c))
            face_materials.append(part["material"])
        uvs.extend(part["uv"])
        colors.extend(part["color"])
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    uv = mesh.uv_layers.new(name="UVMap")
    uv.data.foreach_set("uv", [uvs[2 * loop.vertex_index + d] for loop in mesh.loops for d in range(2)])
    color = mesh.color_attributes.new(name=COLOR_LAYER, type='FLOAT_COLOR', domain='POINT')
    color.data.foreach_set("color", colors)
    for material in materials:
        mesh.materials.append(material)
    mesh.polygons.foreach_set("material_index", face_materials)
    return mesh


def validate(data):
    frames = data.get("frames")
    if data.get("version") != 1 or not isinstance(frames, list) or not 1 <= len(frames) <= 240:
        raise ValueError("Unsupported NeoX FX file or frame count.")
    if not isinstance(data.get("fps"), int) or not 1 <= data["fps"] <= 120:
        raise ValueError("Invalid NeoX FX frame rate.")
    materials = data["materials"]
    for material in materials:
        texture = material["texture"]
        if texture is not None and not 0 <= texture < len(data["textures"]):
            raise ValueError("Invalid NeoX FX texture index.")
    total = 0
    for meshes in frames:
        for part in meshes:
            count, remainder = divmod(len(part["positions"]), 3)
            indices = part["indices"]
            if (not count or remainder or len(part["uv"]) != count * 2 or len(part["color"]) != count * 4
                    or not indices or len(indices) % 3 or min(indices) < 0 or max(indices) >= count
                    or not 0 <= part["material"] < len(materials)):
                raise ValueError("Invalid NeoX FX mesh data.")
            total += count
    if not 0 < total <= 1_000_000:
        raise ValueError("No visible NeoX FX geometry, or the vertex limit was exceeded.")


def import_effects(path, scene, start=1):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    validate(data)
    label = str(data["name"])[:70]
    frames = data["frames"]
    images = packed_images(data["textures"])
    materials = [make_material(i, settings, images) for i, settings in enumerate(data["materials"])]
    collection = bpy.data.collections.new(f"NeoX FX · {label}")
    scene.collection.children.link(collection)
    collection["neox_source"] = str(Path(path).name)
    collection["neox_material_approximations"] = ", ".join(data.get("unsupported") or ())
    collection["neox_first_visible_frame"] = start + next(
        (i for i, meshes in enumerate(frames) if any(max(part["color"][3::4]) >= 0.003 for part in meshes)), 0
    )
    scene.render.fps = data["fps"]
    scene.render.fps_base = 1.0
    offset = 0
    for clip in data.get("clips", ()):
        markers = set()
        for cue in data.get("cues", ()):
            if cue.get("clip") != clip["name"] or cue.get("persist"):
                continue
            for time in cue.get("at", ()):
                frame = math.ceil(time * data["fps"] - 1e-6)
                if 0 <= frame < clip["frames"]:
                    marker = f'{label} {cue.get("spark", "Start")} {cue.get("socket") or cue.get("bone") or ""}'
                    markers.add((start + offset + frame, marker))
        for frame, marker in sorted(markers):
            scene.timeline_markers.new(marker, frame=frame)
        offset += clip["frames"]
    for offset, meshes in enumerate(frames):
        if not meshes:
            continue
        frame = start + offset
        name = f"{label} FX {frame:04d}"
        obj = bpy.data.objects.new(name, frame_mesh(name, meshes, materials))
        collection.objects.link(obj)
        obj["neox_node_types"] = ", ".join(sorted({part["type"] for part in meshes}))
        for key, hidden in ((frame - 1, True), (frame, False), (frame + 1, True)):
            for prop in ("hide_viewport", "hide_render"):
                setattr(obj, prop, hidden)
                obj.keyframe_insert(data_path=prop, frame=key)
    view = data.get("view")
    if view and len(view["matrix"]) == 16:
        camera_data = bpy.data.cameras.new(f"{label} FX reference camera")
        camera_data.sensor_fit = 'VERTICAL'
        camera_data.angle = math.radians(view["fov"])
        camera_data.clip_end = 8000
        camera = bpy.data.objects.new(camera_data.name, camera_data)
        matrix = view["matrix"]
        camera.matrix_world = Y_UP_TO_Z_UP @ Matrix([matrix[i::4] for i in range(4)])
        collection.objects.link(camera)
        if scene.camera is None:
            scene.camera = camera
            scene.render.resolution_x = 1280
            scene.render.resolution_y = max(1, round(1280 / view["aspect"]))
    scene.frame_end = max(scene.frame_end, start + len(frames) - 1)
    scene.frame_set(start)
    return collection


class IMPORT_SCENE_OT_neox_fx(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.neox_fx"
    bl_label = "Import NeoX Effects"
    bl_options = {'UNDO'}
    filename_ext = ".json"
    filter_glob: bpy.props.StringProperty(default="*.neox-fx.json", options={'HIDDEN'})
    start: bpy.props.IntProperty(name="Start frame", default=1, min=1)

    def execute(self, context):
        try:
            import_effects(self.filepath, context.scene, self.start)
        except (ValueError, TypeError, KeyError, IndexError, OSError, RuntimeError) as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


def menu(self, _context):
    self.layout.operator(IMPORT_SCENE_OT_neox_fx.bl_idname, text="NeoX Effects (.neox-fx.json)")


def register():
    bpy.utils.register_class(IMPORT_SCENE_OT_neox_fx)
    bpy.types.TOPBAR_MT_file_import.append(menu)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu)
    bpy.utils.unregister_class(IMPORT_SCENE_OT_neox_fx)


if __name__ == "__main__":
    if "--" in sys.argv:
        args = sys.argv[sys.argv.index("--") + 1:]
        if len(args) != 2:
            raise SystemExit("Pass the input JSON and output .blend after --.")
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.frame_end = 1
        collection = import_effects(args[0], scene)
        scene.frame_set(collection["neox_first_visible_frame"])
        bpy.ops.wm.save_as_mainfile(filepath=str(Path(args[1]).resolve()))
        print(f"Imported {len(collection.objects)} objects into {collection.name}")
    else:
        register()
