"""
Read HPMA pose cues and the effect definitions they reference.

Contributed by Cindy-Master (pull request 4 of tokkiloid/NeoXtractor-HPMA-check); changed here to read the rig
through accessory_sockets.rig_root. See NOTICE.md.
"""
from __future__ import annotations

import ntpath
import re
import struct
import xml.etree.ElementTree as ET

import numpy as np

from core.mesh_converter.character_anim import RIGS
from core.npk.accessory_sockets import Sockets, rig_root
from core.npk.game_xml import parse, reader
from core.npk.stage_export import clean_asset_path

_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?", re.I)
_ASSET = re.compile(r"\.(?:sfx|spr|trk|mesh|gim|png|dds|tga|jpe?g|bmp|ktx|pvr|astc|spx|fx)$", re.I)
_MIRROR = np.diag([-1.0, 1.0, 1.0, 1.0])


def _xml(data):
    return parse(data) if data else None


def _value(text):
    text = text.strip()
    if _NUMBER.fullmatch(text):
        return float(text) if "." in text or "e" in text.lower() else int(text)
    if text.startswith("[") and text.endswith("]"):
        items = [part.strip() for part in text[1:-1].split(",") if part.strip()]
        if all(_NUMBER.fullmatch(part) for part in items):
            return [float(part) for part in items]
    if text in ("true", "false"):
        return text == "true"
    return clean_asset_path(text) if _ASSET.search(text) else text


def effect_tree(element, assets):
    """Serialize typed parameters, keyframes and children without evaluating the effect."""
    attrs = {key: _value(value) for key, value in element.attrib.items()}
    for value in attrs.values():
        if isinstance(value, str) and _ASSET.search(value):
            assets.add(value)
    node = {"t": element.tag, "a": attrs}
    frames, children = [], []
    for child in element:
        if child.tag == "Frame" and child.get("Time") is not None:
            value = _value(child.get("Value") or "0")
            frames.append([float(child.get("Time")), *(value if isinstance(value, list) else [value])])
        elif child.tag == "Frame" and child.get("Vertices") is not None:
            frames.append(_value(child.get("Vertices")))
        else:
            children.append(effect_tree(child, assets))
    if frames:
        node["k"] = frames
    if children:
        node["c"] = children
    return node


def annotation_times(root):
    """Animation events in seconds from the start of the authored clip."""
    times = {}
    if root is None:
        return times
    prop = root.find("Property")
    start = float(prop.get("StartTime", "0")) if prop is not None else 0.0
    for frame in root.iterfind("Annotation/Track/KeyFrame"):
        event, time = frame.get("Value"), frame.get("Time")
        if event and time is not None:
            times.setdefault(event, []).append(max(0.0, float(time) - start))
    return times


def piece_event_times(read, gim, root, clip):
    """
    The events of a piece's own animation for a clip ({event: [seconds]}, as annotation_times), found through the
    clip list its .gim (root) names; {} when it has none. read(path) -> bytes or None.
    """
    named = root.find("AnimationConfigFile/FileName")
    value = named.get("Value") if named is not None else None
    config = ntpath.normpath(ntpath.join(ntpath.dirname(gim), value.replace("/", "\\"))) if value else (
        gim.rsplit(".", 1)[0] + ".animconfig")
    try:
        clips = _xml(read(config))
        file = next((node.get("FileName") for node in clips.iter("Animation")
                     if (node.get("Name") or "").lower() == clip.lower()), None) if clips is not None else None
        if not file:
            return {}
        path = ntpath.normpath(ntpath.join(ntpath.dirname(config), file.replace("/", "\\")))
        return annotation_times(_xml(read(path.rsplit(".", 1)[0] + ".animation")))
    except (ET.ParseError, ValueError):
        return {}


def sampled_track(data):
    """Read an NTRK path in authored coordinates. Time samples are stored in ms."""
    if not data.startswith(b"NTRK"):
        raise ValueError("Not an NTRK resource")
    count = struct.unpack_from("<H", data, 48)[0]
    time_end = 50 + 4 * count
    times = struct.unpack_from(f"<{count}f", data, 50)
    cursor = time_end + 6
    positions = struct.unpack_from(f"<{3 * count}f", data, cursor)
    rotations = None
    if data[time_end + 3] == 1:
        cursor += 12 * count
        rot = struct.unpack_from(f"<{4 * count}f", data, cursor)
        rotations = [rot[i:i + 4] for i in range(0, len(rot), 4)]
    return {"times": [value / 1000 for value in times],
            "positions": [positions[i:i + 3] for i in range(0, len(positions), 3)], "rotations": rotations}


def pose_effects(index, sex, clips):
    """Extract effect cues, typed .sfx trees and sampled paths from the local packs."""
    read = reader(index)
    rig = rig_root(index, sex)  # read once and shared
    if rig is None:
        raise ValueError(f"Character rig could not be read for {sex}.")
    triggers = {action.tag.lower(): action for action in rig.findall("Triggers/*")}
    sockets = Sockets(index, None).sockets(sex)
    bindings = {socket.get("Name"): socket.get("BindType") for socket in rig.findall("Sockets/*")}
    cues, missing_events, paths = [], [], set()
    for clip in clips:
        action = triggers.get(clip.lower())
        if action is None:
            continue
        animation = f"{RIGS[sex]['folder']}\\{clip}.animation"
        times = annotation_times(_xml(read(animation)))
        for step in action:
            event = step.tag if step.tag != "trigger" else "start"
            at = times.get(event, [0.0] if event == "start" else [])
            for trigger in step.iter("trigger"):
                path = clean_asset_path(trigger.get("ObjectFileName") or "")
                if trigger.get("Type") != "2" or not path.endswith(".sfx") or trigger.get("EnableInGame") == "false":
                    continue
                if not at:
                    item = {"clip": clip, "event": event, "file": path}
                    if item not in missing_events:
                        missing_events.append(item)
                    continue
                socket = trigger.get("SocketName") or ""
                bone, matrix = sockets.get(socket, ("biped", np.eye(4)))
                raw_bind = bindings.get(socket)
                bind = int(raw_bind) if raw_bind and raw_bind.lstrip("-").isdigit() else None
                cue = {"clip": clip, "file": path, "event": event, "at": at, "socket": socket,
                       "bone": bone, "bind": bind, "matrix": (_MIRROR @ matrix.T).T.reshape(-1).tolist(),
                       "spark": trigger.get("Spark") or "Start", "respond": trigger.get("AnimStoppedRespond") == "true"}
                if cue not in cues:
                    cues.append(cue)
                paths.add(path)

    effects, tracks, dependencies, missing = {}, {}, set(), set()
    while paths:
        path = paths.pop()
        if path in effects or path in missing:
            continue
        try:
            root = _xml(read(path))
            if root is None:
                missing.add(path)
                continue
            assets = set()
            effects[path] = effect_tree(root, assets)
            dependencies.update(assets)
            paths.update(value for value in assets if value.endswith(".sfx"))
        except (ET.ParseError, ValueError):
            missing.add(path)
    for path in sorted(value for value in dependencies if value.endswith(".trk")):
        data = read(path)
        if data:
            try:
                tracks[path] = sampled_track(data)
                continue
            except (ValueError, struct.error):
                pass
        missing.add(path)
    return {"version": 1, "format": "neox-vfx-source", "sex": sex, "clips": clips, "cues": cues,
            "effects": dict(sorted(effects.items())), "tracks": tracks, "dependencies": sorted(dependencies),
            "missingResources": sorted(missing), "unresolvedCues": missing_events}
