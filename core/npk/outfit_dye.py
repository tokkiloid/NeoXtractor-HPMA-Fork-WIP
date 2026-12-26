"""
Mythic outfit dye (the game's "magic tailor"), baked into the outfit's texture as the game's shader does it
(MASK_16_TINT in shader\\cartoon_common.hlsl and cartoon_cloth_common.hlsl).

A dyeable outfit has a .colormap (JSON) beside its mesh and a mask picture per submesh (<texture>_rs):
- the mask's red and green pick one of 16 columns (floor(r / 64) * 4 + floor(g / 64)); blue is the share of the
  column's upper colour, alpha of its lower one (fading columns only);
- color_area gives a column (map_index) its blend mode (0 multiply, 1 soft light, 2 hard light, 3 overlay), hsv_adjust
  (hue, saturation, value, strength), level_adjust (in min, in max, gamma / 10, power / 10) and named parts (area_id,
  area_id_upper: cloth_color_area rows, ui text shizhuangranse_buweiming<id>);
- preview_colors: the slots ("area") and starting colours; color_schemes: ready-made sets; available_color: the
  palette.

Colours are used as stored (not linear), the more natural of the two readings. A slot without a colour leaves its
pixels as they are. Not ported: glow colours and the older format of the girl's 211_zszw.
"""

from __future__ import annotations

import json
import re

import numpy as np

from core.npk.face_makeup import linear_to_srgb, srgb_to_linear

COLUMNS = 16
EXTENSIONS = (".dds", ".tga", ".png")


def _hex(value) -> np.ndarray:
    text = str(value or "#000000").lstrip("#")
    text = (text + "000000")[:6]
    return np.array([int(text[i:i + 2], 16) for i in (0, 2, 4)], float) / 255.0


def _bytes(values) -> np.ndarray:
    """A value as the game's 8-bit colour table holds it."""
    return np.round(np.clip(np.asarray(values, float), 0.0, 1.0) * 255.0) / 255.0


def _entry(colour) -> dict:
    """A palette or preview colour as {color, hsv_pos_delta, hsv_neg_delta}."""
    if isinstance(colour, dict):
        found = colour.get("color_config", colour)
        return {
            "color": str(found.get("color") or "#000000"),
            "hsv_pos_delta": str(found.get("hsv_pos_delta") or "#000000"),
            "hsv_neg_delta": str(found.get("hsv_neg_delta") or "#000000"),
        }
    return {"color": str(colour or "#000000"), "hsv_pos_delta": "#000000", "hsv_neg_delta": "#000000"}


def _of(value, version: str = "0"):
    """A colour version's own entry (the .mvar's variant numbers); older files keep one entry, bare."""
    if isinstance(value, dict) and "0" in value:
        return value.get(version, value["0"])
    return value


class Slot:
    """
    One colour the player picks, named after its part: a column's upper or lower colour, or several columns' (298's
    files give some slots two columns).
    """

    def __init__(self, number: int, part: int | None, default: dict):
        self.number = number  # the .colormap's "area": how saved dyes name it
        self.targets: list[tuple[int, bool]] = []  # (column, upper)
        self.part = part  # cloth_color_area id
        self.default = default
        self.name = f"Part {number + 1}"
        self.group: int | None = None  # cloth_color_area group_id (Neck, Top, ...)
        self.group_name = ""
        self.fade = False  # a gradient's upper or lower colour


class Colormap:
    """The dye of an outfit in one of its colour versions: each has its own masks, settings and parts."""

    def __init__(self, path: str, data: dict, version: str = "0"):
        self.path = path
        self.version = version
        self.masks = {}  # submesh name (lower case) -> mask path
        for name, value in (_of(data.get("submesh_name_to_tex"), version) or {}).items():
            mask = value.get("rs") if isinstance(value, dict) else value
            if mask:
                self.masks[str(name).lower()] = str(mask).replace("/", "\\")
        self.blend = np.zeros(COLUMNS, int)
        self.hsv = np.zeros((COLUMNS, 4))
        self.levels = np.zeros((COLUMNS, 4))
        self.levels[:, 1] = 1.0
        self.parts = {}  # (column, upper) -> cloth_color_area id
        self.fades: set[int] = set()  # columns with an upper and a lower colour
        for area in _of(data.get("color_area"), version) or []:
            column = int(area.get("map_index", 0))
            if not 0 <= column < COLUMNS or not area.get("is_enabled", True):
                continue
            self.blend[column] = int(area.get("blend_mode", 0) or 0)
            self.hsv[column] = _bytes((list(area.get("hsv_adjust") or [1, 1, 1, 1]) + [1.0] * 4)[:4])
            self.levels[column] = _bytes((list(area.get("level_adjust") or [0, 1, 0.1, 0.1]) + [0.1] * 4)[:4])
            if area.get("is_fade"):
                self.fades.add(column)
            lower = area.get("area_id")
            upper = area.get("area_id_upper") if area.get("is_fade") else lower
            self.parts[(column, True)] = upper if upper is not None else lower
            self.parts[(column, False)] = lower
        slots: dict[int, Slot] = {}
        for entry in _of(data.get("preview_colors"), version) or []:
            column = int(entry.get("map_index", 0))
            upper = bool(entry.get("is_upper_color", True))
            if (column, True) not in self.parts:
                continue
            number = int(entry.get("area", len(slots)))
            if number not in slots:
                slots[number] = Slot(number, self.parts.get((column, upper)), _entry(entry))
            slots[number].targets.append((column, upper))
            slots[number].fade = slots[number].fade or column in self.fades
        self.slots = [slots[number] for number in sorted(slots)]
        available = data.get("available_color") or {}
        self.palette = [[_entry(colour) for colour in group] for group in available.get("groups") or []]
        # groups whose colours the wheel can shift (the game's "super VIP" groups): {group: {h/s/v_per_gear_pos/neg}}
        self.gear_steps: dict[int, dict] = {}
        for key, steps in (available.get("groupsaddition") or {}).items():
            try:
                self.gear_steps[int(key)] = {name: float(value) for name, value in (steps or {}).items()}
            except (TypeError, ValueError):
                continue
        self.schemes = []
        for scheme in _of(data.get("color_schemes"), version) or []:
            colours = {int(entry.get("area", -1)): _entry(entry) for entry in scheme.get("preview_colors") or []}
            self.schemes.append({number: colour for number, colour in colours.items() if number >= 0})
        config = _of(data.get("mvar_config"), version) or {}
        self.soft_light = bool(config.get("MASK_16_TINT_SOFT_LIGHT_BLEND_FINAL"))

    def name_slots(self, texts: dict, areas: dict | None = None) -> None:
        """
        Name each slot after its part (ui text shizhuangranse_buweiming<id>), numbered where a part has several, and
        its group (areas: the cloth_color_area table; group names shizhuangranse_main_buweiming<group>).
        """
        for slot in self.slots:
            row = (areas or {}).get(slot.part) if slot.part is not None else None
            if isinstance(row, dict) and row.get("group_id") is not None:
                slot.group = int(row["group_id"])
                # the socks are group 13, but their heading is the game's text number 12 (it has no 13)
                number = 12 if slot.group == 13 else slot.group
                slot.group_name = texts.get(f"shizhuangranse_main_buweiming{number}") or ""
        counts, seen = {}, {}
        for slot in self.slots:
            counts[slot.part] = counts.get(slot.part, 0) + 1
        for slot in self.slots:
            text = texts.get(f"shizhuangranse_buweiming{slot.part}") if slot.part is not None else None
            if not text:
                continue
            seen[slot.part] = seen.get(slot.part, 0) + 1
            number = str(seen[slot.part]) if counts[slot.part] > 1 else ""
            slot.name = re.sub(r"\s+", " ", text.replace("{0}", number)).strip()

    def mask_for(self, mesh_stem: str, part_index: int) -> str | None:
        return self.masks.get(f"{mesh_stem}_h_{part_index}".lower())


def colormap_path(mesh_path: str) -> str:
    return mesh_path.rsplit(".", 1)[0] + ".colormap"


def read_colormap(read, mesh_path: str, version: str = "0") -> Colormap | None:
    """The dye of an outfit mesh in a colour version, or None when it can't be dyed. read(path) -> bytes or None."""
    path = colormap_path(mesh_path)
    data = read(path)
    if not data:
        return None
    try:
        parsed = json.loads(data.decode("utf-8-sig") if isinstance(data, bytes) else data)
    except ValueError:
        return None
    if not isinstance(parsed, dict) or not isinstance(_of(parsed.get("color_area"), version), list):
        return None
    found = Colormap(path, parsed, version)
    if not found.slots or not found.masks:
        return None
    if not any(isinstance(area, dict) and "blend_mode" in area for area in _of(parsed.get("color_area"), version)):
        return None  # the older format (211_zszw): another way of dyeing, not ported
    return found


def resolve(read, path: str) -> str | None:
    """A texture path as the files have it (the .colormap says .tga, the outfits ship .dds)."""
    stem = path.rsplit(".", 1)[0]
    for extension in (path[len(stem):].lower(), *EXTENSIONS):
        if extension and read(stem + extension):
            return stem + extension
    return None


def rgb2hsv(c):
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    gb = (g >= b)[..., None]
    p = np.where(gb, np.stack([g, b, np.zeros_like(g), np.full_like(g, -1.0 / 3.0)], -1),
                 np.stack([b, g, np.full_like(g, -1.0), np.full_like(g, 2.0 / 3.0)], -1))
    rp = (r >= p[..., 0])[..., None]
    q = np.where(rp, np.stack([r, p[..., 1], p[..., 2], p[..., 0]], -1),
                 np.stack([p[..., 0], p[..., 1], p[..., 3], r], -1))
    d = q[..., 0] - np.minimum(q[..., 3], q[..., 1])
    e = 1.0e-10
    return np.stack([np.abs(q[..., 2] + (q[..., 3] - q[..., 1]) / (6.0 * d + e)), d / (q[..., 0] + e), q[..., 0]], -1)


def hsv2rgb(c):
    k = np.array([1.0, 2.0 / 3.0, 1.0 / 3.0])
    p = np.abs(((c[..., 0:1] + k) % 1.0) * 6.0 - 3.0)
    return c[..., 2:3] * (1.0 + (np.clip(p - 1.0, 0.0, 1.0) - 1.0) * c[..., 1:2])


def soft_light(base, blend):
    d = np.where(base <= 0.25, ((16.0 * base - 12.0) * base + 4.0) * base, np.sqrt(np.maximum(base, 0.0)))
    return np.where(blend <= 0.5, base - (1.0 - 2.0 * blend) * base * (1.0 - base), base + (2.0 * blend - 1.0) * (d - base))


def hard_light(base, blend):
    return np.where(blend >= 0.5, 1.0 - 2.0 * (1.0 - base) * (1.0 - blend), 2.0 * base * blend)


def overlay(base, blend):
    return np.where(base >= 0.5, 1.0 - 2.0 * (1.0 - base) * (1.0 - blend), 2.0 * base * blend)


def _resize_nearest(image: np.ndarray, width: int, height: int) -> np.ndarray:
    """The mask at the texture's size: nearest pixels, as its red and green are column numbers, not shades."""
    if image.shape[0] == height and image.shape[1] == width:
        return image
    rows = (np.arange(height) * image.shape[0] // height).clip(0, image.shape[0] - 1)
    cols = (np.arange(width) * image.shape[1] // width).clip(0, image.shape[1] - 1)
    return image[rows][:, cols]


def bake(base: np.ndarray, mask: np.ndarray, colormap: Colormap, colours: dict) -> np.ndarray:
    """
    The dyed texture: base and mask are RGBA float pictures (0..1), colours {slot number: {color, hsv_pos_delta,
    hsv_neg_delta}}. Returns RGBA float (the base's alpha kept).
    """
    height, width = base.shape[:2]
    mask = _resize_nearest(mask, width, height)
    tints = np.zeros((2, 3, COLUMNS, 3), np.float32)  # layer (upper, lower), (colour, push up, push down), column
    for slot in colormap.slots:
        colour = colours.get(slot.number)
        if colour is None:
            continue
        for column, upper in slot.targets:
            layer = 0 if upper else 1
            tints[layer, 0, column] = _hex(colour["color"])
            tints[layer, 1, column] = _hex(colour.get("hsv_pos_delta"))
            tints[layer, 2, column] = _hex(colour.get("hsv_neg_delta"))
    bytes_ = np.round(mask * 255.0)
    columns = (np.floor(bytes_[..., 0] / 64.0) * 4 + np.floor(bytes_[..., 1] / 64.0)).astype(int).clip(0, COLUMNS - 1)
    tinted = tints[:, 0].sum(-1).max(0) >= 0.01  # the columns some colour reaches
    where = tinted[columns]
    result = base.astype(np.float32).copy()
    if not where.any():
        return result
    # only the dyed pixels are worked out (a 2048 texture is mostly other parts)
    column, mask, chosen = columns[where], mask[where], base[where]
    albedo = srgb_to_linear(chosen[..., :3].astype(np.float32))
    hsv = colormap.hsv.astype(np.float32)[column]
    levels = colormap.levels.astype(np.float32)[column]
    changed = hsv2rgb(rgb2hsv(albedo) * hsv[..., :3])
    low, high = levels[..., 0:1], levels[..., 1:2]
    toned = np.clip((changed - low) / np.maximum(high - low, 1e-5), 0.0, 1.0)
    toned = toned ** (1.0 / np.maximum(levels[..., 2:3] * 10.0, 1e-5))
    toned = (toned * 2.0) ** (levels[..., 3:4] * 10.0) * 0.5
    mode = colormap.blend[column]
    upper, lower = mask[..., 2:3].astype(np.float32), mask[..., 3:4].astype(np.float32)
    blends = (lambda b, t: b * t, soft_light, hard_light, overlay)
    out = np.zeros_like(albedo)
    weights = []
    for layer, share in ((0, upper), (1, lower)):
        tint_all = tints[layer, 0][column]
        weight = (tint_all.sum(-1) >= 0.01)[..., None]
        weights.append(weight)
        coloured = albedo.copy()  # a layer without a colour keeps the texture
        reached = weight[..., 0] & (share[..., 0] > 0.0)  # only where this layer shows
        for number, blend in enumerate(blends):
            pick = reached & (mode == number)
            if not pick.any():
                continue
            base_, tint = toned[pick], tint_all[pick]
            mixed = base_ + (blend(base_, tint) - base_) * hsv[pick][..., 3:4]
            pushed = np.clip(rgb2hsv(mixed) + tints[layer, 1][column[pick]] - tints[layer, 2][column[pick]], 0.0, 1.0)
            coloured[pick] = hsv2rgb(pushed)
        out += coloured * share
    if colormap.soft_light:  # the outfit's last soft light, from the texture's own green
        lit = soft_light(out, albedo[..., 1:2])
        lit = np.where(weights[0], lit, out) * upper + np.where(weights[1], lit, out) * lower
        out = out + (lit - out) * 0.6
    dyed = (weights[0] | weights[1])
    result[where, :3] = np.where(dyed, linear_to_srgb(out), chosen[..., :3])
    return result


GEAR_RANGE = (-5, 5)  # wheel notches per channel (ClothColorUtil.get_gear_range)


def with_gears(colour: dict, gears, steps: dict) -> dict:
    """
    Shifts a palette colour by the wheel's steps for hue, saturation and brightness, on top of the colour's own shifts.
    """
    up = _hex(colour.get("hsv_pos_delta"))
    down = _hex(colour.get("hsv_neg_delta"))
    for channel, (name, full) in enumerate((("h", 360.0), ("s", 100.0), ("v", 100.0))):
        gear = int(gears[channel]) if channel < len(gears) else 0
        if gear > 0:
            up[channel] += gear * steps.get(f"{name}_per_gear_pos", 0.0) / full
        elif gear < 0:
            down[channel] += -gear * steps.get(f"{name}_per_gear_neg", 0.0) / full

    def text(values):
        return "#" + "".join(f"{int(round(min(max(v, 0.0), 1.0) * 255)):02x}" for v in values)

    return dict(colour, hsv_pos_delta=text(up), hsv_neg_delta=text(down))


def dye_key(colours: dict) -> tuple:
    return tuple(sorted((int(k), v["color"], v.get("hsv_pos_delta"), v.get("hsv_neg_delta"))
                        for k, v in (colours or {}).items()))


def clean(colours) -> dict:
    """A saved dye ({slot: [colour, push up, push down]} or {slot: {...}}) as bake takes it; bad entries dropped."""
    found = {}
    for key, value in (colours or {}).items():
        try:
            number = int(key)
        except (TypeError, ValueError):
            continue
        if isinstance(value, (list, tuple)) and value:
            value = {"color": value[0], "hsv_pos_delta": value[1] if len(value) > 1 else "#000000",
                     "hsv_neg_delta": value[2] if len(value) > 2 else "#000000",
                     "pick": value[3] if len(value) > 3 else None}
        if isinstance(value, dict) and re.fullmatch(r"#?[0-9a-fA-F]{6}", str(value.get("color", ""))):
            found[number] = _entry(value)
            pick = value.get("pick")
            if isinstance(pick, (list, tuple)) and len(pick) == 5 and all(isinstance(x, int) for x in pick):
                found[number]["pick"] = list(pick)  # (group, colour, h, s, v gears): the tailor screen's spool
    return found


def moved(colours: dict, before: Colormap, after: Colormap) -> dict:
    """
    A dye picked with one version's parts, on another's: each colour stays on its part (the numbers differ). A part
    only the other version has takes a colour of its group (Top, Neck, ...), one without a place first.
    """

    def places(colormap):  # (part, which of the slots with that part) -> slot number
        found, seen = {}, {}
        for slot in colormap.slots:
            seen[slot.part] = seen.get(slot.part, 0) + 1
            found[(slot.part, seen[slot.part])] = slot.number
        return found

    old, now = places(before), places(after)
    groups = {slot.number: slot.group for slot in before.slots if slot.group is not None}
    left = [number for place, number in old.items() if place not in now] + list(old.values())
    found = {}
    for slot, place in zip(after.slots, now):
        number = old.get(place)
        if number is None:
            number = next((n for n in left if groups.get(n) == slot.group), None)
        if number in colours:
            found[slot.number] = colours[number]
    return found


def saved(colours: dict) -> dict:
    """A dye as saved looks keep it: {"slot": [colour, push up, push down]}."""
    return {str(k): [v["color"], v.get("hsv_pos_delta", "#000000"), v.get("hsv_neg_delta", "#000000")]
            + ([list(v["pick"])] if v.get("pick") else [])
            for k, v in sorted((colours or {}).items())}


__all__ = [
    "Colormap", "Slot", "read_colormap", "resolve", "bake", "clean", "moved", "saved", "dye_key", "colormap_path",
    "with_gears", "GEAR_RANGE",
]
