"""The game's tailor screen for dyeing an outfit, built from the game's own layout files and shown over the 3D view."""

from __future__ import annotations

import io
import math
import random
import threading

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from core import language
from core.language import tr
from core.logger import get_logger
from core.npk import outfit_dye
from gui.widgets import creator_dye_share

MAIN_LAYOUT = "senior_tailor/senior_tailor_main"
BACK_LAYOUT = "com_button_return/com_button_return"
CONFIRM_LAYOUT = "com_button_normal/com_button_normal_comm_2"  # the config's btn:2:2: this button's look number 2
PC_SCREEN = (1920.0, 1080.0)  # measured on the PC game: units of the screen the layouts are fitted to
PC_SCALE = {  # senior_tailor_main.ui_config, pc_scale
    f"RootNode/panel/{name}": 1.25
    for name in ("left_top", "clue_select", "center", "left_panel/node_btn_1", "left_panel/node_btn_2", "right_bottom")
}
SPOOL_MODELS = (
    "levelsets_model\\saiji_juqing_daoju\\sqdw_saiji\\zhenxian01.gim",  # the lower shelf's groups
    "levelsets_model\\saiji_juqing_daoju\\sqdw_saiji\\zhenxian02.gim",  # the upper shelf's (carved red wood)
)
# How the game draws a spool (SeniorTailorClueItem): its own camera, and how each place turns it (radians)
SPOOL_UNITS = 155.0 * 1.2  # the picture's side, in the units of its node
SPOOL_FOV = 25.0
SPOOL_AWAY = 5.0
SPOOL_DROP = 0.7
SPOOL_TURNS = (
    (0.188, 0.251, -0.094), (-0.157, 0.314, 0.22), (0.283, -0.126, 0.157), (-0.22, 0.063, -0.283),
    (0.094, 0.188, 0.314), (-0.314, -0.22, 0.126), (0.126, -0.283, -0.157), (-0.063, 0.157, 0.251),
    (0.251, -0.094, -0.22), (-0.188, 0.22, 0.063),
)
SPOOL_PIXELS = 200
# Where the pictures come from: sheets (plist + dds) and loose files
SHEETS = tuple(f"ui\\senior_tailor\\resource\\senior_tailor_main{n}" for n in (1, 2, 3, 4, 9, 10, 11)) + (
    "ui\\senior_tailor\\resource\\plist1",
    "ui\\senior_tailor\\resource\\node_senior_tailor_light_vx1",
    *creator_dye_share.SHEETS,
    "ui\\com_button_return\\resource\\plist1",  # the back arrow
    "ui\\com_button_normal\\resource\\plist1",  # Confirm Design
    "ui\\activity_children\\resource\\plist1",  # pic_ktjs_gou
    "ui\\activity_christmas_gift\\resource\\activity_christmas_gift_select1",  # pic_xuanzhong
    "ui\\direct_senior_panel\\resource\\node_template1",  # pic_gou
    "ui\\direct_senior_panel\\resource\\direct_senior_pop_up1",  # img_gouxuan_hui
    "ui\\blacklake_buff_info\\resource\\plist1",  # pic_jiantou
    "ui\\activity_halloween_make\\resource\\activity_halloween_make_main1",  # pic_dangao_diguang
    "ui\\activity_halloween_make\\resource\\plist1",  # icon_dangao_houtui
    "ui\\activity_fbi_save\\resource\\plist1",  # the list's top line
)
# the layouts that move on their own, read again each frame, and the nodes of the main layout that hold them
CLUE_LAYOUT = "senior_tailor/node_senior_tailor_clue"
COLOR_LAYOUT = "senior_tailor/node_color"
LIGHT_LAYOUT = "senior_tailor/vx_dingdaer_4"
HOSTS = {
    CLUE_LAYOUT: "RootNode/panel/center/node_clue",
    COLOR_LAYOUT: "RootNode/panel/center/node_color",
    LIGHT_LAYOUT: "RootNode/panel/center_top/node_light",
}
COLOR_INNER = ("senior_tailor/node_senior_tailor_clue_1", "senior_tailor/node_senior_tailor_color_change")
FPS = 60.0  # cocos studio's timeline frames a second
BACK_HOST = "RootNode/panel/left_top/node_back"
CONFIRM_HOST = "RootNode/panel/right_bottom/pnl_price/btn_buy"
GROUP_ICONS = {  # SeniorTailorDyeData.GROUP_ICON_MAP
    1: "icon_fuzhuang_jingbu_lingkou", 2: "icon_fuzhuang", 3: "icon_fuzhuang_kuzi", 4: "icon_fuzhuang_xiezi",
    5: "icon_fuzhuang_xiuzi", 6: "icon_fuzhuang_yaobu", 7: "icon_fuzhuang_shoubu", 8: "icon_fuzhuang_doupeng",
    9: "icon_fuzhuang_piaodai", 10: "icon_fuzhuang_peijian", 11: "icon_fuzhuang_zhuangshi", 12: "icon_fuzhuang_qita",
    13: "icon_fuzhuang_wazi",
}
LOOSE = {name: "image\\senior_tailor_dye\\dye_group_icon\\" + name for name in GROUP_ICONS.values()}
REST = 0.15  # seconds between the pieces of work while loading ahead: about as long as drawing one spool
SCROLL_WAIT, SCROLL_SPEED = 1.5, 50.0  # a long title: seconds still at each end, units a second (text_loop_playback)
# The game's code puts the ring round the spools back to a plain blend each time they come in (SeniorTailorDyePanel);
# the layout has it adding light.
PLAIN_BLEND = ("node_vx/pic_mofacaifeng_ranse_guangquan01_2",)
TEXT = QtGui.QColor("#efe3c6")


def _load_sprites(index, names: set[str]) -> dict:
    from gui.widgets.face_makeup_workers import read_loose_sprites, read_sheet_sprites

    return read_loose_sprites(index, LOOSE, read_sheet_sprites(index, names.__contains__, sheets=SHEETS))


def _shader_textures(index, placed, sprites) -> dict:
    """
    The textures the shown sprites' materials read (ui_shaders), and the material changes the game makes in code
    (PLAIN_BLEND). Keyed by texture path; each sprite's own picture also by its name, for a shader's fallback.
    """
    from gui.widgets.ui_material import GL_ONE_MINUS_SRC_ALPHA, GL_SRC_ALPHA
    from gui.widgets.ui_shaders import SHADERS, Texture, load_textures

    shown = [p for p in placed if p.material is not None and p.material.shader in SHADERS
             and any(p.path.startswith(HOSTS[name] + "/") for name in HOSTS)]
    for p in shown:
        if any(p.path.endswith(end) for end in PLAIN_BLEND):
            p.material.blend = (GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)  # shared with the layout's other readings
    textures = load_textures(index, [p.material for p in shown])
    for p in shown:
        if p.picture and p.picture in sprites:
            textures[p.picture] = Texture(np.asarray(sprites[p.picture].convert("RGBA"), np.float32) / 255.0)
    return textures


def _rotation(x, y, z) -> np.ndarray:
    """Turned about z, then x, then y (radians), for points as rows (assumed order; the angles are small)."""

    def about(first, second, angle):
        out = np.eye(3)
        out[first, first] = out[second, second] = math.cos(angle)
        out[first, second], out[second, first] = math.sin(angle), -math.sin(angle)
        return out

    return about(0, 1, z) @ about(1, 2, x) @ about(2, 0, y)


def render_spool(index, model_path: str, turn, size=SPOOL_PIXELS):
    """
    A thread spool as the game's own little camera sees it (SPOOL_FOV, SPOOL_AWAY), twice the size then halved: (rgb,
    alpha, thread mask) as float arrays. The thread's material is unlit (manual_lightmap); the wood is drawn so too.
    """
    from core.npk.stage_export import StageLoader

    model = StageLoader(index, max_texture_size=1024).model(model_path)
    if model is None:
        return None
    mesh, parts = model
    textures = [np.asarray(p["image"].convert("RGBA"), np.float32) / 255.0 for p in parts]
    faces = np.asarray(mesh.face)
    first = int(mesh.mesh[0][1]) if mesh.mesh else len(faces)  # faces of the wooden spool; the rest is thread
    n = size * 2
    points = np.asarray(mesh.position, float) @ _rotation(*turn)
    points = points * [-1.0, 1.0, -1.0] + [0.0, -SPOOL_DROP, SPOOL_AWAY]  # seen from the needle's side
    uv = np.asarray(mesh.uv, float)
    near = 1.0 / points[:, 2]
    scale = n / 2 / math.tan(math.radians(SPOOL_FOV) / 2)
    sx, sy = n / 2 + points[:, 0] * near * scale, n / 2 - points[:, 1] * near * scale
    rgb = np.zeros((n, n, 3), np.float32)
    alpha = np.zeros((n, n), np.float32)
    thread = np.zeros((n, n), bool)
    nearest = np.zeros((n, n), np.float32)
    for number, corners in enumerate(faces):
        xs, ys = sx[corners], sy[corners]
        x0, x1 = max(int(xs.min()), 0), min(int(xs.max()) + 1, n)
        y0, y1 = max(int(ys.min()), 0), min(int(ys.max()) + 1, n)
        if x0 >= x1 or y0 >= y1:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        area = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
        if abs(area) < 1e-9:
            continue
        w0 = ((ys[1] - ys[2]) * (gx - xs[2]) + (xs[2] - xs[1]) * (gy - ys[2])) / area
        w1 = ((ys[2] - ys[0]) * (gx - xs[2]) + (xs[0] - xs[2]) * (gy - ys[2])) / area
        w2 = 1.0 - w0 - w1
        z = w0 * near[corners[0]] + w1 * near[corners[1]] + w2 * near[corners[2]]
        held = nearest[y0:y1, x0:x1]
        inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0) & (z > held)
        if not inside.any():
            continue
        weights = np.stack([w0[inside], w1[inside], w2[inside]], 1) * near[corners] / z[inside][:, None]
        u, v = (weights @ uv[corners] % 1.0).T
        texture = textures[1 if number >= first and len(textures) > 1 else 0]
        held[inside] = z[inside]
        rgb[y0:y1, x0:x1][inside] = texture[(v * texture.shape[0]).astype(int) % texture.shape[0],
                                            (u * texture.shape[1]).astype(int) % texture.shape[1], :3]
        alpha[y0:y1, x0:x1][inside] = 1.0
        thread[y0:y1, x0:x1][inside] = number >= first

    def half(values):
        return values.reshape(size, 2, size, 2, *values.shape[2:]).mean(axis=(1, 3))

    weight = half(alpha)
    colour = half(rgb * alpha[..., None]) / np.maximum(weight[..., None], 1e-6)
    return colour, weight, half(thread.astype(np.float32))


def tint_spool(rendered, colour: str) -> QtGui.QImage:
    """The spool with its thread in a colour: colour x grey of the shaded texture (the thread material's tint)."""
    rgb, alpha, thread = rendered
    grey = rgb @ np.array([0.2125, 0.7145, 0.0721], np.float32)
    tint = outfit_dye._hex(colour).astype(np.float32)  # pylint: disable=protected-access
    out = rgb * (1.0 - thread[..., None]) + (grey[..., None] * tint) * thread[..., None]
    pixels = (np.dstack([np.clip(out, 0, 1) * alpha[..., None], alpha]) * 255.0 + 0.5).astype(np.uint8)
    height, width = alpha.shape
    image = QtGui.QImage(pixels.tobytes(), width, height, width * 4, QtGui.QImage.Format.Format_RGBA8888_Premultiplied)
    return image.copy()


def glowing(picture: QtGui.QPixmap, colour: QtGui.QColor) -> QtGui.QPixmap:
    """
    An additive particle's picture for a see-through layer: its light, with as much cover as its brightest channel.
    """
    image = picture.toImage().convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    pixels = pixels[:, :image.width() * 4].reshape(image.height(), image.width(), 4).astype(np.float32) / 255.0
    light = pixels[..., :3] * pixels[..., 3:4] * np.array(colour.getRgbF()[:3], np.float32)
    out = np.empty(pixels.shape, np.uint8)
    out[..., :3] = np.clip(light * 255.0 + 0.5, 0, 255)
    out[..., 3] = np.clip(light.max(-1) * 255.0 + 0.5, 0, 255)  # premultiplied: the light is its own cover
    result = QtGui.QImage(out.tobytes(), image.width(), image.height(), image.width() * 4,
                          QtGui.QImage.Format.Format_RGBA8888_Premultiplied)
    return QtGui.QPixmap.fromImage(result.copy())


class ParticleEmitter:
    """
    A cocos2d particle system (gravity mode, as the tailor's .plist files have it): particles in the node's own units,
    y up, moving with it. Additive (blend one or source alpha, one), as all of these are: drawn as glowing() light.
    """

    def __init__(self, config: dict, texture: QtGui.QPixmap | None):
        self.c = config
        self.texture = texture
        self.particles: list[list] = []  # [x, y, vx, vy, life left, life, r, g, b, a, dr, dg, db, da, size, dsize, rot, drot]
        self.spare = 0.0
        life = float(config.get("particleLifespan", 1.0)) or 1.0
        self.rate = float(config.get("maxParticles", 0)) / life
        self.most = int(config.get("maxParticles", 0))
        self._tints: dict = {}

    def _pick(self, base, spread):
        return float(self.c.get(base, 0.0)) + float(self.c.get(spread, 0.0)) * random.uniform(-1.0, 1.0)

    def _spawn(self):
        c = self.c
        life = max(0.05, self._pick("particleLifespan", "particleLifespanVariance"))
        x = self._pick("sourcePositionx", "sourcePositionVariancex") - float(c.get("sourcePositionx", 0.0))
        y = self._pick("sourcePositiony", "sourcePositionVariancey") - float(c.get("sourcePositiony", 0.0))
        angle = math.radians(self._pick("angle", "angleVariance"))
        speed = self._pick("speed", "speedVariance")
        start = [min(max(self._pick(f"startColor{n}", f"startColorVariance{n}"), 0.0), 1.0)
                 for n in ("Red", "Green", "Blue", "Alpha")]
        end = [min(max(self._pick(f"finishColor{n}", f"finishColorVariance{n}"), 0.0), 1.0)
               for n in ("Red", "Green", "Blue", "Alpha")]
        size = max(0.0, self._pick("startParticleSize", "startParticleSizeVariance"))
        end_size = size if float(c.get("finishParticleSize", 0.0)) == -1 else max(
            0.0, self._pick("finishParticleSize", "finishParticleSizeVariance"))
        rot = self._pick("rotationStart", "rotationStartVariance")
        rot_end = self._pick("rotationEnd", "rotationEndVariance")
        self.particles.append([x, y, math.cos(angle) * speed, math.sin(angle) * speed, life, life, *start,
                               *[(e - s) / life for s, e in zip(start, end)], size, (end_size - size) / life,
                               rot, (rot_end - rot) / life])

    def step(self, dt: float, emitting: bool):
        gx, gy = float(self.c.get("gravityx", 0.0)), float(self.c.get("gravityy", 0.0))
        alive = []
        for p in self.particles:
            p[4] -= dt
            if p[4] <= 0:
                continue
            p[2] += gx * dt
            p[3] += gy * dt
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            for i in range(4):
                p[6 + i] = min(max(p[6 + i] + p[10 + i] * dt, 0.0), 1.0)
            p[14] = max(0.0, p[14] + p[15] * dt)
            p[16] += p[17] * dt
            alive.append(p)
        self.particles = alive
        if emitting and self.rate > 0:
            self.spare += dt * self.rate
            while self.spare >= 1.0 and len(self.particles) < self.most:
                self._spawn()
                self.spare -= 1.0
            self.spare = min(self.spare, 1.0)
        else:
            self.spare = 0.0

    def draw(self, painter: QtGui.QPainter, transform: QtGui.QTransform, opacity: float):
        """transform: the node's units (y up) to the widget."""
        if self.texture is None or self.texture.isNull() or not self.particles:
            return
        painter.save()
        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Plus)
        w, h = self.texture.width(), self.texture.height()
        for p in self.particles:
            size = p[14]
            if size <= 0.5 or p[9] <= 0.01:
                continue
            key = tuple(int(v * 15 + 0.5) for v in p[6:9])
            if key not in self._tints:
                self._tints[key] = glowing(self.texture, QtGui.QColor.fromRgbF(*(k / 15 for k in key)))
            place = QtGui.QTransform()
            place.translate(p[0], p[1])
            place.rotate(-p[16])  # cocos turns clockwise; y is up here
            place.scale(size / w, -size / w)
            place.translate(-w / 2, -h / 2)
            painter.setTransform(place * transform)
            painter.setOpacity(opacity * p[9])
            painter.drawPixmap(0, 0, self._tints[key])
        painter.restore()


def _load_particles(index, sources: set[str]) -> dict:
    """{plist path: (settings, PIL image or None)}; the picture is looked for beside the .plist, then by name."""
    import plistlib

    from PIL import Image

    def read(path):
        found = index.read(path)
        return found[0] if isinstance(found, tuple) else found

    found = {}
    names = None
    for source in sources:
        try:
            config = plistlib.loads(read(source))
        except Exception:
            continue
        stem = str(config.get("textureFileName") or "").rsplit(".", 1)[0]
        image = None
        folder = source.rsplit("\\", 1)[0]
        tries = [f"{folder}\\{stem}{ext}" for ext in (".png", ".dds")]
        if names is None:
            names = {}
            for path in index.manifest():
                low = path.lower()
                if low.startswith("ui\\") and low.endswith((".png", ".dds")):
                    names.setdefault(path.rsplit("\\", 1)[-1].rsplit(".", 1)[0].lower(), path)
        if stem.lower() in names:
            tries.append(names[stem.lower()])
        for path in tries:
            data = read(path)
            if data:
                try:
                    image = Image.open(io.BytesIO(data)).convert("RGBA")
                    break
                except Exception:
                    continue
        found[source] = (config, image)
    return found


class _Loader(QtCore.QObject):
    done = QtCore.Signal(object)
    room = QtCore.Signal(object)


def greyed(pixmap: QtGui.QPixmap) -> QtGui.QPixmap:
    """A picture without its colour, as the game greys what can't be used (cocos' grey: the eye's weights)."""
    image = pixmap.toImage().convertToFormat(QtGui.QImage.Format.Format_RGBA8888_Premultiplied)
    pixels = np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4).copy()
    pixels[..., :3] = (pixels[..., :3] @ np.array([0.299, 0.587, 0.114])).round()[..., None]
    data = pixels.tobytes()
    return QtGui.QPixmap.fromImage(QtGui.QImage(data, image.width(), image.height(), image.bytesPerLine(), image.format()))


def _lines(metrics, text: str, width: float) -> list[str]:
    lines = [""]
    for word in text.split(" "):
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and metrics.horizontalAdvance(longer) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


class TailorScreen(QtWidgets.QWidget):
    """
    The tailor screen over the stage. changed(dict): the dye ({slot: colour}, {} for the outfit's own); left(): it is
    closed; save_requested(): Save Texture; told(str): a notice to show; backdrop(QImage): the room behind the character, for the 3D view.
    """

    changed = QtCore.Signal(object)
    left = QtCore.Signal()
    save_requested = QtCore.Signal()
    told = QtCore.Signal(str)
    backdrop = QtCore.Signal(object)
    loaded = QtCore.Signal()  # the screen is ready, and camera is known

    def __init__(self, fonts: dict | None = None, parent=None):
        super().__init__(parent)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.fonts = fonts or {}
        self.sharing = creator_dye_share.DyeShare(self)
        self.placed: list = []
        self.back: list = []  # the back arrow's nodes and Confirm Design's, each in its own layout
        self.confirm: list = []
        self.camera: dict | None = None  # where the game's camera is (tailor_room.view_of_player, and its fov)
        self.room = None  # the shop's picture (QImage), once drawn
        self.by_path: dict = {}
        self.sprites: dict[str, QtGui.QPixmap] = {}
        self.spools: list = []  # rendered views
        self._tinted: dict = {}
        self.ready = False
        self._loading = False
        self._wanted = threading.Event()  # someone waits for the screen: the loading no longer takes its time
        self.colormap = None
        self.title = ""
        self.colours: dict = {}
        self.selected: list[int] = []
        self.multi = False
        self.group = 0
        self.collapsed: set = set()
        self.scroll = 0.0
        self.undo_stack: list = []
        self.redo_stack: list = []
        self.designs: list = [None, None, None]
        self.design = 0
        self.showing_original = False
        self.hover = None
        self._drag_wheel = False
        self._hits: list = []
        self._loader = _Loader()
        self._loader.done.connect(self._loaded)
        self._loader.room.connect(self._room_drawn)
        # the clips playing: {layout: (clip, started at (ms), clip after it or None)}
        self._cache: dict = {}
        self._shaded: dict = {}  # node path -> ui_shaders.ShadedSprite (or None: its shader is not ported)
        self._glows: dict = {}
        self._shader_textures: dict = {}
        self._clips: dict = {}
        self._playing: dict = {}
        self._main_still = None  # the main layout once its "in" has played (it doesn't move after)
        self._particle_kinds: dict = {}
        self._emitters: dict = {}
        self._clock = QtCore.QElapsedTimer()
        self._clock.start()
        self._last_tick = 0
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def load(self, index, ahead: bool = False):
        """
        Reads the layouts and pictures and draws the spools in the background, once. With ahead=True it works in small
        steps, so the 3D view stays smooth until the screen is opened.
        """
        if not ahead:
            self._wanted.set()
        if self.ready or self._loading:
            return
        self._loading = True
        loader, wanted = self._loader, self._wanted

        def run():
            from gui.widgets.ui_layout import read_layout

            try:
                cache: dict = {}
                placed = read_layout(index, MAIN_LAYOUT, cache=cache)  # everything, at rest: for the pictures
                for name in (CLUE_LAYOUT, COLOR_LAYOUT, LIGHT_LAYOUT):
                    read_layout(index, name, cache=cache)
                back = read_layout(index, BACK_LAYOUT, cache=cache)
                confirm = read_layout(index, CONFIRM_LAYOUT, cache=cache)
                shared = [p for name in creator_dye_share.LAYOUTS for p in read_layout(index, name, cache=cache)]
                names = {p.picture for p in placed + back + confirm + shared if p.picture} | set(LOOSE)
                particles = _load_particles(index, {
                    p.source for p in placed if p.kind == "Particle" and p.source
                    and any(p.path.startswith(HOSTS[name] + "/") for name in (CLUE_LAYOUT, LIGHT_LAYOUT))})
                wanted.wait(REST)
                names |= {
                    "icon_mofacaifeng_ranse_xianquan_putong_mask", "icon_mofacaifeng_ranse_xianquan_putong_mask2",
                    "icon_mofacaifeng_ranse_xianquan_gaoji_mask01", "icon_mofacaifeng_ranse_xianquan_gaoji_mask02",
                    "icon_mofacaifeng_ranse_xianquan_gaoji_gray",
                }
                sprites = _load_sprites(index, names)
                shaded = _shader_textures(index, placed, sprites)
                wanted.wait(REST)
                spools = []
                for model in SPOOL_MODELS:
                    for turn in SPOOL_TURNS:
                        try:
                            spools.append(render_spool(index, model, turn))
                        except Exception:
                            get_logger().debug("Tailor: could not draw the spool", exc_info=True)
                            spools.append(None)
                        wanted.wait(REST)
                from gui.widgets.tailor_room import read_camera, view_of_player

                matrix, fov = read_camera(index)
                self.camera = {**view_of_player(matrix), "fov": fov}
                result = (cache, back, confirm, sprites, spools, particles, shaded)
            except Exception:
                get_logger().warning("Tailor: could not read the screen", exc_info=True)
                result = None
            try:
                loader.done.emit(result)
            except RuntimeError:
                return
            try:
                from gui.widgets.tailor_room import room_picture

                loader.room.emit(room_picture(index))
            except RuntimeError:
                pass
            except Exception:
                get_logger().warning("Tailor: could not draw the shop", exc_info=True)

        threading.Thread(target=run, daemon=True).start()

    def _room_drawn(self, room):
        self.room = room
        self._send_backdrop()

    def _loaded(self, result):
        from gui.widgets.scene_render import pil_to_qimage

        self._loading = False
        if result is None:
            return
        cache, self.back, self.confirm, sprites, self.spools, particles, self._shader_textures = result
        from gui.widgets.ui_layout import clips

        self._cache = cache
        self._clips = {name: clips(layout) for name, layout in cache.items() if layout}
        self._shaded, self._glows = {}, {}
        self.sprites = {name: QtGui.QPixmap.fromImage(pil_to_qimage(image)) for name, image in sprites.items()}
        self._particle_kinds = {
            source: (config, QtGui.QPixmap.fromImage(pil_to_qimage(image)) if image is not None else None)
            for source, (config, image) in particles.items()
        }
        self.ready = True
        self.loaded.emit()
        if self.isVisible():  # loaded ahead: it comes in when it is shown
            self.play_in()
            self.update()

    def _place_main(self, frame):
        """The main layout's own nodes at a frame (None: at rest), without what its hosts embed."""
        from gui.widgets.ui_layout import read_layout

        frames = None if frame is None else {MAIN_LAYOUT: frame}
        return read_layout(None, MAIN_LAYOUT, frames=frames, cache=self._cache, expand=False,
                           screen=self._units(), scales=PC_SCALE)

    def _play(self, name: str, clip: str, then: str | None = "loop"):
        if clip in self._clips.get(name, {}):
            self._playing[name] = (clip, self._clock.elapsed(), then)

    def play_in(self):
        self._main_still = None
        self._play(MAIN_LAYOUT, "in", None)
        self._play(LIGHT_LAYOUT, "in")
        self._play(COLOR_LAYOUT if self._premium() else CLUE_LAYOUT, "in")
        self._emitters = {}
        self._tick()

    def _switch(self, was_premium: bool):
        """Another part or group: the spools fly round again (or come in, from the other kind of group)."""
        if not self.ready:
            return
        now = self._premium()
        name = COLOR_LAYOUT if now else CLUE_LAYOUT
        self._play(name, "switch" if now == was_premium else "in")
        self._tick()

    def _frame(self, name: str):
        """The frame a layout shows now, moving on to the clip after when one ends (loops wrap)."""
        playing = self._playing.get(name)
        if playing is None:
            return None
        clip, started, then = playing
        first, last = self._clips[name][clip]
        frame = first + (self._clock.elapsed() - started) * FPS / 1000.0
        if frame <= last:
            return frame
        if clip == "loop":
            return first + (frame - first) % max(1, last - first)
        if then and then in self._clips[name]:
            self._playing[name] = (then, started + (last - first) * 1000.0 / FPS, None if then == "loop" else "loop")
            return self._frame(name)
        return float(last)

    def _tick(self):
        from gui.widgets.ui_layout import embed, read_layout

        if not self.ready:
            return
        now = self._clock.elapsed()
        dt = min(0.1, max(0.0, (now - self._last_tick) / 1000.0))
        self._last_tick = now
        if self._main_still is not None:
            main = self._main_still
        else:
            frame = self._frame(MAIN_LAYOUT)
            main = self._place_main(frame)
            clip = self._playing.get(MAIN_LAYOUT)
            if clip is None or frame is None or frame >= self._clips[MAIN_LAYOUT][clip[0]][1]:
                self._main_still = main
        hosts = {p.path: p for p in main}
        placed = list(main)
        shown = (LIGHT_LAYOUT, COLOR_LAYOUT if self._premium() else CLUE_LAYOUT)
        for name in shown:
            host = hosts.get(HOSTS[name])
            if host is None:
                continue
            frame = self._frame(name)
            frames = {name: frame if frame is not None else self._clips.get(name, {}).get("in", (0, 0))[1]}
            if name == COLOR_LAYOUT:
                for inner in COLOR_INNER:
                    frames[inner] = frames[name]
            placed += embed(host, read_layout(None, name, frames=frames, cache=self._cache))
        self.placed = placed
        self.by_path = {p.path: p for p in placed}
        # the sparkles: one emitter per particle node, emitting while the node is shown
        alive = {}
        for node in placed:
            if node.kind != "Particle" or node.source not in self._particle_kinds:
                continue
            emitter = self._emitters.get(node.path)
            if emitter is None:
                emitter = ParticleEmitter(*self._particle_kinds[node.source])
            emitter.step(dt, node.visible and node.alpha > 0.01)
            alive[node.path] = emitter
        self._emitters = alive
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if self.ready:
            self.play_in()
        self._timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()
        self.sharing.close()

    def set_outfit(self, colormap, colours: dict | None, title: str = ""):
        """Show an outfit's parts and colours (no changed signal); a new outfit starts with its first part picked."""
        fresh = colormap is not self.colormap
        self.colormap, self.title = colormap, title
        self.colours = {int(k): dict(v) for k, v in (colours or {}).items()}
        if fresh:
            self.selected = [colormap.slots[0].number] if colormap is not None and colormap.slots else []
            self.multi, self.scroll, self.collapsed = False, 0.0, set()
            self.undo_stack, self.redo_stack = [], []
            self.designs, self.design = [dict(self.colours), None, None], 0
            self.group = self._group_of_selection()
            self.showing_original = False
            self.sharing.close()
            if self.ready and self.isVisible():
                self.play_in()
        self.update()

    def _group_of_selection(self) -> int:
        for number in self.selected:
            pick = (self.colours.get(number) or {}).get("pick")
            if pick:
                return int(pick[0])
        return self.group if self.colormap is not None and self.group < len(self.colormap.palette) else 0

    def _premium(self, group: int | None = None) -> bool:
        group = self.group if group is None else group
        return self.colormap is not None and group in self.colormap.gear_steps

    def _shelves(self) -> list[tuple[str, int, bool]]:
        """
        [(node, group, whether on the upper shelf)]: the spool stand's places, in the order of the game's panel
        (_init_clue_btns): the lower shelf, then the upper one's sides; the premium group in the middle.
        """
        premium = next(iter(sorted(self.colormap.gear_steps)), None)
        normal = [g for g in range(len(self.colormap.palette)) if g != premium]
        places = [("node_normal/btn_normal_1", False), ("node_normal/btn_normal_2", False),
                  ("node_normal/btn_normal_3", False), ("node_advanced/btn_senior_1", True),
                  ("node_advanced/btn_senior_2", True)]
        found = [(place, group, upper) for group, (place, upper) in zip(normal, places)]
        return found + ([("node_advanced/btn_senior_3", premium, True)] if premium is not None else [])

    def _advanced(self, group: int) -> bool:
        return self.colormap is not None and any(upper for _place, g, upper in self._shelves() if g == group)

    def _commit(self, colours: dict):
        if colours == self.colours:
            return
        self.undo_stack.append(dict(self.colours))
        del self.undo_stack[:-50]
        self.redo_stack.clear()
        self.colours = colours
        self.designs[self.design] = dict(colours)
        self.showing_original = False
        self.changed.emit(dict(colours))
        self.update()

    def wear(self, colours: dict):
        """A whole dye at once (a shared design), in place of the design slot's."""
        if self.showing_original:
            self.toggle_original()
        self._commit(colours)

    def _apply(self, group: int, index: int, gears=(0, 0, 0)):
        if self.colormap is None or not self.selected:
            return
        base = self.colormap.palette[group][index]
        steps = self.colormap.gear_steps.get(group)
        colour = outfit_dye.with_gears(base, gears, steps) if steps else dict(base)
        colour["pick"] = [group, index, int(gears[0]), int(gears[1]), int(gears[2])]
        colours = dict(self.colours)
        for number in self.selected:
            colours[number] = dict(colour)
        self._commit(colours)

    def _current_pick(self):
        for number in self.selected:
            pick = (self.colours.get(number) or {}).get("pick")
            if pick:
                return pick
        return None

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(dict(self.colours))
            self.colours = self.undo_stack.pop()
            self.designs[self.design] = dict(self.colours)
            self.changed.emit(dict(self.colours))
            self.update()

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(dict(self.colours))
            self.colours = self.redo_stack.pop()
            self.designs[self.design] = dict(self.colours)
            self.changed.emit(dict(self.colours))
            self.update()

    def random_scheme(self):
        """
        A new colour set each time, from the outfit's palette: one colour group for most parts, another for accents.
        Approximate: the game's own rule is not known.
        """
        if self.colormap is None:
            return
        groups = [g for g, colours in enumerate(self.colormap.palette) if colours]
        if not groups or not self.colormap.slots:
            return
        main = random.choice(groups)
        accent = random.choice([g for g in groups if g != main] or groups)
        colours = {}
        for slot in self.colormap.slots:
            group = main if random.random() < 0.7 else accent
            index = random.randrange(len(self.colormap.palette[group]))
            colours[slot.number] = dict(self.colormap.palette[group][index], pick=[group, index, 0, 0, 0])
        if colours == self.colours:
            return self.random_scheme()
        self._commit(colours)

    def toggle_original(self):
        self.showing_original = not self.showing_original
        self.changed.emit({} if self.showing_original else dict(self.colours))
        self.update()

    def pick_design(self, number: int):
        if number == self.design:
            return
        self.designs[self.design] = dict(self.colours)
        self.design = number
        colours = dict(self.designs[number] or {})
        self.undo_stack, self.redo_stack = [], []
        self.colours = colours
        self.showing_original = False
        self.changed.emit(dict(colours))
        self.update()

    def _k(self) -> float:
        """Pixels a unit: the PC game's screen fits whole into the window."""
        return min(self.width() / PC_SCREEN[0], self.height() / PC_SCREEN[1]) or 1.0

    def _units(self) -> tuple[float, float]:
        """The window's size in units: the panels stretch to it."""
        k = self._k()
        return self.width() / k, self.height() / k

    def _screen(self, _path: str = "") -> QtGui.QTransform:
        k = self._k()
        return QtGui.QTransform(k, 0, 0, -k, 0, self.height())

    @staticmethod
    def _matrix(placed) -> QtGui.QTransform:
        m = placed.matrix
        return QtGui.QTransform(m[0, 0], m[1, 0], m[0, 1], m[1, 1], m[0, 2], m[1, 2])

    def _box(self, placed, screen=None) -> QtGui.QPolygonF:
        w, h = placed.size
        transform = self._matrix(placed) * (screen or self._screen(placed.path))
        return transform.map(QtGui.QPolygonF(QtCore.QRectF(0, 0, w, h)))

    def _draw(self, painter, placed, pixmap=None, opacity=1.0, screen=None, size=None, grey=False):
        material = getattr(placed, "material", None) if pixmap is None else None
        if material is not None and material.shader:
            shaded = self._shaded_sprite(placed)
            if shaded is not None:
                self._draw_shaded(painter, placed, shaded, opacity, screen)
                return
        pixmap = pixmap if pixmap is not None else self.sprites.get(placed.picture or "")
        if material is not None and material.additive and pixmap is not None and not pixmap.isNull():
            key = (placed.picture, placed.colour)
            if key not in self._glows:  # light (blend ..., one): drawn as glowing() light
                self._glows[key] = glowing(pixmap, QtGui.QColor(*placed.colour))
            pixmap = self._glows[key]
        if pixmap is None or pixmap.isNull():
            return
        if grey:
            key = ("grey", placed.picture, placed.colour)
            if key not in self._glows:
                self._glows[key] = greyed(pixmap)
            pixmap = self._glows[key]
        w, h = size or placed.size
        if placed.caps and w > 0 and h > 0 and (w, h) != (pixmap.width(), pixmap.height()):
            pixmap = self._sliced(pixmap, placed, w, h)
        if placed.kind == "Sprite" or w <= 0 or h <= 0:
            w, h = pixmap.width(), pixmap.height()
        fx, fy = placed.flip
        picture = QtGui.QTransform(
            (-1 if fx else 1) * w / pixmap.width(), 0, 0, (1 if fy else -1) * h / pixmap.height(),
            w if fx else 0, 0 if fy else h,
        )
        painter.save()
        painter.setTransform(picture * self._matrix(placed) * (screen or self._screen(placed.path)))
        painter.setOpacity(opacity * placed.alpha)
        painter.drawPixmap(0, 0, pixmap)
        painter.restore()

    def _sliced(self, pixmap, placed, w, h) -> QtGui.QPixmap:
        """A nine-slice picture grown to its node's size: its corners stay as they are."""
        key = (placed.picture, w, h)
        if key not in self._glows:
            x, y, cw, ch = placed.caps
            xs, ys = (0, x, x + cw, pixmap.width()), (0, y, y + ch, pixmap.height())
            to_x = (0, x, w - (pixmap.width() - x - cw), w)
            to_y = (0, y, h - (pixmap.height() - y - ch), h)
            grown = QtGui.QPixmap(int(w), int(h))
            grown.fill(QtCore.Qt.GlobalColor.transparent)
            painter = QtGui.QPainter(grown)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            for i in range(3):
                for j in range(3):
                    painter.drawPixmap(
                        QtCore.QRectF(to_x[i], to_y[j], to_x[i + 1] - to_x[i], to_y[j + 1] - to_y[j]), pixmap,
                        QtCore.QRectF(xs[i], ys[j], xs[i + 1] - xs[i], ys[j + 1] - ys[j]))
            painter.end()
            self._glows[key] = grown
        return self._glows[key]

    def _shaded_sprite(self, placed):
        """The ported shader (ui_shaders) for a sprite with a material, made once per node; None: not ported."""
        from gui.widgets.ui_shaders import ShadedSprite

        if placed.path not in self._shaded:
            shaded = ShadedSprite(placed.material, self._shader_textures, placed.size,
                                  self._shader_textures.get(placed.picture or ""))
            self._shaded[placed.path] = shaded if shaded.usable else None
        return self._shaded[placed.path]

    def _draw_shaded(self, painter, placed, shaded, opacity=1.0, screen=None):
        w, h = placed.size
        image = shaded.image(self._clock.elapsed() / 1000.0, placed.colour, placed.alpha * opacity)
        painter.save()
        # the picture's top row at the sprite's top (y is up in the layout)
        painter.setTransform(QtGui.QTransform(w / image.width(), 0, 0, -h / image.height(), 0, h)
                             * self._matrix(placed) * (screen or self._screen(placed.path)))
        painter.drawImage(QtCore.QRectF(0, 0, image.width(), image.height()), image)
        painter.restore()

    def _draw_tree(self, painter, prefix: str, skip=()):
        for placed in self.placed:
            if not placed.path.startswith(prefix) or not placed.visible or not placed.picture:
                continue
            if any(part in placed.path for part in skip):
                continue
            if placed.kind in ("Particle",):
                continue
            self._draw(painter, placed)

    def _hit(self, placed, key, screen=None):
        if placed is not None:
            self._hits.append((self._box(placed, screen), key))

    def _send_backdrop(self):
        if self.width() <= 0 or self.height() <= 0:
            return
        # RGBA byte order: the 3D view uploads the picture as it is (ARGB32 would swap red and blue)
        image = QtGui.QImage(self.size(), QtGui.QImage.Format.Format_RGBA8888_Premultiplied)
        image.fill(QtGui.QColor(30, 18, 24))
        if self.room is not None:
            painter = QtGui.QPainter(image)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            # the camera's view is as high as the window; a wider window than the picture shows it grown
            grow = max(self.height() / self.room.height(), self.width() / self.room.width())
            w, h = self.room.width() * grow, self.room.height() * grow
            painter.drawImage(QtCore.QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), self.room)
            painter.end()
        self.backdrop.emit(image)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._main_still = None  # the panels stretch to the new size
        if self.ready:
            self._tick()
        self._send_backdrop()

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self._hits = []
        if not self.ready:
            painter.setPen(TEXT)
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, tr("Opening the tailor..."))
            return
        self._paint_light(painter)
        if self._premium():
            self._paint_wheel(painter)
        else:
            self._paint_spools_around(painter)
        self._paint_stand(painter)
        self._paint_left(painter)
        self._paint_title(painter)
        self._paint_bottom_right(painter)
        self._paint_back(painter)
        self.sharing.paint(painter)
        painter.end()

    def _font(self, units: float, title=False) -> QtGui.QFont:
        """A font of so many units: the painter's transform scales it (see _text)."""
        family = self.fonts.get("title" if title else "body") or self.fonts.get("body")
        font = QtGui.QFont(family) if family else QtGui.QFont()
        font.setPixelSize(max(1, round(units)))
        return font

    def _text(self, painter, placed, text, colour=None, screen=None, wrap=False, fit=False, scroll=False):
        """
        Text as its Text node has it: size, colour, face and alignment, middle of its box. wrap: on several lines;
        fit: smaller where it doesn't fit; scroll: a longer line runs through the box (the game's ScrollText).
        """
        if placed is None or not placed.font:
            return
        w, h = placed.size
        upright = QtGui.QTransform(1, 0, 0, -1, 0, h)  # text runs down, the box's units run up
        painter.save()
        painter.setTransform(upright * self._matrix(placed) * (screen or self._screen()))
        painter.setOpacity(placed.alpha)
        painter.setPen(QtGui.QColor(*placed.colour) if colour is None else colour)
        font = self._font(placed.font, placed.title)
        painter.setFont(font)
        flag = QtCore.Qt.AlignmentFlag
        across = (flag.AlignLeft, flag.AlignHCenter, flag.AlignRight)[min(placed.align, 2)]
        flags = (across | flag.AlignVCenter).value | (QtCore.Qt.TextFlag.TextWordWrap.value if wrap else 0)
        box = QtCore.QRectF(0, 0, w, h)
        if fit:
            lines = _lines(painter.fontMetrics(), text, w)
            while font.pixelSize() > 8 and (len(lines) * font.pixelSize() > h or max(
                    painter.fontMetrics().horizontalAdvance(line) for line in lines) > w):
                font.setPixelSize(font.pixelSize() - 1)
                painter.setFont(font)
                lines = _lines(painter.fontMetrics(), text, w)
            if len(lines) > 1:  # the game sets its lines a font's height apart
                pitch = font.pixelSize() * 1.0
                top = (h - pitch * len(lines)) / 2
                for number, line in enumerate(lines):
                    row = QtCore.QRectF(0, top + number * pitch - pitch, w, pitch * 3)
                    painter.drawText(row, (across | flag.AlignVCenter).value, line)
                painter.restore()
                return
        width = painter.fontMetrics().horizontalAdvance(text)
        if scroll and width > w:
            travel = width - w
            period = 2 * SCROLL_WAIT + travel / SCROLL_SPEED
            at = (self._clock.elapsed() / 1000.0) % period
            shift = min(max(at - SCROLL_WAIT, 0.0) * SCROLL_SPEED, travel)
            painter.setClipRect(box)
            painter.drawText(QtCore.QRectF(-shift, 0, width + 4, h), (flag.AlignLeft | flag.AlignVCenter).value, text)
        else:
            room = 0 if wrap else 200  # a single line may run over its box, from where it is aligned
            box = box.adjusted(-room if placed.align else 0, -h, room if placed.align != 2 else 0, h)
            painter.drawText(box, flags, text)
        painter.restore()

    def _paint_light(self, painter):
        self._draw_tree(painter, "RootNode/panel/center_top")
        self._paint_particles(painter, "RootNode/panel/center_top/")

    def _paint_particles(self, painter, prefix: str):
        for path, emitter in self._emitters.items():
            node = self.by_path.get(path)
            if node is not None and path.startswith(prefix):
                emitter.draw(painter, self._matrix(node) * self._screen(node.path), node.alpha)

    def _spool_pixmap(self, place: int, colour: str) -> QtGui.QPixmap | None:
        """The picked group's kind of spool, turned as its place turns it, in a colour."""
        number = place % len(SPOOL_TURNS) + (len(SPOOL_TURNS) if self._advanced(self.group) else 0)
        if number >= len(self.spools) or self.spools[number] is None:
            return None
        key = (number, colour)
        if key not in self._tinted:
            self._tinted[key] = QtGui.QPixmap.fromImage(tint_spool(self.spools[number], colour))
            if len(self._tinted) > 200:
                self._tinted.pop(next(iter(self._tinted)))
        return self._tinted[key]

    def _paint_spool_set(self, painter, items: list):
        """items: [(colour index, node_rtt, img_select, img_equip, btn)]"""
        if self.colormap is None or self.group >= len(self.colormap.palette):
            return
        colours = self.colormap.palette[self.group]
        pick = self._current_pick()
        for index, rtt, select, equip, button in items:
            if index >= len(colours) or rtt is None:
                continue
            pixmap = self._spool_pixmap(index, colours[index]["color"])
            if pixmap is not None:
                transform = self._matrix(rtt) * self._screen(rtt.path)
                side = SPOOL_UNITS
                painter.save()
                painter.setTransform(QtGui.QTransform(side / pixmap.width(), 0, 0, -side / pixmap.height(),
                                                      -side / 2, side / 2) * transform)
                painter.setOpacity(rtt.alpha)
                painter.drawPixmap(0, 0, pixmap)
                painter.restore()
            worn = pick is not None and pick[0] == self.group and pick[1] == index
            if select is not None and worn:  # the game's ring marks the picked spool only, not one pointed at
                self._draw(painter, select)
            if equip is not None and worn:
                self._draw(painter, equip)
            self._hit(button or rtt, ("spool", index))

    def _paint_spools_around(self, painter):
        prefix = "RootNode/panel/center/node_clue/"
        self._draw_tree(painter, prefix + "Node/node_vx/")
        self._paint_particles(painter, prefix)
        items = []
        for number in range(1, 11):
            base = f"{prefix}Node/node_clue/node_item_{number}/node_item_{number}"
            items.append((number - 1, self.by_path.get(base + "/node_rtt"), self.by_path.get(base + "/img_select"),
                          self.by_path.get(base + "/img_equip"), self.by_path.get(base + "/btn")))
        self._paint_spool_set(painter, items)

    def _paint_wheel(self, painter):
        prefix = "RootNode/panel/center/node_color/"
        # the arc and its line to the wheel
        for placed in self.placed:
            if placed.path.startswith(prefix + "Node/node_vx/") and placed.picture and placed.visible:
                self._draw(painter, placed)
            if placed.path.startswith(prefix + "Node/node_clue/Node/node_vx/") and placed.picture and placed.visible:
                self._draw(painter, placed)
        items = []
        for number in range(1, 11):
            base = f"{prefix}Node/node_clue/Node/node_clue/node_item_{number}/node_item_{number}"
            items.append((number - 1, self.by_path.get(base + "/node_rtt"), self.by_path.get(base + "/img_select"),
                          self.by_path.get(base + "/img_equip"), self.by_path.get(base + "/btn")))
        self._paint_spool_set(painter, items)
        wheel = prefix + "Node/node_color/Node/Layout1/pnl/"
        for placed in self.placed:
            if not placed.path.startswith(wheel) or not placed.picture or not placed.visible:
                continue
            if "/node_dot/" in placed.path:
                continue
            self._draw(painter, placed)
        self._text(painter, self.by_path.get(wheel + "node_title/txt_title"), tr("Adjust Colour"))
        self._text(painter, self.by_path.get(wheel + "node_left/text"), tr("Colour"))
        self._text(painter, self.by_path.get(wheel + "node_bottom/text"), tr("Brightness"))
        # the dot, where the picked colour's gears put it (23 units a notch, as the dots stand)
        pick = self._current_pick()
        gears = pick[2:5] if pick and pick[0] == self.group else (0, 0, 0)
        dot = self.by_path.get(wheel + "node_dot/img_dot")
        panel = self.by_path.get(wheel[:-1])
        if dot is not None and panel is not None:
            grown = PC_SCALE["RootNode/panel/center"]
            shift = QtGui.QTransform.fromTranslate(gears[0] * 23.0 * grown, gears[2] * 23.0 * grown)
            for part in ("img_dot", "img_line1", "img_line2"):
                placed = self.by_path.get(wheel + "node_dot/" + part)
                if placed is not None:
                    self._draw(painter, placed, screen=shift * self._screen(placed.path))
            self._hit(panel, ("wheel", None))

    def _wheel_gears(self, point: QtCore.QPointF):
        """The notches under a point on the wheel: across (hue), up (brightness)."""
        wheel = "RootNode/panel/center/node_color/Node/node_color/Node/Layout1/pnl/node_dot"
        centre = self.by_path.get(wheel)
        if centre is None:
            return None
        transform = self._matrix(centre) * self._screen(centre.path)
        inverse, ok = transform.inverted()
        if not ok:
            return None
        local = inverse.map(point)
        low, high = outfit_dye.GEAR_RANGE
        h = int(round(min(max(local.x() / 23.0, low), high)))
        v = int(round(min(max(local.y() / 23.0, low), high)))
        return h, 0, v

    def _paint_stand(self, painter):
        prefix = "RootNode/panel/clue_select/node_ui/"
        stand = self.by_path.get(prefix + "img_ui")
        if stand is not None:
            self._draw(painter, stand)
        if self.colormap is None:
            return
        premium = None
        for place, group, upper in self._shelves():
            if self._premium(group):
                premium = group
            else:
                self._paint_stand_spool(painter, prefix + place, group, upper)
        if premium is not None:
            base = prefix + "node_advanced/btn_senior_3"
            icon = self.by_path.get(base + "/img_icon")
            if self.group == premium:
                self._draw(painter, self.by_path.get(base + "/node_select/img_select"))
            if icon is not None:
                self._draw(painter, icon)
            self._hit(self.by_path.get(base), ("group", premium))

    def _paint_stand_spool(self, painter, base, group, advanced):
        node = self.by_path.get(base)
        if node is None:
            return
        if self.group == group:
            select = self.by_path.get(base + "/node_select/img_select")
            if select is not None:
                self._draw(painter, select)
        grey = self.by_path.get(base + "/node_clolor/img_bg")
        colours = self.colormap.palette[group]
        if grey is not None and colours:
            kind = "gaoji" if advanced else "putong"
            # the panel gives its left half (clip_left, the upper one) the group's first colour, the right its sixth
            masks = ((f"icon_mofacaifeng_ranse_xianquan_{kind}_mask" + ("01" if advanced else "2"), 0),
                     (f"icon_mofacaifeng_ranse_xianquan_{kind}_mask" + ("02" if advanced else ""),
                      min(5, len(colours) - 1)))
            base_picture = self.sprites.get(grey.picture or "")
            if base_picture is not None:
                image = base_picture.toImage().convertToFormat(QtGui.QImage.Format.Format_ARGB32_Premultiplied)
                for mask_name, index in masks:
                    mask = self.sprites.get(mask_name)
                    if mask is None:
                        continue
                    layer = base_picture.toImage().convertToFormat(QtGui.QImage.Format.Format_ARGB32_Premultiplied)
                    tinter = QtGui.QPainter(layer)
                    tinter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Multiply)
                    tinter.fillRect(layer.rect(), QtGui.QColor(colours[index]["color"]))
                    tinter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_DestinationIn)
                    tinter.drawPixmap(layer.rect(), mask)
                    tinter.end()
                    joiner = QtGui.QPainter(image)
                    joiner.drawImage(0, 0, layer)
                    joiner.end()
                self._draw(painter, grey, QtGui.QPixmap.fromImage(image))
        self._hit(node, ("group", group))

    # the left: parts list, multi-select, tabs
    def _rows(self):
        """[(kind, group or slot, height)] of the list: group headers and their parts."""
        rows = []
        if self.colormap is None:
            return rows
        order: list = []
        members: dict = {}
        for slot in self.colormap.slots:
            key = slot.group if slot.group is not None else -1
            if key not in members:
                order.append(key)
                members[key] = []
            members[key].append(slot)
        for key in order:
            rows.append(("group", key, 51.0))
            if key in self.collapsed:
                continue
            for i, slot in enumerate(members[key]):
                rows.append(("slot", slot, 55.0 if i == len(members[key]) - 1 else 68.0))
        return rows

    def _paint_left(self, painter):
        prefix = "RootNode/panel/left_panel/"
        self._draw(painter, self.by_path.get(prefix + "pnl_list/line"))
        box = self.by_path.get(prefix + "pnl_list/sv_list")
        if box is not None:
            self._paint_list(painter, box)
        if self.multi:
            for name in ("node_btn_1/node_btn_all/btn_close/img_icon", "node_btn_1/node_btn_all/btn_all/img_ui"):
                self._draw(painter, self.by_path.get(prefix + name))
            every = self.colormap is not None and len(self.selected) == len(self.colormap.slots)
            self._text(painter, self.by_path.get(prefix + "node_btn_1/node_btn_all/btn_all/text"),
                       tr("Cancel Select All") if every else tr("Select All"), fit=True)
            self._hit(self.by_path.get(prefix + "node_btn_1/node_btn_all/btn_close"), ("multi_off", None))
            self._hit(self.by_path.get(prefix + "node_btn_1/node_btn_all/btn_all"), ("select_all", None))
        else:
            self._draw(painter, self.by_path.get(prefix + "node_btn_1/btn_1/img_ui"))
            self._text(painter, self.by_path.get(prefix + "node_btn_1/btn_1/text"), tr("Multi-Select"), fit=True)
            self._hit(self.by_path.get(prefix + "node_btn_1/btn_1"), ("multi_on", None))
        actions = {1: "reset", 2: "undo", 3: "redo", 4: "share", 5: "random", 6: "original"}
        for number, action in actions.items():
            base = prefix + f"node_btn_2/pnl_tab_{number}"
            # as in the game: a soft light always behind the icon, and both grey while there is nothing to do
            off = ((action == "undo" and not self.undo_stack) or (action == "redo" and not self.redo_stack)
                   or (action == "reset" and not self.colours))
            for part in ("img_light", "img_icon"):
                node = self.by_path.get(f"{base}/{part}")
                if node is not None:
                    self._draw(painter, node, grey=off)
            self._hit(self.by_path.get(base), ("tab", action))

    def _paint_list(self, painter, box):
        """The parts: each row is the layout's own row (a heading, a part, a group's last part), one under another."""
        from gui.widgets.creator_motion import tinted

        k = self._k()
        area = self._box(box).boundingRect()
        prefix = "RootNode/panel/left_panel/pnl_list/sv_list/"
        rows = {name: {p.path[len(prefix) + len(name) + 1:]: p for p in self.placed
                       if p.path.startswith(prefix + name + "/")}
                for name in ("pnl_title", "pnl_template", "pnl_tamplate_1")}
        painter.save()
        painter.setClipRect(area.adjusted(-40 * k, 0, 40 * k, 0))
        y = 0.0  # units down from the list's top
        for kind, value, height in self._rows():
            at = area.top() + (y - self.scroll) * k
            y += height
            if at + height * k < area.top() or at > area.bottom():
                continue
            name = "pnl_title" if kind == "group" else ("pnl_template" if height > 60 else "pnl_tamplate_1")
            template = self.by_path.get(prefix + name)
            if template is None:
                continue
            place = self._box(template).boundingRect()
            screen = self._screen() * QtGui.QTransform.fromTranslate(area.left() - place.left(), at - place.top())
            nodes = rows[name]
            if kind == "group":
                members = [s for s in self.colormap.slots if (s.group if s.group is not None else -1) == value]
                label = next((s.group_name for s in members if s.group_name), "") or tr("Parts")
                if any(s.number in self.selected for s in members):
                    self._draw(painter, nodes["img_select"], screen=screen)
                else:
                    icon = self.sprites.get(GROUP_ICONS.get(value, "")) or self.sprites.get("icon_fuzhuang")
                    if icon is not None:
                        self._draw(painter, nodes["img_icon"], tinted(icon, QtGui.QColor(180, 180, 180)), screen=screen)
                self._text(painter, nodes["txt_title"], label, screen=screen)
                self._draw(painter, nodes["btn_arrow/" + ("img_up" if value in self.collapsed else "img_down")],
                           screen=screen)
                key = ("row_group", value)
            else:
                part = "node_clue_all/" if self.multi else "node_clue_one/"
                for line in ("line", "line/img_line2", "line/img_line3"):
                    if line in nodes:
                        self._draw(painter, nodes[line], screen=screen)
                colour = self.colours.get(value.number)
                dyed = nodes[part + ("img_icon_light/img_icon" if self.multi else "img_icon")]
                full = self.sprites.get(dyed.picture or "")
                if self.multi:
                    self._draw(painter, nodes[part + "img_bg"], screen=screen)
                if colour and full is not None:
                    self._draw(painter, dyed, tinted(full, QtGui.QColor(colour["color"])), screen=screen)
                    if self.multi and value.fade:
                        self._draw(painter, nodes[part + "img_icon_light"], screen=screen)
                else:
                    self._draw(painter, nodes[part + "img_icon_empty"], screen=screen)
                if value.number in self.selected:
                    self._draw(painter, nodes[part + "img_select"], screen=screen)
                self._text(painter, nodes[part + "text"], value.name, screen=screen, wrap=True)
                key = ("row_slot", value.number)
            row = QtCore.QRectF(area.left(), at, place.width(), height * k).intersected(area)
            self._hits.append((QtGui.QPolygonF(row), key))
        painter.restore()
        self._list_area = area
        self._list_height = y

    def _paint_title(self, painter):
        prefix = "RootNode/panel/left_top/pnl_title/"
        self._draw(painter, self.by_path.get(prefix + "img_ui"))
        title = self.title or tr("Outfit")
        first, dot, rest = title.partition("\u00b7")
        if dot and language.current() != "en":  # as the game sets a Chinese name in two parts: one under the other
            self._text(painter, self.by_path.get(prefix + "node_after/txt_title_0"), first.strip(), scroll=True)
            self._text(painter, self.by_path.get(prefix + "node_after/txt_title_1"), rest.strip(), scroll=True)
        else:
            self._text(painter, self.by_path.get(prefix + "txt_title"), title, scroll=True)
        for number in (1, 2, 3):
            base = prefix + f"pnl_class_{number}"
            picked = self.design == number - 1
            for part in (("img_select", "img_select/img_num") if picked else ("img_normal", "img_normal/img_num")):
                self._draw(painter, self.by_path.get(f"{base}/{part}"))
            self._hit(self.by_path.get(base), ("design", number - 1))

    def _paint_bottom_right(self, painter):
        from gui.widgets.ui_layout import embed

        self._draw(painter, self.by_path.get("RootNode/panel/right_bottom/pnl_price/img_icon"))
        host = self.by_path.get(CONFIRM_HOST)
        if host is None:
            return
        nodes = {p.path: p for p in embed(host, self.confirm)}
        base = f"{CONFIRM_HOST}/Node/pnl_btn_common/"
        # no glow when pointed at: the layout's img_hover belongs to look 1, hidden while look 2 is shown
        plate = nodes.get(base + "node_2/img_bg")
        if plate is not None:
            self._draw(painter, plate)
            self._text(painter, nodes.get(base + "node_2/txt_desc"), tr("Confirm Design"), wrap=True, fit=True)
            self._hit(plate, ("confirm", None))

    def _paint_back(self, painter):
        from gui.widgets.ui_layout import embed

        host = self.by_path.get(BACK_HOST)
        if host is None:
            return
        for placed in embed(host, self.back):
            if placed.path.endswith("pnl_btn_return/img_return"):
                self._draw(painter, placed)
            elif placed.path.endswith("/pnl_btn_return"):
                self._hit(placed, ("back", None))

    def _hit_at(self, point):
        for polygon, key in reversed(self._hits):
            if polygon.containsPoint(point, QtCore.Qt.FillRule.OddEvenFill):
                return key
        return None

    def mouseMoveEvent(self, event):
        point = event.position()
        if self._drag_wheel:
            self._wheel_to(point)
            return
        hover = self._hit_at(point)
        if hover != self.hover:
            self.hover = hover
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag_wheel = False

    def keyPressEvent(self, event):
        if not self.sharing.key(event):
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        if self.sharing.shown is not None:
            event.accept()
            return
        if getattr(self, "_list_area", None) is not None and self._list_area.contains(event.position()):
            k = self._k()
            most = max(0.0, getattr(self, "_list_height", 0.0) - self._list_area.height() / k)
            self.scroll = min(max(self.scroll - event.angleDelta().y() / 2.0, 0.0), most)
            self.update()
            event.accept()
            return
        event.ignore()

    def _wheel_to(self, point):
        gears = self._wheel_gears(point)
        if gears is None or self.colormap is None or not self.selected or not self._premium():
            return
        pick = self._current_pick()
        if pick is None or pick[0] != self.group:
            # no spool of this group picked yet: the wheel shifts the part's colour if the arc has it, else the arc's
            # first
            colours = self.colormap.palette[self.group]
            now = str((self.colours.get(self.selected[0]) or {}).get("color", "")).lower()
            index = next((i for i, c in enumerate(colours) if str(c.get("color", "")).lower() == now), 0)
            pick = [self.group, index, 0, 0, 0]
        if tuple(pick[2:5]) != tuple(gears):
            self._apply(pick[0], pick[1], gears)

    def mousePressEvent(self, event):
        key = self._hit_at(event.position())
        if key is None:
            event.ignore()  # the 3D view behind turns the character
            return
        kind, value = key
        if kind == "dye_share":
            self.sharing.press(value)
        elif kind == "back" or kind == "confirm":
            self.left.emit()
        elif kind == "design":
            self.pick_design(value)
        elif kind == "group":
            was, before = self._premium(), self.group
            self.group = value
            if value != before:
                self._switch(was)
        elif kind == "spool":
            pick = self._current_pick()
            gears = pick[2:5] if pick and pick[0] == self.group and self._premium() else (0, 0, 0)
            self._apply(self.group, value, gears)
        elif kind == "wheel":
            self._drag_wheel = True
            self._wheel_to(event.position())
        elif kind == "row_group":
            members = [s.number for s in self.colormap.slots if (s.group if s.group is not None else -1) == value]
            if self.multi:
                if all(n in self.selected for n in members):
                    self.selected = [n for n in self.selected if n not in members]
                else:
                    self.selected += [n for n in members if n not in self.selected]
            elif value in self.collapsed:
                self.collapsed.discard(value)
            else:
                self.collapsed.add(value)
        elif kind == "row_slot":
            if self.multi:
                if value in self.selected and len(self.selected) > 1:
                    self.selected.remove(value)
                elif value not in self.selected:
                    self.selected.append(value)
            elif self.selected != [value]:
                was = self._premium()
                self.selected = [value]
                self.group = self._group_of_selection()
                self._switch(was)
        elif kind == "multi_on":
            self.multi = True
        elif kind == "multi_off":
            self.multi = False
            self.selected = self.selected[:1]
        elif kind == "select_all":
            every = [s.number for s in self.colormap.slots]
            self.selected = self.selected[:1] if len(self.selected) == len(every) else every
        elif kind == "tab":
            {"reset": lambda: self._commit({}), "undo": self.undo, "redo": self.redo,
             "share": self.sharing.open_menu, "random": self.random_scheme,
             "original": self.toggle_original}[value]()
        self.update()
        event.accept()
