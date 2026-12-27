# Notice

This branch is a modified version of [NeoXtractor](https://github.com/NeoXtractor/NeoXtractor), which is licensed
under the GNU Affero General Public License v3.0. The modifications are released under the same licence: see
[LICENSE](LICENSE). It comes with no warranty, as the licence states.

NeoXtractor is not affiliated with NetEase, and neither is this branch. It contains no game files: everything it
shows is read from a game install the user already has.

## What was changed (2026)

The branch starts from NeoXtractor commit `e9b3cdb` (19 April 2026) and adds the Harry Potter: Magic Awakened
(HPMA) build on top, in two steps.

**1. The HPMA build** (the commit "Harry Potter: Magic Awakened build").

- New: `core/npk/asset_paths.py`, `related_archives.py`, `metadata_references.py` (real file names, same-name packs
  in `res`, `res2`, ...), `core/npk/character_catalog.py`, `character_folders.py`, `scan_control.py`,
  `core/process_memory.py`, `gui/windows/character_folders_window.py`, `gui/utils/character_scan.py`,
  `character_tree_index.py`, `file_list_theme.py` (the Characters page).
- Modified NeoXtractor files: `core/config.py`, `core/mesh_converter/formats/pmx.py`,
  `gui/models/npk_file_model.py`, `gui/npk_entry_filter.py`, `gui/renderers/mesh_renderer.py`,
  `gui/renderers/point_renderer.py`, `gui/theme/theme_manager.py`, `gui/utils/viewer.py`,
  `gui/widgets/managed_rhi_widget.py`, `gui/widgets/npk_file_list.py`, `gui/widgets/preview_widget.py`,
  `gui/windows/config_manager/edit_config_dialog.py`, `new_config_dialog.py`, `gui/windows/main_window.py`,
  `gui/windows/settings_window.py`.

**2. Additions to the HPMA build** (the commit "HPMA build: creator, viewers and exports" and the ones after it).

- Modified NeoXtractor files: `core/mesh_converter/formats/pmx.py` (MMD bone names, bone setup, fingers, rigid
  bodies, material and tail settings), `gui/__init__.py` (starts the additions below through `gui/addons.py`),
  `gui/windows/main_window.py` (now only hooks: archive openers for add-ons, archives that prepare themselves on the
  loading thread, and an error message when an archive can't be read; the Characters page and the same-name packs
  switch moved to `gui/widgets/characters_page.py`),
  `gui/windows/settings_window.py` (the language setting),
  `gui/utils/viewer.py` (registers the newer audio and sound bank viewers),
  `gui/widgets/viewers/audio_viewer.py` (NeoXtractor's main-branch audio viewer; the info line also names the
  sound for HPMA), and the build setup: `main.spec` (packs the audio decoder's data), `.python-version` and
  `.github/workflows/build.yml` (any Python 3.13, Linux builds on Ubuntu 24.04).
- Taken unchanged from NeoXtractor's main branch: `core/wem/` and `gui/widgets/viewers/bnk_viewer.py`.
- Taken from NeoXtractor's main branch and modified: `core/mesh_converter/formats/fbx.py` (the binary FBX
  export by jaylac23, commit `cbb4d02`), changed to write this branch's mesh data and several pieces at once,
  each with its own material and texture, on one skeleton.
- New: the Main Character Creator (`gui/widgets/face_makeup_*`, `creator_*`, `character_parts.py`, `look_scene.py`,
  `flat_stage.py`, `kept_files.py`, `core/npk/face_makeup.py`, `hair_dye.py`, `accessory_sockets.py`, `game_tables.py`,
  `game_xml.py`, `game_pack.py`) with its Favourite book and pet colours; the outfit dye and its tailor screen
  (`core/npk/outfit_dye.py`, `dye_share.py`, `gui/widgets/creator_tailor.py`, `tailor_room.py`, `ui_layout.py`,
  `ui_material.py`, `ui_shaders.py`); the body sliders and pieces worn by either character (`creator_body.py`,
  `scene_body.py`, `core/mesh_converter/body_size.py`, `rig_fit.py`, `moved_clip.py`); outfit and pose effects (`core/npk/sfx_effects.py`, `sfx_particles.py`,
  `effect_shading.py`, `gui/widgets/effect_render.py`, `creator_effects.py`); character shading
  (`core/npk/cartoon_shading.py`, `gui/widgets/cartoon_render.py`: our own shaders, written to match the game's
  look); its Chinese texts (`core/language.py`, `language_zh.py`, `language_zh_tw.py`; the
  item names in `data/creator/language/zh_TW.json.gz` are the game's own); character and animation exports
  (`core/mesh_converter/*`, including the MME / ray-mmd materials in `mme_toon.py`,
  `mme_flow.py`, `mme_lens.py` and
  `ray_common.py`, and `gui/widgets/character_*`); the file list as folders (`gui/widgets/folder_view.py`); the
  Animations, Stages and Scene Viewer pages; item names in the Characters tab; the names of the game's sounds and the
  Audio page (`core/npk/wwise_names.py`, `gui/widgets/audio_page.py`); speed-ups (`core/fast_*.py`,
  `core/npk/metadata_cache.py`, `core/caches.py`).

## Contributions

- `core/npk/pose_effects.py` and the Creator's **Pose effects (source JSON)** export (`_export_pose_effects` in
  `gui/widgets/creator_effects.py`) come from
  [pull request 4](https://github.com/tokkiloid/NeoXtractor-HPMA-check/pull/4) by Cindy-Master. Changed here: the
  rig is read once through `accessory_sockets.rig_root`, and the export lives with the Creator's other effects. The
  pull request's Blender add-on and Three.js capture reference are not included.
- The ray materials follow the approach of the ray-mmd material mod 【Ray材质改】程序化眼部扩散高光束 (procedural
  highlight by paierer): an edited `material_common_2.0.fxsub` that works the moving colour out in the shader with
  ray's clock. None of its code is used.

## Third-party data

`core/wem/data/packed_codebooks_aoTuV_603.bin` is the packed Vorbis codebook file from the
[ww2ogg](https://github.com/hcs64/ww2ogg) project by Adam Gashlin (hcs), used to turn Wwise audio back into Ogg
Vorbis. It is distributed under ww2ogg's own licence (`core/wem/LICENSE.ww2ogg.md`), as in NeoXtractor.

`core/mesh_converter/ray_common.py` contains `Materials/material_common_2.0.fxsub` from
[ray-mmd](https://github.com/ray-cast/ray-mmd) (Copyright (C) 2016-2018 Rui, MIT licence), with NeoXtractor's hooks
added. The licence is kept in that file and written as `RAY_LICENSE.txt` beside every exported ray material.

The pictures in `data/creator` (the character switch, the Body button and the tailor button) come from Harry Potter:
Magic Awakened, some of them edited. They belong to NetEase and Warner Bros. and are not covered by this project's
licence.
