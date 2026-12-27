"""
Main Character Creator data, without Qt: the game's face folders, hair dye, wardrobe lists (outfits, recolours,
socket attachments), face presets, and loading / dressing the pieces for the 3D view and the export.
"""

from __future__ import annotations

import ntpath
import os
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from core.caches import Bounded, cache_of
from core.logger import get_logger
from core.npk.game_xml import gim_mesh, reader
from core.npk.cartoon_shading import with_lens, with_settings
from core.npk.sfx_effects import animated_models  # noqa: F401  (its old home)

BODY_FOLDERS = ("model\\character\\appearance\\boy\\high\\body\\", "model\\character\\appearance\\girl\\high\\body\\")


KINDS = (
    ("eyeshadow", "Eyeshadow"),
    ("blush", "Blush / face decal"),
    ("lips", "Lip colour"),
    ("eyebrow", "Eyebrow colour"),
    ("eyetype", "Eye type (iris)"),
    ("eyecolor", "Eye colour"),
)


FACE_TEXTURE = re.compile(r"^(male|female)_body_\d+(_\d+)?$")


_LIBRARY: dict[str, object] = {}


_LOCK = threading.Lock()


def release_caches() -> None:
    """Drop what the creator keeps between windows (game data, trimmed meshes): called when the last one closes."""
    import gc

    with _LOCK:
        for cache in (_LIBRARY, _HALVES, _PUPIL_MODELS, _FACE_SOCKETS):
            cache.clear()
    gc.collect()


def _library(game, options=None):
    """(MakeupLibrary, face folders {folder: [mesh paths]}, files {folder: [all files]}), built once per game."""
    from core.npk.face_makeup import MakeupLibrary
    from core.npk.game_tables import RootTables
    from core.npk.stage_export import read_options_for
    from gui.widgets.character_anim_export import _index

    options = options or read_options_for(None)
    with _LOCK:
        key = str(game)
        if key not in _LIBRARY:
            index = _index(game, options)
            library = MakeupLibrary(index, RootTables(game, options))
            library.read_options = options
            files: dict[str, list[str]] = {}
            for path in index.manifest():
                lower = path.lower()
                if lower.startswith(BODY_FOLDERS):
                    folder = path.rsplit("\\", 1)[0]
                    if folder.count("\\") == 6:  # ...\body\<face>\file
                        files.setdefault(folder, []).append(path)
            faces = {
                folder: sorted(p for p in paths if p.lower().endswith(".mesh"))
                for folder, paths in files.items()
                if re.search(r"_body_\d+$", folder.lower()) and any(p.lower().endswith(".mesh") for p in paths)
            }
            _LIBRARY.clear()
            _LIBRARY[key] = (library, dict(sorted(faces.items(), key=lambda kv: _face_sort(kv[0]))), files)
        return _LIBRARY[key]


def _face_sort(folder):
    name = folder.rsplit("\\", 1)[-1]
    match = re.search(r"(\d+)$", name)
    return (0 if name.startswith("male") else 1, int(match.group(1)) if match else 0)


def _hair_data(game, library):
    """Hairstyles with their English names (dyeable ones, then basic ones with preset colours) and the dyes."""
    from core.npk import game_tables, hair_dye
    from core.npk.stage_export import read_options_for

    dye = hair_dye.HairDye(library.index, library.tables)
    hairs = [dict(h) for h in dye.hairs()]
    try:
        links = game_tables.mesh_links(
            game,
            getattr(library, "read_options", None) or read_options_for(None),
            lambda path: (library.index.read(path) or (None,))[0],
        )
    except Exception:
        links = {}
    for hair in hairs:
        link = game_tables.link_for(links, hair["mesh"]) if links else None
        stem = hair["folder"].rsplit("\\", 1)[-1]
        hair["name"] = f"{link['name']}  ·  {stem}" if link and link.get("name") else stem
        item = library.tables.keyed_rows("item").get(link.get("item")) if link and link.get("name") else None
        hair["local"] = game_tables.local_name(library.tables, item, stem) if item else None
        hair["icon"] = link.get("icon") if link else None
        hair["rarity"] = game_tables.item_rarity(library.tables, link.get("item")) if link else None
        hair["traits"] = game_tables.item_traits(library.tables, link.get("item")) if link else ()
        hair["tags"] = game_tables.item_tags(library.tables, link.get("item")) if link else ()
    hairs += _basic_hairs(library, {hair["folder"].lower() for hair in hairs})
    hairs.sort(key=lambda h: h["folder"].lower())
    return {"dye": dye, "hairs": hairs, "colors": dye.colors(), "originals": {}, "links": links}


def mvar_texture(library, gim: str, number, cache: dict | None = None) -> str | None:
    """The base texture (uniform_Tex0) of material variant `number` in the .mvar next to the model."""
    import json

    cache = cache if cache is not None else {}
    mvar = gim.rsplit(".", 1)[0] + ".mvar"
    if mvar not in cache:
        cache[mvar] = None
        found = library.index.read(mvar)
        if found is not None:
            try:
                cache[mvar] = json.loads(found[0].decode("utf-8"))
            except ValueError:
                pass
    for material in (cache[mvar] or {}).values():
        if not isinstance(material, dict):
            continue
        columns = [
            column[1] if isinstance(column, list) and len(column) > 1 else "" for column in material.get("columns", [])
        ]
        if "uniform_Tex0" not in columns:
            continue
        variant = material.get("variants", {}).get(str(number))
        values = variant[1] if isinstance(variant, list) and len(variant) > 1 else {}
        path = values.get(str(columns.index("uniform_Tex0"))) if isinstance(values, dict) else None
        if isinstance(path, str) and path:
            return path.replace("/", "\\")
    return None


def _basic_hairs(library, listed) -> list[dict]:
    """
    The basic (not dyeable) hairstyles from color_hair: each style's colour items give its presets, a model per
    colour (<folder>_NN.gim) or a texture on one model. qs / rs stay None.
    """
    from core.npk import game_tables

    try:
        tables = library.tables
        styles, items, dresses = (tables.keyed_rows(name) for name in ("color_hair", "item", "role_dress"))
        english = {
            key: row.get("text_en", "")
            for key, row in tables.keyed_rows("item_text_os_en").items()
            if isinstance(row, dict)
        }
    except Exception:
        return []
    found, mvar_cache = [], {}
    for style_id, style in sorted(styles.items(), key=lambda kv: str(kv[0])):
        item = items.get(style_id)
        colours = [items.get(c) for c in (style.get("color_hair_items") or ()) if isinstance(style, dict)]
        dress = next(
            (
                dresses.get(c.get("mini_type"))
                for c in colours
                if isinstance(c, dict) and isinstance(dresses.get(c.get("mini_type")), dict)
            ),
            None,
        )
        if not isinstance(item, dict) or not dress or not dress.get("model"):
            continue
        gim = dress["model"].replace("/", "\\")
        folder = gim.rsplit("\\", 1)[0]
        if folder.lower() in listed or library.index.locate(gim) is None:  # there or not: no need to read it
            continue
        listed.add(folder.lower())
        name = english.get(item.get("name", ""), "").strip()
        stem = folder.rsplit("\\", 1)[-1]
        icon = item.get("icon_path")
        presets = []
        for colour in colours:
            row = dresses.get(colour.get("mini_type")) if isinstance(colour, dict) else None
            if isinstance(row, dict) and row.get("model"):
                model = row["model"].replace("/", "\\")
                texture = (row.get("model_tex") or "").replace("/", "\\") or None
                if texture is None and row.get("model_mtg_id") is not None:  # a material variant (.mvar)
                    texture = mvar_texture(library, model, int(row["model_mtg_id"]), mvar_cache)
                presets.append({"mesh": model, "texture": texture})
        found.append(
            {
                "folder": folder,
                "mesh": gim,
                "presets": presets if len(presets) > 1 else [],
                "preset": 0,
                "preset_texture": presets[0]["texture"] if presets else None,
                "qs": None,
                "rs": None,
                "dress_id": dress.get("id"),
                "sex": "female" if "\\girl\\" in folder.lower() else "male",
                "name": f"{name}  ·  {stem}" if name else stem,
                "local": game_tables.local_name(tables, item, stem) if name else None,
                "icon": None if game_tables.is_generic_icon(icon) else icon,
                "rarity": game_tables.item_rarity(tables, style_id),
                "traits": game_tables.item_traits(tables, style_id),
                "tags": game_tables.item_tags(tables, style_id),
            }
        )
    return found


WARDROBE = (
    ("clothes", "Outfit"),
    ("hat", "Hat"),
    ("earring", "Earrings"),
    ("glasses", "Glasses"),
    ("scarf", "Scarf"),
    ("brooch", "Brooch"),
    ("bag", "Bag"),
    ("wand", "Wand"),
    ("owl", "Owl"),
    ("pet", "Pet"),
)
WAND_ITEM = (200, 101)  # item type and sub_type of wand skins
WAND_SOCKET = "attack_point"  # the wand tip's socket: wands are modelled in the space of its bone (the hand's prop)
POSE_ACTION = 3  # quick_action rows of standing poses (站姿)
STANDARD_POSE = "idle"  # the plain Standard pose (quick_action 1005), for outfits without one of their own
OWL_ITEM = (200, 103)  # item type and sub_type of owls; their model is the character row named by mini_type
OWL_FOLDER = "model\\items\\maotouying_all\\"
# Picking an owl plays the landing on the hand, then the holding idle; the owl plays its own clips of the same names
OWL_ARRIVE, OWL_HOLD = "buy_born_maotouying", "buy_idle_maotouying"
OWL_PREVIEW = f"{OWL_ARRIVE}+{OWL_HOLD}"  # a pose name for "the first clip once, then the second looped"
OWL_POSE = "xinshou_buy_idle_maotouying"  # the standing pose with the owl on the hand (持鸮而立)
PET_ITEM = 129  # item type of pets; the item's id is its beasts_list row
PET_FLOOR = (-7.0, 0.0, 3.0)  # where a pet without a shoulder socket sits: beside the feet, in the root bone's space
# Shoulder pets are modelled at most this big (bounding radius); the Niffler, modelled far bigger, is brought down
PET_SHOULDER_MAX, PET_SHOULDER_SIZE = 6.5, 3.0


DRESS_SEXES = {1: ("male",), 2: ("female",), 3: ("male", "female")}


# outfits that have dress rows (and an unnamed item) in the game but are not out yet: left out of the lists
UNRELEASED = ("aisidaila_",)


def _outfit_group(parts) -> str:
    """The outfit a model belongs to: its number (male_clothes_182_wyds_mao -> 182), else its folder."""
    folder = parts[6].lower() if len(parts) > 6 else ""
    match = re.match(r"(?:male|female|common)_[a-z]+_(\d+)(?:_|$)", folder)
    return match.group(1) if match else folder


def _wardrobe(library, links):
    """
    The wardrobe lists per sex and slot from the dress rows (one entry per outfit and recolour; models without a
    row last, incomplete remakes hidden), and each hat's trimmed hairstyles.
    """
    from core.mesh_converter import character_anim
    from core.npk import game_tables

    kinds = {kind for kind, _label in WARDROBE}
    paths_now = library.index.manifest()
    clips = {sex: {n.lower() for n in character_anim.animation_names(paths_now, sex)} for sex in ("female", "male")}
    found = {"male": {k: [] for k in kinds}, "female": {k: [] for k in kinds}}
    masks: dict[str, dict[str, str]] = {}
    files: dict[str, list[str]] = {}
    for path in library.index.manifest():
        lower = path.lower()
        if not lower.endswith(".mesh") or not lower.startswith("model\\character\\appearance\\"):
            continue
        parts = path.split("\\")
        if len(parts) < 7 or parts[4].lower() != "high":
            continue
        kind = parts[5].lower()
        if len(parts) == 8 and kind in kinds:
            files.setdefault("\\".join(parts[:7]).lower(), []).append(path)
        elif kind == "hat" and len(parts) == 10 and parts[7].lower() == "mask" and parts[8].lower() == "hair":
            hat_folder = "\\".join(parts[:7]).lower()
            masks.setdefault(hat_folder, {})[parts[9][:-5].lower()] = path
    by_lower = {p.lower(): p for paths in files.values() for p in paths}

    # Find each dress row's name and icon from the shop item that belongs to it.
    tables = library.tables
    english = {
        key: row.get("text_en", "")
        for key, row in tables.keyed_rows("item_text_os_en").items()
        if isinstance(row, dict)
    }
    items_for = game_tables.items_by_dress(tables)
    mesh_of_gim: dict[str, str | None] = {}

    read = reader(library.index)

    def mesh_for(gim):
        if gim not in mesh_of_gim:
            mesh_of_gim[gim] = by_lower.get(gim_mesh(read, gim).replace("/", "\\").lower())
        return mesh_of_gim[gim]

    mvar_cache: dict = {}

    def variant_texture(gim, number):
        return mvar_texture(library, gim, number, mvar_cache)

    default_cache: dict = {}

    def default_texture(gim):
        if gim not in default_cache:
            default_cache[gim] = _model_texture(library, gim)
        return default_cache[gim]

    # Models the game gives colour variants (model_mtg_id > 0 without a texture of their own)
    variant_models = {
        str(row["model"]).replace("/", "\\").lower()
        for row in tables.keyed_rows("role_dress").values()
        if isinstance(row, dict)
        and row.get("model")
        and not row.get("model_tex")
        and row.get("model_mtg_id") not in (None, 0)
    }
    incomplete_cache: dict[str, bool] = {}
    hidden: set = set()
    dress_rows = tables.keyed_rows("role_dress")
    every_path = {path.lower(): path for path in paths_now}
    dye_rows = tables.keyed_rows("hair_color_tex")

    def transform_of(dress):
        """
        An outfit's other look (role_dress trans_*), or None: the change clip (<clip>_on / _off), the models it brings
        on trans_socket, and the hairstyle and pieces the look wears (trans_model_1 / _2_bind_dress).
        """
        clip = str(dress.get("trans_ani") or "")
        if not clip:
            return None
        socket = str(dress.get("trans_socket") or "fx_root")
        props = [[str(gim).replace("/", "\\"), socket] for gim in dress.get("trans_model") or () if gim]
        hair, pieces = None, []
        for field in ("trans_model_1_bind_dress", "trans_model_2_bind_dress"):
            for bound in dress.get(field) or ():
                row = dress_rows.get(bound)
                if not isinstance(row, dict) or not row.get("model"):
                    continue
                bound_gim = str(row["model"]).replace("/", "\\")
                # hairstyles are not among the wardrobe files: their mesh is found by name
                bound_mesh = mesh_for(bound_gim) or every_path.get(bound_gim.rsplit(".", 1)[0].lower() + ".mesh")
                if bound_mesh is None:
                    continue
                if row.get("part") == 1:  # a hairstyle
                    dye = dye_rows.get(bound)
                    dye_folder = (
                        str(dye["high_rs_tex"]).replace("/", "\\").rsplit("\\", 1)[0]
                        if isinstance(dye, dict) and dye.get("high_rs_tex") else None
                    )
                    hair = {"mesh": bound_mesh, "folder": dye_folder}
                else:
                    pieces.append(bound_mesh)
        return {"clip": clip, "props": props, "hair": hair, "pieces": pieces}

    # Keep one dress row per model and texture: the one with the best name and icon. The game repeats outfits across
    # shop, transformation and event rows, and most of those copies have no item of their own.
    best: dict[tuple, dict] = {}
    has_item: set = set()
    used_folders = set()
    for key, dress in sorted(tables.keyed_rows("role_dress").items(), key=lambda kv: str(kv[0])):
        if not isinstance(dress, dict) or not dress.get("model"):
            continue
        mesh = mesh_for(dress["model"].replace("/", "\\"))
        if mesh is None:
            continue
        parts = mesh.split("\\")
        # the row's own sex (1 male, 2 female, 3 both): every brooch is modelled under girl, shared hats under common
        sexes = DRESS_SEXES.get(dress.get("sex")) or (
            ("male",) if parts[3].lower() == "boy" else ("female",) if parts[3].lower() == "girl" else ()
        )
        kind = parts[5].lower()
        if not sexes or kind not in kinds:
            continue
        used_folders.add("\\".join(parts[:7]).lower())
        model = dress["model"].replace("/", "\\")
        if model.lower() in variant_models:
            if model.lower() not in incomplete_cache:
                incomplete_cache[model.lower()] = incomplete_remake(library, model)
            if incomplete_cache[model.lower()]:
                hidden.add(mesh)
                continue
        texture = (dress.get("model_tex") or "").replace("/", "\\") or None
        if texture is None and dress.get("model_mtg_id") is not None:
            # a colour variant of the model's own material set (.mvar): another base texture (variant 0 too: the
            # material the game uses for the mesh, unless it is just the model's default texture)
            gim = dress["model"].replace("/", "\\")
            texture = variant_texture(gim, int(dress["model_mtg_id"]))
            if texture and int(dress["model_mtg_id"]) == 0 and texture.lower() == (default_texture(gim) or "").lower():
                texture = None
        item = game_tables.best_item(items_for.get(dress.get("id", key), ()), kind, english)
        title = english.get(item.get("name", ""), "") if item else ""
        if title.strip().lower() in ("", "null!", "null"):
            title = ""
        icon = item.get("icon_path") if item else None
        if icon and game_tables.is_generic_icon(icon):
            icon = None
        # on a tie, the base dress before its upgraded one (idle_tbp_*: Darkness Incarnate's idle_tbp_hazx), whose
        # idle the outfit's effects don't name (its dark aura, attachment 1100, plays in idle_hazx only)
        base = "_tbp" not in str(dress.get("idle_action") or "").lower()
        score = (item is not None, bool(title), bool(icon), base)
        group = _outfit_group(parts)
        for sex in sexes:
            if item is not None:
                has_item.add((sex, kind, group))
            slot = (sex, mesh.lower(), (texture or "").lower())
            if slot not in best or score > best[slot]["score"]:
                best[slot] = {
                    "score": score,
                    "kind": kind,
                    "group": group,
                    "mesh": mesh,
                    "texture": texture,
                    "title": title,
                    "item": item,
                    "icon": icon,
                    "sockets": list(dress.get("socket_list") or []),
                    "idle": dress.get("idle_action") or None,
                    # the outfit's second idle (idle_xiuxian_*), which brings the props it is shown with
                    "leisure": dress.get("idle_action_2") if str(dress.get("idle_action_2") or "").lower() in clips[sex]
                    else None,
                    "transform": transform_of(dress),
                    "lasting": dress.get("persist_effect_id") or None,  # its changzhu row (lasting_effect)
                    "ghost": ghost_of(dress),
                    "rarity": game_tables.item_rarity(tables, item.get("_id")) if item else None,
                    "traits": game_tables.item_traits(tables, item.get("_id")) if item else (),
                    "tags": game_tables.item_tags(tables, item.get("_id")) if item else (),
                }
    for (sex, _mesh, _texture), row in best.items():
        kind, mesh, texture = row["kind"], row["mesh"], row["texture"]
        if not row["score"][0] and (sex, kind, row["group"]) in has_item:
            continue  # a piece of a sold outfit (hood, effects, inner layer)
        if mesh.rsplit("\\", 1)[-1].lower().startswith(UNRELEASED):
            continue
        stem = mesh.rsplit("\\", 1)[-1][:-5]
        if texture:
            tex_stem = texture.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
            tex_stem = re.sub(r"_(af|h|d|diff)$", "", tex_stem, flags=re.I)
            if tex_stem.lower() != stem.lower() and tex_stem.lower().startswith(stem.lower()):
                stem = tex_stem  # recolour: use its own name (..._02) for the filter
            elif tex_stem.lower() != stem.lower():
                stem = f"{stem} ({tex_stem})"  # a recolour texture named differently (aisidaila_02)
        title = row["title"]
        found[sex][kind].append(
            {
                "name": f"{title}  ·  {stem}" if title else stem,
                "local": game_tables.local_name(tables, row["item"], stem) if title else None,
                "path": mesh,
                "icon": row["icon"],
                "texture": texture,
                "sockets": row["sockets"],
                "idle": row["idle"],
                "leisure": row["leisure"],
                "transform": row["transform"],
                "lasting": row["lasting"],
                "ghost": row["ghost"],
                "rarity": row["rarity"],
                "traits": row["traits"],
                "tags": row["tags"],
                "order": (mesh.lower(), stem.lower() != mesh.rsplit("\\", 1)[-1][:-5].lower(), texture or ""),
            }
        )
    # Add the models that no dress row uses but a shop item still names (found through the item links) at the end;
    # the ones nothing names are cut or unreleased and are left out. In folders of listed outfits, keep only the
    # meshes the rows name; the other meshes are pieces the game swaps in by itself.
    for folder, paths in files.items():
        base_folder = re.sub(r"_a$", "", folder)
        if folder in used_folders or base_folder in used_folders:
            continue
        parts = folder.split("\\")
        sex = "male" if parts[3] == "boy" else "female" if parts[3] == "girl" else None
        if sex is None:
            continue
        link_paths = sorted(paths, key=lambda p: (len(p), p.lower()))
        for path in link_paths[:1]:
            link = game_tables.link_for(links, path) if links else None
            if not link or not link.get("name"):
                continue
            stem = path.rsplit("\\", 1)[-1][:-5]
            found[sex][parts[5]].append(
                {
                    "name": f"{link['name']}  ·  {stem}",
                    "local": game_tables.local_name(tables, tables.keyed_rows("item").get(link.get("item")), stem),
                    "path": path,
                    "icon": link.get("icon"),
                    "texture": None,
                    "sockets": [],
                    "idle": None,
                    "rarity": game_tables.item_rarity(tables, link.get("item")),
                    "traits": game_tables.item_traits(tables, link.get("item")),
                    "tags": game_tables.item_tags(tables, link.get("item")),
                    "order": ("~" + path.lower(), False, ""),
                }
            )
    for per_sex in found.values():
        for entries in per_sex.values():
            entries.sort(key=lambda e: e["order"])
    wands, owls, pets = _wands(library, english), _owls(library, english), _pets(library, english)
    for per_sex in found.values():
        per_sex["wand"] = list(wands)
        per_sex["owl"] = list(owls)
        per_sex["pet"] = list(pets)
    return {"items": found, "masks": masks, "hidden": sorted(hidden)}


def _item_entry(tables, english, item_id, item, path: str, stem: str, order: str, sockets=()) -> dict:
    """A wardrobe entry for an item drawn by one model (owls, wands, pets): "English name  ·  model", or the model."""
    from core.npk import game_tables

    title = english.get(item.get("name", ""), "").strip()
    if title.lower() in ("null!", "null", "n/a"):
        title = ""
    return {
        "name": f"{title}  ·  {stem}" if title else stem,
        "local": game_tables.local_name(tables, item, stem) if title else None,
        "path": path,
        "icon": item.get("icon_path"),
        "texture": None,
        "sockets": list(sockets),
        "idle": None,
        "rarity": game_tables.item_rarity(tables, item_id),
        "traits": game_tables.item_traits(tables, item_id),
        "tags": game_tables.item_tags(tables, item_id),
        "order": (order, False, ""),
    }


def _owls(library, english) -> list[dict]:
    """The released owls as wardrobe entries: item -> character row, whose model_file is the owl's .gim."""

    tables = library.tables
    characters = tables.keyed_rows("character")
    entries, seen = [], set()
    for item_id, item in tables.keyed_rows("item").items():
        if not isinstance(item, dict) or (item.get("type"), item.get("sub_type")) != OWL_ITEM or not item.get("launch"):
            continue
        gim = str((characters.get(item.get("mini_type")) or {}).get("model_file") or "").replace("/", "\\")
        if not gim or gim.lower() in seen:
            continue
        seen.add(gim.lower())
        stem = gim.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
        mesh = gim_mesh(reader(library.index), gim)
        entries.append(_item_entry(tables, english, item_id, item, mesh, stem, gim.lower()))
    entries.sort(key=lambda entry: entry["order"])
    return entries


def _owl_on_root(library, items, path, sex, report):
    """
    An owl at the character's root: its clips (landing, holding) move it about the body in the character's space,
    so it is placed like the props the game's code brings. Tagged, so it shows only while an owl clip plays.
    """
    from core.npk import accessory_sockets

    rest = accessory_sockets.for_library(library).rest(sex)
    if "biped" not in rest:
        report.append("Owl: the character rig's root bone was not found")
        return []
    gim = path.rsplit(".", 1)[0] + ".gim"
    owl = []
    for item in items:
        name = item["name"]
        owl.append(
            dict(
                item,
                mesh=accessory_sockets._place(item["mesh"], rest["biped"], "biped", rest["biped"], name),
                attach={"gim": gim, "bone": "biped", "offset": np.eye(4), "tag": name},
                owl=True,
            )
        )
    return owl


def owl_clip(library, gim: str, character_clip: str, sex: str):
    """
    The owl's clip for a character clip (its sexed version first, then the plain one; the preview pairs landing and
    holding; the owl pose uses holding), or None.
    """
    from core.npk.neox_anim import SequenceClip

    if "+" in character_clip:
        first, then = character_clip.split("+", 1)
        parts = [owl_clip(library, gim, name, sex) for name in (first, then)]
        return SequenceClip(*parts) if all(parts) else None
    suffix = "_nv" if sex == "female" else "_nan"
    for name in (character_clip + suffix, character_clip) + (
        (OWL_HOLD + suffix, OWL_HOLD) if character_clip == OWL_POSE else ()
    ):
        clip = prop_clip(library, gim, name)
        if clip is not None:
            return clip
    return None


def _pets(library, english) -> list[dict]:
    """
    The released pets as wardrobe entries (item -> beasts_list -> character model_file). sockets holds ("pet", .gim,
    rig socket or "" for the floor, its idle, its scale).
    """
    tables = library.tables
    characters, beasts = tables.keyed_rows("character"), tables.keyed_rows("beasts_list")
    entries = []
    dyes = _pet_dyes(tables)
    for item_id, item in tables.keyed_rows("item").items():
        if not isinstance(item, dict) or item.get("type") != PET_ITEM or not item.get("launch"):
            continue
        beast = beasts.get(item_id) or {}
        gim = str((characters.get(beast.get("model_id")) or {}).get("model_file") or "").replace("/", "\\")
        if not gim:
            continue
        stem = gim.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
        socket = beast.get("shoulder_socket") or ""
        pet = ("pet", gim, socket, beast.get("shoulder_idle_anim") or "", _pet_scale(library, gim, socket, beast))
        mesh = gim_mesh(reader(library.index), gim)
        entry = _item_entry(tables, english, item_id, item, mesh, stem, str(item_id).zfill(8), [pet])
        colours = [(mvar_texture(library, gim, number), hex_colour) for number, hex_colour in dyes.get(item_id, ())]
        if any(texture for texture, _hex in colours):
            entry["colours"] = [(None, PET_ORIGINAL_SWATCH)] + [pair for pair in colours if pair[0]]
        entries.append(entry)
    entries.sort(key=lambda entry: entry["order"])
    return entries


PET_ORIGINAL_SWATCH = "#9a9a9a"  # the game's grey swatch for a pet's own colours
PET_COLOUR_ITEM = 1  # item.type of a pet's colour (tagged chongwu_waiguan)


def _pet_dyes(tables) -> dict[int, list[tuple[int, str]]]:
    """
    {pet item id: [(.mvar variant, swatch hex)]} of the pets' colours: item <pet id><N> picks variant N of the pet's
    .mvar (the rabbit's 70211-70213, whose colours match variants 1-3), in the game's order.
    """
    found: dict[int, list[tuple[int, str]]] = {}
    for item_id, item in tables.keyed_rows("item").items():
        if not isinstance(item, dict) or item.get("type") != PET_COLOUR_ITEM or not item.get("launch"):
            continue
        params = item.get("sub_type_param") or ()
        if "chongwu_waiguan" not in (item.get("item_tags") or ()) or not params or not item.get("color_id"):
            continue
        try:
            pet = int(params[0])
        except (TypeError, ValueError):
            continue
        number = str(item_id).removeprefix(str(pet))
        if number.isdigit() and str(item_id) != str(pet):
            found.setdefault(pet, []).append((int(number), str(item["color_id"])))
    return {pet: sorted(pairs) for pet, pairs in found.items()}


def _pet_scale(library, gim: str, socket: str, beast: dict) -> float:
    """
    How much a pet is shrunk: floor pets modelled big (the Salamander, Wyvern, Streeler) by their extra_scale below
    1; a shoulder pet bigger than the others (its .gim's bounding radius) down to the usual shoulder size.
    """
    scale = 1.0 if socket else min(1.0, float(beast.get("extra_scale") or 1.0))
    found = library.index.read(gim)
    if socket and found is not None:
        match = re.search(rb'BoundingInfo="[^"]*\),([\d.]+)"', found[0])
        radius = float(match.group(1)) if match else 0.0
        if radius > PET_SHOULDER_MAX:
            scale = PET_SHOULDER_SIZE / radius
    return scale


def _pet_items(library, items, pet, sex, report):
    """
    A pet on its shoulder socket, or on the floor beside the character when it has none. Tagged with its own idle,
    which it plays whatever the pose; poses never put it away.
    """
    from core.npk import accessory_sockets

    _kind, gim, socket, idle, scale = pet
    sockets = accessory_sockets.for_library(library)
    table, rest = sockets.sockets(sex), sockets.rest(sex)
    if socket in table and table[socket][0] in rest:
        bone, offset = table[socket][0], np.asarray(table[socket][1], float)
    elif "biped" in rest:
        bone, offset = "biped", np.eye(4)
        offset[3, :3] = PET_FLOOR
    else:
        report.append("Pet: the character rig's root bone was not found")
        return []
    offset = np.diag([scale, scale, scale, 1.0]) @ offset
    return [
        dict(
            item,
            mesh=accessory_sockets._place(item["mesh"], offset @ rest[bone], bone, rest[bone], item["name"]),
            attach={"gim": gim, "bone": bone, "offset": offset, "tag": item["name"], "clip": idle or "idle"},
            pet=True,
        )
        for item in items
    ]


def pet_clip(library, gim: str, idle: str):
    """A pet's own idle, looped; its plain idle when that one is missing. None when it has neither."""
    for name in dict.fromkeys((idle, "idle")):
        clip = prop_clip(library, gim, name)
        if clip is not None:
            clip.loop = True
            return clip
    return None


def write_pet_pmx_vmd(library, mesh_path: str, pet, folder, only: str = "", texture=None) -> tuple:
    """A pet on its own as PMX + VMD. only: "pmx" or "vmd" for one of them (the other is None); they fit together."""
    _kind, gim, _socket, idle, scale = tuple(pet)[:5]
    clip = pet_clip(library, gim, idle or "idle")
    if clip is None:
        raise ValueError("The pet's idle could not be read.")
    return write_alone_pmx_vmd(library, mesh_path, clip, scale, folder, only, texture)


def write_alone_pmx_vmd(library, mesh_path: str, clip, scale: float, folder, only: str = "", texture=None) -> tuple:
    """
    A model on its own (a pet, an owl) as PMX + VMD playing clip, shrunk by scale, on its own rig (not translated for
    MMD). only: "pmx" or "vmd" for one of them. texture: a colour of its .mvar.
    """
    import copy

    from core.mesh_converter import vmd_export
    from core.npk import anim_library
    from core.npk.neox_anim import SequenceClip

    model = model_loader(library).model(mesh_path)
    if model is None or clip is None:
        raise ValueError("The model or its clip could not be read.")
    mesh, parts = model
    if isinstance(clip, SequenceClip):  # the owl's landing, then its holding idle
        for part in (clip.first, clip.then):
            anim_library.match_bones(part, mesh)
        clip.bone_names = clip.first.bone_names
    else:
        anim_library.match_bones(clip, mesh)
    if abs(scale - 1.0) > 1e-6:  # shrunk like in the creator: the model and its motion alike
        mesh = copy.copy(mesh)
        mesh.position = [tuple(np.asarray(p, float) * scale) for p in mesh.position]
        shrink = np.diag([scale, scale, scale, 1.0])
        mesh.bone_matrix = [(np.asarray(m, float) @ shrink).astype(np.float32) for m in mesh.bone_matrix or ()]
        clip = _ScaledClip(clip, scale)
    name = mesh_path.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
    item = {"name": name, "mesh": mesh, "parts": parts, "animation": clip}
    if texture:
        item = _recolour(library, [item], texture, [], mesh_path)[0]
    return vmd_export.write_pmx_vmd(item, folder, translate=False, only=only)


class _ScaledClip:
    """The pet's idle, shrunk by the same amount as its model."""

    def __init__(self, clip, scale: float):
        self.clip, self.name, self.duration = clip, clip.name, clip.duration
        self.bone_names, self.parents = clip.bone_names, clip.parents
        self._shrink = np.diag([scale, scale, scale, 1.0])

    def world_matrices(self, time: float, root=None) -> np.ndarray:
        return self._shrink @ self.clip.world_matrices(time)


def model_loader(library):
    """A loader of the game's models with their materials, at the pictures' full size."""
    from core.npk.stage_export import StageLoader

    return StageLoader(library.index, max_texture_size=8192)


def report_loading(report, loader) -> None:
    report.extend(line for line in loader.report if "material taken from" not in line)


def on_socket(item) -> bool:
    """Whether a piece hangs on one of the character's own sockets (a hat, an earring, a brooch)."""
    return bool(item.get("socket_bone")) and item.get("socket_offset") is not None


def _hung_piece(model, name, gim, place, bone, offset, worn, still) -> dict:
    """
    A loaded model as a piece hung at place on a socket's bone. worn, still: the wearer's bone and its rest matrix
    when the pose is another body's (_emote_bone).
    """
    from core.npk import accessory_sockets

    return {
        "name": name,
        "mesh": accessory_sockets._place(model[0], place, worn or bone, still, name),
        "parts": [dict(part) for part in model[1]],
        "attach": {"gim": gim, "bone": worn or bone, "offset": offset, "tag": name}
        | ({"emote": bone} if worn else {}),
    }


def _wands(library, english) -> list[dict]:
    """
    The wand skins as wardrobe entries: item -> wand row -> wand_wood row, whose .gim is the model
    (model\\items\\mozhang\\...). Both sexes hold the same wands.
    """
    tables = library.tables
    wands, woods = tables.keyed_rows("wand"), tables.keyed_rows("wand_wood")
    entries, seen = [], set()
    for item_id, item in tables.keyed_rows("item").items():
        if not isinstance(item, dict) or (item.get("type"), item.get("sub_type")) != WAND_ITEM:
            continue
        gim = (woods.get((wands.get(item.get("mini_type")) or {}).get("wood")) or {}).get("gim")
        if not gim:
            continue
        mesh = gim_mesh(reader(library.index), gim.replace("/", "\\"))
        stem = mesh.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
        entry = _item_entry(tables, english, item_id, item, mesh, stem, mesh.lower())
        if (mesh.lower(), entry["name"]) in seen:
            continue
        seen.add((mesh.lower(), entry["name"]))
        entries.append(entry)
    entries.sort(key=lambda entry: entry["order"])
    return entries


def is_owl(path: str | None) -> bool:
    return bool(path) and path.lower().startswith(OWL_FOLDER)


def is_wand(path: str | None) -> bool:
    return bool(path) and path.lower().startswith("model\\items\\") and not is_owl(path)


def _hold_wand(library, items, sex, report):
    """A wand in the right hand, on the bone its tip socket hangs on."""
    from core.npk import accessory_sockets

    sockets = accessory_sockets.for_library(library)
    socket, rest = sockets.sockets(sex).get(WAND_SOCKET), sockets.rest(sex)
    if socket is None or socket[0] not in rest:
        report.append("Wand: the hand's prop bone was not found on the character rig")
        return items
    bone = socket[0]
    return [
        dict(item, mesh=accessory_sockets._place(item["mesh"], rest[bone], bone, rest[bone], item["name"]), wand=True)
        for item in items
    ]


def poses(library) -> dict[str, list[dict]]:
    """
    The released standing poses for each sex, from quick_action: name, clip, icon, rarity and whether everyone has
    it. A pose is offered for a sex when its clip is in that sex's animation folder.
    """
    from core.mesh_converter import character_anim
    from core.npk import accessory_sockets, game_tables

    tables = library.tables
    english = {
        key: row.get("text_en", "")
        for key, row in tables.keyed_rows("item_text_os_en").items()
        if isinstance(row, dict)
    }
    chinese = {
        key: row.get("text_cn", "") for key, row in tables.keyed_rows("item_text_cn").items() if isinstance(row, dict)
    }
    items = tables.keyed_rows("item")
    props = _pose_props(tables)
    paths = library.index.manifest()
    clips = {sex: {name.lower() for name in character_anim.animation_names(paths, sex)} for sex in ("female", "male")}
    sockets = accessory_sockets.for_library(library)
    triggered = {sex: sockets.triggers(sex) for sex in ("female", "male")}
    found: dict[str, list[dict]] = {"female": [], "male": []}
    seen = set()
    for _key, row in sorted(tables.keyed_rows("quick_action").items(), key=lambda kv: str(kv[0]).zfill(12)):
        if not isinstance(row, dict) or row.get("action_type") != POSE_ACTION or not row.get("skill_id"):
            continue
        name_key = row.get("action_name") or ""
        number = name_key.rsplit("_", 1)[-1]
        item_id = int(number) if number.isdigit() else None
        item = items.get(item_id) or {}
        if item and not item.get("launch"):
            continue  # not released (st_mfsy has no name in any language)
        title = english.get(name_key, "").strip()
        if title.lower() in ("", "n/a", "null", "null!"):
            title = chinese.get(name_key, "") or row["skill_id"]
        clip = row["skill_id"]
        # A pose's two rows share one item, whose sex says nothing about who may use it: the clip decides
        for sex in ("male", "female"):
            if clip.lower() not in clips[sex] or (sex, clip.lower()) in seen:
                continue
            seen.add((sex, clip.lower()))
            found[sex].append(
                {
                    "name": title,
                    "local": game_tables.local_name(tables, name_key),
                    "clip": clip,
                    "icon": item.get("icon_path") or row.get("icon"),
                    "rarity": game_tables.item_rarity(tables, item_id) if item_id else None,
                    "traits": game_tables.item_traits(tables, item_id) if item_id else (),
                    "tags": game_tables.item_tags(tables, item_id) if item_id else (),
                    "default": bool(row.get("is_default")),
                    "wand": bool(row.get("wand", 1)),
                    "props": props.get((sex, clip.lower()), []),
                    "prop_files": triggered[sex].get(clip.lower(), []),
                }
            )
    return found


def _pose_props(tables) -> dict[tuple[str, str], list[int]]:
    """
    {(sex, clip): attachment ids} of the props a pose shows, such as the doll of idle_276_sylg. They come from the
    first outfit that has the pose as its idle; its colour variants may swap a prop, the first outfit has the base one.
    """
    try:
        attachments = tables.keyed_rows("attachments")
        dresses = tables.keyed_rows("role_dress")
    except Exception:
        get_logger().debug("No attachments or role_dress table for pose props", exc_info=True)
        return {}
    found: dict[tuple[str, str], list[int]] = {}
    for _key, dress in sorted(dresses.items(), key=lambda kv: str(kv[0]).zfill(12)):
        if not isinstance(dress, dict) or not dress.get("idle_action"):
            continue
        clip = dress["idle_action"].lower()
        for sex, limit in (("male", 1), ("female", 2)):
            if (sex, clip) in found:
                continue
            ids = [
                number
                for number in dress.get("socket_list") or ()
                if isinstance(attachments.get(number), dict)
                and attachments[number].get("sex_limit") in (None, 0, limit)
                and clip in prop_clips(attachments[number])
                and str(attachments[number].get("path", "")).lower().endswith(".gim")
            ]
            if ids:
                found[(sex, clip)] = ids
    return found | {key: [number for number, _row in rows] for key, rows in _loose_props(attachments, dresses).items()
                    if key not in found}


def _loose_props(attachments, dresses) -> dict[tuple[str, str], list[tuple[int, dict]]]:
    """
    {(sex, clip): [(id, row)]} of the attachment rows no outfit lists, by the clips they name: the whip of
    idle_yqlg, the snowman of idle_xxmy.
    """
    owned = {
        number for dress in dresses.values() if isinstance(dress, dict) for number in dress.get("socket_list") or ()
    }
    loose: dict[tuple[str, str], list[tuple[int, dict]]] = {}
    for number, row in attachments.items():
        if number in owned or not isinstance(row, dict) or not str(row.get("path", "")).lower().endswith(".gim"):
            continue
        for sex, limit in (("male", 1), ("female", 2)):
            if row.get("sex_limit") in (None, 0, limit):
                for clip in prop_clips(row):
                    loose.setdefault((sex, clip), []).append((number, row))
    return loose


def loose_props(library) -> dict[tuple[str, str], list[tuple[int, dict]]]:
    """_loose_props of the game's tables, worked out once."""
    if "_loose_props" not in library.__dict__:
        try:
            tables = library.tables
            found = _loose_props(tables.keyed_rows("attachments"), tables.keyed_rows("role_dress"))
        except Exception:
            get_logger().debug("No attachments or role_dress table for an idle's props", exc_info=True)
            found = {}
        library._loose_props = found
    return library._loose_props


def worn_pose_props(library, sex: str, clip: str, ids, sockets) -> list[int]:
    """
    A pose's props (ids) while an outfit made for it is worn, without those the outfit brings its own of, on the same
    socket or its numbered twin (sockets: its attachment ids): the pose list names the first outfit's.
    """
    try:
        rows = library.tables.keyed_rows("attachments")
    except Exception:
        return list(ids)

    def place(number):
        return str((rows.get(number) or {}).get("socket")).rstrip("0123456789")

    limit = {"male": 1, "female": 2}.get(sex)
    own = {number: rows[number] for number in sockets if isinstance(rows.get(number), dict)}
    taken = {
        place(number) for number, row in own.items()
        if row.get("sex_limit") in (None, 0, limit) and clip.lower() in prop_clips(row)
        and str(row.get("path", "")).lower().endswith(".gim")
    }
    return [number for number in ids if number in own or place(number) not in taken]


HAND_PROP = 5  # the attachments' logic_type of the props an outfit's own clips show, one row per sex


def own_idle_props(library, sex: str, clip: str, brought=()) -> list[int]:
    """
    The attachment ids of the props a worn outfit's own idle shows although its row does not list them. brought: the
    models (.gim) the clip brings anyway.
    """
    models = {ntpath.basename(str(gim)).lower() for gim in brought}
    return [number for number, row in loose_props(library).get((sex, clip.lower()), ())
            if row.get("logic_type") == HAND_PROP and ntpath.basename(row["path"]).lower() not in models]


def _model_of(item) -> str:
    """The model file a shown piece comes from (its .gim's name), or its own name."""
    gim = (item.get("attach") or {}).get("gim") or item.get("path") or item.get("name") or ""
    return ntpath.basename(str(gim)).rsplit(".", 1)[0].lower()


def not_brought(props, shown) -> list[dict]:
    """
    A pose's props but those the shown pieces already bring (the same model): Radiant Rebirth's staff, which the
    outfit itself shows in its own clips, no longer keeps out the phoenix the rig brings in its leisure idle.
    """
    brought = {_model_of(item) for item in shown}
    return [prop for prop in props if _model_of(prop) not in brought]


def is_pose_prop(item) -> bool:
    """
    Tells if a piece belongs to the pose and not to the look. That is true for props the pose brings, pieces an outfit
    only shows in some clips, and anything such a prop carries.
    """
    attach = item.get("attach") or {}
    if attach.get("parent") is not None:
        return is_pose_prop(attach["parent"])
    if item.get("owl") or item.get("pet"):
        return False
    return bool(item.get("pose_prop") or (attach and item.get("clips")))


def is_separate_prop(item) -> bool:
    """Whether the character's export writes this pose prop to a file of its own: not what is worn (sleeves, a veil)."""
    holder = item
    while (holder.get("attach") or {}).get("parent") is not None:
        holder = holder["attach"]["parent"]
    return is_pose_prop(item) and not holder.get("cloth")


def prop_key(item) -> tuple:
    """A hung piece's name and bone: tells apart the pieces of one character."""
    return (item.get("name"), (item.get("attach") or {}).get("bone"))


def write_props(library, items, folder, only: str, report) -> list:
    """
    Each prop (Creator items with their "animation") on its own: <name>.pmx, its motion as <name>.vmd (only: "pmx",
    "vmd", or "" for both) or one <name>.fbx with its motion ("fbx"). All are where the prop is on the character, so
    they line up with the character's own files.
    """
    from core.mesh_converter import model_export, vmd_export

    written, names = [], set()
    for item in items:
        name, number = str(item["name"]), 2
        while name.lower() in names:
            name, number = f"{item['name']}_{number}", number + 1
        names.add(name.lower())
        item = dict(item, name=name)
        if only == "fbx":
            os.makedirs(folder, exist_ok=True)
            stem = re.sub(r'[<>:"/\\|?*\s]+', "_", name)
            path = Path(model_export.WRITERS["fbx"]([item], os.path.join(folder, f"{stem}.fbx")))
            save_flow_textures(library, [item], str(path.with_name(f"{path.stem}_textures")), report)
            written.append(path)
            continue
        path = next(file for file in vmd_export.write_pmx_vmd(item, folder, translate=False, only=only) if file)
        if only != "vmd":  # ray-mmd materials, with their own pictures
            save_flow_effects(library, [item], str(path.with_name(f"{path.stem}_textures")), report)
        written.append(path)
    return written


def pose_items(items, clip: str | None, wand: bool = True) -> list[dict]:
    """
    The pieces shown while a clip plays: props of other clips are put away, the wand when the pose has none, and the
    owl unless an owl clip plays (the landing preview or the owl pose).
    """
    name = (clip or "").lower()
    owl = name in (OWL_PREVIEW, OWL_POSE)
    return [
        item
        for item in items
        if shown_in(item, name)
        and (wand or not item.get("wand"))
        and (owl or not item.get("owl"))
    ]


def load_pose_props(library, sex: str, ids, report, files=(), wearer=None) -> list[dict]:
    """
    A pose's own props, hung on the wearer's sockets: ids in the attachments table, and (model, socket) pairs the
    rig's Triggers spawn (the sword of idle_shoucang_02); a model the attachments already bring is not added twice.
    wearer: as attachment_items.
    """
    from core.npk import accessory_sockets

    pieces = attachment_items(library, "", ids, report, sex, wearer)
    if not files:
        return pieces
    sockets = accessory_sockets.for_library(library)
    socket_table, rest = sockets.sockets(sex), sockets.rest(sex)
    loader = model_loader(library)
    from core.npk.cartoon_shading import with_look

    brought = {piece["attach"]["gim"].lower() for piece in pieces}

    def place(socket_name):
        """(bone, where it hangs) of a socket, alike for two names of one place (292_mingxiangpen and fx_root)."""
        found = socket_table.get(socket_name)
        if found is None or found[0] not in rest:
            return socket_name
        return found[0], tuple(np.round(found[1] @ rest[found[0]], 3).ravel() + 0.0)

    # an effect's model comes with its nodes' looks (gim, socket, looks), one copy per look; a plain (gim, socket) of
    # the same model in the same place is left out
    looked = {(entry[0].lower(), place(entry[1])) for entry in files if len(entry) > 2 and entry[2]}
    for entry in files:
        gim, socket_name = entry[0], entry[1]
        looks = tuple(entry[2]) if len(entry) > 2 else ()
        if gim.lower() in brought or (not looks and (gim.lower(), place(socket_name)) in looked):
            continue
        socket = socket_table.get(socket_name)
        if socket is None or socket[0] not in rest:
            report.append(f"{ntpath.basename(gim)}: socket {socket_name} not found")
            continue
        model = loader.model(gim)
        if model is None:
            report.append(f"{ntpath.basename(gim)}: not readable")
            continue
        bone, offset = socket
        worn, still = _emote_bone(sockets, bone, sex, wearer)
        stem = ntpath.basename(gim).rsplit(".", 1)[0]
        for number, look in enumerate(looks or (None,)):
            name = stem if number == 0 else f"{stem}_{number + 1}"
            piece = _hung_piece(model, name, gim, offset @ still, bone, offset, worn, still)
            if look is not None:
                for part in piece["parts"]:
                    part["shading"] = with_look(part.get("shading"), look)
            pieces.append(piece)
    report_loading(report, loader)
    return pieces


def _gim_sockets(library, gim: str):
    """The <Sockets> table of a .gim (its XML), or None when it can't be read."""
    import xml.etree.ElementTree as ET

    found = library.index.read(gim)
    try:
        root = ET.fromstring(found[0]) if found is not None else None
    except ET.ParseError:
        return None
    return root.find("Sockets") if root is not None else None


def _socket_models(socket) -> list[str]:
    """The .gim models a socket carries (its <Object> names, backslashed)."""
    models = [o.get("Name", "").replace("/", "\\") for o in socket.iter("Object")]
    return [m for m in models if m.lower().endswith(".gim")]


def _always_shown(socket) -> bool:
    """Whether the game always draws what a socket carries (MustShow); the rest waits for a trigger."""
    return socket.get("MustShow") in ("true", "1")


def own_models(library, path, sex, loader=None) -> list[dict]:
    """
    The models a skinned piece's own .gim always shows on the character's bones (198_jmr_02's arm chain, a bag's
    ribbon), each playing its own "idle" there.
    """
    from core.npk import accessory_sockets

    table = _gim_sockets(library, path.rsplit(".", 1)[0] + ".gim")
    rest, pieces = accessory_sockets.for_library(library).rest(sex), []
    for socket in table if table is not None else []:
        bone = accessory_sockets.bone_key(socket.get("BoneName") or "")
        models = _socket_models(socket) if _always_shown(socket) and bone in rest else []
        if models:
            loader = loader or model_loader(library)
            offset = accessory_sockets.socket_matrix(socket, np.eye(4))
            pieces += _hung_models(loader, models, offset, np.asarray(rest[bone], float), bone, {"worn": True})
    return pieces


def _hung_models(loader, models, offset, rest, bone, attach_extra: dict, label="", **extra) -> list[dict]:
    """
    The models (paths) as pieces hung on bone (rest: its rest matrix) at offset, each playing its own "idle";
    attach_extra goes into each piece's "attach", extra into the piece. label: tells copies of one model apart.
    """
    from core.npk import accessory_sockets

    pieces = []
    for model_path in models:
        model = loader.model(model_path)
        if model is None:
            continue
        tag = ntpath.basename(model_path).rsplit(".", 1)[0] + label
        attach = {"gim": model_path, "bone": bone, "offset": offset, "tag": tag, "clip": "idle", **attach_extra}
        pieces.append(
            {
                "name": tag,
                "mesh": accessory_sockets._place(model[0], offset @ rest, bone, rest, tag),
                "parts": [dict(part) for part in model[1]],
                "attach": attach,
                **extra,
            }
        )
    return pieces


def _see_through_words(part: dict) -> dict:
    """
    An FX_TEXT part with its letters (white on black, for the shader) as a see-through picture, for the exports and the
    plain look; the shader reads the game's own.
    """
    from PIL import Image

    if part.get("image") is None:
        return part
    letters = part["image"].convert("RGB").getchannel("R")
    image = Image.new("RGBA", letters.size, (255, 255, 255, 255))
    image.putalpha(letters)
    return {**part, "image": image, "alpha": "BLEND"}


def nested_items(library, item, loader=None) -> list[dict]:
    """
    The models a shown prop keeps on its own sockets, hung on its bones (or where a brooch hangs), each playing its
    own "idle". Always shown with their prop, as no trigger names them. On a pose prop's sockets without a bone
    only moving words are (Botanist's Overcoat): the rest there is for the story.
    """
    from core.npk import accessory_sockets
    from core.npk.cartoon_shading import FX_TEXT

    attach = item.get("attach") or {}
    if on_socket(item):
        return _socket_nested_items(library, item, loader)
    gim = str(attach.get("gim") or "")
    if not gim.lower().endswith(".gim") or attach.get("parent") is not None:
        return []  # one level is enough: no bird carries anything
    table = _gim_sockets(library, gim)
    mesh = item["mesh"]
    names = list(getattr(mesh, "bone_name", None) or [])
    loader = loader or model_loader(library)
    pieces = []
    for socket in table if table is not None else []:
        models = _socket_models(socket)
        bone = f"{attach.get('tag')}_{accessory_sockets.bone_key(socket.get('BoneName') or '')}"
        if models and not socket.get("BoneName") and attach.get("offset") is not None and attach.get("bone") in names:
            own = accessory_sockets.socket_matrix(socket, np.eye(4)) @ np.asarray(attach["offset"], float)
            rest = np.asarray(mesh.bone_matrix[names.index(attach["bone"])], float)
            for piece in _hung_models(loader, models, own, rest, attach["bone"], {"parent": item}):
                if all((part.get("shading") or {}).get("kind") == FX_TEXT for part in piece["parts"]):
                    piece["parts"] = [_see_through_words(part) for part in piece["parts"]]
                    pieces.append(piece)
            continue
        if not models or not socket.get("BoneName") or bone not in names:
            continue
        offset = accessory_sockets.socket_matrix(socket, np.eye(4))
        rest = np.asarray(mesh.bone_matrix[names.index(bone)], float)
        pieces += _hung_models(loader, models, offset, rest, bone, {"parent": item})
    return pieces


def _socket_nested_items(library, item, loader=None) -> list[dict]:
    """
    nested_items for a piece on the character's sockets, and those always shown on its own bones (a hat's numerals, the
    second part of an earring).
    """
    from core.npk import accessory_sockets

    path = str(item.get("path") or "")
    gim = path[:-5] + ".gim" if path.lower().endswith(".mesh") else path
    table = _gim_sockets(library, gim) if gim.lower().endswith(".gim") else None
    bone, sex = item["socket_bone"], item.get("socket_sex", "female")
    rest = accessory_sockets.for_library(library).rest(sex).get(bone)
    if table is None or rest is None:
        return []
    rest = np.asarray(rest, float)
    loader = loader or model_loader(library)
    mesh, tag = item["mesh"], (item.get("attach") or {}).get("tag")
    names, pieces = list(getattr(mesh, "bone_name", None) or []), []
    carried = [model for socket in table if _always_shown(socket) for model in _socket_models(socket)]
    for socket in table:
        models = _socket_models(socket)
        if models and socket.get("BoneName"):
            holder = f"{tag}_{accessory_sockets.bone_key(socket.get('BoneName'))}"
            if _always_shown(socket) and holder in names:
                pieces += _hung_models(
                    loader, models, accessory_sockets.socket_matrix(socket, np.eye(4)),
                    np.asarray(mesh.bone_matrix[names.index(holder)], float), holder, {"parent": item},
                    f"_{socket.get('Name')}" if any(carried.count(model) > 1 for model in models) else "",
                    path=item.get("path"),  # listed with its hat in Layers
                )
            continue
        if not models:
            continue
        own = accessory_sockets.socket_matrix(socket, np.eye(4))
        offset = own @ np.asarray(item["socket_offset"], float)
        pieces += _hung_models(loader, models, offset, rest, bone, {}, socket_param=item.get("socket_param"),
                               socket_bone=bone, socket_sex=sex)
    return pieces


def prop_clip(library, gim: str, clip_name: str):
    """
    A prop's own animation for a character clip: the clip of the same name in the prop's .animconfig, on the prop's
    skeleton, or None if it has none. It is what makes the doll of idle_276_sylg move with the hands holding it.
    """
    import xml.etree.ElementTree as ET
    from core.npk import neox_anim
    from core.npk.anim_library import read_animation_data

    stem = gim.rsplit(".", 1)[0]
    config_name, skeleton_name = stem + ".animconfig", stem + ".skeleton"
    found = library.index.read(gim)
    if found is not None:
        # The .gim names its skeleton and clip list, which may carry a hash (hengbanlinxiao_aa8c7b.animconfig)
        try:
            node = ET.fromstring(found[0])
            for tag in ("SkeletonFile", "AnimationConfigFile"):
                value = node.find(f"{tag}/FileName")
                if value is not None and value.get("Value"):
                    named = ntpath.normpath(ntpath.join(ntpath.dirname(stem), value.get("Value").replace("/", "\\")))
                    if tag == "SkeletonFile":
                        skeleton_name = named
                    else:
                        config_name = named
        except ET.ParseError:
            get_logger().debug("Unreadable model file %s", gim, exc_info=True)
    config = library.index.read(config_name) if clip_name else None
    skeleton = _skeleton(library, skeleton_name) if config is not None else None
    if config is None or skeleton is None:
        return None
    try:
        animations = {
            (node.get("Name") or "").lower(): node.get("FileName") or ""
            for node in ET.fromstring(config[0]).iter("Animation")
        }
    except ET.ParseError:
        get_logger().debug("Unreadable animconfig %s", stem, exc_info=True)
        return None
    file = animations.get(clip_name.lower())
    if not file:  # the same words in another order: the suitcase of idle_303_lxws plays idle_lxws_303
        words = sorted(clip_name.lower().split("_"))
        file = next((path for name, path in animations.items() if sorted(name.split("_")) == words), None)
    if not file:
        return None
    file = file.replace("/", "\\")
    folder = ntpath.normpath(ntpath.join(ntpath.dirname(config_name), ntpath.dirname(file)))

    read = reader(library.index)
    try:
        _path, data = read_animation_data(read, folder, ntpath.basename(file).rsplit(".", 1)[0])
        return neox_anim.Clip(clip_name, neox_anim.Animation(data), skeleton)
    except Exception:
        get_logger().debug("Could not read the clip %s of %s", clip_name, stem, exc_info=True)
        return None


def _skeleton(library, path, data=None):
    """
    The parsed skeleton of a path, read and parsed once per library (clips only read it): the character's for every
    pose, a prop's for each pose it plays in. data: its bytes, when already read.
    """
    from core.npk import neox_anim

    with _SKELETON_LOCK:
        kept = cache_of(library, "_skeletons", 49)
        key = path.lower()
        if key not in kept:
            if data is None:
                found = library.index.read(path)
                data = found[0] if found else None
            if data is None:
                return None
            kept[key] = neox_anim.Skeleton(data)
        return kept[key]


_SKELETON_LOCK = threading.RLock()  # pieces and poses load on several threads


def emote_sex(outfit: str | None, sex: str) -> str:
    """Whose version of the poses a character plays: the worn outfit's, as its cloth moves with that one only."""
    from core.mesh_converter.body_size import sex_of

    return (sex_of(outfit) if outfit else None) or sex


def load_pose_clip(library, sex: str, clip_name: str, wearer: str | None = None):
    """
    A pose's neox_anim.Clip on the character rig, its bones named like the character meshes'. "first+then" names the
    first clip played once, then the second looped (the owl preview). wearer: the body it plays on, when that is the
    other sex's.
    """
    from core.mesh_converter import character_anim
    from core.npk.neox_anim import SequenceClip

    if "+" in clip_name:
        first, then = clip_name.split("+", 1)
        parts = [load_pose_clip(library, sex, name, wearer) for name in (first, then)]
        clip = SequenceClip(*parts)
        if wearer not in (None, sex):  # as a MovedClip has them
            clip.source, clip.own = SequenceClip(*(part.source for part in parts)), None
        return clip

    read = reader(library.index)
    skeleton = _skeleton(library, character_anim.RIGS[sex]["skeleton"])
    if skeleton is None:
        raise FileNotFoundError(character_anim.RIGS[sex]["skeleton"])
    if wearer in (None, sex):
        return character_anim.load_clip(read, sex, clip_name, skeleton)
    own = _skeleton(library, character_anim.RIGS[wearer]["skeleton"])
    if own is None:
        raise FileNotFoundError(character_anim.RIGS[wearer]["skeleton"])
    return character_anim.load_worn_clip(read, sex, clip_name, skeleton, wearer, own)


FLOW_TEXTURES = ("FlowLightMaskTex", "FlowLightNoiseTex")  # the flow light's moving pattern and its noise


def save_flow_textures(library, items, folder, report) -> int:
    """
    The flow-light pictures (the pattern that moves over an outfit, and its noise) of every part that has the effect,
    as PNGs named after the game's files in folder. Returns how many were written.
    """
    import os

    done: dict[str, bool] = {}
    for item in items:
        for part in item.get("parts") or ():
            shading = part.get("shading")
            if not shading or "FLOW_LIGHT_ENABLE" not in shading.get("switches", ()):
                continue
            for name in FLOW_TEXTURES:
                path = (shading.get("textures") or {}).get(name)
                if not path or path.lower() in done:
                    continue
                image = _read_texture(library, path)
                done[path.lower()] = image is not None
                if image is None:
                    report.append(f"Flow light: {path} is not in the game files")
                    continue
                os.makedirs(folder, exist_ok=True)
                stem = path.replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[0]
                image.save(os.path.join(folder, re.sub(r'[<>:"/\\|?*\s]+', "_", stem) + ".png"))
    return sum(done.values())


def save_mmd_shading(library, items, target, face_folder, sex, look, report) -> str | None:
    """
    For a PMX (target): the game's shading as one MME effect, <name>_hpma.fx beside it, with its pictures in
    <name>_textures\\hpma. Ice, fur and effect pieces keep MMD's own look. Returns the effect's path, if it has any part.
    """
    from pathlib import Path

    from core.mesh_converter import bone_names, mme_toon
    from core.mesh_converter.formats.pmx import _settings_manager
    from core.mesh_converter.model_export import face_ranges
    from core.npk.cartoon_shading import FUR, FX, ICE, LENS_BASE, wanted_textures
    from gui.widgets.cartoon_render import material_data

    target = Path(target)
    folder = target.parent / f"{target.stem}_textures" / "hpma"
    skin, tone = library.skin_shading(face_folder), library.skin_settings(face_folder, sex, look)
    files, taken = {}, set()

    def picture(path, image=None) -> str | None:  # its file from the effect's folder, or None when it can't be read
        key = path.lower()
        if key not in files:
            image = image if image is not None else _read_texture(library, path)
            files[key] = None
            if image is None:
                report.append(f"MME shading: {path} is not in the game files")
            else:
                stem = re.sub(r"[^A-Za-z0-9_-]+", "_", ntpath.basename(path).rsplit(".", 1)[0]) or "picture"
                name, number = stem, 1
                while name.lower() in taken:
                    number += 1
                    name = f"{stem}_{number}"
                taken.add(name.lower())
                folder.mkdir(parents=True, exist_ok=True)
                image.save(folder / f"{name}.png")
                files[key] = f"{folder.parent.name}/{folder.name}/{name}.png"
        return files[key]

    looks, plain, number = [], [], -1
    for item in items:
        if not len(item["mesh"].position):
            continue  # as model_export.merge, which numbers the materials
        name, parts = re.sub(r"\.(mesh|gim)$", "", item["name"], flags=re.I), item.get("parts") or []
        is_face = re.match(r"(fe)?male_body_\d+", name.lower()) is not None and not item.get("body_piece")
        shadings = item_shading(dict(item, parts=parts), skin, tone, is_face)
        ranges = face_ranges(item["mesh"])
        for place in range(len(ranges)):
            number += 1
            shading = shadings[place] if place < len(shadings) else None
            title = name if len(ranges) == 1 else f"{name}_{place}"
            if shading is None or shading["shader"] in (ICE, FUR, FX):
                plain.append(title)
                continue
            pictures = {slot: picture(path) for slot, path in wanted_textures(shading).items()}
            for slot, image in (shading.get("images") or {}).items():
                lens = parts[place].get("lens") or {}
                pictures[slot] = picture(f"{lens.get('name', title)}_{'iris' if slot == LENS_BASE else slot}", image)
            pictures = {slot: file for slot, file in pictures.items() if file}
            part = parts[place]
            alpha, cutoff = part.get("alpha", "OPAQUE"), part.get("cutoff", 0.5)
            fades = alpha == "MASK" and bool(shading["fades"])  # as the 3D view's parts
            looks.append({
                "number": number,
                "name": title,
                "rows": material_data(shading, pictures, fades),
                "pictures": pictures,
                "textured": part.get("image") is not None,
                "cutoff": 0.004 if fades or alpha == "BLEND" else cutoff if alpha == "MASK" else 0.0,
                "fades": fades or alpha == "BLEND",
                "head": is_face or "_eye" in name.lower(),
            })
    if not looks:
        return None
    bones = (mme_toon.BODY_BONE, mme_toon.HEAD_BONE)
    if not bone_names.enabled(_settings_manager()):
        bones = ("bip001_spine1", "bip001_head")
    path = target.with_name(f"{target.stem}_hpma.fx")
    path.write_text(mme_toon.effect_text(looks, bones), encoding=mme_toon.ENCODING, newline="\r\n")
    report.append(f"The game's shading for MMD: give the whole model {path.name} in MMEffect's Effect Assignment")
    if plain:
        report.append(f"MME shading: {', '.join(plain)} keep MMD's own look")
    return str(path)


def save_flow_effects(library, items, folder, report) -> int:
    """For a PMX: each flow-light part as a ray-mmd material (material_<name>.fx) with its pictures; returns the count."""
    import os
    from core.mesh_converter.mme_flow import flow_ray_material
    from core.mesh_converter.model_export import face_ranges
    from core.npk.cartoon_shading import DEFAULTS

    pictures: dict[str, str | None] = {}

    def picture(path):  # the PNG's name in the ray folder, or "" when the game has no such picture
        if path.lower() not in pictures:
            image = _read_texture(library, path)
            name = None
            if image is not None:
                stem = path.replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[0]
                name = re.sub(r'[<>:"/\\|?*\s]+', "_", stem) + ".png"
                image.save(os.path.join(ray_folder(folder), name))
            else:
                report.append(f"Flow light: {path} is not in the game files")
            pictures[path.lower()] = name
        return pictures[path.lower()] or ""

    done = []
    for item in items:
        mesh, parts = item.get("mesh"), item.get("parts") or ()
        if mesh is None or not parts:
            continue
        ranges = face_ranges(mesh)
        stem = re.sub(r"\.(mesh|gim)$", "", item["name"], flags=re.I)
        for number, part in enumerate(parts[: len(ranges)]):
            shading = part.get("shading") or {}
            switches, textures = shading.get("switches", ()), shading.get("textures") or {}
            if "FLOW_LIGHT_ENABLE" not in switches or not all(textures.get(n) for n in FLOW_TEXTURES):
                continue
            values = {**DEFAULTS, **(shading.get("values") or {})}
            pattern, noise = (picture(textures[n]) for n in FLOW_TEXTURES)
            if not (pattern and noise):
                continue
            glows = "EMISSION_ENABLE" in switches and textures.get("EmissionTex")
            glow = picture(textures["EmissionTex"]) if glows else ""
            material = stem if len(ranges) == 1 else f"{stem}_{number}"
            if material in done:
                continue
            done.append(material)
            name = re.sub(r'[<>:"/\\|?*\s]+', "_", material)
            ray = ray_folder(folder)
            with open(os.path.join(ray, f"material_{name}.fx"), "w", encoding="utf-8", newline="\r\n") as file:
                file.write(flow_ray_material(material, values, pattern, noise, glow))
    if done:
        where = os.path.join(os.path.basename(folder), RAY_FOLDER)
        report.append(
            f"Moving outfit light for ray-mmd: in {where}, give each of the materials {', '.join(done)} the "
            "material_*.fx named after it in ray's MaterialMap tab (keep the folder together; it can go anywhere)."
        )
    return len(done)


RAY_FOLDER = "ray_materials"  # the export's ray-mmd materials, with NeoXtractor's copy of ray's shared code


def ray_folder(folder) -> str:
    """The export's ray-mmd folder in folder, with ray_common's shared code and its licence (written once)."""
    import os
    from core.mesh_converter.ray_common import COMMON, FILE_NAME, LICENSE, LICENSE_NAME

    ray = os.path.join(folder, RAY_FOLDER)
    os.makedirs(ray, exist_ok=True)
    for name, text in ((FILE_NAME, COMMON), (LICENSE_NAME, LICENSE)):
        if not os.path.isfile(os.path.join(ray, name)):
            with open(os.path.join(ray, name), "w", encoding="ascii", newline="\r\n") as file:
                file.write(text)
    return ray


def save_lens_effects(library, items, folder, report) -> int:
    """For a PMX: each moving lens (eye_lens) as a ray-mmd material with its iris, pattern and mask; returns the count."""
    import os
    from core.mesh_converter.mme_lens import ray_material

    done, eyes = set(), []
    for item in items:
        for part in item.get("parts") or ():
            lens = part.get("lens")
            if not lens:
                continue
            eyes.append(item["name"])
            if lens["name"] in done:
                continue
            pattern = _read_texture(library, lens["pattern"])
            ring = _read_texture(library, lens["ring"]) if lens["ring"] else None
            if pattern is None:
                report.append(f"Moving lens: {lens['pattern']} is not in the game files")
                continue
            done.add(lens["name"])
            ray = ray_folder(folder)
            names = {key: f"{lens['name']}_{key}.png" for key in ("iris", "pattern", "ring")}
            lens["base"].save(os.path.join(ray, names["iris"]))
            pattern.save(os.path.join(ray, names["pattern"]))
            if ring is not None:
                ring.save(os.path.join(ray, names["ring"]))
            ring_name = names["ring"] if ring is not None else ""
            material = os.path.join(ray, f"material_{lens['name']}.fx")
            with open(material, "w", encoding="utf-8", newline="\r\n") as file:
                file.write(ray_material(lens["layers"], names["iris"], names["pattern"], ring_name))
    if done:
        where, eye_list = os.path.join(os.path.basename(folder), RAY_FOLDER), ", ".join(dict.fromkeys(eyes))
        report.append(
            f"Moving lens for ray-mmd: in {where}, give the eye material(s) ({eye_list}) the "
            "material_*_lens*.fx named after them in ray's MaterialMap tab (keep the folder together; it can go "
            "anywhere)."
        )
    return len(done)


def _read_texture(library, texture):
    """A texture as RGBA (the game ships .dds for the .tga a material names), or None."""
    import io
    from PIL import Image

    for candidate in (texture.rsplit(".", 1)[0] + ".dds", texture, texture.rsplit(".", 1)[0] + ".png"):
        found = library.index.read(candidate)
        if found is None:
            continue
        try:
            return Image.open(io.BytesIO(found[0])).convert("RGBA")
        except Exception:
            get_logger().debug("Could not decode the texture %s", candidate, exc_info=True)
            continue
    return None


def _mvar_variant(library, path, texture) -> dict[str, dict] | None:
    """
    {material (lower case): {setting: value}} of the .mvar colour variant using `texture`, or None. Settings it
    leaves out keep the material's own.
    """
    found = _mvar_match(library, path, texture)
    return found[1] if found else None


def _mvar_match(library, path, texture) -> tuple[str, dict[str, dict]] | None:
    """(number, settings) of the .mvar colour variant using `texture` (see _mvar_variant), or None."""
    import json

    stem = path.rsplit(".", 1)[0]
    found = None
    for candidate in (stem + ".mvar", re.sub(r"_all$", "", stem) + ".mvar"):
        found = library.index.read(candidate)
        if found is not None:
            break
    if found is None:
        return None
    try:
        materials = json.loads(found[0].decode("utf-8"))
    except ValueError:
        return None
    wanted = texture.replace("/", "\\").lower()
    variants: dict[str, dict[str, dict]] = {}
    first: dict[str, str] = {}  # variant -> its first material's Tex0, as _wardrobe names it
    for name, material in materials.items() if isinstance(materials, dict) else ():
        if not isinstance(material, dict):
            continue
        columns = [
            str(column[1]) if isinstance(column, list) and len(column) > 1 else ""
            for column in material.get("columns", [])
        ]
        for number, variant in (material.get("variants") or {}).items():
            values = variant[1] if isinstance(variant, list) and len(variant) > 1 else {}
            if not isinstance(values, dict):
                continue
            settings = {
                column.removeprefix("uniform_"): values[str(place)]
                for place, column in enumerate(columns)
                if column.startswith("uniform_") and values.get(str(place)) not in (None, "")
            }
            tex = settings.pop("Tex0", None)
            if isinstance(tex, str):
                settings["Tex0"] = tex.replace("/", "\\")
                first.setdefault(str(number), settings["Tex0"].lower())
            if settings:
                variants.setdefault(str(number), {})[str(name).lower()] = settings
    # the variant _wardrobe took this texture from (its first material's Tex0); a recolour, so not variant 0
    # when another one matches too
    matching = sorted((number for number, tex in first.items() if tex == wanted), key=lambda n: (n == "0", n))
    return (matching[0], variants[matching[0]]) if matching else None


def incomplete_remake(library, gim) -> bool:
    """
    A remade model only partly installed: no .mvar for its colour variants and more materials in the .gim than in
    the .mtg (old textures on the new UVs). Checked only for models with colour-variant rows.
    """
    import xml.etree.ElementTree as ET

    stem = gim.rsplit(".", 1)[0]
    if library.index.locate(stem + ".mvar") is not None:
        return False
    found = library.index.read(gim)
    if found is None:
        return False
    try:
        root = ET.fromstring(found[0])
    except ET.ParseError:
        return False
    wanted = [int(sub.get("MtlIdx", 0)) for sub in root.iter() if re.fullmatch(r"Sub\d+", sub.tag)]
    if not wanted or max(wanted) == 0:
        return False
    node = root.find("MtgFile")
    mtg = ((node.get("MtgPath") if node is not None else None) or stem + ".mtg").replace("/", "\\")
    found_mtg = library.index.read(mtg)
    if found_mtg is None:
        return True
    try:
        group = ET.fromstring(found_mtg[0]).find("MaterialGroup")
        count = int(group.get("MaterialCount", 0)) if group is not None else 0
    except (ET.ParseError, ValueError):
        return False
    return max(wanted) >= count


def _recolour(library, items, texture, report, path=None):
    """
    A recolour: with the model's .mvar, each material gets the variant's own texture; otherwise the piece's
    colour texture (<stem>_af) is swapped for the row's (<stem>_02_af etc.).
    """
    texture = texture.replace("/", "\\")
    stem = texture.rsplit("\\", 1)[-1].rsplit(".", 1)[0].lower()
    by_material = _mvar_variant(library, path, texture) if path else None
    if by_material:
        images: dict[str, object] = {}
        swapped = 0
        for item in items:
            if item.get("body_piece"):
                continue
            for part in item["parts"]:
                settings = by_material.get(str(part.get("material") or "").lower(), {})
                part["shading"] = with_settings(part.get("shading"), settings)
                tex = settings.get("Tex0")
                if tex is None:
                    continue
                if tex.lower() not in images:
                    images[tex.lower()] = _read_texture(library, tex)
                    if images[tex.lower()] is None:
                        report.append(
                            f"Recolour texture {ntpath.basename(tex)} could not be read; that part keeps "
                            "its first colours."
                        )
                if images[tex.lower()] is not None:
                    part["image"], part["texture"] = images[tex.lower()], tex
                    swapped += 1
        if swapped:
            return items
    base_stem = re.sub(r"_\d+(?=(_[a-z]+)?$)", "", stem)  # female_x_lyzw_02_af -> female_x_lyzw_af
    image = _read_texture(library, texture)
    if image is None:
        report.append(f"Recolour texture {stem} could not be read; shown in its first colours.")
        return items

    def family(name):
        """male_clothes_146_hdyz_02_af and male_clothes_146_hdyz_04 -> male_clothes_146_hdyz (a colour map's set)."""
        return re.sub(r"(_?\d+)*(_(af|h|d|diff))?$", "", name)

    def is_colour_map(name):
        return not re.search(r"_(ao\d*|mask\w*|n|nm|normal|alpha|ramp|light\w*|spec\w*|emi\w*|fx\w*)$", name)

    swapped = 0
    for item in items:
        if item.get("body_piece"):
            continue
        for part in item["parts"]:
            part_stem = str(part.get("texture") or "").replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[0].lower()
            if not part_stem or not is_colour_map(part_stem):
                continue
            if (
                part_stem in (base_stem, stem)
                or (base_stem.startswith(part_stem) and stem != part_stem)
                or family(part_stem) == family(stem)
            ):
                part["image"] = image
                part["texture"] = texture
                swapped += 1
    if not swapped:  # one colour map for the whole piece (one or more parts)
        main = [part for item in items if not item.get("body_piece") for part in item["parts"]]
        used = {str(part.get("texture") or "").lower() for part in main}
        if main and len(used) == 1:
            for part in main:
                part["image"], part["texture"] = image, texture
        else:
            report.append(
                f"Recolour {stem}: no part of the model uses a matching colour texture; shown in its first colours."
            )
    return items


# How the game shows an outfit's attachments (the attachments table's logic_type picks the game's class
# DressAttachment_<type>, read from script.npk; most build on type 2). Their logic_params start
# [follow_anim (0/1), [clips it shows in], ...]; what follows differs (random sets, file paths, clip names).
SHOWN_IN_CLIPS = frozenset({2, 3, 4, 5, 6, 8, 10, 11, 12, 13, 14, 15, 16, 17, 21})
HIDDEN_IN_CLIPS = 7  # "not shown while the given clips play, the opposite of type 2"
MOVING = 1  # shown by walking or standing: logic_params [0] is 1 = while moving, 0 = while standing
FOLLOWS = 19  # "no condition, always shown, plays the owner's clip"
VEIL = 22  # 298's veil: [follow, born clip, leave clip, keyword, default clip, move clip, [move prefixes], idle]
NEVER = frozenset({"-"})  # a clip name no clip has: never shown


def attachment_rule(row) -> dict:
    """
    How the game shows one attachments row, from its class: {"show": clips it shows in (empty: any), "hide": clips it
    hides in, "follow": whether it plays the character's clip, "anim": {sex: the clip it plays instead}}. A type 1 piece
    shows only when it is the standing kind.
    """
    params = list(row.get("logic_params") or ())
    kind = row.get("logic_type")
    listed = frozenset(
        name.lower() for name in (params[1] if len(params) > 1 and isinstance(params[1], list) else ())
        if isinstance(name, str)
    )
    follow = bool(params[0]) if params and isinstance(params[0], (int, float, bool)) else False
    show, hide = frozenset(), frozenset()
    if kind in SHOWN_IN_CLIPS:
        show = listed
    elif kind == HIDDEN_IN_CLIPS:
        hide = listed
    elif kind == MOVING:
        show = frozenset() if params and params[0] == 0 else NEVER
    elif kind == FOLLOWS:
        follow = True
    elif kind == VEIL:
        follow = bool(params[0]) if params else True
        show = frozenset({params[7].lower()}) if len(params) > 7 and isinstance(params[7], str) else NEVER
    anim = {
        sex: str(row[field]) for sex, field in (("male", "male_socket_anim"), ("female", "female_socket_anim"))
        if isinstance(row.get(field), str) and row.get(field)
    }
    return {"show": show, "hide": hide, "follow": follow, "anim": anim}


def prop_clips(row) -> frozenset:
    """The clips an attachment shows during (lower case; empty: in any clip it is not hidden in): attachment_rule."""
    return attachment_rule(row)["show"]


def shown_in(item, clip: str | None) -> bool:
    """Whether a piece with an attachment rule ("clips", "hide_clips") shows while clip plays."""
    name = (clip or "").lower()
    if not name:
        return True
    return (not item.get("clips") or name in item["clips"]) and name not in (item.get("hide_clips") or ())


def effect_models(read, path) -> list[str]:
    """
    The models of an effect made only of animated models (Model nodes with a .gim and an AnimName), else []: shown
    as props of the pose, since as effect meshes they would stay in their rest pose.
    """
    import xml.etree.ElementTree as ET

    data = read(path)
    try:
        root = ET.fromstring(data) if data else None
    except ET.ParseError:
        return []
    nodes = list(root) if root is not None else []
    models = [str(node.get("ModelName") or "").replace("/", "\\") for node in nodes]
    if not nodes or any(
        node.tag != "Model" or not node.get("AnimName") or not model.lower().endswith(".gim")
        for node, model in zip(nodes, models)
    ):
        return []
    return models


def attachment_effects(tables, ids, sex, clip, named_only=False) -> list[tuple[int, str, str]]:
    """
    [(attachment id, .sfx, rig socket)] of the effects a worn piece's socket_list rows hang on the character in the
    clip (attachment_rule). logic_type 3 (random) shows its likeliest, 15 each. named_only: rows naming the clip.
    """
    if not ids:
        return []
    try:
        table = tables.keyed_rows("attachments")
    except Exception:
        return []
    limit = 2 if sex == "female" else 1
    clip = (clip or "").lower()
    found = []
    for number in ids:
        row = table.get(number) if isinstance(number, int) else None
        if not isinstance(row, dict) or row.get("sex_limit") not in (None, 0, limit):
            continue
        params = list(row.get("logic_params") or ())
        rule = attachment_rule(row)
        names = rule["show"]
        if (names or named_only) and clip not in names or clip in rule["hide"]:
            continue
        socket = str(row.get("socket") or "")
        path = str(row.get("path") or "")
        effects = []
        if path.lower().endswith(".sfx"):
            effects.append((path, socket))
        elif row.get("logic_type") == 3:
            weighted = [entry for value in params[2:] if isinstance(value, list) for entry in value
                        if isinstance(entry, list) and len(entry) == 2 and str(entry[1]).lower().endswith(".sfx")]
            if weighted:
                effects.append((str(max(weighted, key=lambda entry: entry[0])[1]), socket))
        elif row.get("logic_type") == 15:
            effects += [(str(value[0]), str(value[1])) for value in params[2:]
                        if isinstance(value, list) and len(value) == 2 and str(value[0]).lower().endswith(".sfx")]
        found += [(number, sfx.replace("/", "\\"), place) for sfx, place in effects if place]
    return found


def lasting_effect(tables, number, clip) -> tuple[str | None, str, str] | None:
    """
    (start .sfx or None, lasting .sfx, rig socket) of an outfit's lasting effect (its changzhu row, number) while clip
    plays, or None. Not used by the Creator: only the game's world shows it.
    """
    if not number or not clip:
        return None
    try:
        row = tables.keyed_rows("changzhu").get(number)
    except Exception:
        return None
    if not isinstance(row, dict) or not row.get("sfx_path"):
        return None
    clip = clip.lower()
    clips = {str(name).lower() for name in row.get("persist_anim") or () if isinstance(name, str)}
    if clip not in clips and clip != str(row.get("trigger_anim") or "").lower():
        return None
    start = str(row.get("start_sfx_path") or "")
    return (
        start.replace("/", "\\") if start.lower().endswith(".sfx") else None,
        str(row["sfx_path"]).replace("/", "\\"),
        str(row.get("socket_point") or "fx"),
    )


def _socket_triggers(library, path) -> dict:
    """
    {socket: frozenset of clips} for the sockets an outfit's own .gim keeps hidden (MustShow false) and shows only
    when its Triggers name them in a clip (Type 4); sockets no trigger names are left out.
    """
    import xml.etree.ElementTree as ET

    if not path:
        return {}
    found = library.index.read(path.rsplit(".", 1)[0] + ".gim")
    try:
        root = ET.fromstring(found[0]) if found is not None else None
    except ET.ParseError:
        return {}
    if root is None:
        return {}
    table = root.find("Sockets")
    hidden = {s.get("Name") for s in (table if table is not None else []) if s.get("MustShow") not in ("true", "1")}
    clips: dict[str, set] = {}
    triggers = root.find("Triggers")
    for clip in triggers if triggers is not None else []:
        for trigger in clip.iter("trigger"):
            name = trigger.get("SocketName")
            if trigger.get("Type") == "4" and name in hidden:
                clips.setdefault(name, set()).add(clip.tag.lower())
    return {name: frozenset(found) for name, found in clips.items()}


def _outfit_sockets(library, path) -> dict:
    """{socket: (bone, matrix)} of an outfit's own .gim, for pieces the rig has no socket for (307_gxzlg's ribbons)."""
    from core.npk import accessory_sockets

    table = _gim_sockets(library, path.rsplit(".", 1)[0] + ".gim") if path else None
    places = {s.get("Name"): (s.get("BoneName"), accessory_sockets.socket_matrix(s))
              for s in (table if table is not None else [])}
    return {name: (accessory_sockets.bone_key(bone), matrix) for name, (bone, matrix) in places.items()
            if bone and matrix is not None}


def _emote_bone(sockets, bone: str, sex: str, wearer: str | None) -> tuple:
    """
    (name, rest matrix) of a bone of sex's rig when its emote plays on the wearer's body: a held thing is at the
    wearer's hand. The name is None when the body is sex's own.
    """
    from core.mesh_converter.moved_clip import PARENTS, PROPS, worn_name

    rest = sockets.rest(sex)
    if wearer in (None, sex):
        return None, rest[bone]
    own, holder = sockets.rest(wearer), PARENTS.get(bone, bone) if bone in PROPS else bone
    name = worn_name(bone, own)
    if holder not in own or (name != bone and holder == bone):
        return name, rest[bone]
    return name, rest[bone] @ np.linalg.inv(rest[holder]) @ own[holder]


def emote_pieces(library, path, ids) -> set:
    """
    Those of an outfit's attachments (ids) that belong to its poses and are held or stand beside the character, and its
    own cloth. What is worn on the head stays with the head.
    """
    from core.mesh_converter.rig_fit import HEAD
    from core.npk import accessory_sockets

    try:
        table = library.tables.keyed_rows("attachments")
    except Exception:
        return set()
    sockets, triggered = accessory_sockets.for_library(library), _socket_triggers(library, path)
    own = _outfit_sockets(library, path)
    found = set()
    for number in ids:
        row = table.get(number) if isinstance(number, int) else None
        if not isinstance(row, dict) or row.get("logic_type") == VEIL:
            continue
        rule, name = attachment_rule(row), row.get("socket")
        places = [sockets.sockets(sex).get(name) for sex in ("male", "female")] + [own.get(name)]
        cloth = "/clothes/" in str(row.get("path")).lower().replace("\\", "/")
        if (cloth or rule["show"] or rule["hide"] or name in triggered) and not any(p and p[0] == HEAD for p in places):
            found.add(number)
    return found


def attachment_items(library, path, sockets, report, sex=None, wearer=None, texture=None):
    """
    The extra pieces an outfit hangs on sockets of the rig or of its own (sockets: the dress row's attachment ids). A
    piece shown only in some clips carries them as "clips". wearer: the body that plays sex's version of the emotes,
    when the other's: the pieces hang where the emote has them ("emote": the bone's name in its own rig). texture:
    the worn recolour's, for the pieces that follow it.
    """
    from core.npk import accessory_sockets

    ids = list(sockets or ())
    if not ids:
        return []
    try:
        table = library.tables.keyed_rows("attachments")
    except Exception:
        return []
    sex = sex or ("female" if "\\girl\\" in path.lower() else "male")
    sockets = accessory_sockets.for_library(library)
    socket_table, rest = sockets.sockets(sex), sockets.rest(sex)
    loader = model_loader(library)
    triggered, own_sockets = _socket_triggers(library, path), _outfit_sockets(library, path)
    # an outfit lists both sexes' versions of a prop on one socket; the wearer's is shown (sex_limit 1 boy, 2 girl, 0
    # both)
    limit = 2 if sex == "female" else 1
    pieces = []
    for number in ids:
        row = table.get(number)
        if not isinstance(row, dict) or not row.get("path") or row.get("sex_limit") not in (None, 0, limit):
            continue
        gim = row["path"].replace("/", "\\")
        if not gim.lower().endswith((".gim", ".mesh")):
            continue  # particle effects (.sfx) and the like: nothing to show
        socket = socket_table.get(row.get("socket")) or own_sockets.get(row.get("socket"))
        if socket is None or socket[0] not in rest:
            report.append(f"{ntpath.basename(gim)}: socket {row.get('socket')} not found")
            continue
        model = loader.model(gim)
        if model is None:
            report.append(f"{ntpath.basename(gim)}: not readable")
            continue
        bone, offset = socket
        worn, still = _emote_bone(sockets, bone, sex, wearer)
        place = offset @ still
        rule = attachment_rule(row)
        if row.get("socket") not in socket_table and model[0].bone_matrix:
            place = np.linalg.inv(np.asarray(model[0].bone_matrix[0], float)) @ place  # it is modelled in its place
        name = gim.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
        piece = _hung_piece(model, name, gim, place, bone, offset, worn, still)
        clips = rule["show"]
        if row.get("logic_type") == VEIL or "\\clothes\\" in gim.lower():
            piece["cloth"] = True
        if row.get("logic_type") == FOLLOWS:
            piece["attach"]["rest_clip"] = "idle"  # its own for the clips it has no version of
        if texture and row.get("follow_clothes_material_variant"):
            _recolour(library, [piece], texture, report, gim)
        if rule["hide"]:
            piece["hide_clips"] = rule["hide"]
        if not rule["follow"] and rule["anim"].get(sex):
            piece["attach"]["clip"] = rule["anim"][sex]  # it plays its own clip, whatever the character plays
        if row.get("socket") in triggered:
            # the outfit's .gim hides this socket and shows it only in the clips its Triggers name: Poltergeist's
            # Parade's balloons are in the row's idle_ppg but not in the gim's, and the game's idle has none
            clips = (clips or triggered[row["socket"]]) & triggered[row["socket"]]
            clips = clips or frozenset({"-"})
        if clips:
            piece["clips"] = clips
        pieces.append(piece)
    report_loading(report, loader)
    return pieces


def load_wardrobe_items(library, path, report, texture=None, sockets=(), sex=None):
    """
    A wardrobe piece as export items, with an outfit's body piece and socketed pieces (sockets: attachment ids; a
    ("flip",) entry puts an earring or brooch on the other side, an ("emote", sex, ids) one hangs what the poses of
    the outfit's own sex bring). sex: the wearer's rig (default: the file's).
    """
    import xml.etree.ElementTree as ET

    items = load_face_items(library, [path], [], None, report)
    special = {entry[0]: tuple(entry) for entry in sockets if isinstance(entry, (tuple, list)) and entry}
    sockets = [entry for entry in sockets if not isinstance(entry, (tuple, list))]  # the IDs of the attachments
    if "pet" in special:
        if texture:  # one of its colours (an .mvar variant)
            items = _recolour(library, items, texture, report, path)
        return _pet_items(library, items, special["pet"], sex or "female", report)
    if is_owl(path):
        return _owl_on_root(library, items, path, sex or "female", report)
    if is_wand(path):
        return _hold_wand(library, items, sex or "female", report)
    if texture:
        items = _recolour(library, items, texture, report, path)
    if _hung_on_its_socket(library, path, sockets):
        items = []  # the game draws this piece only where its socket hangs it (Lavish Danglers on the ear)
    items += attachment_items(library, path, sockets, report, sex, texture=texture)
    if "emote" in special:
        items += attachment_items(library, path, special["emote"][2], report, special["emote"][1], sex, texture)
    if "\\clothes\\" in path.lower():
        items += own_models(library, path, sex or _piece_sex(path))
        gim_path = _body_piece(library, path, texture)
        found = library.index.read(gim_path) if gim_path else None
        if found is not None:
            try:
                target = (ET.fromstring(found[0]).get("Mesh") or "").strip()
            except ET.ParseError:
                target = ""
            model = model_loader(library).model(gim_path)
            if model is not None:
                name = target.rsplit("\\", 1)[-1].rsplit(".", 1)[0] if target else "body"
                items.append({"name": name, "mesh": model[0], "parts": [dict(p) for p in model[1]], "body_piece": True})
        return fit_items(library, items, _piece_sex(path), sex)
    # Earrings, glasses, hats: the game hangs these on sockets of the character rig
    from core.npk.accessory_sockets import for_library

    sockets = for_library(library)
    sex = sex or ("female" if "\\girl\\" in path.lower() else "male")
    placed = _on_the_head(sockets, sockets.attach(items, path, sex, report, flip="flip" in special), path, sex)
    if not any(item.get("socket_bone") for item in placed):
        placed = placed + own_models(library, path, sex)  # a bag, skinned like clothes
    return fit_items(library, placed, _piece_sex(path), sex)


def _piece_sex(path) -> str | None:
    """The rig a wardrobe piece is made for (None: either, as wands, owls and pets)."""
    from core.mesh_converter.body_size import sex_of

    return sex_of(path)


def _body_piece(library, path, texture=None) -> str | None:
    """The outfit's body piece: <outfit>_body.gim, else the worn colour's, else the one in its folder."""
    candidates = [path.rsplit(".", 1)[0] + "_body.gim"]
    if texture:
        candidates.append(texture.rsplit(".", 1)[0] + "_body.gim")
    for candidate in candidates:
        if library.index.locate(candidate) is not None:  # only whether it is there: it is read once, later
            return candidate
    folder = path.rsplit("\\", 1)[0].lower() + "\\"
    in_folder = sorted(
        name
        for name in library.index.manifest()
        if name.lower().startswith(folder) and name.lower().endswith("_body.gim") and "\\" not in name[len(folder) :]
    )
    return in_folder[0] if in_folder else None


def _hung_on_its_socket(library, path, sockets) -> bool:
    """Whether one of the piece's attachments hangs its own model on a socket (then that copy is the one shown)."""
    own = path.rsplit(".", 1)[0].lower() + ".gim"
    rows = library.tables.keyed_rows("attachments") if sockets else {}
    return any(str((rows.get(number) or {}).get("path") or "").replace("/", "\\").lower() == own for number in sockets)


def _on_the_head(sockets, items, path, sex):
    """
    Earrings, glasses and hats whose bones hang on no bone of the character (the left earring of
    male_earring_141_yxzs, a dangle chain of its own) on the head, where they are modelled, so they follow it.
    """
    from core.npk.accessory_sockets import _place

    parts = path.lower().split("\\")
    if len(parts) < 6 or parts[5] not in ("earring", "glasses", "hat"):
        return items
    rest = sockets.rest(sex)
    own = sockets.rest(_piece_sex(path) or sex)  # where it is modelled: a piece of the other catalogue is fitted later
    head = next((name for name in rest if name.lower().replace(" ", "_") == "bip001_head"), None)
    if head is None or head not in own:
        return items
    placed = []
    for item in items:
        mesh = item.get("mesh")
        names = list(getattr(mesh, "bone_name", None) or [])
        if names and not any(name in rest for name in names):
            item = dict(item, mesh=_place(mesh, np.eye(4), head, own[head], item["name"]))
        placed.append(item)
    return placed


_BODY_SKINS: dict = {}


def ghost_of(dress) -> int | None:
    """
    The special skin (material_plus ghost_data) an outfit always gives its wearer, or None. Skins the game sells apart
    from their outfit are not included.
    """
    if not dress.get("open_ghost") or dress.get("ghost_unlock_item_id"):
        return None
    return int(dress.get("ghost_mp_id") or 0) or None


def other_body_skin(library, texture: str, tone, ghost=None):
    """
    The skin for a body piece drawn on the other catalogue's face atlas (a girl's outfit on a boy): that face's own
    texture in the same tone, without makeup, or None. The atlases differ, so the made-up face texture can't be used.
    """
    from core.npk.face_makeup import Look

    if library is None or tone is None:
        return None
    folder = ntpath.dirname(str(texture).replace("/", "\\"))
    stem = ntpath.basename(folder).lower()
    match = re.match(r"(fe)?male_body_\d+$", stem)
    if not match:
        return None
    sex = "female" if match.group(1) else "male"
    key = (id(library), folder.lower(), tone, ghost)
    if key not in _BODY_SKINS:
        image = None
        try:
            if any(number == tone for number, *_rest in library.skins(folder)):
                image = library.bake(folder, sex, Look(skin=tone, ghost=ghost))
        except Exception:  # pylint: disable=broad-except
            image = None
        _BODY_SKINS[key] = image
    return _BODY_SKINS[key]


def dress_wardrobe_items(items, skin, sex=None, library=None, tone=None, ghost=None):
    """
    Body pieces wear the made-up face texture: their skin lives in its atlas. A piece on the other catalogue's atlas
    (sex: the wearer's) wears that one in the same tone and ghost skin (other_body_skin), else its own.
    """
    output = []
    for source in items:
        item = dict(source, parts=[dict(part) for part in source["parts"]])
        if skin is not None:
            for part in item["parts"]:
                stem = os.path.basename(str(part.get("texture") or "")).rsplit(".", 1)[0].lower()
                if not FACE_TEXTURE.match(stem):
                    continue
                if sex and stem.startswith("female") != (sex == "female"):
                    other = other_body_skin(library, part.get("texture"), tone, ghost)
                    if other is not None:
                        part["image"], part["texture"] = other, "skin.png"
                    continue
                part["image"] = skin
                part["texture"] = "skin.png"
        output.append(item)
    return output


def item_shading(item, skin, tone, face=False):
    """
    Each part's shading (cartoon_shading, or None) as worn. skin: the face's shading (None: plain), tone: the skin
    tone's settings, face: whether the item is the face. The body keeps its own material apart from the tone.
    """
    is_face = face and re.match(r"(fe)?male_body_\d+", item["name"].lower()) is not None
    output = []
    for part in item["parts"]:
        shading = part.get("shading")
        if is_face:
            shading = with_settings(skin, tone)
        elif shading is not None and shading["shader"] == "cartoon_face" and part.get("texture") == "skin.png":
            shading = with_settings(shading, tone) if skin is not None else None
        output.append(shading)
    return output


def hair_original(hair_data, hair):
    """The hairstyle's own texture (PIL) for its cut-out edges, cached."""
    originals = hair_data["originals"]
    if hair["folder"] not in originals:
        from core.npk.stage_export import StageLoader

        model = StageLoader(hair_data["dye"].index).model(hair["mesh"])
        originals[hair["folder"]] = next(
            (part.get("image") for part in (model[1] if model else []) if part.get("image") is not None), None
        )
    return originals[hair["folder"]]


def bake_hair(hair_data, hair_choice, notes):
    """The dyed hair texture for (hair, colour 1, colour 2), or None when no dye is chosen."""
    if not hair_choice:
        return None
    hair, color1, color2 = hair_choice
    if hair is not None and not hair.get("qs") and hair.get("preset_texture"):
        # Some basic hairstyles keep one model and swap only the texture per colour: the chosen colour's texture
        return _read_texture(SimpleNamespace(index=hair_data["dye"].index), hair["preset_texture"])
    if hair is None or (color1 is None and color2 is None) or not hair.get("qs"):
        return None  # nothing to change: no dye picked, or a basic hairstyle whose colour comes with its model
    color1 = color1 if color1 is not None else color2
    color2 = color2 if color2 is not None else color1
    try:
        return hair_data["dye"].bake(hair, color1, color2, hair_original(hair_data, hair))
    except Exception as exc:
        notes.append(f"Hair dye: {exc}")
        return None


def hair_with_preset(hair, number: int):
    """A basic hairstyle in one of its preset colours (unchanged when it has no such colour)."""
    presets = hair.get("presets") or ()
    if not 0 <= number < len(presets):
        return hair
    preset = presets[number]
    return dict(hair, mesh=preset["mesh"], preset_texture=preset["texture"], preset=number)


def hair_is(hair, saved) -> bool:
    """Whether this hairstyle is the saved one: its model (in any of its preset colours) or its folder."""
    meshes = [preset["mesh"] for preset in hair.get("presets") or ()]
    return saved is not None and saved in (hair.get("mesh"), hair.get("folder"), *meshes)


def saved_preset(hair, saved, number) -> int:
    """
    The preset colour of a saved hairstyle. number is None in looks saved without it: then it is the colour whose
    model was saved, or the first when all the colours share one model.
    """
    meshes = [preset["mesh"] for preset in hair.get("presets") or ()]
    if isinstance(number, int) and 0 <= number < len(meshes):
        return number
    return meshes.index(saved) if saved in meshes else 0


def _model_texture(library, gim: str) -> str | None:
    """A model's own main texture (Tex0 of its .mtg)."""
    found = library.index.read(gim.rsplit(".", 1)[0] + ".mtg")
    match = re.search(rb'<Tex0 Value="([^"]+)"', found[0]) if found else None
    return match.group(1).decode("utf-8", "replace").replace("/", "\\") if match else None


def offered_shapes(library) -> dict[str, list[str]]:
    """
    Face model -> the shape suffixes the game offers for it, in its order (role_face): "00"/"0" is the base face,
    "01", ... are <face>_<suffix>.mb. Shape files a face has but the game never offers are left out of this list.
    """
    try:
        models = {row["id"]: row.get("face_model") for row in library.tables.keyed_rows("face_shape").values()}
        offered: dict[str, list[str]] = {}
        rows = sorted(library.tables.keyed_rows("role_face").values(), key=lambda r: (r.get("sort", 0), r.get("id", 0)))
        for row in rows:
            model = models.get(row.get("shape_id"))
            suffix = str(row.get("bone_suffix", ""))
            if model and suffix not in offered.setdefault(model, []):
                offered[model].append(suffix)
        return offered
    except Exception:
        return {}


# Exclusive skin tones (face_skincolor.is_exclusive_skin) offered next to the standard ones
EXTRA_SKIN_TONES = (49,)


def skin_icons(library) -> dict[str, dict[int, tuple[int, str]]]:
    """Per sex: skin variant (model_mtg_id) -> (order, swatch sprite) for the offered tones and EXTRA_SKIN_TONES."""
    result: dict[str, dict[int, tuple[int, str]]] = {"male": {}, "female": {}}
    try:
        for row in library.tables.keyed_rows("face_skincolor").values():
            if not row.get("is_default_skin") and int(row.get("model_mtg_id", 0)) not in EXTRA_SKIN_TONES:
                continue
            sex = "male" if row.get("sex") == 1 else "female"
            result[sex].setdefault(
                int(row.get("model_mtg_id", 0)), (int(row.get("order", 999)), str(row.get("icon", "")))
            )
    except Exception:
        get_logger().warning("Could not read the skin tone table (face_skincolor)", exc_info=True)
    return result


TRAIT_KEYS = ("yifu_qd", "yifu_zc", "yifu_jx", "jiaju_dunhuang", "yifu_ccgb", "yifu_syzp")  # game_tables.TRAITS


def face_presets(library, faces, files) -> list[dict]:
    """
    The face presets in the game's order (role_face): {key "<folder>|<shape .mb or ''>", name, icon}, then the
    faces and shapes it never offers.
    """
    presets, seen = [], set()

    def face_picture(stem):
        """The face list's picture of a face or face shape (image/face/faces/<stem>_192), if the game has one."""
        path = f"image/face/faces/{stem}_192.png"
        return path if library.index.locate(path.replace("/", "\\")) is not None else None

    folder_of = {folder.rsplit("\\", 1)[-1].lower(): folder for folder in faces}
    shape_file = {}
    for folder in faces:
        for path in files.get(folder, []):
            if path.lower().endswith(".mb"):
                shape_file[(folder, path.rsplit("\\", 1)[-1][:-3].rsplit("_", 1)[-1])] = path
    try:
        tables = library.tables
        models = {row["id"]: row.get("face_model") for row in tables.keyed_rows("face_shape").values()}
        english = {
            key: row.get("text_en", "")
            for key, row in tables.keyed_rows("item_text_os_en").items()
            if isinstance(row, dict)
        }
        item_of = {}
        for _item_id, row in sorted(tables.keyed_rows("item").items(), key=lambda kv: str(kv[0])):
            if isinstance(row, dict) and row.get("type") == 200 and row.get("mini_type"):
                item_of.setdefault(row["mini_type"], row)
        rows = sorted(
            tables.keyed_rows("role_face").values(),
            key=lambda r: (r.get("sex", 0), r.get("hide_in_ui", 0), r.get("sort", 0), r.get("id", 0)),
        )
    except Exception:
        rows, models, english, item_of = [], {}, {}, {}
    from core.npk.game_tables import local_name

    for row in rows:
        folder = folder_of.get(str(models.get(row.get("shape_id")) or "").lower())
        if folder is None:
            continue
        suffix = str(row.get("bone_suffix", ""))
        shape = shape_file.get((folder, suffix), "") if suffix.strip("0") else ""
        if suffix.strip("0") and not shape:
            if any(path.lower().endswith(".mb") for path in files.get(folder, [])):
                continue  # the shape file is not in this install
            # a face without shape files, though its row names one: the face as it is
        key = f"{folder}|{shape}"
        if key in seen:
            continue
        seen.add(key)
        face = folder.rsplit("\\", 1)[-1]
        stem = f"{face}_{suffix}" if shape else face
        item = item_of.get(row.get("id")) or {}
        title = english.get(item.get("name", ""), "")
        icon = item.get("icon_path")
        if icon and icon.endswith("pic_item_face.png"):
            icon = face_picture(stem)  # the generic item icon: use the face's own picture
        rarity = item.get("rarity") if item.get("rarity") in (1, 2, 3, 4, 5) else None
        traits = tuple(key for key in TRAIT_KEYS if key in set(item.get("item_tags") or ()))
        presets.append(
            {
                "key": key,
                "name": f"{title}  ·  {stem}" if title else stem,
                "local": local_name(tables, item, stem) if title else None,
                "icon": icon,
                "rarity": rarity,
                "traits": traits,
                "tags": tuple(str(t) for t in (item.get("item_tags") or ())),
            }
        )
    # Faces with no preset in the game are added as plain base faces. Their extra shape files are left out, since
    # the game never uses them.
    for folder in faces:
        face = folder.rsplit("\\", 1)[-1]
        if f"{folder}|" not in seen:
            presets.append({"key": f"{folder}|", "name": f"{face} (base face)", "icon": face_picture(face)})
            seen.add(f"{folder}|")
    return presets


def choice_key(path, texture):
    return f"{path}|{texture or ''}"


_FITTED: dict = Bounded(64)  # (id(mesh), from, to): (mesh, fitted mesh)
_SKULLS: dict = {}  # (id(library), sex): skull landmarks of the sex's first face
SKULL_FACE = "{sex}_body_01"


def _skull(library, sex: str):
    """rig_fit.skull_landmarks of a sex's first face, in its rig's head bone frame (None when it can't be read)."""
    from core.mesh_converter import rig_fit
    from core.npk.accessory_sockets import for_library

    key = (id(library), sex)
    if key not in _SKULLS:
        found = None
        try:
            name = SKULL_FACE.format(sex=sex)
            folder = BODY_FOLDERS[0 if sex == "male" else 1] + name
            mesh = load_face_items(library, [f"{folder}\\{name}.mesh"], [], None, [])[0]["mesh"]
            head = np.asarray(for_library(library).rest(sex)[rig_fit.HEAD], float)
            points = np.c_[np.asarray(mesh.position, float), np.ones(len(mesh.position))] @ np.linalg.inv(head)
            found = rig_fit.skull_landmarks(points[:, :3])
        except Exception:
            get_logger().debug("No skull landmarks for %s", sex, exc_info=True)
        _SKULLS[key] = found
    return _SKULLS[key]


def fit_items(library, items, piece_sex, sex) -> list:
    """
    The items of a piece made for piece_sex's rig as worn by sex's: skinned meshes fitted onto its body (rig_fit).
    Pieces hung on a socket are left alone: they are put on the wearer's own sockets already.
    """
    if not sex or not piece_sex or piece_sex == sex or library is None:
        return items
    from core.mesh_converter import rig_fit
    from core.npk.accessory_sockets import for_library

    sockets = for_library(library)
    rest_from, rest_to = sockets.rest(piece_sex), sockets.rest(sex)
    if not rest_from or not rest_to:
        return items
    output = []
    for item in items:
        mesh = item.get("mesh")
        if mesh is None or item.get("socket_bone") or item.get("attach"):
            output.append(item)
            continue
        key = (id(mesh), piece_sex, sex)
        kept = _FITTED.get(key)
        if kept is None or kept[0] is not mesh:
            head = rig_fit.head_map(_skull(library, piece_sex), _skull(library, sex))
            kept = _FITTED[key] = (mesh, rig_fit.fit(mesh, rest_from, rest_to, head))
        output.append(dict(item, mesh=kept[1]) if kept[1] is not mesh else item)
    return output


def _hair_pieces(library, path: str) -> list:
    """
    [(rig socket, model)] a hairstyle's dress row hangs beside its own model (dress_effect_params), such as a second
    braid or ribbons. path: its mesh, or a hat's trimmed copy.
    """
    stem = path.rsplit("\\", 1)[-1].rsplit(".", 1)[0].lower()
    try:
        rows = library.tables.keyed_rows("role_dress").values()
    except Exception:
        return []
    for row in rows:
        entries = row.get("dress_effect_params") if isinstance(row, dict) else None
        model = str(row.get("model") or "").lower() if entries else ""
        if "/hair/" not in model or model.rsplit("/", 1)[-1].rsplit(".", 1)[0] != stem:
            continue
        return [(entry[0], str(entry[1]).replace("/", "\\")) for entry in entries
                if isinstance(entry, (list, tuple)) and len(entry) > 1 and str(entry[1]).lower().endswith(".gim")]
    return []


def load_hair_items(library, path: str, report) -> list[dict]:
    """A hairstyle (or a hat's trimmed copy) as export items, with the pieces the game hangs beside it."""
    from core.npk import accessory_sockets

    items = load_face_items(library, [path], [], None, report)
    hung = _hair_pieces(library, path)
    if not hung:
        return items
    sockets = accessory_sockets.for_library(library)
    sex = _piece_sex(path) or "female"
    table, rest = sockets.sockets(sex), sockets.rest(sex)
    loader = model_loader(library)
    for name, gim in hung:
        socket = table.get(name)
        if socket is None or socket[0] not in rest:
            report.append(f"{ntpath.basename(gim)}: socket {name} not found")
            continue
        bone, offset = socket
        items += _hung_models(loader, [gim], offset, rest[bone], bone, {})
    return items


def dress_hair_items(items, hair, dyed, library=None, sex=None):
    """
    Copies of the hair items wearing the dyed texture (when a dye is chosen); a hairstyle of the other catalogue
    fitted onto the wearer (sex).
    """
    output = []
    for source in fit_items(library, items, hair.get("sex"), sex):
        item = dict(source, parts=[dict(part) for part in source["parts"]])
        if dyed is not None:
            stem = hair["folder"].rsplit("\\", 1)[-1]
            for part in item["parts"]:
                texture = str(part.get("texture") or "")
                if not texture or texture.lower().startswith(hair["folder"].lower()):
                    part["image"] = dyed
                    part["texture"] = f"{stem}_dyed.png"
        output.append(item)
    return output


def _wardrobe_choice(choice) -> tuple:
    """(path, texture, sockets) from a path, (path, texture) or (path, texture, sockets)."""
    if not isinstance(choice, tuple):
        return choice, None, ()
    texture = choice[1] if len(choice) > 1 else None
    sockets = choice[2] if len(choice) > 2 else ()
    return choice[0], texture, tuple(sockets or ())


def face_folder_of(path: str | None) -> str | None:
    """The face folder (...\\body\\<face>) a Characters-tab path is in, or None."""
    if not path:
        return None
    lower = str(path).lower()
    for root in BODY_FOLDERS:
        if lower.startswith(root):
            rest = str(path)[len(root) :].split("\\")
            if rest and rest[0] and re.search(r"_body_\d+$", rest[0].lower()):
                return str(path)[: len(root)] + rest[0]
    return None


def without_old_eye_faces(mesh_paths):
    """Leave out <face>_all_jr.mesh (an old face with built-in eyeballs) when the plain face mesh is there."""
    lowered = {p.lower() for p in mesh_paths}
    kept = []
    for path in mesh_paths:
        lower = path.lower()
        if lower.endswith("_all_jr.mesh"):
            plain = lower[: -len("_all_jr.mesh")]
            if plain + ".mesh" in lowered or plain + "_all.mesh" in lowered:
                continue
        kept.append(path)
    return kept


def load_face_items(library, mesh_paths, files, shape_path, report, progress=None, cancelled=None):
    """The face folder's meshes as export items (face, eyes, lashes, eyebrows), in the chosen face shape."""
    from core.mesh_converter import face_shapes
    from gui.widgets.character_exports import textured_model

    metadata = [p for p in files if p.lower().endswith((".gim", ".mtg", ".mvar"))]
    mesh_paths = without_old_eye_faces(mesh_paths)
    loader = model_loader(library)
    items = []
    for number, path in enumerate(mesh_paths):
        if cancelled is not None and cancelled():
            raise InterruptedError
        if progress is not None:
            progress(f"Loading {ntpath.basename(path)}", number, len(mesh_paths) + 2)
        model = textured_model(loader, path, metadata)
        if model is None:
            report.append(f"{ntpath.basename(path)}: not readable")
            continue
        mesh = model[0]
        if re.search(r"_body_\d+(_all)?\.mesh$", path.lower()):
            mesh = face_shapes.mirror_normal_fix(mesh)
        items.append(
            {
                "name": path.rsplit("\\", 1)[-1].rsplit(".", 1)[0],
                "mesh": mesh,
                "parts": [dict(part) for part in model[1]],
            }
        )
    # The face mesh is listed twice in many folders (<face>.mesh and <face>_all.mesh): keep one
    seen, unique = set(), []
    for item in items:
        key = (len(item["mesh"].position), len(item["mesh"].face), item["name"].replace("_all", ""))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    items = unique
    if not items:
        raise ValueError("No meshes could be loaded for this face.")
    if shape_path:
        found = library.index.read(shape_path)
        if found is not None:
            bones = face_shapes.shape_by_name(
                face_shapes.read_mb(found[0]), face_shapes.reference_mesh([i["mesh"] for i in items])
            )
            for item in items:
                if re.search(r"_eye_(l|r|jyq)_", item["name"].lower()):
                    item["mesh"] = face_shapes.apply_shape_to_eyes(item["mesh"], bones)
                else:
                    item["mesh"] = face_shapes.apply_shape(item["mesh"], bones)
    report_loading(report, loader)
    return items


_HALVES: dict[int, tuple] = Bounded(33)


def _halves(mesh):
    """The left/right halves of a face mesh, made once per mesh (so redraws reuse them)."""
    from core.npk import face_makeup

    found = _HALVES.get(id(mesh))
    if found is None or found[0] is not mesh:
        found = _HALVES[id(mesh)] = (mesh, face_makeup.split_by_side(mesh))
    return found[1]


def dress_face_items(library, items, sex, face, look, baked, eye, brow):
    """
    Copies of the face items wearing the look: the baked face texture (split into left/right halves
    when the look has a one-cheek decal), the iris and eyebrow textures. Returns (items, eye meshes dressed).
    """
    sides = tuple(baked)
    output, eye_meshes = [], 0
    # Faces have either old one-piece eyeballs (<sex>_eye_jyq_NN) or separate left/right eyes. Prefer the
    # separate ones (the old eyeballs don't fit reshaped faces); keep the old ones only if there's nothing else.
    has_split = any(re.search(r"_eye_(l|r)_", i["name"].lower()) for i in items)
    has_old = any("_eye_jyq_" in i["name"].lower() for i in items)
    for source in items:
        lower_name = source["name"].lower()
        if has_split and "_eye_jyq_" in lower_name:
            continue
        if not has_split and has_old and re.search(r"_eye_(l|r)_", lower_name):
            continue
        item = dict(source, parts=[dict(part) for part in source["parts"]])
        lower = item["name"].lower()
        # The face, and anything else drawn with the face texture (the old one-piece eyeballs _eye_jyq_)
        is_face = any(
            FACE_TEXTURE.match(os.path.basename(str(part.get("texture") or "")).rsplit(".", 1)[0].lower())
            for part in item["parts"]
        ) or (lower.startswith(f"{sex}_body_") and "eye" not in lower)
        if "eyebrow" in lower and look.eyebrow is not None:
            for part in item["parts"]:
                if brow is not None:
                    part["image"] = brow
                    part["texture"] = f"{face}_makeup_eyebrow.png"
                else:
                    part["image"] = library.tint_eyebrow_texture(part.get("image"), look.eyebrow)
        if eye is not None and re.search(r"_eye_(l|r)_", lower):
            eye_meshes += 1
            right = isinstance(eye, tuple) and "_eye_r_" in lower
            iris = (eye[1] if right else eye[0]) if isinstance(eye, tuple) else eye
            lens = eye_lens(library, look, right)
            for part in item["parts"]:
                part["image"] = iris
                part["texture"] = f"{face}_makeup_eye{'_r' if right else ''}.png"
                part["material"] = f"{part.get('material') or 'eye'}_makeup"
                if lens is not None:  # drawn moving: in the 3D view, and by an MME effect beside a PMX
                    part["lens"] = dict(lens, name=f"{face}_lens{'_r' if right else ''}", look=look, right=right)
                    if part.get("shading") is not None:
                        part["shading"] = with_lens(part["shading"], lens, lens["base"])
        if not is_face:
            output.append(item)
            continue
        if sides == (None,):
            for part in item["parts"]:
                part["image"] = baked[None]
                part["texture"] = f"{face}_makeup.png"
                part["material"] = f"{part.get('material') or face}_makeup"
            output.append(item)
            continue
        for side, half in zip(("left", "right"), _halves(item["mesh"])):
            parts = [
                dict(
                    part,
                    image=baked[side],
                    texture=f"{face}_makeup_{side}.png",
                    material=f"{part.get('material') or face}_makeup_{side}",
                )
                for part in item["parts"]
            ]
            output.append({"name": f"{item['name']}_{side}", "mesh": half, "parts": parts})
    output += pupil_items(library, look, [i for i in output if re.search(r"_eye_(l|r)_", i["name"].lower())], sex, face)
    return output, eye_meshes


_LENS_BASES: dict = {}


def eye_lens(library, look, right=False) -> dict | None:
    """
    The look's moving lens (MakeupLibrary.lens_layers) with "base": the iris baked without its pattern, or None.
    The last few irises are kept: a look changes often.
    """
    lens = library.lens_layers(look, right)
    if lens is None:
        return None
    key = (id(library), look.eyetype.id, look.eyecolor.id if look.eyecolor is not None else None, right)
    if key not in _LENS_BASES:
        base = library.bake_eye(look, right=right, pattern=False)
        if base is None:
            return None
        while len(_LENS_BASES) >= 4:
            del _LENS_BASES[next(iter(_LENS_BASES))]
        _LENS_BASES[key] = base
    return dict(lens, base=_LENS_BASES[key])


_PUPIL_MODELS: dict = {}
_FACE_SOCKETS: dict = {}


def face_sockets(library, sex, face) -> dict:
    """Socket name -> (bone, MatrixToBone) from the face's <face>_all.gim (the pupil sockets tongkong_l / _r)."""
    import xml.etree.ElementTree as ET
    from core.npk.accessory_sockets import socket_matrix

    key = (sex, face)
    if key not in _FACE_SOCKETS:
        found = {}
        path = f"{BODY_FOLDERS[sex == 'female']}{face}\\{face}_all.gim"
        data = library.index.read(path)
        try:
            sockets = ET.fromstring(data[0]).find("Sockets") if data is not None else None
        except ET.ParseError:
            sockets = None
        for socket in (sockets if sockets is not None else []):
            matrix = socket_matrix(socket)
            if matrix is None:
                continue
            found[socket.get("Name")] = (socket.get("BoneName") or "", matrix)
        _FACE_SOCKETS[key] = found
    return _FACE_SOCKETS[key]


def pupil_items(library, look, eyes, sex=None, face=None) -> list:
    """
    The small model some iris patterns hang on each pupil (eye_bind_model on the eye_bind_param sockets of the
    face's eye bones), else at the front centre of the eye mesh.
    """
    path = (look.eyetype.row.get("eye_bind_model") if look.eyetype is not None else None) or ""
    if not path or not eyes:
        return []
    mesh_path = path.replace("/", "\\").rsplit(".", 1)[0] + ".mesh"
    if mesh_path not in _PUPIL_MODELS:
        try:
            _PUPIL_MODELS[mesh_path] = load_face_items(library, [mesh_path], [], None, [])
        except Exception:
            _PUPIL_MODELS[mesh_path] = []
    models = _PUPIL_MODELS[mesh_path]
    if not models:
        return []
    import copy

    sockets = face_sockets(library, sex, face) if sex and face else {}
    wanted = [n for n in (look.eyetype.row.get("eye_bind_param") or [])[1:] if isinstance(n, str)]
    output = []
    for eye in eyes:
        mesh = eye["mesh"]
        points = np.asarray(mesh.position, float)
        if not len(points):
            continue
        side = "l" if "_eye_l_" in eye["name"].lower() else "r"
        names = list(mesh.bone_name or [])
        socket = next(
            (sockets[n] for n in wanted + [f"tongkong_{side}"] if n.endswith(f"_{side}") and n in sockets), None
        )
        place, bone = None, None
        if socket is not None and socket[0] in names and mesh.bone_matrix:
            bone = names.index(socket[0])
            world = np.asarray(mesh.bone_matrix[bone], float).copy()
            scales = np.linalg.norm(world[:3, :3], axis=1, keepdims=True)
            world[:3, :3] *= float(scales.min()) / np.maximum(scales, 1e-9)  # evenly sized, as the eye itself
            place = socket[1] @ world
        else:
            middle = points.mean(axis=0)
            near = np.hypot(points[:, 0] - middle[0], points[:, 1] - middle[1])
            candidates = np.where(near <= max(near.min() * 4, 0.05))[0]
            front = candidates[np.argmax(points[candidates, 2])]
        for model in models:
            source = model["mesh"]
            placed = copy.copy(source)
            local = np.asarray(source.position, float)
            if place is not None:
                placed.position = [tuple(p) for p in (np.c_[local, np.ones(len(local))] @ place)[:, :3]]
                linear = place[:3, :3]
                if source.normal and len(source.normal) == len(local):
                    normals = np.asarray(source.normal, float) @ np.linalg.inv(linear).T
                    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
                    placed.normal = [tuple(n) for n in normals]
                if np.linalg.det(linear) < 0:
                    placed.face = [(a, c, b) for a, b, c in source.face]
                skin = ([(bone, 0, 0, 0)], [(1.0, 0.0, 0.0, 0.0)])
            else:
                offset = local - np.array([local[:, 0].mean(), local[:, 1].mean(), local[:, 2].max()])
                anchor = np.array([middle[0], middle[1], points[front, 2] + 0.004])
                placed.position = [tuple(p) for p in offset + anchor]
                skin = None
                if mesh.vertex_bone and len(mesh.vertex_bone) == len(points):
                    skin = ([tuple(mesh.vertex_bone[front])], [tuple(mesh.vertex_weight[front])])
            placed.bone_name = names
            placed.bone_parent = list(mesh.bone_parent or [])
            placed.bone_matrix = list(mesh.bone_matrix or [])
            if skin is not None:
                placed.vertex_bone = skin[0] * len(local)
                placed.vertex_weight = skin[1] * len(local)
            try:
                placed.bone_count = len(placed.bone_name)
                placed.bone_exist = 1 if placed.bone_name else 0
            except AttributeError:
                pass
            parts = [dict(part, alpha="BLEND") for part in model["parts"]]
            output.append({"name": f"{model['name']}_{side}", "mesh": placed, "parts": parts})
    return output


_DYES: dict = Bounded(16)  # (outfit mesh path (lower case), colour version, language) -> Colormap or None
_VERSIONS: dict = Bounded(64)  # (outfit mesh path, recolour texture), both lower case -> its .mvar variant number
_DYED: dict = Bounded(24)  # (texture, mask, id(image), dye) -> the baked texture (PIL)
_UI_TEXTS: dict = {}


def _ui_texts(library) -> dict:
    """The game's interface texts in the app's language (Chinese ones over the English: ui_text_os_cn or ui_text_cn)."""
    from core import language

    tables = getattr(library, "tables", None)
    key = (id(tables), language.current())
    if key not in _UI_TEXTS:
        texts = {}
        for name in ("ui_text_os_en", "ui_text_en"):
            try:
                rows = tables.keyed_rows(name) if tables is not None else {}
            except Exception:
                rows = {}
            texts = {k: row.get("text_en", "") for k, row in rows.items() if isinstance(row, dict)}
            if texts:
                break
        if language.current() != "en":
            for name in ("ui_text_os_cn", "ui_text_cn"):
                try:
                    rows = tables.keyed_rows(name) if tables is not None else {}
                except Exception:
                    rows = {}
                if rows:
                    texts.update({k: r["text_cn"] for k, r in rows.items() if isinstance(r, dict) and r.get("text_cn")})
                    break
            texts.update(language.game_names())
        _UI_TEXTS.clear()
        _UI_TEXTS[key] = texts
    return _UI_TEXTS[key]


def colour_version(library, path, texture) -> str:
    """The .mvar variant number of an outfit's recolour ("0": its first colours), as its .colormap counts them."""
    if not texture:
        return "0"
    key = (path.lower(), texture.lower())
    if key not in _VERSIONS:
        found = _mvar_match(library, path, texture)
        _VERSIONS[key] = found[0] if found else "0"
    return _VERSIONS[key]


def outfit_dye_key(library, path, texture=None) -> str:
    """What the dyes are kept under: the mesh path, and the colour version, as each version is dyed on its own."""
    version = colour_version(library, path, texture)
    return path.lower() + ("" if version == "0" else f"|{version}")


def saved_dyes(library, dyes, choices) -> dict:
    """
    A saved look's dyes ({key: dye}) for the pieces it wears ((mesh path, texture, ...) each). Older looks kept a
    recolour's dye under the path alone: it is moved to the version's own.
    """
    from core.npk import outfit_dye

    found = {str(key).lower(): dye for key, value in (dyes or {}).items() if (dye := outfit_dye.clean(value))}
    for path, texture, *_rest in choices:
        old = str(path).lower()
        key = outfit_dye_key(library, path, texture) if old in found else old
        if key == old:
            continue
        dye = found.pop(old)
        before, after = outfit_colormap(library, path), outfit_colormap(library, path, texture)
        if key not in found and before is not None and after is not None:
            found[key] = outfit_dye.moved(dye, before, after)
    return found


def outfit_colormap(library, path, texture=None):
    """
    The dye of an outfit (core.npk.outfit_dye.Colormap, its slots named), or None when it can't be dyed. texture: the
    recolour worn, as each colour version has its own.
    """
    if not path:
        return None
    from core import language

    stem = path.lower()
    version = colour_version(library, path, texture)
    key = (stem, version, language.current())  # its parts are named in the app's language
    if key not in _DYES:
        found = None
        if "\\clothes\\" in stem and stem.endswith(".mesh"):
            from core.npk import outfit_dye

            def read(name):
                data = library.index.read(name)
                return data[0] if data else None

            try:
                found = outfit_dye.read_colormap(read, path, version)
                if found is not None:
                    try:
                        areas = library.tables.keyed_rows("cloth_color_area")
                    except Exception:
                        areas = {}
                    found.name_slots(_ui_texts(library), areas)
            except Exception:
                get_logger().debug("Could not read the dye of %s", path, exc_info=True)
                found = None
        _DYES[key] = found
    return _DYES[key]


def _dyed_texture(library, texture, image, mask_path, colormap, colours, wait=True):
    from core.npk import outfit_dye
    from PIL import Image

    key = (str(texture).lower(), mask_path.lower(), id(image), outfit_dye.dye_key(colours))
    kept = _DYED.get(key)
    if (kept is None or kept[0] is not image) and not wait:
        return None
    if kept is None or kept[0] is not image:
        mask = _read_texture(library, mask_path)
        if mask is None:
            return None
        base = np.asarray(image.convert("RGBA"), np.float32) / 255.0
        out = outfit_dye.bake(base, np.asarray(mask, np.float32) / 255.0, colormap, colours)
        baked = Image.fromarray((np.clip(out, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8), "RGBA")
        kept = _DYED[key] = (image, baked)
    return kept[1]


def dye_outfit_items(library, items, path, colours, wait=True, texture=None):
    """
    Copies of an outfit's items wearing its dyed textures (colours: {slot: colour} or a saved dye; texture: the
    recolour worn); unchanged when there is nothing to dye. Body and socketed pieces keep theirs. wait=False: only
    textures already baked are used.
    """
    from core.npk import outfit_dye

    colours = outfit_dye.clean(colours)
    colormap = outfit_colormap(library, path, texture) if colours else None
    if colormap is None:
        return items
    stem = path.rsplit("\\", 1)[-1].rsplit(".", 1)[0]
    output = []
    for item in items:
        if item.get("body_piece") or item.get("attach") or str(item.get("name", "")).lower() != stem.lower():
            output.append(item)
            continue
        parts = []
        for number, part in enumerate(item["parts"]):
            mask = colormap.mask_for(stem, number)
            image = part.get("image")
            if mask and image is not None:
                try:
                    dyed = _dyed_texture(library, part.get("texture"), image, mask, colormap, colours, wait)
                except Exception:
                    get_logger().debug("Could not dye %s", part.get("texture"), exc_info=True)
                    dyed = None
                if dyed is not None:
                    name = ntpath.basename(str(part.get("texture") or stem)).rsplit(".", 1)[0]
                    part = dict(part, image=dyed, texture=f"{name}_dyed.png")
            parts.append(part)
        output.append(dict(item, parts=parts))
    return output
