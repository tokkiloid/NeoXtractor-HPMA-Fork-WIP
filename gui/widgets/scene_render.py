"""
Scene Viewer rendering: the Direct3D 11 render widget, the shaders, scene objects and parts, and the
image helpers they use.
"""

from __future__ import annotations

import ctypes
import itertools
import math
import os
import sys
import time
import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from core.logger import get_logger
from core.mesh_converter.face_shapes import skin_bind
from core.utils import get_application_path
from gui.utils.rendering import grid
from gui.widgets import cartoon_render as cartoon
from gui.widgets import effect_render
from gui.widgets import flat_stage
from gui.widgets import portable_shaders
from gui.widgets.viewers.mesh_viewer.camera_controller import CameraController

# NeoX is left-handed; the viewer is right-handed. Mirroring X matches the Mesh Viewer.
MIRROR = np.diag([-1.0, 1.0, 1.0, 1.0])


BONE_COLOR = (1.0, 0.82, 0.25)


HIGHLIGHT = 1.0


UPLOAD_BUDGET_SECONDS = 0.03


CAMERA_BYTES = 160  # the view, the eye's direction, then a stage's shadow: its matrix and colour


SHADING_INTERVAL = 33  # milliseconds between frames while only the cartoon shading's lights move


VERTEX_SHADER = """
cbuffer Camera : register(b0) { row_major float4x4 view_proj; float4 light_dir; };
cbuffer Draw : register(b2) { row_major float4x4 model; float4 base_color; float4 params; };
struct VSIn { float3 pos : TEXCOORD0; float3 nrm : TEXCOORD1; float2 uv : TEXCOORD2; };
struct VSOut { float4 position : SV_Position; float3 nrm : TEXCOORD0; float2 uv : TEXCOORD1; };
VSOut main(VSIn i)
{
    VSOut o;
    float4 world = mul(float4(i.pos, 1.0), model);
    o.position = mul(world, view_proj);
    o.nrm = mul(float4(i.nrm, 0.0), model).xyz;
    o.uv = i.uv;
    return o;
}
"""


# params: x = has texture, y = alpha cutoff (0 = none), z = highlight, w = unused
PIXEL_SHADER = """
cbuffer Camera : register(b0) { row_major float4x4 view_proj; float4 light_dir; };
cbuffer Draw : register(b2) { row_major float4x4 model; float4 base_color; float4 params; };
Texture2D tex : register(t1);
SamplerState samp : register(s1);
struct VSOut { float4 position : SV_Position; float3 nrm : TEXCOORD0; float2 uv : TEXCOORD1; };
float4 main(VSOut i) : SV_Target
{
    float4 c = base_color;
    if (params.x > 0.5)
        c *= tex.Sample(samp, i.uv);
    if (c.a < params.y)
        discard;
    float3 n = i.nrm;
    float len_n = length(n);
    float light = 1.0;
    if (len_n > 1e-5)
        light = 0.38 + 0.62 * abs(dot(n / len_n, normalize(light_dir.xyz)));
    float3 rgb = c.rgb * light;
    rgb = lerp(rgb, float3(1.0, 0.62, 0.15), params.z * 0.35);
    return float4(rgb, c.a);
}
"""


def _blob(array) -> ctypes.Array:
    array = np.ascontiguousarray(array)
    return (ctypes.c_char * array.nbytes).from_buffer_copy(array)


def _qsb_shader(name: str) -> QtGui.QShader:
    with open(os.path.join(get_application_path(), "data", "shaders", name), "rb") as stream:
        return QtGui.QShader.fromSerialized(stream.read())


# Textures made in the app (hair and makeup) are kept in memory for the Scene Viewer and only written to disk when
# exported.
MEMORY_TEXTURES: dict[str, object] = {}


_MEMORY_IDS = itertools.count(1)


def remember_texture(image) -> str:
    key = f"memory:{next(_MEMORY_IDS)}"
    MEMORY_TEXTURES[key] = image
    return key


def pil_to_qimage(image) -> QtGui.QImage:
    image = image.convert("RGBA")
    data = image.tobytes()
    qimage = QtGui.QImage(data, image.width, image.height, image.width * 4, QtGui.QImage.Format.Format_RGBA8888)
    return qimage.copy()


def dress_parts(view, obj, infos) -> None:
    """Give an object's parts their game materials and pictures. infos: StageLoader's, by part (None: left as it is)."""
    for part, info in zip(obj.parts, infos or ()):
        if not info:
            continue
        part.material = info.get("material") or part.material
        if info.get("qimage") is not None:
            texture = info.get("texture") or ""
            part.texture_key = view.set_texture(
                "game:" + (texture or f"{id(info)}"), info["qimage"], texture.rsplit("\\", 1)[-1]
            )
            part.alpha = info.get("alpha", "OPAQUE")
            part.cutoff = info.get("cutoff", 0.5)


def decode_image_bytes(data: bytes):
    from core.npk.stage_export import decode_texture

    return decode_texture(data)


def _destroy(*resources):
    for resource in resources:
        if resource is not None:
            resource.destroy()


class ScenePart:
    """One sub-mesh draw with its own material state."""

    def __init__(self, first: int, count: int, material: str):
        self.first = first
        self.count = count
        self.material = material
        self.texture_key: str | None = None
        self.alpha = "OPAQUE"  # OPAQUE, MASK or BLEND
        self.cutoff = 0.5
        self.highlight = False
        self.ubuf = None
        self.srb = None
        self.srb_texture = None
        self.dirty = True
        self.shading: dict | None = None  # its cartoon shading (cartoon_render), else the plain look
        self.shading_textures: dict[str, str] = {}  # texture name -> its key in the view
        self.moving = False  # its shading moves by itself
        self.fades = False  # see-through where its texture is, instead of cut out (cartoon shading only)
        self.ice = False  # shaded as the game's ice: drawn blended with its own shader
        self.fur = False  # shaded as the game's fur: its shells drawn blended (cartoon.FUR_SHELLS instances)
        # shaded as one of the game's effects: blended ("fx"; "fx_solid" hides what is behind) or adding light ("fx_glow")
        self.fx = ""
        self.cartoon_ubuf = None
        self.cartoon_srb = None
        self.material_rows = None  # what its Material buffer holds (cartoon.material_data)
        self.fading = False  # an effect on its whole piece changes it now (SceneObject.fade)

    def set_shading(self, shading: dict | None, textures: dict[str, str]):
        if shading != self.shading or textures != self.shading_textures:
            self.shading, self.shading_textures = shading, textures
            self.moving = shading is not None and cartoon.is_moving(shading, textures)
            self.dirty = True

    def release_shading(self):
        _destroy(self.cartoon_srb, self.cartoon_ubuf)
        self.cartoon_srb = self.cartoon_ubuf = None
        self.fades = self.ice = self.fur = self.fading = False
        self.fx = ""
        self.material_rows = None

    def release(self):
        self.release_shading()
        _destroy(self.srb, self.ubuf)
        self.srb = self.ubuf = self.srb_texture = None
        self.dirty = True


def faded_opacity(fade, time: float) -> float:
    """An effect node's AlphaMtl at a time of its clip (fade: (start, life, ((phase, value), ...))); 0 off its life."""
    start, life, keys = fade
    age = time - start
    if age < 0 or age > life or not keys:
        return 0.0
    phase = age / life
    times = [t for t, _v in keys]
    values = [v for _t, v in keys]
    return float(min(max(np.interp(phase, times, values), 0.0), 1.0))


class SceneObject:
    """A mesh placed in the scene: geometry in viewer space, parts and rig lines."""

    _ids = itertools.count(1)

    def __init__(self, name: str, mesh, matrix=None, path: str | None = None, source: str = ""):
        self.id = next(self._ids)
        self.name = name
        self.path = path
        self.source = source
        self.visible = True
        self.group: str | None = None
        # An effect playing on the whole piece (sfx_effects.ShaderControl): fade(the view's time) -> (opacity,
        # dissolve) or None, the picture it dissolves by, and its opacity in the frame being drawn
        self.fade = None
        self.dissolve_picture: str | None = None
        self.opacity = 1.0
        world = np.eye(4) if matrix is None else np.asarray(matrix, float)
        self.neox_matrix = world
        self.matrix = MIRROR @ world @ MIRROR
        self._geometry(mesh)
        faces = self.indices.reshape(-1, 3)
        ranges = [part[1] for part in mesh.mesh] if mesh.mesh else [len(faces)]
        self.parts: list[ScenePart] = []
        start = 0
        for number, face_count in enumerate(ranges):
            face_count = min(face_count, len(faces) - start)
            if face_count <= 0:
                continue
            self.parts.append(ScenePart(start * 3, face_count * 3, f"part {number}"))
            start += face_count

        self.clip = None
        self._weighted = None  # the mesh whose bone weights are ready for pose()
        self.pose_key = None  # equal for pieces pose() gives the same (copies of one model moving alike), None: unknown
        self.vbuf = None
        self.ibuf = None

    def set_mesh(self, mesh):
        """
        The same model in a new shape (the body sliders): its geometry again, uploaded on the next frame; its parts,
        textures and shading stay. The mesh is what gets exported.
        """
        self._geometry(mesh)
        _destroy(self.vbuf, self.ibuf)
        self.vbuf = self.ibuf = None
        clip, self.clip = self.clip, None
        if clip is not None:
            self.set_animation(clip)

    def _geometry(self, mesh):
        """Vertices, triangles, bounds and rig lines of a mesh, in viewer space."""
        self.mesh = mesh  # kept for exporting
        count = len(mesh.position)
        positions = np.asarray(mesh.position, np.float32).reshape(-1, 3) * np.float32([-1, 1, 1])
        normals = np.zeros((count, 3), np.float32)
        if mesh.normal and len(mesh.normal) == count:
            normals = np.asarray(mesh.normal, np.float32).reshape(-1, 3) * np.float32([-1, 1, 1])
        uvs = np.zeros((count, 2), np.float32)
        if mesh.uv and len(mesh.uv) == count:
            uvs = np.asarray(mesh.uv, np.float32).reshape(-1, 2)
        self.vertices = np.hstack([positions, normals, uvs]).astype(np.float32)
        faces = np.asarray(mesh.face, np.uint32).reshape(-1, 3)[:, [0, 2, 1]]  # mirrored: reverse winding
        self.indices = faces.reshape(-1)
        self.vertex_count = count
        self.triangle_count = len(faces)

        low, high = (positions.min(0), positions.max(0)) if count else (np.zeros(3), np.zeros(3))
        corners = np.array(
            [[x, y, z, 1.0] for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
        )
        world_corners = corners @ self.matrix.T
        self.bounds = (world_corners[:, :3].min(0), world_corners[:, :3].max(0))

        self.bone_count = len(mesh.bone_name) if mesh.bone_matrix else 0
        self.bone_lines = np.zeros((0, 6), np.float32)
        if mesh.bone_matrix and mesh.bone_parent:
            joints = np.array([np.asarray(m)[3, :3] for m in mesh.bone_matrix], float) * [-1, 1, 1]
            joints = np.hstack([joints, np.ones((len(joints), 1))]) @ self.matrix.T
            lines = []
            for bone, parent in enumerate(mesh.bone_parent):
                if 0 <= parent < len(joints) and bone < len(joints):
                    lines.append((*joints[parent, :3], *BONE_COLOR))
                    lines.append((*joints[bone, :3], *BONE_COLOR))
            if lines:
                self.bone_lines = np.array(lines, np.float32)
        self._rest_lines = self.bone_lines

    def play(self, clip) -> bool:
        """Show the same piece under another clip, or standing still (None), as a new object would; False: it can't."""
        moved = self.clip is not None
        if clip is None:
            self.clip = None
            self.bone_lines = self._rest_lines
        elif not self.set_animation(clip):
            return False
        if moved != (clip is not None):  # moving and still pieces have different kinds of buffers
            _destroy(self.vbuf, self.ibuf)
            self.vbuf = self.ibuf = None
        self.fade, self.dissolve_picture, self.opacity = None, None, 1.0
        return True

    def set_animation(self, clip) -> bool:
        """Bind a neox_anim.Clip; skinning is measured against this mesh's own bind pose."""
        mesh = self.mesh
        if clip is None or not mesh.bone_matrix or len(mesh.vertex_bone) != self.vertex_count:
            return False
        skeleton_index = {name: i for i, name in enumerate(clip.bone_names)}
        self.clip = clip
        self._skeleton_of_bone = np.array([skeleton_index.get(name, -1) for name in mesh.bone_name])
        self._carried_by = self._nearest_animated(mesh)
        binds = np.array([np.asarray(m, float).T for m in skin_bind(mesh)])  # row-vector -> column-vector
        # Some models carry unused bones with an all-zero bind (the owls): those stay put instead of failing the rest
        usable = np.abs(np.linalg.det(binds)) > 1e-12
        self._inverse_binds = np.tile(np.eye(4), (len(binds), 1, 1))
        if usable.any():
            self._inverse_binds[usable] = np.linalg.inv(binds[usable])
        if self._weighted is not mesh:
            self._weigh(mesh)
        motion = getattr(clip, "motion", None)
        self.pose_key = motion and (motion, *(hash(values.tobytes()) for values in (
            self.vertices, self._weights, self._used_bones, self._inverse_binds, self._skeleton_of_bone,
            self._carried_by)))
        return True

    def _weigh(self, mesh):
        """The mesh's bone weights as pose() multiplies them."""
        bones = len(mesh.bone_name)
        joints = np.array([list(b)[:4] + [bones] * (4 - len(b)) for b in mesh.vertex_bone], np.int64)
        weights = np.array([list(w)[:4] + [0.0] * (4 - len(w)) for w in mesh.vertex_weight], float)
        invalid = (joints < 0) | (joints >= bones)
        weights = np.where(invalid, 0.0, weights)
        joints = np.where(invalid, 0, joints)
        used = np.bincount(joints.reshape(-1), minlength=bones) > 0
        self._used_bones = np.flatnonzero(used)
        # (bones it uses, vertices), 32-bit as the vertex buffer is: one matrix product blends every vertex's bones
        cells = (np.cumsum(used) - 1)[joints] * self.vertex_count + np.arange(self.vertex_count)[:, None]
        size = len(self._used_bones) * self.vertex_count
        blended = np.bincount(cells.reshape(-1), weights.reshape(-1), size).astype(np.float32)
        self._weights = blended.reshape(len(self._used_bones), self.vertex_count)
        self._rest_positions = np.asarray(mesh.position, np.float32).reshape(-1, 3).T.copy()
        self._rest_normals = (self.vertices[:, 3:6] * np.array([-1.0, 1.0, 1.0], np.float32)).T.copy()
        self._weighted = mesh

    def _nearest_animated(self, mesh) -> np.ndarray:
        """
        For each bone the clip does not move, its nearest ancestor that it does (-1: none). A prop's own bones
        (the ribbons of a pose's prop, hung on a socket) are carried along rigidly by the bone they hang from.
        """
        parents = list(mesh.bone_parent or [])
        carried = np.full(len(self._skeleton_of_bone), -1)
        for bone in np.where(self._skeleton_of_bone < 0)[0]:
            parent, steps = bone, 0
            while steps < 64:
                parent = parents[parent] if parent < len(parents) else -1
                if not 0 <= parent < len(carried):
                    break
                if self._skeleton_of_bone[parent] >= 0:
                    carried[bone] = parent
                    break
                steps += 1
        return carried

    def pose(self, time_seconds: float, lines: bool = True) -> np.ndarray:
        """
        Interleaved vertex data (viewer space) skinned to the clip at a time; lines: also update the bone lines (a
        Python loop over every bone: only when they are shown).
        """
        world = self.clip.world_matrices(time_seconds)
        skin = np.tile(np.eye(4), (len(self._inverse_binds), 1, 1))
        mapped = self._skeleton_of_bone >= 0
        skin[mapped] = world[self._skeleton_of_bone[mapped]] @ self._inverse_binds[mapped]
        carried = self._carried_by >= 0
        skin[carried] = skin[self._carried_by[carried]]
        # One blended 3x4 matrix per vertex (its 12 numbers in rows: arrays over the vertices), then one product
        rows = skin[self._used_bones, :3, :].reshape(-1, 12).astype(np.float32)
        blend = (rows.T @ self._weights).reshape(3, 4, -1)
        x, y, z = self._rest_positions
        nx, ny, nz = self._rest_normals
        normals = [row[0] * nx + row[1] * ny + row[2] * nz for row in blend]
        length = np.maximum(np.sqrt(normals[0] ** 2 + normals[1] ** 2 + normals[2] ** 2), np.float32(1e-9))
        mirror = np.array([-1.0, 1.0, 1.0], np.float32)
        data = self.vertices.copy()
        for axis, row in enumerate(blend):
            data[:, axis] = (row[0] * x + row[1] * y + row[2] * z + row[3]) * mirror[axis]
            data[:, 3 + axis] = normals[axis] / length * mirror[axis]
        if lines and len(self.bone_lines):
            joints = world[:, :3, 3] * mirror
            joints = np.hstack([joints, np.ones((len(joints), 1))]) @ self.matrix.T
            lines = []
            for bone, parent in enumerate(self.clip.parents[: len(joints)]):
                if parent >= 0:
                    lines.append((*joints[parent, :3], *BONE_COLOR))
                    lines.append((*joints[bone, :3], *BONE_COLOR))
            if lines:
                self.bone_lines = np.array(lines, np.float32)
        return data

    def release(self):
        _destroy(self.vbuf, self.ibuf)
        self.vbuf = self.ibuf = None
        for part in self.parts:
            part.release()


class SceneRenderWidget(QtWidgets.QRhiWidget, CameraController):
    """Direct3D 11 renderer for SceneObjects with textures, transparency and rigs."""

    upload_progress = QtCore.Signal(int, int)

    def __init__(self, parent=None):
        QtWidgets.QRhiWidget.__init__(self, parent)
        CameraController.__init__(self)
        if sys.platform == "win32":
            # Custom shaders are HLSL source, compiled by Direct3D at run time
            self.setApi(QtWidgets.QRhiWidget.Api.Direct3D11)
        app = QtWidgets.QApplication.instance()
        settings = app.property("settings_manager") if app is not None else None
        try:
            self.setSampleCount(int(settings.get("graphics.msaa", 1)) if settings is not None else 1)
        except Exception:
            get_logger().warning("Could not set the MSAA sample count", exc_info=True)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 240)
        self.objects: list[SceneObject] = []
        self.effects: list[effect_render.EffectInstance] = []  # particles playing round the objects
        self._effect_layer = effect_render.EffectLayer()
        self.textures: dict[str, dict] = {}
        self.show_bones = True
        self.playing = True
        self._clock = QtCore.QElapsedTimer()
        self._clock.start()
        self._time_offset = 0.0
        self.error: str | None = None
        self._rhi = None
        self._ready = False
        self._bones_dirty = True
        self._bone_vbuf = None
        self._bone_vertices = 0
        self.show_grid = True
        self.frame_interval = 0  # milliseconds between an animation's frames (0: every screen refresh)
        self.kept_textures: set[str] = set()  # kept even while no part uses them
        self._cartoon = None  # the cartoon shading's pipelines and buffers (None: not available)
        self._shading_time, self._shading_drawn = 0.0, None
        self._frame_timer = QtCore.QTimer(self)
        self._frame_timer.setSingleShot(True)
        self._frame_timer.timeout.connect(self.update)
        # A picture filling the view behind the objects, and over them at the veil's opacity (to fade them in)
        self._backdrop = {"image": None, "dirty": False, "veil": 0.0, "tex": None, "quad": None, "layers": []}
        # A room behind the character (flat_stage, tailor_room), with its own camera
        self.stage: flat_stage.FlatStage | None = None
        self.stage_camera: flat_stage.StageCamera | None = None
        self._stage_gpu: dict = {}
        self._shadow_pipeline = None  # None: not made yet, False: not available
        self._covered = 0  # pixels

    def set_covered(self, left: int):
        """Something covers this much of the view's left: what it looks at moves to the middle of the rest."""
        if left != self._covered:
            self._covered = left
            self.update()

    def set_stage(self, stage: flat_stage.FlatStage | None, objects=None):
        """Show a stage behind the character, or None for the free camera and the grid."""
        if stage is self.stage:
            return
        self._release_stage()
        self.stage = stage
        before, self.stage_camera = self.stage_camera, stage.camera() if stage is not None else None
        self._keyboard_pressed_keys.clear()
        if before is None or self.stage_camera is not before:
            self.focus(objects)
        self.update()

    def set_backdrop(self, image: QtGui.QImage):
        """Show a picture behind the objects (an opaque view that looks see-through over what it pictures); None: none."""
        if image is None:
            if self._backdrop["image"] is not None:
                self._backdrop.update(image=None, dirty=False)
                self.update()
            return
        if self._backdrop["image"] is None or self._backdrop["image"] != image:
            self._backdrop.update(image=image, dirty=True)
            self.update()

    def set_veil(self, opacity: float):
        """Cover the objects with the backdrop: 1 hides them, 0 shows them."""
        if self._backdrop["veil"] != opacity:
            self._backdrop["veil"] = opacity
            self.update()

    def add_object(self, obj: SceneObject):
        self.objects.append(obj)
        self._bones_dirty = True
        self.update()

    def show_again(self, obj: SceneObject):
        """An object of the view's that got another clip: posed anew, and last as if just added."""
        self.objects.remove(obj)
        self._posed_at = None
        self.add_object(obj)

    def remove_objects(self, objects):
        doomed = {obj.id for obj in objects}
        for obj in self.objects:
            if obj.id in doomed:
                obj.release()
        self.objects = [obj for obj in self.objects if obj.id not in doomed]
        self._collect_textures()
        self._bones_dirty = True
        self.update()

    def set_effects(self, effects):
        """The effects to play (effect_render.EffectInstance); their textures are set with set_texture first."""
        self.effects = list(effects)
        self._collect_textures()
        self.update()

    def set_texture(self, key: str, qimage: QtGui.QImage | None, label: str):
        entry = self.textures.get(key)
        if entry is None or (qimage is not None and entry.get("tex") is None and entry.get("image") is None):
            self.textures[key] = {
                "image": qimage,
                "tex": None,
                "label": label,
                "size": qimage.size() if qimage else None,
            }
        return key

    def _collect_textures(self):
        used = {part.texture_key for obj in self.objects for part in obj.parts} | self.kept_textures
        used.update(key for obj in self.objects for part in obj.parts for key in part.shading_textures.values())
        used.update(key for effect in self.effects for key in effect.texture_keys())
        for key in [k for k in self.textures if k not in used]:
            _destroy(self.textures[key].get("tex"))
            del self.textures[key]
        alive = [entry["tex"] for entry in self.textures.values() if entry.get("tex") is not None]
        self._effect_layer.forget_textures(alive + [getattr(self, "_white", None)])

    def drop_unused_textures(self):
        self._release_unshaded()  # what still points at them first
        self._collect_textures()

    def _release_unshaded(self):
        for obj in self.objects:
            for part in obj.parts:
                if part.dirty and part.cartoon_srb is not None:
                    part.release_shading()

    def changed(self):
        self._bones_dirty = True
        for obj in self.objects:
            for part in obj.parts:
                part.dirty = True
        self.update()

    def scene_bounds(self, objects=None):
        objects = [o for o in (objects or self.objects) if o.visible]
        objects = [o for o in objects if getattr(o, "frame", True)] or objects  # frame=False: left out of F
        if not objects:
            return None
        if len(objects) > 20:
            # Sky domes and background cards dwarf a stage; frame the rest (not a character: its outfit is its largest)
            sizes = np.array([float(np.linalg.norm(o.bounds[1] - o.bounds[0])) for o in objects])
            limit = 4.0 * float(np.percentile(sizes, 75))
            kept = [o for o, size in zip(objects, sizes) if size <= limit]
            objects = kept or objects
        lows = np.array([o.bounds[0] for o in objects])
        highs = np.array([o.bounds[1] for o in objects])
        return lows.min(0), highs.max(0)

    def focus(self, objects=None):
        bounds = self.scene_bounds(objects)
        if self.stage_camera is not None:  # the whole character, seen from the front
            self.camera.yaw = self.stage_camera.front
            self.stage_camera.reset(None if bounds is None else float(bounds[1][1]))
            self.stage_camera.place(self.camera)
        elif bounds is None:
            self.camera.focus()
        else:
            low, high = bounds
            center = (low + high) / 2
            radius = max(float(np.linalg.norm(high - low)) / 2, 1.0)
            self.camera.focus(center.tolist())
            self.camera.dist = max(
                self.camera.min_dist, min(radius / math.sin(math.radians(self.camera.fov_y) / 2), self.camera.max_dist)
            )
            self.movement_factor = radius * 0.1
        self.update()

    def _release_gpu(self):
        self._effect_layer.release()
        for obj in self.objects:
            obj.release()
        for entry in self.textures.values():
            entry["tex"] = None
        self._bone_vbuf = None
        self._bones_dirty = True
        backdrop = self._backdrop
        for ubuf, srb in backdrop["layers"]:
            _destroy(srb, ubuf)
        _destroy(backdrop["tex"], backdrop["quad"])
        backdrop.update(tex=None, quad=None, layers=[], dirty=backdrop["image"] is not None)
        self._release_cartoon()
        self._release_stage()
        _destroy(self._shadow_pipeline or None)
        self._shadow_pipeline = None
        self._ready = False

    def _release_stage(self):
        _destroy(*reversed(self._stage_gpu.values()))
        self._stage_gpu = {}

    def _release_cartoon(self):
        if self._cartoon is not None:
            _destroy(*reversed(self._cartoon.values()))
            self._cartoon = None

    def initialize(self, cb):
        rhi = self.rhi()
        if rhi is None:
            return
        if self._rhi is not rhi:
            self._release_gpu()
            self._rhi = rhi
        if self._ready:
            self.camera.set_aspect_ratio(
                self.renderTarget().pixelSize().width(), self.renderTarget().pixelSize().height()
            )
            return
        if not portable_shaders.is_direct3d(rhi) and not portable_shaders.all_baked():
            # Off Direct3D (Metal on a Mac, Vulkan, OpenGL) the view takes the shaders baked by tools/bake_hpma_shaders.py
            self.error = f"The 3D view's shaders are missing for {rhi.backendName()} (data/shaders/hpma)."
            return

        Usage = QtGui.QRhiBuffer.UsageFlag
        Stage = QtGui.QRhiShaderResourceBinding.StageFlag
        self._camera_ubuf = rhi.newBuffer(QtGui.QRhiBuffer.Type.Dynamic, Usage.UniformBuffer, CAMERA_BYTES)
        self._camera_ubuf.create()
        self._template_ubuf = rhi.newBuffer(QtGui.QRhiBuffer.Type.Dynamic, Usage.UniformBuffer, 96)
        self._template_ubuf.create()
        self._sampler = rhi.newSampler(
            QtGui.QRhiSampler.Filter.Linear,
            QtGui.QRhiSampler.Filter.Linear,
            QtGui.QRhiSampler.Filter.Linear,
            QtGui.QRhiSampler.AddressMode.Repeat,
            QtGui.QRhiSampler.AddressMode.Repeat,
        )
        self._sampler.create()
        self._white = rhi.newTexture(QtGui.QRhiTexture.Format.RGBA8, QtCore.QSize(1, 1))
        self._white.create()
        white = QtGui.QImage(1, 1, QtGui.QImage.Format.Format_RGBA8888)
        white.fill(QtGui.QColor(255, 255, 255))

        self._template_srb = self._mesh_srb(self._template_ubuf, self._white)
        self._lines_srb = rhi.newShaderResourceBindings()
        self._lines_srb.setBindings(
            [QtGui.QRhiShaderResourceBinding.uniformBuffer(0, Stage.VertexStage, self._camera_ubuf)]
        )
        self._lines_srb.create()

        samples = self.renderTarget().sampleCount()
        rpd = self.renderTarget().renderPassDescriptor()
        Fmt = QtGui.QRhiVertexInputAttribute.Format
        mesh_layout = QtGui.QRhiVertexInputLayout()
        mesh_layout.setBindings([QtGui.QRhiVertexInputBinding(32)])
        mesh_layout.setAttributes(
            [
                QtGui.QRhiVertexInputAttribute(0, 0, Fmt.Float3, 0),
                QtGui.QRhiVertexInputAttribute(0, 1, Fmt.Float3, 12),
                QtGui.QRhiVertexInputAttribute(0, 2, Fmt.Float2, 24),
            ]
        )
        mesh_stages = [
            QtGui.QRhiShaderStage(
                QtGui.QRhiShaderStage.Type.Vertex, self._shader(QtGui.QShader.Stage.VertexStage, VERTEX_SHADER)
            ),
            QtGui.QRhiShaderStage(
                QtGui.QRhiShaderStage.Type.Fragment, self._shader(QtGui.QShader.Stage.FragmentStage, PIXEL_SHADER)
            ),
        ]

        def mesh_pipeline(
            blend: bool, stages=mesh_stages, template=self._template_srb, depth_write=None, once=False, adds=False
        ):
            pipeline = rhi.newGraphicsPipeline()
            pipeline.setShaderStages(stages)
            pipeline.setVertexInputLayout(mesh_layout)
            pipeline.setShaderResourceBindings(template)
            pipeline.setRenderPassDescriptor(rpd)
            pipeline.setSampleCount(samples)
            pipeline.setCullMode(QtGui.QRhiGraphicsPipeline.CullMode.None_)
            pipeline.setDepthTest(True)
            pipeline.setDepthWrite(not blend if depth_write is None else depth_write)
            if blend:
                target = QtGui.QRhiGraphicsPipeline.TargetBlend()
                target.enable = True
                target.srcColor = QtGui.QRhiGraphicsPipeline.BlendFactor.SrcAlpha
                target.dstColor = QtGui.QRhiGraphicsPipeline.BlendFactor.One if adds else (
                    QtGui.QRhiGraphicsPipeline.BlendFactor.OneMinusSrcAlpha
                )
                target.srcAlpha = QtGui.QRhiGraphicsPipeline.BlendFactor.Zero if adds else (
                    QtGui.QRhiGraphicsPipeline.BlendFactor.One
                )
                target.dstAlpha = QtGui.QRhiGraphicsPipeline.BlendFactor.One if adds else (
                    QtGui.QRhiGraphicsPipeline.BlendFactor.OneMinusSrcAlpha
                )
                pipeline.setTargetBlends([target])
            if once:  # paints each pixel at most once, whatever its depth
                state = QtGui.QRhiGraphicsPipeline.StencilOpState()
                state.compareOp = QtGui.QRhiGraphicsPipeline.CompareOp.Equal
                state.passOp = QtGui.QRhiGraphicsPipeline.StencilOp.IncrementAndClamp
                pipeline.setDepthTest(False)
                pipeline.setStencilTest(True)
                pipeline.setStencilFront(state)
                pipeline.setStencilBack(state)
            if not pipeline.create():
                raise RuntimeError("Could not create the scene pipeline")
            return pipeline

        colored = (_qsb_shader("colored_vertices.vert.qsb"), _qsb_shader("colored_vertices.frag.qsb"))
        line_layout = QtGui.QRhiVertexInputLayout()
        line_layout.setBindings([QtGui.QRhiVertexInputBinding(24)])
        line_layout.setAttributes(
            [QtGui.QRhiVertexInputAttribute(0, 0, Fmt.Float3, 0), QtGui.QRhiVertexInputAttribute(0, 1, Fmt.Float3, 12)]
        )

        def line_pipeline(depth: bool):
            pipeline = rhi.newGraphicsPipeline()
            pipeline.setShaderStages(
                [
                    QtGui.QRhiShaderStage(QtGui.QRhiShaderStage.Type.Vertex, colored[0]),
                    QtGui.QRhiShaderStage(QtGui.QRhiShaderStage.Type.Fragment, colored[1]),
                ]
            )
            pipeline.setVertexInputLayout(line_layout)
            pipeline.setShaderResourceBindings(self._lines_srb)
            pipeline.setRenderPassDescriptor(rpd)
            pipeline.setSampleCount(samples)
            pipeline.setTopology(QtGui.QRhiGraphicsPipeline.Topology.Lines)
            pipeline.setDepthTest(depth)
            pipeline.setDepthWrite(depth)
            if not pipeline.create():
                raise RuntimeError("Could not create the line pipeline")
            return pipeline

        try:
            self._opaque = mesh_pipeline(False)
            self._blended = mesh_pipeline(True)
            self._grid_pipeline = line_pipeline(True)
            self._bone_pipeline = line_pipeline(False)
        except Exception as exc:
            self.error = str(exc)
            return

        self._mesh_pipeline = mesh_pipeline
        grid_lines = np.asarray(grid(360, 10), np.float32).reshape(-1, 3)
        grid_data = np.hstack([grid_lines, np.full((len(grid_lines), 3), 0.3, np.float32)]).astype(np.float32)
        self._grid_vertices = len(grid_data)
        self._grid_vbuf = rhi.newBuffer(QtGui.QRhiBuffer.Type.Immutable, Usage.VertexBuffer, grid_data.nbytes)
        self._grid_vbuf.create()
        updates = rhi.nextResourceUpdateBatch()
        updates.uploadStaticBuffer(self._grid_vbuf, _blob(grid_data))
        updates.uploadTexture(self._white, white)
        cb.resourceUpdate(updates)
        self.camera.set_aspect_ratio(self.renderTarget().pixelSize().width(), self.renderTarget().pixelSize().height())
        self._ready = True
        self.error = None

    def _mesh_srb(self, ubuf, texture):
        Stage = QtGui.QRhiShaderResourceBinding.StageFlag
        srb = self._rhi.newShaderResourceBindings()
        srb.setBindings(
            [
                QtGui.QRhiShaderResourceBinding.uniformBuffer(
                    0, Stage.VertexStage | Stage.FragmentStage, self._camera_ubuf
                ),
                QtGui.QRhiShaderResourceBinding.sampledTexture(1, Stage.FragmentStage, texture, self._sampler),
                QtGui.QRhiShaderResourceBinding.uniformBuffer(2, Stage.VertexStage | Stage.FragmentStage, ubuf),
            ]
        )
        srb.create()
        return srb

    def _shader(self, stage, source: str) -> QtGui.QShader:
        """An HLSL shader as this backend takes it (portable_shaders: Direct3D the HLSL, the others their baked one)."""
        return portable_shaders.shader(self._rhi, stage, source)

    def _start_cartoon(self) -> bool:
        """The cartoon shading's pipelines, made the first time a part uses them; False: the plain look stays."""
        if self._cartoon is not None:
            return bool(self._cartoon)
        rhi, made = self._rhi, {}
        Stage = QtGui.QShader.Stage
        Address, Linear = QtGui.QRhiSampler.AddressMode, QtGui.QRhiSampler.Filter.Linear
        try:
            for name, address in (("clamp", Address.ClampToEdge), ("wrap", Address.Repeat)):
                made[name] = rhi.newSampler(Linear, Linear, Linear, address, address)
            Dynamic, Uniform = QtGui.QRhiBuffer.Type.Dynamic, QtGui.QRhiBuffer.UsageFlag.UniformBuffer
            for name, size in (("frame", cartoon.FRAME_BYTES), ("material", cartoon.MATERIAL_BYTES)):
                made[name] = rhi.newBuffer(Dynamic, Uniform, size)
            if not all(resource.create() for resource in made.values()):
                raise RuntimeError("Could not create the cartoon shading's buffers")
            made["template"] = self._cartoon_srb(made, self._template_ubuf, made["material"], self._white, {})
            Kind = QtGui.QRhiShaderStage.Type
            vertex = QtGui.QRhiShaderStage(Kind.Vertex, self._shader(Stage.VertexStage, cartoon.VERTEX_SHADER))
            full, solid = (
                [vertex, QtGui.QRhiShaderStage(Kind.Fragment, self._shader(Stage.FragmentStage, source))]
                for source in (cartoon.PIXEL_SHADER, cartoon.SOLID_PIXEL_SHADER)
            )
            # A part that fades: its solid pixels, then the rest (which hide what is behind them, as in the game)
            for name, stages, blend, depth_write in (
                ("opaque", full, False, True),
                ("blended", full, True, False),
                ("solid", solid, False, True),
                ("faded", full, True, True),
            ):
                made[name] = self._mesh_pipeline(blend, stages, made["template"], depth_write)
            ice = QtGui.QRhiShaderStage(Kind.Fragment, self._shader(Stage.FragmentStage, cartoon.ICE_PIXEL_SHADER))
            made["ice"] = self._mesh_pipeline(True, [vertex, ice], made["template"], False)
            fur = [
                QtGui.QRhiShaderStage(Kind.Vertex, self._shader(Stage.VertexStage, cartoon.FUR_VERTEX_SHADER)),
                QtGui.QRhiShaderStage(Kind.Fragment, self._shader(Stage.FragmentStage, cartoon.FUR_PIXEL_SHADER)),
            ]
            made["fur"] = self._mesh_pipeline(True, fur, made["template"], True)  # each shell hides what is behind
            fx = [vertex, QtGui.QRhiShaderStage(Kind.Fragment, self._shader(Stage.FragmentStage, cartoon.FX_PIXEL_SHADER))]
            made["fx"] = self._mesh_pipeline(True, fx, made["template"], False)
            made["fx_solid"] = self._mesh_pipeline(True, fx, made["template"], True)
            made["fx_glow"] = self._mesh_pipeline(True, fx, made["template"], False, adds=True)
        except Exception:
            get_logger().exception("The cartoon shading is not available; the plain look stays")
            _destroy(*reversed(made.values()))
            made = {}
        self._cartoon = made
        return bool(made)

    def _cartoon_srb(self, shared, ubuf, material, texture, textures):
        Stage, Binding = QtGui.QRhiShaderResourceBinding.StageFlag, QtGui.QRhiShaderResourceBinding
        both = Stage.VertexStage | Stage.FragmentStage
        srb = self._rhi.newShaderResourceBindings()
        srb.setBindings(
            [
                Binding.uniformBuffer(0, both, self._camera_ubuf),
                Binding.sampledTexture(1, Stage.FragmentStage, texture, shared["clamp"]),
                Binding.uniformBuffer(2, both, ubuf),
                *(
                    Binding.sampledTexture(
                        slot,
                        Stage.FragmentStage,
                        textures.get(name) or self._white,
                        shared["wrap" if name in cartoon.WRAPPED else "clamp"],
                    )
                    for name, slot in cartoon.SLOTS.items()
                ),
                Binding.uniformBuffer(cartoon.MATERIAL_SLOT, both, material),  # fur's shells read it too
                Binding.uniformBuffer(cartoon.FRAME_SLOT, both, shared["frame"]),
            ]
        )
        if not srb.create():
            raise RuntimeError("Could not create the cartoon shading's bindings")
        return srb

    def _upload_shading(self, part, texture, updates):
        """A dirty part's cartoon shading; without all it needs, the part keeps the plain look."""
        part.release_shading()
        if texture is None and part.texture_key is None and part.shading and part.shading["shader"] == cartoon.FX:
            texture = self._white  # an effect piece without a picture (an empty Tex0) draws on white
        if part.shading is None or texture is None or not self._start_cartoon():
            return
        textures = {name: self._texture_for(key, updates) for name, key in part.shading_textures.items()}
        if None in textures.values():
            return
        ice = part.shading["shader"] == cartoon.ICE
        fur = part.shading["shader"] == cartoon.FUR
        fx = part.shading["shader"] == cartoon.FX
        part.fades = part.alpha == "MASK" and part.shading["fades"] and not ice and not fur and not fx
        data = cartoon.material_data(part.shading, textures, part.fades)
        part.cartoon_ubuf = self._rhi.newBuffer(
            QtGui.QRhiBuffer.Type.Dynamic, QtGui.QRhiBuffer.UsageFlag.UniformBuffer, cartoon.MATERIAL_BYTES
        )
        try:
            if not part.cartoon_ubuf.create():
                raise RuntimeError("Could not create a part's shading buffer")
            part.cartoon_srb = self._cartoon_srb(self._cartoon, part.ubuf, part.cartoon_ubuf, texture, textures)
        except RuntimeError:
            get_logger().exception("%s keeps the plain look", part.material)
            part.release_shading()
            return
        part.ice, part.fur = ice, fur
        kind = "fx_glow" if part.shading.get("glows") else "fx_solid" if part.shading.get("solid") else "fx"
        part.fx = kind if fx else ""
        part.material_rows = data
        updates.updateDynamicBuffer(part.cartoon_ubuf, 0, cartoon.MATERIAL_BYTES, _blob(data))

    def _upload_fades(self, updates):
        """The pieces an effect fades or dissolves as a whole, as they are now; back as they were after it."""
        for obj in self.objects:
            look = obj.fade(self.animation_time()) if obj.fade is not None and obj.visible else None
            obj.opacity = 1.0 if look is None else look[0]
            for part in obj.parts:
                if part.cartoon_srb is None or part.material_rows is None or not (look or part.fading):
                    continue
                rows = part.material_rows
                if look is not None:
                    solid = part.alpha != "BLEND" and not part.fades
                    rows = cartoon.faded_material(rows, part.shading["shader"], look, solid, part.shading_textures)
                updates.updateDynamicBuffer(part.cartoon_ubuf, 0, cartoon.MATERIAL_BYTES, _blob(rows))
                part.fading = look is not None

    def _upload_frame(self, updates) -> bool:
        """The cartoon shading's camera, light and time; True while a visible part's lights move."""
        self._upload_fades(updates)
        shaded = [p for o in self.objects if o.visible for p in o.parts if p.cartoon_srb is not None]
        now = time.perf_counter()
        if not shaded:
            self._shading_drawn = None
            return False
        if self.playing and self._shading_drawn is not None:
            self._shading_time += now - self._shading_drawn
        self._shading_drawn = now
        # camera.pos() is what it looks at; without perspective every line of sight is the same (from far away)
        away = self.camera.dist if self.camera.perspective else 1e5
        eye = self.camera.pos() + self.camera.rot().inverted()[0].map(QtGui.QVector4D(0, 0, away, 0))
        ambient = cartoon.AMBIENT if self.stage is None else self.stage.ambient
        data = np.array([eye.x(), eye.y(), eye.z(), self._shading_time, *ambient, 1.0], np.float32)
        updates.updateDynamicBuffer(self._cartoon["frame"], 0, cartoon.FRAME_BYTES, _blob(data))
        fading = False
        for obj in self.objects:
            if not obj.visible:
                continue
            for part in obj.parts:
                fade = (part.shading or {}).get("fade") if part.cartoon_srb is not None and part.fx else None
                if fade is None:
                    continue
                length = float(getattr(obj.clip, "duration", 0.0) or 0.0)
                now_in = self.animation_time() % length if length > 0 else self.animation_time()
                row = cartoon.fx_data(dict(part.shading, opacity=faded_opacity(fade, now_in) * obj.opacity))[0]
                updates.updateDynamicBuffer(part.cartoon_ubuf, 0, 16, _blob(np.asarray(row, np.float32)))
                fading = True
        return self.playing and (fading or any(part.moving for part in shaded))

    def _texture_for(self, key, updates):
        entry = self.textures.get(key) if key else None
        if entry is None:
            return None
        if entry["tex"] is None and entry["image"] is not None:
            image = entry["image"]
            Flag = QtGui.QRhiTexture.Flag
            texture = self._rhi.newTexture(
                QtGui.QRhiTexture.Format.RGBA8, image.size(), 1, Flag.MipMapped | Flag.UsedWithGenerateMips
            )
            texture.create()
            updates.uploadTexture(texture, image)
            updates.generateMips(texture)
            entry["tex"] = texture
            entry["image"] = None  # the GPU copy is all the viewer needs now
        return entry["tex"]

    def _upload(self, updates) -> int:
        """Create GPU resources for new or changed objects within a time budget; returns pending count."""
        Usage = QtGui.QRhiBuffer.UsageFlag
        deadline = time.perf_counter() + UPLOAD_BUDGET_SECONDS
        pending, shaded = 0, False
        for obj in self.objects:
            if obj.vbuf is None:
                if time.perf_counter() > deadline:
                    pending += 1
                    continue
                kind = QtGui.QRhiBuffer.Type.Dynamic if obj.clip is not None else QtGui.QRhiBuffer.Type.Immutable
                obj.vbuf = self._rhi.newBuffer(kind, Usage.VertexBuffer, max(obj.vertices.nbytes, 32))
                obj.vbuf.create()
                self._posed_at = None  # a paused view still poses it
                obj.ibuf = self._rhi.newBuffer(
                    QtGui.QRhiBuffer.Type.Immutable, Usage.IndexBuffer, max(obj.indices.nbytes, 4)
                )
                obj.ibuf.create()
                if obj.vertices.nbytes and obj.clip is not None:
                    updates.updateDynamicBuffer(obj.vbuf, 0, obj.vertices.nbytes, _blob(obj.vertices))
                elif obj.vertices.nbytes:
                    updates.uploadStaticBuffer(obj.vbuf, _blob(obj.vertices))
                if obj.indices.nbytes:
                    updates.uploadStaticBuffer(obj.ibuf, _blob(obj.indices))
            for part in obj.parts:
                if not part.dirty:
                    continue
                if time.perf_counter() > deadline and part.ubuf is None:
                    pending += 1
                    continue
                texture = self._texture_for(part.texture_key, updates)
                if part.ubuf is None:
                    part.ubuf = self._rhi.newBuffer(QtGui.QRhiBuffer.Type.Dynamic, Usage.UniformBuffer, 96)
                    part.ubuf.create()
                if part.srb is None or part.srb_texture is not (texture or self._white):
                    _destroy(part.srb)
                    part.srb = self._mesh_srb(part.ubuf, texture or self._white)
                    part.srb_texture = texture or self._white
                cutoff = part.cutoff if part.alpha == "MASK" else (0.004 if part.alpha == "BLEND" else 0.0)
                params = [1.0 if texture is not None else 0.0, cutoff, HIGHLIGHT if part.highlight else 0.0, 0.0]
                color = [1.0, 1.0, 1.0, 1.0] if texture is not None else [0.72, 0.72, 0.72, 1.0]
                data = np.concatenate([obj.matrix.T.reshape(-1), color, params]).astype(np.float32)
                updates.updateDynamicBuffer(part.ubuf, 0, 96, _blob(data))
                if part.shading is not None and shaded and time.perf_counter() > deadline:
                    pending += 1  # plain until a later frame: the shading brings several textures
                    continue
                shaded |= part.shading is not None
                self._upload_shading(part, texture, updates)
                part.dirty = False
        return pending

    def _upload_bones(self, updates):
        if not self._bones_dirty:
            return
        self._bones_dirty = False
        _destroy(self._bone_vbuf)
        self._bone_vbuf = None
        lines = [obj.bone_lines for obj in self.objects if obj.visible and len(obj.bone_lines)]
        if not lines:
            self._bone_vertices = 0
            return
        data = np.concatenate(lines).astype(np.float32)
        self._bone_vertices = len(data)
        self._bone_vbuf = self._rhi.newBuffer(
            QtGui.QRhiBuffer.Type.Immutable, QtGui.QRhiBuffer.UsageFlag.VertexBuffer, data.nbytes
        )
        self._bone_vbuf.create()
        updates.uploadStaticBuffer(self._bone_vbuf, _blob(data))

    def backdrop_matrix(self, depth: float) -> np.ndarray:
        """Places the unit quad (corners at -1 and 1) so that it fills the view, depth in front of the camera."""
        camera = self.camera
        half = math.tan(math.radians(camera.fov_y) / 2) * (depth if camera.perspective else abs(camera.dist))
        eye = camera.pos()
        place = np.eye(4)
        place[:3, 3] = (eye.x(), eye.y(), eye.z())
        fit = np.diag([half * camera.aspect_ratio, half, 1.0, 1.0])
        fit[2, 3] = camera.dist - depth
        return place @ flat_stage.facing(camera) @ fit

    def _upload_backdrop(self, updates):
        backdrop = self._backdrop
        image = backdrop["image"]
        if image is None:
            if backdrop["layers"]:  # taken away (set_backdrop(None))
                for ubuf, srb in backdrop["layers"]:
                    _destroy(srb, ubuf)
                _destroy(backdrop["tex"])
                backdrop.update(layers=[], tex=None)
            return
        Usage = QtGui.QRhiBuffer.UsageFlag
        if backdrop["quad"] is None:
            corners = ((-1, 1), (-1, -1), (1, -1), (-1, 1), (1, -1), (1, 1))
            # no normal: the shader leaves it unlit
            quad = np.array([(x, y, 0, 0, 0, 0, (x + 1) / 2, (1 - y) / 2) for x, y in corners], np.float32)
            backdrop["quad"] = self._rhi.newBuffer(QtGui.QRhiBuffer.Type.Immutable, Usage.VertexBuffer, quad.nbytes)
            backdrop["quad"].create()
            updates.uploadStaticBuffer(backdrop["quad"], _blob(quad))
        if backdrop["dirty"]:
            texture = backdrop["tex"]
            if texture is None or texture.pixelSize() != image.size():
                for ubuf, srb in backdrop["layers"]:
                    _destroy(srb, ubuf)
                _destroy(texture)
                texture = self._rhi.newTexture(QtGui.QRhiTexture.Format.RGBA8, image.size())
                texture.create()
                layers = []
                for _layer in range(2):
                    ubuf = self._rhi.newBuffer(QtGui.QRhiBuffer.Type.Dynamic, Usage.UniformBuffer, 96)
                    ubuf.create()
                    layers.append((ubuf, self._mesh_srb(ubuf, texture)))
                backdrop.update(tex=texture, layers=layers)
            updates.uploadTexture(texture, image)
            backdrop["dirty"] = False
        camera = self.camera
        depths = (camera.dist * 4, min(1.0, camera.dist / 4))  # behind the objects, then in front of them
        for (ubuf, _srb), depth, opacity in zip(backdrop["layers"], depths, (1.0, backdrop["veil"])):
            model = self.backdrop_matrix(depth).T.reshape(-1)
            data = np.concatenate([model, [1.0, 1.0, 1.0, opacity], [1.0, 0.0, 0.0, 0.0]]).astype(np.float32)
            updates.updateDynamicBuffer(ubuf, 0, 96, _blob(data))

    def _upload_stage(self, updates, grow: float):
        stage, gpu = self.stage, self._stage_gpu
        if stage is None:
            return
        if not gpu:
            Type, Usage = QtGui.QRhiBuffer.Type, QtGui.QRhiBuffer.UsageFlag
            for n, (image, vertices, indices) in enumerate(stage.layers):
                gpu[f"tex{n}"] = self._rhi.newTexture(QtGui.QRhiTexture.Format.RGBA8, image.size())
                gpu[f"vbuf{n}"] = self._rhi.newBuffer(Type.Immutable, Usage.VertexBuffer, vertices.nbytes)
                gpu[f"ibuf{n}"] = self._rhi.newBuffer(Type.Immutable, Usage.IndexBuffer, indices.nbytes)
            gpu["ubuf"] = self._rhi.newBuffer(Type.Dynamic, Usage.UniformBuffer, 96)
            if not all(resource.create() for resource in gpu.values()):
                get_logger().error("Could not create the stage's picture")
                self._release_stage()
                self.stage = self.stage_camera = None
                return
            for n, (image, vertices, indices) in enumerate(stage.layers):
                gpu[f"srb{n}"] = self._mesh_srb(gpu["ubuf"], gpu[f"tex{n}"])
                updates.uploadTexture(gpu[f"tex{n}"], image)
                updates.uploadStaticBuffer(gpu[f"vbuf{n}"], _blob(vertices))
                updates.uploadStaticBuffer(gpu[f"ibuf{n}"], _blob(indices))
        model = stage.matrix(self.camera, grow).T.reshape(-1)
        data = np.concatenate([model, [1.0, 1.0, 1.0, 1.0], [1.0, 0.0, 0.0, 0.0]]).astype(np.float32)
        updates.updateDynamicBuffer(gpu["ubuf"], 0, 96, _blob(data))

    def _start_shadow(self) -> bool:
        """The shadow's pipeline, made the first time a stage has one; False: the stage shows without it."""
        if self._shadow_pipeline is None:
            Kind, Stage = QtGui.QRhiShaderStage.Type, QtGui.QShader.Stage
            stages = [
                QtGui.QRhiShaderStage(
                    Kind.Vertex, self._shader(Stage.VertexStage, flat_stage.SHADOW_VERTEX_SHADER)
                ),
                QtGui.QRhiShaderStage(
                    Kind.Fragment, self._shader(Stage.FragmentStage, flat_stage.SHADOW_PIXEL_SHADER)
                ),
            ]
            try:
                self._shadow_pipeline = self._mesh_pipeline(True, stages, depth_write=False, once=True)
            except Exception:
                get_logger().exception("The stage's shadow is not available")
                self._shadow_pipeline = False
        return bool(self._shadow_pipeline)

    def _draw_stage(self, cb, viewport):
        """The room, then the shadow on its floor; the character goes over both."""
        if not self._stage_gpu:
            return
        index_format = QtGui.QRhiCommandBuffer.IndexFormat.IndexUInt32
        gpu = self._stage_gpu
        cb.setGraphicsPipeline(self._blended)
        cb.setViewport(viewport)
        for n, (_image, _vertices, indices) in enumerate(self.stage.layers):
            cb.setShaderResources(gpu[f"srb{n}"])
            cb.setVertexInput(0, [(gpu[f"vbuf{n}"], 0)], gpu[f"ibuf{n}"], 0, index_format)
            cb.drawIndexed(len(indices), 1, 0)
        if self.stage.shadow_opacity <= 0 or not self._start_shadow():
            return
        cb.setGraphicsPipeline(self._shadow_pipeline)
        cb.setViewport(viewport)
        for obj in self.objects:
            if not obj.visible or obj.vbuf is None or obj.opacity < 0.5:
                continue
            cb.setVertexInput(0, [(obj.vbuf, 0)], obj.ibuf, 0, index_format)
            for part in obj.parts:
                if part.srb is not None and part.alpha != "BLEND":
                    cb.setShaderResources(part.srb)
                    cb.drawIndexed(part.count, 1, part.first)

    def _draw_backdrop(self, cb, viewport, layer: int):
        backdrop = self._backdrop
        if backdrop["layers"]:
            cb.setGraphicsPipeline(self._blended)
            cb.setViewport(viewport)
            cb.setShaderResources(backdrop["layers"][layer][1])
            cb.setVertexInput(0, [(backdrop["quad"], 0)])
            cb.draw(6)

    def render(self, cb):
        background = QtGui.QColor.fromRgbF(0.23, 0.23, 0.23)
        if not self._ready or self._rhi is None:
            cb.beginPass(self.renderTarget(), background, QtGui.QRhiDepthStencilClearValue(1, 0))
            cb.endPass()
            return
        grow = 1.0
        aside = self._covered / max(1, self.width())  # of half the view's width
        if self.stage_camera is not None:
            self.stage_camera.aside = aside
            grow = self.stage_camera.place(self.camera)
        else:
            self._camera_update()
        rhi = self._rhi
        updates = rhi.nextResourceUpdateBatch()
        self._upload_stage(updates, grow)
        moved = QtGui.QMatrix4x4()
        moved.translate(aside, 0.0, 0.0)
        view_proj = rhi.clipSpaceCorrMatrix() * moved * self.camera.view_proj()
        eye = self.camera.rot().inverted()[0].map(QtGui.QVector4D(0, 0, 1, 0))
        seen = np.array(view_proj.data(), np.float32)
        shadow, opacity = seen, 0.0
        if self.stage is not None:
            laid = seen.reshape(4, 4).T @ flat_stage.shadow_matrix(self.stage, self.camera)
            shadow, opacity = laid.T.reshape(-1), self.stage.shadow_opacity
        camera_data = np.concatenate([seen, [eye.x(), eye.y(), eye.z(), 0.0], shadow, [0.0, 0.0, 0.0, opacity]])
        updates.updateDynamicBuffer(self._camera_ubuf, 0, CAMERA_BYTES, _blob(camera_data.astype(np.float32)))
        pending = self._upload(updates)
        animating = self._animate(updates)
        moving = self._upload_frame(updates)
        self._upload_bones(updates)
        self._upload_backdrop(updates)
        effects_on = self._prepare_effects(updates)

        size = self.renderTarget().pixelSize()
        cb.beginPass(self.renderTarget(), background, QtGui.QRhiDepthStencilClearValue(1, 0), updates)
        viewport = QtGui.QRhiViewport(0, 0, size.width(), size.height())
        self._draw_stage(cb, viewport)
        if self.show_grid and self.stage is None:
            cb.setGraphicsPipeline(self._grid_pipeline)
            cb.setViewport(viewport)
            cb.setShaderResources(self._lines_srb)
            cb.setVertexInput(0, [(self._grid_vbuf, 0)])
            cb.draw(self._grid_vertices)
        self._draw_backdrop(cb, viewport, 0)

        index_format = QtGui.QRhiCommandBuffer.IndexFormat.IndexUInt32
        blended, shaded = [], []
        cb.setGraphicsPipeline(self._opaque)
        cb.setViewport(viewport)
        for obj in self.objects:
            if not obj.visible or obj.vbuf is None:
                continue
            bound = False
            for part in obj.parts:
                if part.srb is None:
                    continue
                if obj.opacity < 0.5 and (part.fur or not part.fading):
                    continue  # it can't be drawn see-through: gone while it is mostly faded
                own = (part.ice or part.fur or part.fx) and part.cartoon_srb is not None  # a shader of its own: blended
                if part.alpha == "BLEND" or part.fades or part.fading or own:
                    blended.append((obj, part))  # in the piece's own order: the sort below keeps it
                if part.alpha == "BLEND" or part.fading or own:
                    continue
                if part.cartoon_srb is not None:
                    shaded.append((obj, part))
                    continue
                if not bound:
                    cb.setVertexInput(0, [(obj.vbuf, 0)], obj.ibuf, 0, index_format)
                    bound = True
                cb.setShaderResources(part.srb)
                cb.drawIndexed(part.count, 1, part.first)
        for name, fades in (("opaque", False), ("solid", True)):
            parts = [(obj, part) for obj, part in shaded if part.fades == fades]
            if parts:
                cb.setGraphicsPipeline(self._cartoon[name])
                cb.setViewport(viewport)
            for obj, part in parts:
                cb.setVertexInput(0, [(obj.vbuf, 0)], obj.ibuf, 0, index_format)
                cb.setShaderResources(part.cartoon_srb)
                cb.drawIndexed(part.count, 1, part.first)
        if blended:
            eye_pos = self.camera.pos().toVector3D()
            eye_point = np.array([eye_pos.x(), eye_pos.y(), eye_pos.z()])
            blended.sort(
                key=lambda item: -float(np.linalg.norm((item[0].bounds[0] + item[0].bounds[1]) / 2 - eye_point))
            )
            for obj, part in blended:
                plain = part.cartoon_srb is None
                faded = part.fades or (part.fading and part.alpha != "BLEND")
                name = part.fx or ("ice" if part.ice else "fur" if part.fur else "faded" if faded else "blended")
                shaded_by = None if plain else self._cartoon[name]
                cb.setGraphicsPipeline(shaded_by or self._blended)
                cb.setViewport(viewport)
                cb.setVertexInput(0, [(obj.vbuf, 0)], obj.ibuf, 0, index_format)
                cb.setShaderResources(part.srb if plain else part.cartoon_srb)
                cb.drawIndexed(part.count, cartoon.FUR_SHELLS if part.fur and not plain else 1, part.first)
        if effects_on:
            self._effect_layer.draw(cb, viewport)
        if self.show_bones and self._bone_vbuf is not None and self._bone_vertices:
            cb.setGraphicsPipeline(self._bone_pipeline)
            cb.setViewport(viewport)
            cb.setShaderResources(self._lines_srb)
            cb.setVertexInput(0, [(self._bone_vbuf, 0)])
            cb.draw(self._bone_vertices)
        if self._backdrop["veil"] > 0:
            self._draw_backdrop(cb, viewport, 1)
        cb.endPass()

        self.upload_progress.emit(len(self.objects) - pending, len(self.objects))
        animating = animating or (bool(self.effects) and self.playing)  # particles move even in a still pose
        if pending or self._keyboard_pressed_keys or (animating and not self.frame_interval):
            self.update()
        elif (animating or moving) and not self._frame_timer.isActive():
            self._frame_timer.start(self.frame_interval or SHADING_INTERVAL)  # lights alone need fewer frames

    def _prepare_effects(self, updates) -> bool:
        """This frame's particles, uploaded; True when there are any to draw. A broken effect stops only itself."""
        if not self.effects:
            self._effect_layer.draws = []
            return False
        back = self.camera.rot().inverted()[0]

        def along(x, y, z):
            v = back.map(QtGui.QVector4D(x, y, z, 0))
            return np.array([v.x(), v.y(), v.z()])

        away = self.camera.dist if self.camera.perspective else 1e5
        target = self.camera.pos().toVector3D()
        eye = np.array([target.x(), target.y(), target.z()]) + along(0, 0, away)
        now = self.animation_time()
        entries = []
        for effect in list(self.effects):
            try:
                entries.extend(effect_render.effect_vertices([effect], now, along(1, 0, 0), along(0, 1, 0), eye))
            except Exception:
                get_logger().exception("Could not play the effect %s", effect.name)
                self.effects.remove(effect)
        entries.sort(key=lambda entry: entry[1])  # see-through ones first, then the glowing ones
        try:
            return self._effect_layer.prepare(self, updates, entries, self._shader, _blob)
        except Exception:
            get_logger().exception("Could not draw effects")
            self.effects = []
            return False

    def animation_time(self) -> float:
        if self.playing:
            return self._time_offset + self._clock.elapsed() / 1000.0
        return self._time_offset

    def restart_animation(self):
        """Play from the start (the owl's landing from its first frame)."""
        self._time_offset = 0.0
        self._clock.restart()
        self.update()

    def set_playing(self, playing: bool):
        if playing == self.playing:
            return
        self._time_offset = self.animation_time()
        self.playing = playing
        self._clock.restart()
        self.update()

    def _animate(self, updates) -> bool:
        """Re-skin visible animated objects for the current time; True while anything is playing."""
        animated = [obj for obj in self.objects if obj.clip is not None and obj.vbuf is not None and obj.visible]
        if not animated:
            return False
        now = self.animation_time()
        posed = (now, self.show_bones)  # bones shown since: their lines are worked out again
        if not self.playing and getattr(self, "_posed_at", None) == posed:
            return False
        self._posed_at = posed
        alike = {}
        for obj in animated:
            key = None if self.show_bones else obj.pose_key
            try:
                data = alike[key] if key in alike else obj.pose(now, self.show_bones)
            except Exception:  # one broken clip stops only its own object, not the whole view
                get_logger().exception("Could not pose %s", obj.name)
                obj.clip = None
                continue
            if key is not None:
                alike[key] = data
            updates.updateDynamicBuffer(obj.vbuf, 0, data.nbytes, _blob(data))
        if self.show_bones:
            self._bones_dirty = True
        return self.playing

    def mousePressEvent(self, event):
        self._camera_mouse_pressed_event(event)
        self.update()

    def mouseReleaseEvent(self, event):
        self._camera_mouse_released_event(event)
        self.update()

    def mouseMoveEvent(self, event):
        if self.stage_camera is not None:
            self._stage_dragged(event)
        else:
            self._camera_mouse_moved_event(event)
        self.update()

    def _stage_dragged(self, event):
        """On a stage, a drag turns the character; with the right button it looks up or down, once close enough."""
        moved = event.position() - self._last_mouse_pos
        self._last_mouse_pos = event.position()
        left = self._mouse_pressed_buttons[QtCore.Qt.MouseButton.LeftButton]
        if left:
            turned = self.stage_camera.turned(moved.x(), max(1, self.height()))
            self.camera.yaw = (self.camera.yaw + turned) % 360.0
        if self.stage_camera.one_button if left else self._mouse_pressed_buttons[QtCore.Qt.MouseButton.RightButton]:
            self.stage_camera.look(moved.y() / max(1, self.height()))

    def wheelEvent(self, event):
        if self.stage_camera is not None:
            self.stage_camera.zoom(event.angleDelta().y() / 120.0)
        else:
            self._camera_wheel_event(event)
        self.update()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key.Key_F:
            self.focus()
        if self.stage_camera is None:  # the other keys move or turn the camera, which a flat room can't follow
            self._camera_key_pressed_event(event)
        self.update()

    def keyReleaseEvent(self, event):
        self._camera_key_released_event(event)
        self.update()
