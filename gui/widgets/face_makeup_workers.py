"""
Main Character Creator background work: loading the game data, sprites, icons and pieces off the UI thread, and
the export job.
"""

from __future__ import annotations

import ntpath
import os
import re
from PySide6 import QtCore
from core import language
from core.logger import get_logger
from core.npk import game_pack
from gui.widgets.face_makeup_data import (  # noqa: F401
    _hair_data,
    _library,
    _wardrobe,
    _wardrobe_choice,
    bake_hair,
    choice_key,
    dress_face_items,
    dress_hair_items,
    dress_wardrobe_items,
    face_presets,
    is_separate_prop,
    load_face_items,
    load_hair_items,
    load_pose_clip,
    load_pose_props,
    nested_items,
    load_wardrobe_items,
    offered_shapes,
    not_brought,
    on_socket,
    pose_items,
    prop_key,
    poses,
    skin_icons,
    write_props,
)
from gui.widgets.face_makeup_widgets import (  # noqa: F401
    LOOSE_SPRITES,
    RARITY_GEM_FOLDER,
    RARITY_GEMS,
    SKIN_SPRITE_PREFIX,
    TILE_ICON_PIXELS,
    UI_SHEETS,
    UI_SPRITES,
)


class _Signals(QtCore.QObject):
    loaded = QtCore.Signal(object, str)
    icons = QtCore.Signal(object)
    baked = QtCore.Signal(int, object, object, str)
    meshes = QtCore.Signal(object, object, str)
    hair = QtCore.Signal(object, object, str)
    part = QtCore.Signal(object, object, str)
    item_icons = QtCore.Signal(object)
    ui_sprites = QtCore.Signal(object)
    pose = QtCore.Signal(object, object, str)
    stage = QtCore.Signal(str, object)
    tap = QtCore.Signal(object)
    pointers = QtCore.Signal(object)


OPENING_WAIT = 2.5  # seconds the loading waits for the window's opening animation, at most


def make_lists(game, library, faces, files) -> dict:
    """Everything the lists show, from the game's tables and files."""
    options = {sex: library.options(sex) for sex in ("male", "female")}
    options["hair"] = _hair_data(game, library)
    options["wardrobe"] = _wardrobe(library, options["hair"]["links"])
    options["shapes"] = offered_shapes(library)
    options["presets"] = face_presets(library, faces, files)
    options["skin_icons"] = skin_icons(library)
    options["poses"] = poses(library)
    return options


KEPT_LISTS = "creator"  # their name in a game_pack


def lists_to_keep(library, options) -> tuple:
    """(what to keep for kept_lists, its stand-ins): the lists, and what the library read to make them."""
    stand_ins = (("library", library), ("index", library.index), ("tables", library.tables))
    left_out = ("index", "tables", "read_options", "_images")
    return (options, {k: v for k, v in vars(library).items() if k not in left_out}), stand_ins


def kept_lists(library, game, stamp=None) -> dict | None:
    """make_lists' result finished, from the game_pack or from the last start; None when it isn't kept."""
    from core.npk import game_tables
    from gui.widgets import kept_files

    stand_ins = (("library", library), ("index", library.index), ("tables", library.tables))
    kept = library.index.kept(KEPT_LISTS, stand_ins) or kept_files.lists(stamp, stand_ins, library.tables)
    if kept is None:
        return None
    options, state = kept
    vars(library).update(state)
    for table in library._rows:  # the tables' own rows, not a second copy
        library._rows[table] = library.tables.keyed_rows(table)
    if options["hair"]["links"]:
        game_tables.remember_links(game, options["hair"]["links"])
    return options


def open_packs(library, options) -> None:
    """Open the packs a character is read from ahead of time, so that the window doesn't wait for them."""
    from PIL import Image

    Image.preinit()
    for folder in {preset["key"].split("|", 1)[0] for preset in options["presets"]}:
        for _number, _label, base, _tint in library.skins(folder)[:1]:
            library.index.locate(base)


def _load(game, signals, read_options=None, opened=None):
    from gui.widgets import kept_files

    finished = game_pack.is_pack(game)  # its lists are ready so soon that they don't hold the animation up
    if opened is not None and not finished:
        opened.wait(OPENING_WAIT)
    try:
        library, faces, files = _library(game, read_options)
        stamp = kept_files.stamp(library.index, language.current())  # they hold the items' names
        options, new = kept_lists(library, game, stamp), None
        if options is not None:
            open_packs(library, options)
        else:
            options = make_lists(game, library, faces, files)
            new = kept_files.pack_lists(*lists_to_keep(library, options), library.tables) if stamp else None
        payload, error = (library, faces, files, options), ""
    except Exception as exc:
        payload, error, new = None, str(exc), None
    if opened is not None and finished:
        opened.wait(OPENING_WAIT)
    try:
        signals.loaded.emit(payload, error)
    except RuntimeError:
        pass
    if new:
        kept_files.keep_lists(stamp, new)


def read_sheet_sprites(index, keep, wanted=None, sheets=UI_SHEETS) -> dict:
    """
    Sprites cut from the UI sheets (sheets) whose names keep(name) accepts, name -> PIL image; wanted: the names
    sought, to stop once all are found.
    """
    import io
    import plistlib
    from PIL import Image

    sprites = {}
    for stem in sheets:
        if wanted is not None and all(name in sprites for name in wanted):
            break
        try:
            data = index.read(stem + ".dds")
            atlas = Image.open(io.BytesIO(data[0] if isinstance(data, tuple) else data)).convert("RGBA")
            plist = index.read(stem + ".plist")
            frames = plistlib.loads(plist[0] if isinstance(plist, tuple) else plist).get("frames", {})
        except Exception:
            get_logger().debug("Could not read the sprite sheet %s", stem, exc_info=True)
            continue
        for name, info in frames.items():
            short = name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            if not keep(short) or short in sprites:
                continue
            try:
                x, y, w, h = (
                    int(float(v)) for v in re.findall(r"-?\d+(?:\.\d+)?", info.get("frame") or info.get("textureRect"))
                )
                rotated = info.get("rotated") or info.get("textureRotated")
                sprite = atlas.crop((x, y, x + (h if rotated else w), y + (w if rotated else h)))
                sprites[short] = sprite.rotate(90, expand=True) if rotated else sprite
            except Exception:
                get_logger().debug("Skipping a sprite with an unreadable frame in %s", stem, exc_info=True)
                continue
    return sprites


def read_loose_sprites(index, loose: dict, sprites: dict) -> dict:
    """Pictures of their own (name -> path without extension, .dds or .png) added to sprites as PIL images."""
    import io
    from PIL import Image

    for name, stem in loose.items():
        for extension in (".dds", ".png"):
            try:
                data = index.read(stem + extension)
                if data:
                    sprites[name] = Image.open(io.BytesIO(data[0] if isinstance(data, tuple) else data)).convert("RGBA")
                    break
            except Exception:
                get_logger().debug("Could not read the sprite image %s", stem, exc_info=True)
                continue
    return sprites


def _load_ui_sprites(index, signals, opened=None):
    """The wardrobe screen's own sprites (slot icons, round frames, buttons): the kept ones, or cut from UI.npk."""
    import io
    from PIL import Image
    from gui.widgets import kept_files

    stamp = kept_files.stamp(index, (sorted(UI_SPRITES), sorted(LOOSE_SPRITES.items()), UI_SHEETS))
    kept = kept_files.sprites(stamp)
    if kept:
        signals.ui_sprites.emit(kept)
        if opened is not None:
            opened.wait(OPENING_WAIT)
        return
    sprites = read_sheet_sprites(index, lambda short: short in UI_SPRITES or short.startswith(SKIN_SPRITE_PREFIX))
    loose = {name: RARITY_GEM_FOLDER + name for name in RARITY_GEMS.values()}  # the filter's rarity gems
    loose.update(LOOSE_SPRITES)
    read_loose_sprites(index, loose, sprites)
    try:
        signals.ui_sprites.emit(dict(sprites))  # rail icons, buttons, discs: show them right away
    except RuntimeError:
        return
    if opened is not None:
        opened.wait(OPENING_WAIT)
    shown, sprites = sprites, {}
    for path in index.manifest():  # skin tone icons (image\\face\\skins\\icon_fuse_N)
        lower = path.lower()
        if lower.startswith("image\\face\\skins\\icon_fuse_") and lower.endswith((".dds", ".png")):
            try:
                data = index.read(path)
                sprites[path.rsplit("\\", 1)[-1].rsplit(".", 1)[0]] = Image.open(
                    io.BytesIO(data[0] if isinstance(data, tuple) else data)
                ).convert("RGBA")
            except Exception:
                get_logger().debug("Could not read the icon %s", path, exc_info=True)
                continue
    try:
        signals.ui_sprites.emit(dict(sprites))
    except RuntimeError:
        pass
    kept_files.keep_sprites(stamp, {**shown, **sprites})


def _load_ui_sprites_early(game, signals, opened=None):
    """The UI sprites as soon as the window opens: they need only the pack index, not the game data."""
    from gui.widgets.character_anim_export import _index
    from gui.widgets.creator_pointer import load_pointers_worker
    from gui.widgets.creator_switch import load_tap_worker

    try:
        index = _index(game)
        _load_ui_sprites(index, signals, opened)
        load_tap_worker(index, signals)
    except Exception:
        get_logger().exception("Could not load the creator's UI sprites")
        try:
            signals.ui_sprites.emit({})  # the window opens without them
        except RuntimeError:
            return
    load_pointers_worker(game, signals)


def _load_icons(library, options, signals):
    from gui.widgets.scene_render import pil_to_qimage

    icons = {}
    for sex_key, per_sex in options.items():
        if sex_key not in ("male", "female") or not isinstance(per_sex, dict):
            continue
        for items in per_sex.values():
            for option in items:
                try:
                    image = library.icon(option)
                except Exception:
                    image = None
                if image is not None:
                    image = image.convert("RGBA")
                    image.thumbnail((TILE_ICON_PIXELS, TILE_ICON_PIXELS))
                    icons[(option.kind, option.id)] = pil_to_qimage(image)
    try:
        signals.icons.emit(icons)
    except RuntimeError:
        pass


def _load_item_icons(index, paths, signals):
    """Item icons (image/clothes/*.png) as small QImages, sent in batches as they decode."""
    from core.npk.stage_export import decode_texture
    from gui.widgets.scene_render import pil_to_qimage

    batch = {}
    for number, path in enumerate(paths):
        try:
            found = index.read(path.replace("/", "\\"))
            image = decode_texture(found[0]).convert("RGBA") if found else None
        except Exception:
            image = None
        if image is not None:
            image.thumbnail((TILE_ICON_PIXELS, TILE_ICON_PIXELS))
            batch[path] = pil_to_qimage(image)
        if len(batch) >= 60 or number == len(paths) - 1:
            try:
                signals.item_icons.emit(batch)
            except RuntimeError:
                return
            batch = {}


def _load_part_worker(library, path, texture, sockets, signals, sex=None, key=None):
    report: list[str] = []
    try:
        items, error = load_wardrobe_items(library, path, report, texture, sockets, sex), ""
    except Exception as exc:
        get_logger().exception("Main Character Creator: loading %s failed", path)  # the traceback, in the console
        items, error = None, str(exc)
    try:
        signals.part.emit(key or choice_key(path, texture), items, error)
    except RuntimeError:
        pass


def _load_pose_worker(library, key, signals, props=(), files=()):
    """
    key: (sex, clip name) of a standing pose, and the body it plays on when that is the other sex's; props, files: its
    own props (attachment ids, model files).
    """
    report: list[str] = []
    try:
        loaded, error = {"clip": load_pose_clip(library, *key), "props": []}, ""
        loaded["props"] = load_pose_props(library, key[0], props, report, files, *key[2:])
        error = "; ".join(report)
    except Exception as exc:
        loaded, error = {"clip": None, "props": []}, str(exc)
    try:
        signals.pose.emit(key, loaded, error)
    except RuntimeError:
        pass


def _load_hair_worker(library, path, signals):
    report: list[str] = []
    try:
        items, error = load_hair_items(library, path, report), ""
    except Exception as exc:
        items, error = None, str(exc)
    try:
        signals.hair.emit(path, items, error)
    except RuntimeError:
        pass


def _load_meshes_worker(library, key, mesh_paths, files, shape_path, signals):
    report: list[str] = []
    try:
        items, error = load_face_items(library, mesh_paths, files, shape_path, report), ""
    except Exception as exc:
        items, error = None, str(exc)
    try:
        signals.meshes.emit(key, items, error)
    except RuntimeError:
        pass


def _bake_worker(generation, library, folder, sex, look, side, face_texture, hair_data, hair_choice, signals):
    notes: list[str] = []
    try:
        image = library.bake(folder, sex, look, base_texture=face_texture, side=side, report=notes)
        split = library.needs_split(look, folder, sex)
        info = {
            "split": split,
            "notes": notes,
            "eye": library.bake_eyes(look, notes),
            "eyebrow": library.bake_eyebrow(folder, sex, look, notes),
        }
        info["ghost"] = look.ghost
        info["hair"] = bake_hair(hair_data, hair_choice, notes)
        info["hair_of"] = hair_choice[0]["folder"] if hair_choice else None  # the hairstyle that texture is for
        if split:
            info["sides"] = {
                s: (image if s == side else library.bake(folder, sex, look, base_texture=face_texture, side=s))
                for s in ("left", "right")
            }
        else:
            info["sides"] = {None: image}
        result = (generation, image, info, "")
    except Exception as exc:
        result = (generation, None, {}, f"Could not bake this look: {exc}")
    try:
        signals.baked.emit(*result)
    except RuntimeError:
        pass


def _pose_animation(library, sex: str, pose, body_paths: list[str], report: list, shape=None, emote=None):
    """
    The playing pose as a clip for the FBX, or None. In body size II it is played in that body on the size I
    pieces, as the creator's 3D view (and the game) does. emote: whose version of the pose plays (default: sex's).
    """
    if not pose or not pose[0]:
        return None
    try:
        clip = load_pose_clip(library, emote or sex, pose[0], sex)
    except Exception as exc:
        report.append(f"The pose {pose[0]} could not be read, so the FBX has no animation: {exc}")
        return None
    from gui.widgets.character_exports import body_size_adult

    from core.mesh_converter import body_size

    adult, shape = body_size_adult(), body_size.clean_shape(shape)
    if clip is None or not (adult or shape or body_size.head_moves(body_paths)):
        return clip
    deformer, _source = body_size.deformer_for(
        lambda p: (library.index.read(p) or (None,))[0], body_paths, report, shape, adult
    )
    return deformer.posed(clip) if deformer is not None else clip


def export_face(
    parent,
    library,
    folder,
    mesh_paths,
    hair_data,
    hair_choice,
    hair_path,
    wardrobe_paths,
    files,
    sex,
    look,
    shape_path,
    face_texture,
    fmt,
    hidden=(),
    pose=None,
    body_shape=None,
    outfit_dyes=None,
    played=None,
    emote=None,
):
    """
    Write <output>/model.<fmt>: face (with eyes, lashes, eyebrows) with the makeup baked in, hair, outfit and
    accessories; its extra pictures and effects go to model_textures. pose: (clip, wand shown, prop ids, prop files) of
    the playing pose, whose props come along; an FBX also carries it as its animation. played: {prop_key: clip} of the
    props, the pet and the owl; with it a PMX or FBX gets the pose's props as files of their own, in props. emote: whose
    version of the pose plays, when not sex's (emote_sex).
    """
    from gui.widgets.character_exports import start_export

    face = folder.rsplit("\\", 1)[-1]

    def build(progress, cancelled, report, target):
        from core.mesh_converter import model_export

        writer = model_export.WRITERS[fmt]
        items = load_face_items(library, mesh_paths, files, shape_path, report, progress, cancelled)
        progress("Baking the makeup…", len(mesh_paths), len(mesh_paths) + 2)
        notes: list[str] = []
        split = library.needs_split(look, folder, sex)
        sides = ("left", "right") if split else (None,)
        baked = {
            side: library.bake(folder, sex, look, base_texture=face_texture, side=side, report=notes) for side in sides
        }
        eye = library.bake_eyes(look, notes)
        brow = library.bake_eyebrow(folder, sex, look, notes)
        report.extend(dict.fromkeys(notes))
        output, eye_meshes = dress_face_items(library, items, sex, face, look, baked, eye, brow)
        if hair_choice:
            hair = hair_choice[0]
            dyed = bake_hair(hair_data, hair_choice, notes)
            output += dress_hair_items(
                load_hair_items(library, hair_path or hair["mesh"], report), hair, dyed, library, sex
            )
            if dyed is not None:
                dyed.save(os.path.join(target, f"{ntpath.basename(hair['folder'])}_dyed.png"))
            report.extend(dict.fromkeys(n for n in notes if n.startswith("Hair dye")))
        for side, image in baked.items():
            image.save(os.path.join(target, f"{face}_makeup{'_' + side if side else ''}.png"))
        if isinstance(eye, tuple):
            eye[0].save(os.path.join(target, f"{face}_makeup_eye.png"))
            eye[1].save(os.path.join(target, f"{face}_makeup_eye_r.png"))
        elif eye is not None:
            eye.save(os.path.join(target, f"{face}_makeup_eye.png"))
        if brow is not None:
            brow.save(os.path.join(target, f"{face}_makeup_eyebrow.png"))
            if not eye_meshes:
                report.append(
                    "This face draws its eyes on the face texture (no separate eye meshes), "
                    "so the eye type and colour are not applied to it."
                )
        skin = baked.get(None) or baked.get("left")
        choices = [_wardrobe_choice(c) for c in wardrobe_paths]
        for path, texture, sockets in choices:
            if cancelled():
                raise InterruptedError
            progress(f"Loading {ntpath.basename(path)}", len(mesh_paths), len(mesh_paths) + 2)
            pieces = dress_wardrobe_items(load_wardrobe_items(library, path, report, texture, sockets, sex), skin, sex,
                                          library, look.skin, look.ghost)
            if outfit_dyes:  # a mythic outfit's dye, baked into its texture
                from gui.widgets.face_makeup_data import dye_outfit_items, outfit_dye_key

                dye = outfit_dyes.get(outfit_dye_key(library, path, texture))
                pieces = dye_outfit_items(library, pieces, path, dye, texture=texture)
            output += [
                dict(item, path=item.get("path") or (None if item.get("body_piece") else path))  # as the Creator's
                for item in pieces
            ]
        if pose is not None:
            clip, wand, props, prop_files = pose
            output = pose_items(output, clip, wand)
            brought = load_pose_props(library, emote or sex, props, report, prop_files, sex)
            output += [dict(item, pose_prop=True) for item in not_brought(brought, output)]
        for item in list(output):  # what the shown pieces carry, as the Creator's _nested_props
            hung = item.get("attach") or on_socket(item)
            if hung and not (item.get("owl") or item.get("pet") or item.get("name") in hidden):
                output += nested_items(library, item)
        from gui.widgets.character_exports import with_body_size
        from core.npk.accessory_sockets import apply_bind_offsets, snap_brooches

        worn = [hair_choice[0].get("mesh") if hair_choice and isinstance(hair_choice[0], dict) else None] + [
            c[0] for c in choices if "\\clothes\\" in c[0].lower()
        ]
        output = apply_bind_offsets(library, output, worn)
        output = snap_brooches(library, output)  # brooches rest on the clothes, as the Creator shows them
        own = played or {}
        alone = [
            item for item in output
            if fmt in ("pmx", "fbx") and is_separate_prop(item) and own.get(prop_key(item)) is not None
        ]
        apart = {id(item) for item in alone}
        output = [item for item in output if id(item) not in apart]
        alone = [dict(item, animation=own[prop_key(item)]) for item in alone if item.get("name") not in hidden]
        body_paths = [c[0] for c in choices] + [os.path.join(folder, face + ".mesh")]
        clip = _pose_animation(library, sex, pose, body_paths, report, body_shape, emote) if fmt == "fbx" else None
        if clip is None:
            output = with_body_size(library.index, output, body_paths, report, body_shape)
        else:  # the pose's own body size (see _pose_animation): the pieces stay as they are
            output = [
                dict(item, animation=own.get(prop_key(item), clip)) if item["mesh"].has_bones else item
                for item in output
            ]
        hidden_names = set(hidden)  # pieces hidden in the creator's Layers box
        output = [item for item in output if item.get("name") not in hidden_names]
        progress(f"Writing model.{fmt}", len(mesh_paths) + 1, len(mesh_paths) + 2)
        written = writer(output, os.path.join(target, f"model.{fmt}"))
        if alone:
            write_props(library, alone, os.path.join(target, "props"), "fbx" if fmt == "fbx" else "", report)
        from gui.widgets.face_makeup_data import (
            save_flow_effects, save_flow_textures, save_lens_effects, save_mmd_shading,
        )

        if fmt == "pmx":  # the game's shading for MME, and ray-mmd materials, with their own pictures
            save_mmd_shading(library, output, os.path.join(target, "model.pmx"), folder, sex, look, report)
            save_lens_effects(library, output, os.path.join(target, "model_textures"), report)
            save_flow_effects(library, output, os.path.join(target, "model_textures"), report)
        else:
            save_flow_textures(library, output, os.path.join(target, "model_textures"), report)
        return f"{written}"

    start_export(parent, f"each:{fmt}", f"{face}_makeup", build)
