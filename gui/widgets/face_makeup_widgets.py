"""
Main Character Creator widgets: the game-style tile grids, round buttons, swatch popup and the window's style.
"""

from __future__ import annotations

import random
import re

import numpy as np
from PySide6 import QtCore, QtGui
from core.language import current, shown
from core.npk.game_tables import TRAITS
from gui.widgets.creator_motion import value

ICON_ROLE = QtCore.Qt.ItemDataRole.UserRole + 61


TEXTURE_ROLE = QtCore.Qt.ItemDataRole.UserRole + 62  # a recolour's own texture (same mesh, other colours)


# The game lays its screens out in units of a 1334 x 750 grid; on PC, one pixel per unit in a window 1080 px tall,
# scaled with the window. The Creator does the same (gu); the few sizes drawn by eye are tuned for a window 860 px
# tall and scale along (tuned).
PC_SCREEN = QtCore.QSizeF(1920, 1080)
TUNED_SCALE = 860 / 1080
_ui_scale = [TUNED_SCALE]


def ui_scale() -> float:
    """Pixels per game unit: the window's size against the game's 1920 x 1080 PC screen."""
    return _ui_scale[0]


def set_ui_scale(scale: float) -> None:
    _ui_scale[0] = scale


def gu(units: float) -> int:
    """Game layout units in pixels."""
    return max(1, round(units * _ui_scale[0]))


def tuned(pixels: float) -> int:
    """A size set by eye for a window 860 px tall, in pixels at the current scale."""
    return max(1, round(pixels * _ui_scale[0] / TUNED_SCALE))


def scaled_style(style: str) -> str:
    """A style sheet's sizes (written for a window 860 px tall) at the current scale; hairlines stay 1 px."""
    return re.sub(r"(\d+(?:\.\d+)?)px", lambda m: f"{tuned(float(m[1]))}px" if float(m[1]) > 1 else m[0], style)


# From the game's layouts (com_tab_left_1, node_com_teb1, b_storeroom_wardrobe_panel), in game units
RAIL_UNITS = 118  # the tab column
TAB_UNITS = 100  # one tab, its gap included
TAB_GAP_UNITS = 10
TAB_ICON_UNITS = 58  # the tab icons, at their own size
TILE_UNITS = (141, 130)  # the list's tile template
LIST_MARGIN = 34  # px round the list's tiles in a window 860 px tall (the halo's room and the page margins)
# The Filter button's box (pic_haogandu_di03; di04 while it filters) is left_tab_list's node_left_screen. The script
# moves its other parts: measured on the game, from the box's left edge and middle (right, down)
FILTER_UNITS, FILTER_LIT = (198, 36), (212, 50)
FILTER_TEXT, FILTER_TEXT_AT = 24, 35
FILTER_TEXT_COLOR = "#b6a281"  # txt_screen_0's: the same while it filters
FILTER_ARROW = (28 * 0.95, 20 * 0.95)
FILTER_ARROW_SHUT, FILTER_ARROW_OPEN = (18.6, -0.3), (17.5, 3.3)  # down when shut, up when open
FILTER_X_AT = 179  # on the box's right end
FILTER_X_UNITS = (40, 40, (43 * 0.7, 48 * 0.7), 0)  # as the round buttons' below
# com_button_normal_comm_4: the game's common button (the book's Wear). Its touch area, its plate (whose ends keep
# their width) and its text
PLATE_AREA, PLATE, PLATE_END = (176, 80), (156, 68), 60
PLATE_TEXT, PLATE_TEXT_EDGE = 24, 31  # the edge by eye: clear of the ends
PLATE_SIZE = 0.75  # of the game's size, for three of them to fit under the character
# Behind the left menu (b_storeroom_wardrobe_panel: tab_panel/bg and clothe_list/bg): the picture, the part of it
# that stretches, how far it reaches past the part's left, top, right and bottom, and each copy's opacity
RAIL_BACK = ("bg_huixiang_youdi", (50, 247, 67, 256), (136.74, 125, 75.26, 125), (1.0, 229 / 255))
STRIP_BACK = ("pic_tongyong_yeqiandi_010", (0, 0, 300, 770), (287.33, 0, -5.33, 20), (1.0,))  # com_tab_left_1
LIST_BACK = ("bg_fuzhuangdian_caidandi", (138, 242, 143, 251), (55.74, 139.5, 37, 10.5), (1.0,))
FAVOURITE_UNITS = 80  # btn_mycollect: its disc as wide as the game draws it (about 56 px at 1080 px tall)


def rail_width() -> int:
    return gu(RAIL_UNITS)


def tile_size() -> QtCore.QSize:
    return QtCore.QSize(gu(TILE_UNITS[0]), gu(TILE_UNITS[1]))


def list_width(expanded: bool = False) -> int:
    """The item list: two tiles across, or five when expanded, and its margins (room for the picked tile's halo)."""
    return (5 if expanded else 2) * gu(TILE_UNITS[0]) + tuned(LIST_MARGIN)


GOLD = "#d6aa5a"


UI_FOLDER = "ui\\storeroom_wardrobe_new_panel\\resource\\"


UI_SHEETS = tuple(
    UI_FOLDER + name for name in ("custom", "b_storeroom_wardrobe_panel1", "b_storeroom_wardrobe_panel2", "plist1")
) + (
    "ui\\create_role_panel_new\\resource\\create_role_panel1",
    "ui\\left_tab_list\\resource\\plist1",
    "ui\\com_tag\\resource\\plist1",
    "ui\\com_tab_left\\resource\\plist1",  # the picked tab's glow
    "ui\\com_details_right\\resource\\plist1",
    "ui\\_com_image\\dropdown\\plist",
    "ui\\_com_image\\button\\plist",
    "ui\\_com_image\\icon\\plist",
    "ui\\spontaneous_move_chess\\resource\\spontaneous_move_chess_guide1",
    "ui\\senior_tailor\\resource\\senior_tailor_main1",
    "ui\\fbi_skin\\resource\\fbi_skin_tasktips_room1",  # the pet button's paw
)  # the wardrobe filter's ticks and frame


# The Favourite book (creator_favourites): the game's costume collection layout
FAVOURITE_SHEET = "ui\\storeroom_wardrobe_collocation_panel\\resource\\plist1"
FAVOURITE_BUTTON_SHEET = "ui\\com_button_normal\\resource\\plist1"  # the game's common buttons
FAVOURITE_FOLDER = "ui\\storeroom_wardrobe_collocation_panel\\resource\\"
FAVOURITE_LOOSE = {  # the book's pages: separate images, not in the sheet
    "pic_dapei_diban03": FAVOURITE_FOLDER + "material\\pic_dapei_diban03",
    "pic_dapei_diban06": FAVOURITE_FOLDER + "material\\pic_dapei_diban06",
    "pic_dapei_diban04": FAVOURITE_FOLDER + "material\\pic_dapei_diban04",
    "pic_tongyong_01": "ui\\com_popup_com\\resource\\bigpic\\pic_tongyong_01",  # the popups' paper
    "pic_tongyong_caizhi": "ui\\com_popup_com\\resource\\bigpic\\pic_tongyong_caizhi",
    "pic_tongyong_guang": "ui\\com_popup_com\\resource\\bigpic\\pic_tongyong_guang",
    "pic_tongyongtanchuang_biaotidiban01": "ui\\com_popup_com\\resource\\bigpic\\pic_tongyongtanchuang_biaotidiban01",
    "pic_tongyongtanchuang_biaotidiban03": "ui\\com_popup_com\\resource\\bigpic\\pic_tongyongtanchuang_biaotidiban03",
    "pic_dapei_zhizhang01": FAVOURITE_FOLDER + "bigpic\\pic_dapei_zhizhang01",
}
FAVOURITE_SPRITES = {
    "pic_dapei_diban_wenzixian01",
    "pic_dapei_diban_zhuangshizi02",
    "pic_renwuban_wenhao",
    "pic_dapei_biaoqian01",
    "pic_dapei_biaoqian02",
    "pic_chucangshi_anniu_di",
    "pic_chucangshi_anniu_gengming",
    "pic_chucangshi_anniu_qingkong",
    "btn_dapei_fuzhuangdapeiqiehua",
    "btn_dapei_zhuangrongdapeiqiehua",
    "pic_tongyong_guanbi_03",
    "icon_yimaojian_dapeizhinan",  # the Favourite button's book page
    "pic_dapei_kong_maozi",
    "pic_dapei_kong_maojin",
    "pic_dapei_kong_kuabao",
    "pic_dapei_kong_fuzhuang",
    "pic_dapei_kong_faxing",
    "pic_dapei_kong_mozhang",
    "pic_dapei_kong_maotouying",
    "pic_dapei_kong_ershi",
    "pic_dapei_kong_lianxing",
    "pic_dapei_kong_tongkong",
    "pic_dapei_kong_yanjing",
    "pic_dapei_kong_chunse",
    "pic_dapei_kong_mianbuxijie",
    "btn_tongyong_changgui",  # the book's cream button (com_button_normal sheet)
    "btn_tongyong_jingshi",  # and its red one, for Replace
    "btn_tongyong_jinyong",  # and its grey one, when it can not be used
    "pic_dapei_diban04",
    "pic_dapei_diban",
    "pic_dapei_diban_xin",
    "pic_rijiben_zhuangshi",
    "pic_wannengka_jiantou",
    "pic_zhuangrong_pinzhidi_normal",
    "pic_tongyong_kuang_3",
    "bg_tongyongtanchuang_diwen_04",  # the popups' title flourish
    "pic_tongyong_guanbi_01",  # the popups' close mark
    "pic_tongyong_guanbi_02",
    "pic_renwuban_jiahao",
    "pic_dapei_diban_biaotixian",
}

SKIN_SPRITE_PREFIX = "pic_chuangjue_fuse_"


# The hair dye column's buttons, from the game's node_hair_color_template: each part as
# (sprite, its size, its scale, where its middle is in the template's 90 x 80 button)
DYE_SEAL = ((60, 60), 1.0, (45, 38.3))  # a colour's seal: its size, scale and middle
DYE_PARTS = {
    "original": (("pic_chuangjue_wu2", (80, 80), 0.88, (45, 39)),),
    "seal": (),  # the button's own seal (a preset's picture, a dye in its colours)
    "add": (
        ("pic_tongyong_anniu03_001", (78, 78), 0.7, (45, 40)),
        ("pic_jd_tianjia", (58, 58), 0.8, (45, 40)),
    ),
}
DYE_PICKED = ("pic_chuangjue_xuanzhong", (105, 103), 0.58, (45, 40))
DYE_TEMPLATE = (90, 80, 1.2)  # the button's size and scale in the game
DYE_PITCH = 80  # from one button to the next, in units
DYE_PRESETS = tuple(f"pic_fase_{number}" for number in range(1, 9))  # a basic hairstyle's preset colours
DYE_SEALS = ("pic_fase_ranfa02", "pic_fase_ranfa01")  # a dye's seal, and where its colour goes
DYE_SPRITES = {part[0] for parts in DYE_PARTS.values() for part in parts}

UI_SPRITES = {
    "icon_lianxing",
    "icon_mianbuxijie",
    "pic_jd_qiehuan",  # the arrows on the face detail's flip button
    "icon_chunse",
    "icon_meimao",
    "pic_zr_tongkong_01",
    "pic_zr_yanzhu_01",
    "pic_fuzhuangdian_shaixuan_toufa",
    "pic_duijiaoxiang_tubiao1",
    "pic_fuzhuangdian_shaixuan_maozi",
    "icon_ershi",
    "icon_yanjing",
    "pic_fuzhuangdian_shaixuan_weijin",
    "icon_huizhang",
    "icon_yimaojian_huanmozhang",
    "icon_yimaojian_huanmaotouying",
    "pic_shenqidongwu",
    "pic_ershi_qiehuan",
    "pic_xiongzhen_qiehuan",
    "pic_guanghuibingxue",  # the outfit's change button (Dark Fantasy's hood)
    "pic_fuzhuangdian_shaixuan_zhanzi",
    "pic_fushi_diban",
    "pic_xuanzhong",
    "pic_chuangjue_wu",
    "pic_jd_tianjia",
    *DYE_SPRITES,
    "pic_rukou_chongzhi",
    "pic_waiguan_yulan1",
    "pic_zhiboxin_jiantou",
    "pic_tixing_xuanzhong",
    "pic_chuangjue_xuanzhong",
    "pic_yimaojian_quanbu",
    "icon_tongkongxijie",
    "pic_selected_arrow",
    "pic_wskj_shurukuang",
    "pic_fuzhuangdian_xuanzhongguang",
    "pic_button_choose_guang",  # the glow added on it
    "bg_huixiang_pingzhidi_00",
    "bg_huixiang_pingzhidi_01",
    "bg_huixiang_pingzhidi_02",
    "bg_huixiang_pingzhidi_03",
    "bg_huixiang_pingzhidi_04",
    "pic_ktjs_gou",
    "pic_tongyong_anniu01_001",
    "pic_goumaijinbi_guanbi",
    "pic_haogandu_di03",
    "pic_haogandu_di04",
    "btn_yeqian_qiehuan_jiantou 1",
    "pic_gangqin_di_01",
    "pic_jd_qiehuan",
    "pic_duijiaoxiang_di1",
    "pic_duijue_gouxuandiban",
    "pic_tongyong_xialadi",
    "pic_tongyong_xialaxuanzhong01",
    "pro_huixiang_line_huang",
    "pro_huixiang_line2_huang",
    "pic_zhuangrong_xuanzhong",
    "pic_zhuangrong_xian",
    "icon_fuzhuang_tiaosepan",
    "pic_tongyong_xialafenxian",
    "pic_wushihuzhu_shaixuan_jiantou",
    "pic_shaixuan_di",
    "pic_gou",
    "btn_mfxj_diban",
    "pic_tongyong_anniu03_001",
    "icon_zhiboxin_sousuo",
    "icon_shengxu",
    "icon_jiangxu",
    "pic_tongyong_biaoqian",
    "pic_tongyong_xian",
}


# The parts of a tile (item_template_2), in game units: size, then their middle from the tile's (right, up), in
# drawing order. The layout only has the face items' icon size (FACE_ITEM); the others' was measured on the game.
DISC_UNITS = (153 * 0.9, 147 * 0.9, 2, 1)
PLAIN_DISC_UNITS = (117, 117, 2, 1)  # pic_fushi_diban, for items without a rarity: as wide as the others look
BLANK_UNITS = (80, 80, 0, 0)  # the "None" tile's mark
ICON_UNITS = (192 * 0.54, 192 * 0.54, 0, 0)
FACE_ICON_UNITS = (192 * 0.6, 192 * 0.6, 0, 0)
TICK_UNITS = (40, 40, 39, 32)
CLICK_UNITS = (120, 120, 0, 0)  # click_area
HALO_TURN = 0.0
HALO_CROP = 0.8  # the middle of pic_xuanzhong: its ring and the bloom around it
HALO_UNITS = (260 * 0.82 * HALO_CROP, 260 * 0.82 * HALO_CROP, 0, 0)
FACE_ITEM = "creatorFaceItem"  # set on the lists of faces, makeup, earrings, glasses and poses

# The round buttons, in game units: the room they take (where they can be clicked), their disc, their icon's box and
# how far up it sits. An icon in a scaled disc is scaled with it.
BUTTON_DISC = "pic_tongyong_anniu03_001"
RESET_UNITS = (72, 78 * 0.87, (60 * 1.07 * 0.87, 60 * 1.07 * 0.87), 0)  # node_btn_group: btn_empty
BROWSE_UNITS = (72, 78 * 0.85, (64 * 0.85, 64 * 0.85), 0)  # btn_browse, the eye
ARROW_UNITS = (44, 0, (32 * 1.1, 36 * 1.1), 0)  # pnl_btn_arrow: no disc
BODY_UNITS = (72, 78 * 0.85, (40 * 0.97, 56 * 0.97), 0)  # the body sliders: the eye's disc and the figure
BODY_FIGURE = "pic_body_figure"  # the game's body-size figure without its numeral, in data/creator/body
FLIP_UNITS = (80, 80 * 0.9, (64 * 0.9, 64 * 0.9), 0)  # btn_qiehuan, btn_brooch
# The face detail's flip button, which the game does not have: its tab's icon and a pair of arrows, on the same disc.
# Each is (sprite, its width, its middle from the disc's, degrees clockwise), where the disc is 80 wide.
FLIP_DETAIL_PARTS = (
    ("icon_mianbuxijie", 74.5, (-11.2, -2.1), 0),
    ("pic_jd_qiehuan", 33.05, (11.85, 2.77), 31.6),
)
SORT_DISC = "pic_tongyong_anniu01_001"
SORT_UNITS = (66, 50, (64 * 0.8, 64 * 0.8), 1)  # left_tab_list's node_left_screen: pnl_btn_folding
# Reset, the eye, the body sliders (not in the game) and the arrow: their middles from the list's edge, and how far up.
# The first two are 89 apart in the layout; the rest was measured on the game.
VIEW_BUTTONS_X, VIEW_BUTTONS_UP = (48, 48 + 89, 48 + 89 * 2, 48 + 89 * 2 + 58), 48
TILE_ICON_PIXELS = 120  # icons are loaded at this size: a little over the largest shown on a 1080 px tall screen


# Sprites the wardrobe takes from loose files rather than its atlases: {name: path without extension}
LOOSE_SPRITES = {
    "icon_beibao_01": "image\\storeroom\\icon_beibao_01",
    "bg_huixiang_youdi": "ui\\_bigbg\\bg_huixiang_youdi",
    "bg_fuzhuangdian_caidandi": "ui\\_bigbg\\bg_fuzhuangdian_caidandi",
    "particle_button_choose_01": "ui\\com_tab_left\\resource\\vx\\particle_button_choose_01",
    "pic_tongyong_quesheng_01": "ui\\_com_image\\quesheng\\pic_tongyong_quesheng_01",
    **{name: "image\\face\\icons\\" + name for name in DYE_PRESETS},
    **{name: "image\\potion\\potion\\" + name for name in DYE_SEALS},
}


UI_SHEETS += (
    FAVOURITE_SHEET,
    FAVOURITE_BUTTON_SHEET,
    "ui\\input_box_panel\\resource\\plist1",
    "ui\\com_popup_com\\resource\\plist1",
    "ui\\create_role_panel_new\\resource\\plist1",
    "ui\\common_click_panel\\resource\\plist1",
    "ui\\_com_image\\bg\\plist",
    "ui\\_com_image\\arrow\\plist",  # the Filter's arrow
    "ui\\com_goods\\resource\\plist1",  # the Filtered button's X
    "ui\\_com_image\\ornament\\plist",  # DIVIDER
)
UI_SPRITES |= FAVOURITE_SPRITES
DIVIDER, DIVIDER_ROOM = "line_xinxi_01", 16  # the line with diamonds, and its room in a window 860 px tall
UI_SPRITES |= {DIVIDER}
# creator_switch: the boy and girl switch and the glow of a tap
UI_SPRITES |= {"pic_xuanjue_di_02", "pic_xuanjue_di_03", "pic_xuanjue_nan", "pic_xuanjue_nv"}
# The game's item details, top right (com_details_right): the smoke behind them, a heading's strip, the fold arrow
DETAILS_SMOKE, DETAILS_STRIP, DETAILS_ARROW = "bg_tongyong_tips_yanwudi", "bg_tongyong_tips_baidi", "btn_jiantou_02"
UI_SPRITES |= {DETAILS_STRIP, DETAILS_ARROW}
UI_SHEETS += ("ui\\com_details_right\\resource\\plist1",)
LOOSE_SPRITES[DETAILS_SMOKE] = "ui\\com_details_right\\resource\\bigpic\\" + DETAILS_SMOKE
UI_SPRITES |= {"pic_xianlu_heidi"}  # the soft dark shape behind the 3D / Texture tabs
UI_SPRITES |= {"pic_tongyong_yeqiandi_010"}  # the tab strip's own background (STRIP_BACK)
# the body sliders (creator_body): the Adjust Colour wheel's line and its star
UI_SHEETS += ("ui\\senior_tailor\\resource\\senior_tailor_main11",)
UI_SPRITES |= {"pic_mofacaifeng_tiaose_xian01_fen01", "pic_mofacaifeng_tiaose_xian01_fen02"}
UI_SPRITES |= {"btn_xuanjue_qiehuan", "common_click_tushuguan_halo", "common_click_lizi006"}
UI_SPRITES |= {f"common_click_jinlin_ripples_{number:05d}" for number in range(16)}
UI_SPRITES |= {f"common_click_currents_smoke_{number:05d}" for number in range(15)}
# creator_favourites: the torn paper a popup unfolds from (com_popup_com_bg_min / _max, spr_bg)
UI_SHEETS += ("ui\\com_popup_com\\resource\\vx\\big2\\big2",)
UI_SPRITES |= {f"common_window_big_{number:05d}" for number in range(296, 320, 2)}
LOOSE_SPRITES.update(FAVOURITE_LOOSE)


RARITY_ROLE = QtCore.Qt.ItemDataRole.UserRole + 65  # the item's rarity, 1 Basic ... 5 Mythic

# The game's lists pop their tiles in one after another (UiUtil.show_node_list_action): tile i waits 0.05 s * i, then
# slides 30 px up (0.3 s, EaseCubicActionOut) while fading in (0.3 s, linear).
POP_TIME = 0.3  # seconds for one tile to slide in
POP_STEP = 0.05  # delay between tiles, in list order
POP_LAST = 0.9  # no tile starts later than this (the game animates only the tiles it has drawn)
POP_RISE = 0.23  # 30 px of the game's ~130 px tiles: how far below its place a tile starts, in tile heights


# The wardrobe's rarity discs: grey Basic, teal Rare, purple Epic, gold Legendary, iridescent Mythic
RARITY_SPRITES = {
    1: "bg_huixiang_pingzhidi_03",
    2: "bg_huixiang_pingzhidi_02",
    3: "bg_huixiang_pingzhidi_01",
    4: "bg_huixiang_pingzhidi_00",
    5: "bg_huixiang_pingzhidi_04",
}
RARITY_NAMES = {1: "Basic", 2: "Rare", 3: "Epic", 4: "Legendary", 5: "Mythic"}
RARITY_COLORS = {1: "#b9b2a4", 2: "#62c9be", 3: "#b893e6", 4: "#e9c162", 5: "#eef0ff"}
# The rarity gems shown in the Filter. The game keeps them as individual images in image/echo/echo_rarity/.
RARITY_GEMS = {number: f"pic_shangdian_pinjie_{number}" for number in RARITY_NAMES}
RARITY_GEM_FOLDER = "image\\echo\\echo_rarity\\"


TRAIT_ROLE = QtCore.Qt.ItemDataRole.UserRole + 66  # the item's filter traits (game_tables.TRAITS keys)
ORDER_ROLE = QtCore.Qt.ItemDataRole.UserRole + 67  # the item's place in the game data (ties keep it)
SORT_ROLE = QtCore.Qt.ItemDataRole.UserRole + 68  # the sort key the lists are ordered by
TAGS_ROLE = QtCore.Qt.ItemDataRole.UserRole + 69  # the item's tags (item.item_tags keys)
POSE_ROLE = QtCore.Qt.ItemDataRole.UserRole + 70  # an outfit's own idle pose (a quick_action clip)
LEISURE_ROLE = QtCore.Qt.ItemDataRole.UserRole + 72  # an outfit's second idle (role_dress idle_action_2)
GHOST_ROLE = QtCore.Qt.ItemDataRole.UserRole + 74  # the special skin an outfit gives (ghost_of)
LOCAL_ROLE = QtCore.Qt.ItemDataRole.UserRole + 71  # the item's name in the app's language (None: its text)
COLOURS_ROLE = QtCore.Qt.ItemDataRole.UserRole + 73  # a pet's colours: [(texture or None, swatch hex)]
FILTER_TRAITS = (("none", "None"),) + TRAITS  # the filter's Trait column after "All", in the game's order


SHORT_LABELS = {"Blush / face decal": "Blush"}


def item_text(combo, row: int) -> str:
    """A list's text in the app's language. Its own text is the English one, which is saved and looked for."""
    return combo.itemData(row, LOCAL_ROLE) or shown(combo.itemText(row))


# The game's fonts (res\\ui\\font, the Documents patch layer first), read from the install, never copied: by file, in
# order per role (their internal names can be Chinese even though the Latin letters are the game's own).
GAME_FONT_FILES = {  # these have the Traditional Chinese characters too
    "title": ("uifont_en_title_2.ttf", "uifont_en_title.ttf"),
    "body": ("uifont_en.ttf", "uifont_en_title.ttf"),
}
SIMPLIFIED_FONT_FILES = {
    "title": ("uifont_cn_title_2.ttf", "uifont_cn_title.ttf", "uifont_cn.ttf", "uifont.ttf"),
    "body": ("uifont_cn.ttf", "uifont.ttf"),
}
TITLE_FACE_FILE = "uifont_en_title_2.ttf"  # the decorative title face (its tall line spacing is tightened)
_GAME_FONTS: dict[str, str] = {}


def game_fonts(game) -> dict[str, str]:
    """
    {"title": family, "body": family} for the fonts found (registered once per run); {} when none are.
    "decorative" is set when the title is the game's decorative face.
    """
    import os
    from core.npk.stage_export import game_layers

    if _GAME_FONTS.get("language") == current():
        return dict(_GAME_FONTS)
    _GAME_FONTS.clear()
    # every layer: the game folder is <install>\Documents when an archive was opened from the patch copy
    folders = [os.path.join(str(layer), "res", "ui", "font") for layer in game_layers(game)]
    for role, names in (SIMPLIFIED_FONT_FILES if current() == "zh_CN" else GAME_FONT_FILES).items():
        for name in names:
            path = next((os.path.join(f, name) for f in folders if os.path.isfile(os.path.join(f, name))), None)
            if path is None:
                continue
            font_id = QtGui.QFontDatabase.addApplicationFont(path)
            families = QtGui.QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
            if families:
                _GAME_FONTS[role] = families[0]
                _GAME_FONTS["language"] = current()
                if role == "title" and name == TITLE_FACE_FILE:
                    _GAME_FONTS["decorative"] = "1"
                break
    return dict(_GAME_FONTS)


def game_font_style(fonts: dict[str, str]) -> str:
    """
    Style rules for the game's faces: the book serif on everything (a style rule reaches widgets that have a
    style sheet of their own, which an inherited font does not), the title face on titles and main buttons.
    """
    rules = []
    if fonts.get("body"):
        rules.append(f'* {{ font-family: "{fonts["body"]}"; }}')
    if fonts.get("title"):
        rules.append(
            f'#creatorTitle, #creatorViewBar QToolButton, #creatorActionBar QToolButton '
            f'{{ font-family: "{fonts["title"]}"; }}'
        )
        rules.append("#creatorTitle { font-size: 21px; font-weight: normal; letter-spacing: 1px; }")
    return "\n" + "\n".join(rules) + "\n" if rules else ""


CREATOR_STYLE = """
#creatorViewBar { background: transparent; border: none; }
#creatorViewBar QToolButton { padding: 4px 10px; border: none; border-radius: 5px; font-size: 16px;
    color: #eadfc8; background: transparent; }
#creatorViewBar QToolButton:hover, #creatorViewBar QToolButton:pressed, #creatorViewBar QToolButton:open {
    background: transparent; border: none; }
#creatorViewBar QToolButton[arrow="after"] { padding-right: 30px; }
#creatorActionBar { background: transparent; border: none; }
#creatorViewBar QToolButton::menu-indicator { image: none; width: 0; }
/* _GameMenu draws itself: these only give its lines their room (the right side has the round boxes' too) */
QMenu#creatorPopover { background: transparent; border: none; }
QMenu#creatorPopover[look="hide"] { padding: 8px; font-size: 17px; }
QMenu#creatorPopover[look="hide"]::item { padding: 0 46px 0 11px; min-height: 36px; }
QMenu#creatorPopover[look="dropdown"] { padding: 4px 6px; font-size: 18px; }
QMenu#creatorPopover[look="dropdown"]::item { padding: 0 44px 0 44px; min-height: 48px; }
QMenu#creatorPopover::separator { height: 14px; margin: 0; background: transparent; }
#creatorRail { background: transparent; border: none; }
/* App themes give every widget a background (the dark theme: grey); the rail and the list keep their own */
#creatorRail QWidget, #creatorPanel QWidget { background: transparent; }
#creatorRail QToolButton { border: none; border-radius: 6px; padding: 2px; color: #cbb68e; }
#creatorRail QToolButton:hover { background: transparent; }
#creatorRail QToolButton:checked { background: rgba(214, 170, 90, 55); border-left: 3px solid #d6aa5a; }
#creatorPanel { background: transparent; border: none; }
#creatorTitle { font-size: 18px; font-weight: bold; color: #e6cf9c; padding: 2px 0 4px 2px; }
#creatorPanel QScrollArea, #creatorPanel QScrollArea > QWidget > QWidget { background: transparent; }
#creatorPanel QLineEdit { background: #2a2520; border: 1px solid #4a3f2e; border-radius: 10px; padding: 3px 8px; }
#creatorItemTitle { background: transparent; }
#creatorNotes { background: rgba(30, 30, 30, 200); color: #bbb; border-radius: 4px; padding: 4px 8px; }
#creatorViewControls { background: transparent; border: none; }
#creatorSwatches { background: transparent; border: none; }
#creatorFilter { border: none; background: transparent; font-size: 17px; }
#creatorFilterPanel { background: transparent; border: none; }
#creatorFilterBar { background: transparent; }
#creatorLayers { background: transparent; border: none; }
#creatorLayers QTreeWidget { background: transparent; border: none; color: #e8cea5; outline: none; font-size: 16px; }
#creatorLayers QTreeWidget::item { padding: 3px 0; border: none; }
#creatorLayers QTreeWidget::item:hover { background: rgba(214, 170, 90, 30); }
#creatorLayers QTreeWidget::item:selected { background: transparent; color: #e8cea5; }
#creatorFilterHeading { color: #e6cf9c; font-size: 21px; padding: 6px 0 10px 0; background: transparent; }
QListView#creatorTiles { background: transparent; border: none; }
"""


def _sprite(sprites, name):
    pixmap = sprites.get(name) if sprites else None
    return pixmap if pixmap is not None and not pixmap.isNull() else None


def _draw_fit(painter, rect: QtCore.QRectF, pixmap):
    """pixmap scaled into rect, centred, keeping its shape."""
    scaled = pixmap.size().scaled(rect.size().toSize(), QtCore.Qt.AspectRatioMode.KeepAspectRatio)
    target = QtCore.QRectF(
        rect.center().x() - scaled.width() / 2, rect.center().y() - scaled.height() / 2, scaled.width(), scaled.height()
    )
    painter.drawPixmap(target, pixmap, QtCore.QRectF(pixmap.rect()))


def _draw_nine(painter, rect: QtCore.QRectF, pixmap, edge: int):
    """pixmap stretched over rect in nine slices, so its corners keep their size."""
    w, h = pixmap.width(), pixmap.height()
    edge = max(1, min(edge, w // 2 - 1, h // 2 - 1, int(rect.width() // 2), int(rect.height() // 2)))
    xs = (rect.left(), rect.left() + edge, rect.right() - edge, rect.right())
    ys = (rect.top(), rect.top() + edge, rect.bottom() - edge, rect.bottom())
    sx, sy = (0, edge, w - edge, w), (0, edge, h - edge, h)
    for i in range(3):
        for j in range(3):
            painter.drawPixmap(
                QtCore.QRectF(xs[i], ys[j], xs[i + 1] - xs[i], ys[j + 1] - ys[j]),
                pixmap,
                QtCore.QRectF(sx[i], sy[j], sx[i + 1] - sx[i], sy[j + 1] - sy[j]),
            )


def _tall_box(art, size: QtCore.QSize):
    """
    A box of the game's (pic_shaixuan_di, 192 x 36) at a taller size: its corners, the stud in the middle of each side
    and its thin lines keep their size. Its left side has no line, so both sides are its right one.
    """
    half = QtCore.QSize((size.width() + 1) // 2, size.height())
    right = QtGui.QPixmap(half)
    right.fill(QtCore.Qt.GlobalColor.transparent)
    side = min(17, half.width() - 1)
    top, stud, bottom = 13, 9, 13  # rows 0-12, 13-21 and 23-35; row 22 has only the line
    if size.height() < top + stud + bottom:
        return art.scaled(size)
    above = (size.height() - stud) // 2
    rows = (
        (0, top, 0, top),
        (top, above - top, 22, 1),
        (above, stud, 13, stud),
        (above + stud, size.height() - bottom - above - stud, 22, 1),
        (size.height() - bottom, bottom, 23, bottom),
    )
    painter = QtGui.QPainter(right)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Source)
    for y, height, from_y, from_height in rows:
        for x, width, from_x, from_width in (
            (0, half.width() - side, 96, 1),
            (half.width() - side, side, art.width() - side, side),
        ):
            if height > 0:
                painter.drawPixmap(
                    QtCore.QRect(x, y, width, height), art, QtCore.QRect(from_x, from_y, from_width, from_height)
                )
    painter.end()
    box = QtGui.QPixmap(size)
    box.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(box)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Source)
    painter.drawPixmap(0, 0, right.transformed(QtGui.QTransform().scale(-1, 1)))
    painter.drawPixmap(size.width() - half.width(), 0, right)
    painter.end()
    return box


def _draw_check(painter, center: QtCore.QPointF, radius=9.0):
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QColor(GOLD))
    painter.drawEllipse(center, radius, radius)
    pen = QtGui.QPen(QtGui.QColor("#2a1f10"), 2.2)
    pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    path = QtGui.QPainterPath(QtCore.QPointF(center.x() - radius * 0.45, center.y()))
    path.lineTo(center.x() - radius * 0.1, center.y() + radius * 0.38)
    path.lineTo(center.x() + radius * 0.5, center.y() - radius * 0.4)
    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    painter.drawPath(path)


def _draw_round(painter, circle: QtCore.QRectF, sprites, active=False, hover=False, rarity=None, ring=True):
    """The round frame of a tile or button: the game's disc (coloured by rarity), a gold ring when chosen."""
    disc = _sprite(sprites, RARITY_SPRITES[rarity]) if rarity in RARITY_SPRITES else None
    background = _sprite(sprites, "pic_fushi_diban")
    if disc is not None:
        painter.drawPixmap(circle, disc, QtCore.QRectF(disc.rect()))
    elif background is not None:
        painter.drawPixmap(circle, background, QtCore.QRectF(background.rect()))
    else:
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(34, 29, 24))
        painter.drawEllipse(circle)
    if not ring:
        return
    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    painter.setPen(
        QtGui.QPen(QtGui.QColor(GOLD if active else ("#9c8355" if hover else "#5a4a32")), 2.4 if active else 1.2)
    )
    painter.drawEllipse(circle.adjusted(1, 1, -1, -1))


def _tile_part(rect, units) -> QtCore.QRectF:
    """Where a part of the tile shown in rect goes (units: its size and place, as DISC_UNITS)."""
    width, height, right, up = (value * ui_scale() for value in units)
    middle = QtCore.QRectF(rect).center()
    return QtCore.QRectF(middle.x() + right - width / 2, middle.y() - up - height / 2, width, height)


def _draw_halo(painter, rect, sprites, seconds: float):
    """The game's picked-item halo (pic_xuanzhong), in the middle of the tile shown in rect."""
    glow = _sprite(sprites, "pic_xuanzhong")
    if glow is None:
        return
    box = _tile_part(rect, HALO_UNITS)
    size = box.width()
    painter.save()
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    painter.translate(box.center())
    painter.rotate((seconds * HALO_TURN) % 360.0)
    w, h = glow.width(), glow.height()
    source = QtCore.QRectF(w * (1 - HALO_CROP) / 2, h * (1 - HALO_CROP) / 2, w * HALO_CROP, h * HALO_CROP)
    painter.drawPixmap(QtCore.QRectF(-size / 2, -size / 2, size, size), glow, source)
    painter.restore()


def _draw_tile_icon(painter, rect, index, face_item: bool, zoom: float = 1.0) -> bool:
    """The item's icon, grown by zoom, in the tile shown in rect; False when it has none (yet)."""
    icon = index.data(QtCore.Qt.ItemDataRole.DecorationRole)
    if not isinstance(icon, QtGui.QIcon) or icon.isNull():
        return False
    pixmap = icon.pixmap(TILE_ICON_PIXELS, TILE_ICON_PIXELS)
    if pixmap.isNull():
        return False
    width, height, right, up = FACE_ICON_UNITS if face_item else ICON_UNITS
    _draw_fit(painter, _tile_part(rect, (width * zoom, height * zoom, right, up)), pixmap)
    return True


def _draw_tick(painter, rect, sprites):
    tick = _sprite(sprites, "pic_gou")
    if tick is not None:
        painter.drawPixmap(_tile_part(rect, TICK_UNITS), tick, QtCore.QRectF(tick.rect()))


TAB_SPARK = "particle_button_choose_01"  # the soft dot of the game's picked-tab particles


def _vary() -> float:
    """-1 to 1: a cocos particle setting is its value plus its variance times this."""
    return random.uniform(-1.0, 1.0)


EMPTY_SPRITE = "pic_tongyong_quesheng_01"  # the game's crest for a list with nothing to show


SOURCE_ROLE = QtCore.Qt.ItemDataRole.UserRole + 63  # (source number, row) of an "All" tile


SOCKETS_ROLE = QtCore.Qt.ItemDataRole.UserRole + 64  # attachments table ids the game hangs on rig sockets


def _drawn_bounds(pixmap) -> QtCore.QRect:
    """What a sprite draws (every other pixel looked at, so 1 pixel wider all round), empty if nothing."""
    image = pixmap.toImage().convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
    pixels = np.frombuffer(image.constBits(), np.uint8, image.sizeInBytes())
    pixels = pixels.reshape(image.height(), image.bytesPerLine())[:, : image.width() * 4]
    visible = pixels[::2, 3::8] > 24
    if not visible.any():
        return QtCore.QRect()
    rows, columns = 2 * np.flatnonzero(visible.any(axis=1)), 2 * np.flatnonzero(visible.any(axis=0))
    corner = QtCore.QPoint(int(columns[0]) - 1, int(rows[0]) - 1)
    return QtCore.QRect(corner, QtCore.QPoint(int(columns[-1]) + 1, int(rows[-1]) + 1))


ROW = 48  # a Filter line's height, as the game spaces them


def _inked(pixmap, colour):
    """The solid part of a picture in one colour (its faint glow left out)."""
    image = pixmap.toImage().convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    pixels = pixels[:, : image.width() * 4].reshape(image.height(), image.width(), 4).copy()
    pixels[..., 3] = np.clip((pixels[..., 3].astype(float) - 128) * 2, 0, 255)
    pixels[..., :3] = colour.red(), colour.green(), colour.blue()
    data = pixels.tobytes()
    size = image.width(), image.height(), image.width() * 4
    return QtGui.QPixmap.fromImage(QtGui.QImage(data, *size, QtGui.QImage.Format.Format_RGBA8888).copy())


def _draw_chevron(painter, rect: QtCore.QRectF, sprites, opened: bool, ink=None):
    """
    The glowing arrow of Layers and the menus (pic_wushihuzhu_shaixuan_jiantou): up when shut, as stored, down when
    open. With ink, its shape in that colour, without its glow.
    """
    arrow = _sprite(sprites, "pic_wushihuzhu_shaixuan_jiantou")
    if arrow is not None:
        if ink is not None:
            arrow = _inked(arrow, ink)
        turn = QtGui.QTransform().rotate(180 if opened else 0)
        _draw_fit(painter, rect, arrow.transformed(turn, QtCore.Qt.TransformationMode.SmoothTransformation))


def _capped(art, size: QtCore.QSize, middle: tuple[int, int, int, int]):
    """art stretched to a size in its own pixels, all in its middle (x, y, width, height): the rest keeps its size."""

    def cuts(length, whole, start, taken):
        """(place, length, place in art, length in art) of each piece."""
        after = whole - start - taken
        pieces = ((0, start, 0, start), (start, length - start - after, start, taken),
                  (length - after, after, start + taken, after))
        return [piece for piece in pieces if piece[1] > 0 and piece[3] > 0]

    x, y, width, height = middle
    if size.width() < art.width() - width or size.height() < art.height() - height:
        return art.scaled(size, mode=QtCore.Qt.TransformationMode.SmoothTransformation)
    stretched = QtGui.QPixmap(size)
    stretched.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(stretched)
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Source)
    for top, down, from_top, from_down in cuts(size.height(), art.height(), y, height):
        for left, across, from_left, from_across in cuts(size.width(), art.width(), x, width):
            painter.drawPixmap(QtCore.QRect(left, top, across, down), art,
                               QtCore.QRect(from_left, from_top, from_across, from_down))
    painter.end()
    return stretched


def _wide(art, width: int, end: int):
    """art stretched to a width in its own pixels, all in its middle: its ends keep theirs."""
    return _capped(art, QtCore.QSize(width, art.height()), (end, 0, art.width() - 2 * end, art.height()))


DETAILS_HEADING = 36  # a details heading's height, in game units


def _draw_details_heading(painter, rect: QtCore.QRectF, sprites, fonts, text: str):
    painter.save()
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    strip = _sprite(sprites, DETAILS_STRIP)
    if strip is not None:
        painter.drawPixmap(rect, strip, QtCore.QRectF(strip.rect()))
    font = QtGui.QFont(painter.font())
    if (fonts or {}).get("body"):
        font.setFamily(fonts["body"])
    font.setPixelSize(gu(24))
    painter.setFont(font)
    painter.setPen(QtGui.QColor(255, 185, 59))
    painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft, text)
    painter.restore()


def _draw_divider(painter, rect: QtCore.QRectF, sprites):
    """The game's ornament line (DIVIDER) in the middle of rect, smaller if it is too narrow, else a plain line."""
    art = _sprite(sprites, DIVIDER)
    if art is not None:
        scale = min(ui_scale(), rect.width() / art.width(), rect.height() / art.height())
        place = QtCore.QRectF(0, 0, art.width() * scale, art.height() * scale)
        place.moveCenter(rect.center())
    else:
        art = _sprite(sprites, "pic_tongyong_xialafenxian")
        place = QtCore.QRectF(rect.left() + tuned(8), rect.center().y() - 0.75, rect.width() - tuned(16), 1.5)
    if art is not None:
        painter.drawPixmap(place, art, QtCore.QRectF(art.rect()))
    else:
        painter.fillRect(place, QtGui.QColor("#4a3f2e"))


def _draw_toggle(painter, box: QtCore.QRectF, sprites, on: bool):
    """The game's round box, with its gold tick when on."""
    base = _sprite(sprites, "pic_duijue_gouxuandiban")
    if base is not None:
        painter.drawPixmap(box, base, QtCore.QRectF(base.rect()))
    tick = _sprite(sprites, "pic_ktjs_gou")
    if on and tick is not None:
        unit = box.width() / 34
        _draw_fit(painter, box.adjusted(-2 * unit, -6 * unit, 6 * unit, 0), tick)


# The classes live in topic modules now (they import the groundwork above, so they come last); imported here
# so that every face_makeup_widgets.<name> still works
from gui.widgets.creator_lists import (  # noqa: E402, F401
    _RoundTileDelegate,
    _EmptyNote,
    _HaloLayer,
    _Tiles,
    _AllTiles,
    _DragScroll,
    _ScrollMarker,
)
from gui.widgets.creator_filter import (  # noqa: E402, F401
    _SearchBox,
    _FilterRow,
    _FilterPanel,
    _FilterButton,
    _Backdrop,
)
from gui.widgets.creator_buttons import (  # noqa: E402, F401
    _ArrowButton,
    _Grows,
    _FavouriteButton,
    _PlateButton,
    _PlateBar,
    _RoundButton,
    _SwatchPopup,
    _ExpandArrow,
    _BodySizeButton,
)
from gui.widgets.creator_panels import (  # noqa: E402, F401
    _TabSparkles,
    _SlotTabs,
    _WordTab,
    _WordTabBar,
    _MenuBack,
    _DetailsSmoke,
    _LayerPanel,
    _Tag,
    _ItemTitle,
    _Divider,
    _GameMenu,
    _ToggleRow,
    _HidePopup,
)
