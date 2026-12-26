"""
The game's interface layouts (.csb) flattened into placed pictures. read_layout gives every node, embedded layouts
included, a 2D affine matrix from its own box (y up) to design units (the root's box, y up), as cocos2d builds it:
translate(position) · rotate(-rotationSkew) · scale · translate(-anchor · size). Keyed values are taken at a chosen
frame (the end of "in").
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace

import numpy as np


@dataclass
class Placed:
    """One node of a layout where it rests."""

    name: str
    path: str  # names from the root, joined by "/"
    kind: str  # classname (ImageView, Sprite, Panel, Text, SingleNode, ...)
    matrix: np.ndarray  # 3x3: its box (y up) -> design units (y up)
    size: tuple[float, float]
    picture: str | None  # sprite name without folder or extension
    visible: bool
    alpha: float  # 0..1, with its parents'
    colour: tuple[int, int, int]
    flip: tuple[bool, bool] = (False, False)
    children: list[str] = field(default_factory=list)
    source: str | None = None  # a Particle's .plist (ui\\...), as the layout names it
    material: object = None  # ui_material.Material: the sprite's shader and blend, when it has its own
    font: float = 0.0  # a Text's font size, in units of its own box
    title: bool = False  # ... in the game's title face (uifont_en_title...)
    align: int = 0  # ... across its box: 0 left, 1 middle, 2 right
    caps: tuple | None = None  # a nine-slice picture's middle (x, y from the top, width, height), when it is one

    def corners(self) -> np.ndarray:
        """Its box's four corners in design units (y up): bottom left, bottom right, top right, top left."""
        w, h = self.size
        box = np.array([[0, 0, 1], [w, 0, 1], [w, h, 1], [0, h, 1]], float).T
        return (self.matrix @ box)[:2].T

    def centre(self) -> tuple[float, float]:
        w, h = self.size
        x, y, _ = self.matrix @ np.array([w / 2, h / 2, 1.0])
        return float(x), float(y)


def _short(resource) -> str | None:
    if isinstance(resource, dict) and resource.get("path"):
        return resource["path"].replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return None


def _axis(edge, near_edge, far_edge, near, far, size, place, anchor, parent, stretch, share, spot):
    """
    One axis of cocos2d's LayoutComponent::refreshLayout, for a parent that got another size: (place, size). near and
    far are the margins; share and spot the node's size and place as parts of the parent's (None: not kept).
    """
    if edge == "BothEdge" and stretch:
        size = max(0.0, parent - near - far)
        return near + anchor * size, size
    if share is not None:
        size = parent * share
    if edge == near_edge:
        return near + anchor * size, size
    if edge == far_edge:
        return parent - far - (1 - anchor) * size, size
    if spot is not None:
        return parent * spot, size
    return place, size


def _reflowed(node: dict, parent: tuple[float, float]) -> dict:
    """A node (a copy) where the layout puts it once its parent has another size."""
    rule = node.get("layoutComponent") or {}
    size, position, anchor = node.get("size") or {}, node.get("position") or {}, node.get("anchorPoint") or {}

    def part(name):
        return float(rule.get(name) or 0.0) if rule.get(name + "Enabled") else None

    x, width = _axis(rule.get("horizontalEdge"), "LeftEdge", "RightEdge", float(rule.get("leftMargin") or 0),
                     float(rule.get("rightMargin") or 0), float(size.get("width") or 0), float(position.get("x") or 0),
                     float(anchor.get("x") or 0), parent[0], rule.get("stretchHorizontalEnabled"),
                     part("sizeXPercent"), part("positionXPercent"))
    y, height = _axis(rule.get("verticalEdge"), "BottomEdge", "TopEdge", float(rule.get("bottomMargin") or 0),
                      float(rule.get("topMargin") or 0), float(size.get("height") or 0), float(position.get("y") or 0),
                      float(anchor.get("y") or 0), parent[1], rule.get("stretchVerticalEnabled"),
                      part("sizeYPercent"), part("positionYPercent"))
    return {**node, "size": {"width": width, "height": height}, "position": {"x": x, "y": y}}


def _local(position, rotation, scale, anchor, size) -> np.ndarray:
    turn = math.radians(-rotation)
    cos, sin = math.cos(turn), math.sin(turn)
    move = np.array([[1, 0, position[0]], [0, 1, position[1]], [0, 0, 1]], float)
    spin = np.array([[cos, -sin, 0], [sin, cos, 0], [0, 0, 1]], float)
    grow = np.array([[scale[0], 0, 0], [0, scale[1], 0], [0, 0, 1]], float)
    back = np.array([[1, 0, -anchor[0] * size[0]], [0, 1, -anchor[1] * size[1]], [0, 0, 1]], float)
    return move @ spin @ grow @ back


def parse(index, name: str) -> dict | None:
    """A layout file (ui\\<name>.csb, name like 'senior_tailor/senior_tailor_main') as the app's parser reads it."""
    from gui.widgets.viewers.cocos_viewer.cocos_parser import CocosBinaryParser

    path = "ui\\" + name.replace("/", "\\")
    if not path.lower().endswith(".csb"):
        path += ".csb"
    found = index.read(path)
    data = found[0] if isinstance(found, tuple) else found
    if not data:
        return None
    from gui.widgets.ui_material import read_materials

    layout = CocosBinaryParser(SimpleNamespace(data=data)).parse()
    if isinstance(layout, dict):
        layout["_materials"] = read_materials(data)  # the parser skips them (ui_material)
    return layout


def _mix(a, b, t):
    if isinstance(a, bool) or isinstance(b, bool):
        return a
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a + (b - a) * t
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: _mix(v, b.get(k, v), t) if isinstance(v, (int, float)) else v for k, v in a.items()}
    return a


def _frame_value(frames, frame):
    """
    A timeline's value at a frame: the last key at or before it (the first key before any), straight-line to the
    next key when the key is a tween.
    """
    chosen, after = frames[0], None
    for i, key in enumerate(frames):
        if key.get("frameIndex", 0) <= frame:
            chosen = key
            after = frames[i + 1] if i + 1 < len(frames) else None
    if after is not None and chosen.get("tween") and chosen.get("frameIndex", 0) <= frame:
        start, end = chosen.get("frameIndex", 0), after.get("frameIndex", 0)
        if end > start:
            return _mix(chosen.get("value"), after.get("value"), (frame - start) / (end - start))
    return chosen.get("value")


def clip_end(layout: dict, clip: str = "in") -> int | None:
    for entry in (layout.get("animation") or {}).get("clips") or []:
        if entry.get("name") == clip:
            return entry.get("endIndex")
    return None


def clips(layout: dict) -> dict[str, tuple[int, int]]:
    """{clip name: (first frame, last frame)}"""
    return {c.get("name"): (int(c.get("startIndex", 0)), int(c.get("endIndex", 0)))
            for c in (layout.get("animation") or {}).get("clips") or []}


def read_layout(index, name: str, clip: str = "in", frames: dict | None = None, _depth: int = 0,
                cache: dict | None = None, expand=True, screen: tuple[float, float] | None = None,
                scales: dict[str, float] | None = None) -> list[Placed]:
    """
    Every node of a layout and those it embeds, in drawing order, placed at the end of a clip. frames: {layout name:
    frame}, another frame for an embedded one. cache ({}): keeps the files read. expand: False leaves the embedded
    ones out (see embed). screen: the root's size when not the file's own; nodes move and stretch by their margins.
    scales: {path: factor}, the sizes the game sets in code (its .ui_config's pc_scale).
    """
    if cache is not None:
        if name not in cache:
            cache[name] = parse(index, name)
        layout = cache[name]
    else:
        layout = parse(index, name)
    if layout is None or _depth > 6:
        return []
    frame = (frames or {}).get(name)
    if frame is None:
        frame = clip_end(layout, clip)
    keyed = layout.get("_keyed")
    if keyed is None:
        keyed = {}
        for line in (layout.get("animation") or {}).get("timelines") or []:
            keyed.setdefault(line.get("actionTag", 0), {})[line.get("property")] = line.get("frames") or []
        layout["_keyed"] = keyed
    placed: list[Placed] = []
    materials = layout.get("_materials") or {}

    def value(node, prop, still):
        lines = keyed.get(node.get("actionTag", 0), {})
        if frame is None or not lines.get(prop):
            return still
        found = _frame_value(lines[prop], frame)
        return still if found is None else found

    def walk(node, parent: np.ndarray, path: str, alpha: float, shown: bool, room: tuple | None = None):
        # room: the parent's size when it isn't the file's (None: nothing to fit)
        own = node.get("size") or {}
        own = (float(own.get("width", 0) or 0), float(own.get("height", 0) or 0))
        if room is not None:
            node = _reflowed(node, room)
        size = node.get("size") or {}
        size = (float(size.get("width", 0) or 0), float(size.get("height", 0) or 0))
        position = value(node, "Position", node.get("position") or {})
        scale = value(node, "Scale", node.get("scale") or {})
        turn = value(node, "RotationSkew", node.get("rotationSkew") or {})
        anchor = node.get("anchorPoint") or {}
        opacity = value(node, "Alpha", node.get("alpha", 255))
        visible = value(node, "VisibleForFrame", node.get("visible", True))
        if node.get("classname") == "Particle":
            visible = visible and value(node, "ActiveForFrame", True)
        flip = (bool(node.get("flipX")), bool(node.get("flipY")))
        here = f"{path}/{node.get('name')}" if path else str(node.get("name"))
        if scales and here in scales:
            scale = {"x": scales[here], "y": scales[here]}
        if flip != (False, False) and node.get("classname") == "ImageView":
            # a cocos widget flips by a negative scale, so about its anchor (a sprite flips in its own box)
            scale = {"x": scale.get("x", 1) * (-1 if flip[0] else 1), "y": scale.get("y", 1) * (-1 if flip[1] else 1)}
            flip = (False, False)
        matrix = parent @ _local(
            (position.get("x", 0), position.get("y", 0)),
            turn.get("x", 0) if isinstance(turn, dict) else 0,
            (scale.get("x", 1), scale.get("y", 1)),
            (anchor.get("x", 0), anchor.get("y", 0)),
            size,
        )
        details = node.get("details") or {}
        picture = _short(details.get("resource") or details.get("fileData") or details.get("backGroundImageData"))
        colour = node.get("color") or {}
        alpha = alpha * (float(opacity if isinstance(opacity, (int, float)) else 255) / 255.0)
        shown = shown and bool(visible)
        entry = Placed(
            str(node.get("name")), here, str(node.get("classname")), matrix, size, picture, shown, alpha,
            (colour.get("r", 255), colour.get("g", 255), colour.get("b", 255)), flip,
        )
        resource = details.get("resource") or {}
        if node.get("classname") == "Particle" and isinstance(resource, dict) and resource.get("path"):
            entry.source = "ui\\" + resource["path"].replace("/", "\\")
        entry.material = materials.get(node.get("actionTag", 0))
        if node.get("classname") == "Text":
            entry.font = float(details.get("fontSize") or 0)
            entry.title = "title" in str((details.get("fontResource") or {}).get("path") or "").lower()
            entry.align = int(details.get("horizontalAlignment") or 0)
        if details.get("scale9Enabled") and details.get("capInsets"):
            cap = details["capInsets"]
            entry.caps = tuple(float(cap.get(k) or 0) for k in ("x", "y", "width", "height"))
        placed.append(entry)
        if expand and node.get("classname") == "ProjectNode" and details.get("projectFile"):
            inner_name = details["projectFile"].rsplit(".", 1)[0]
            for inner in read_layout(index, inner_name, clip, frames, _depth + 1, cache):
                inner.matrix = matrix @ inner.matrix
                inner.path = f"{here}/{inner.path}"
                inner.alpha *= alpha
                inner.visible = inner.visible and shown
                placed.append(inner)
        for child in node.get("children") or []:
            walk(child, matrix, here, alpha, shown, size if size != own else None)

    root = layout.get("root") or {}
    if screen is not None:
        size = root.get("size") or {}
        root = {**root, "size": {"width": float(screen[0]), "height": float(screen[1])}}
        fitted = (float(screen[0]), float(screen[1]))
        if (float(size.get("width") or 0), float(size.get("height") or 0)) != fitted:
            place = Placed(str(root.get("name")), str(root.get("name")), str(root.get("classname")), np.eye(3), fitted,
                           None, True, 1.0, (255, 255, 255))
            placed.append(place)
            for child in root.get("children") or []:
                walk(child, np.eye(3), place.path, 1.0, True, fitted)
            return placed
    walk(root, np.eye(3), "", 1.0, True)
    return placed


def embed(host: Placed, inner: list[Placed]) -> list[Placed]:
    """An embedded layout's nodes (read on their own) placed in their host ProjectNode, as read_layout does."""
    from dataclasses import replace

    return [replace(p, matrix=host.matrix @ p.matrix, path=f"{host.path}/{p.path}", alpha=p.alpha * host.alpha,
                    visible=p.visible and host.visible) for p in inner]


def find(placed: list[Placed], path_end: str) -> Placed | None:
    """The first node whose path ends with path_end ('clue_select/node_ui/img_ui')."""
    for entry in placed:
        if entry.path == path_end or entry.path.endswith("/" + path_end):
            return entry
    return None
