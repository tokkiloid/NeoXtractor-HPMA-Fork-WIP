"""
The tailor screen's share button: the game's dropdown (DecorateSceneListPanel over com_dropdown_box_2) and its Import
Design window (SeniorTailorImportPopup). TailorScreen draws them and passes them its clicks; codes are dye_share's.
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from core.language import tr
from core.npk import dye_share

MENU_LAYOUT = "com_dropdown_box/com_dropdown_box_2"
PAPER_LAYOUT = "com_popup_com/com_popup_com_bg_min"
IMPORT_LAYOUT = "christmas_make_popup/christmas_make_popup_named"  # the hat event's, which the tailor's window reuses
BUTTON_LAYOUT = "com_button_normal/com_button_normal_comm_4"
LAYOUTS = (MENU_LAYOUT, PAPER_LAYOUT, IMPORT_LAYOUT, BUTTON_LAYOUT)
SHEETS = (
    "ui\\com_dropdown_box\\resource\\plist1",
    "ui\\christmas_make_popup\\resource\\christmas_make_popup_named1",
)
MENU_AT = (125.0, 375.0)  # the menu's top middle from the button: 100, 300 in the button row's own scale (1.25)
MENU_WIDTH, MENU_FONT = 250.0, 24.0  # its bg_width and text_color's default size
SHARE_TAB = "RootNode/panel/left_panel/node_btn_2/pnl_tab_4"
ROWS = (("share", "Share Design"), ("import", "Import Design"), ("texture", "Save Texture"))  # the last one is ours
OPENING, OPEN = 5.0, 35.0  # the window's "in" clip, frames
FPS = 60.0


def _warning(kind: str) -> str:
    """The red line for a CodeError's kind, or for another outfit's code ("other")."""
    return {
        "empty": tr("Share code cannot be empty"),
        "newer": tr("This code needs a newer version of the app."),
        "other": tr("Unable to apply the design of a different outfit."),
    }.get(kind) or tr("Invalid share code")


class DyeShare:
    """The share menu and the Import Design window over a TailorScreen (screen); shown: None, "menu" or "import"."""

    def __init__(self, screen):
        self.screen = screen
        self.shown = None
        self.warning = ""
        self.outfit = ("", "0")  # the worn outfit in a code: its mesh's name and its colour version
        self.name_of = lambda _outfit, _version: ""  # that outfit's name in the lists, "" when unknown
        self.common = lambda _name: None  # the Creator's own copy of a common picture (the popups' paper)
        self._clock = QtCore.QElapsedTimer()
        self.edit = edit = QtWidgets.QLineEdit(screen)
        edit.setMaxLength(dye_share.LONGEST)
        edit.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        edit.setFrame(False)
        edit.setStyleSheet("QLineEdit { background: transparent; color: #816a52; border: none; }")
        edit.textEdited.connect(self._typed)
        edit.hide()

    def open_menu(self):
        self.shown = "menu"
        self.screen.setFocus()

    def open_import(self):
        """The window, with the code in the clipboard already in it, as in the game."""
        self.shown, self.warning = "import", ""
        self.edit.clear()
        self.paste(warn=False)
        self._clock.restart()
        self.screen.setFocus()

    def close(self):
        self.shown = None
        self.edit.hide()

    def frame(self) -> float:
        """The frame of the window's "in" clip it is at."""
        return min(OPEN, OPENING + self._clock.elapsed() / 1000.0 * FPS)

    def share(self):
        screen = self.screen
        if not screen.colours:
            screen.told.emit(tr("Pick a dye colour for the outfit first."))
            return
        QtGui.QGuiApplication.clipboard().setText(
            dye_share.encode(*self.outfit, screen.colours, screen.colormap))
        screen.told.emit(tr("Share Code Copied!"))

    def paste(self, warn=True):
        code = dye_share.find(QtGui.QGuiApplication.clipboard().text())
        if code is not None:
            self.edit.setText(code)
            self.edit.setCursorPosition(0)
        self.warning = "" if code is not None or not warn else _warning("bad")

    def _typed(self, _text):
        self.warning = ""
        self.screen.update()

    def apply(self):
        """Put the code's colours on the outfit (undo takes them back), or say why not."""
        screen = self.screen
        try:
            outfit, version, found = dye_share.decode(self.edit.text())
            if (outfit.lower(), version) != (self.outfit[0].lower(), self.outfit[1]):
                name = self.name_of(outfit, version)
                self.warning = (tr("This code is for {}.").format(name) if name and name != screen.title
                                else _warning("other"))
                return
            colours = dye_share.colours_on(screen.colormap, found)
        except dye_share.CodeError as error:
            self.warning = _warning(error.kind)
            return
        self.close()
        screen.wear(colours)
        screen.told.emit(tr("Design applied!"))

    def press(self, value):
        """A click on one of its parts (the values paint gives its boxes)."""
        if value == "close":
            self.close()
        elif value == "paste":
            self.paste()
        elif value == "apply":
            self.apply()
        elif value == "share":
            self.close()
            self.share()
        elif value == "import":
            self.open_import()
        elif value == "texture":
            self.close()
            self.screen.save_requested.emit()

    def key(self, event) -> bool:
        if self.shown is None:
            return False
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.close()
        elif event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            if self.shown == "import":
                self.apply()
        else:
            return False
        self.screen.update()
        return True

    def paint(self, painter):
        if self.shown is None:
            return
        # a click beside it closes it and does nothing else
        self.screen._hits.append((QtGui.QPolygonF(QtCore.QRectF(self.screen.rect())), ("dye_share", "close")))
        if self.shown == "menu":
            self._paint_menu(painter)
        else:
            self._paint_import(painter)

    def _nodes(self, name, frame=None) -> dict:
        from gui.widgets.ui_layout import read_layout

        frames = {name: frame} if frame is not None else None
        return {p.path: p for p in read_layout(None, name, frames=frames, cache=self.screen._cache)}

    def _paint_menu(self, painter):
        screen = self.screen
        tab = screen.by_path.get(SHARE_TAB)
        nodes = self._nodes(MENU_LAYOUT)
        if tab is None or not nodes:
            return
        k = screen._k()
        row_node = nodes["Node/img_bg/scroll_list/pnl_template"]
        height = row_node.size[1]
        whole = height * len(ROWS)
        middle = screen._box(tab).boundingRect().center()
        left = middle.x() + (MENU_AT[0] - MENU_WIDTH / 2) * k
        top = middle.y() - MENU_AT[1] * k
        left = min(max(left, 0.0), screen.width() - MENU_WIDTH * k)
        top = min(max(top, 0.0), screen.height() - whole * k)

        def at(bottom):  # the layout's units, from a bottom so many units down from the menu's top
            return QtGui.QTransform(k, 0, 0, -k, left, top + bottom * k)

        screen._draw(painter, nodes["Node/img_bg"], screen=at(whole), size=(MENU_WIDTH, whole))
        base = "Node/img_bg/scroll_list/pnl_template"
        shift = QtGui.QTransform.fromTranslate((MENU_WIDTH - row_node.size[0]) / 2, 0)
        for number, (action, text) in enumerate(ROWS):
            row = shift * at((number + 1) * height)
            screen._draw(painter, nodes[f"{base}/img_line"], screen=row)
            label = nodes[f"{base}/txt_desc"]
            label.font = MENU_FONT
            screen._text(painter, label, tr(text), screen=row, fit=True)
            screen._hit(row_node, ("dye_share", action), screen=row)

    def _paint_import(self, painter):
        screen = self.screen
        frame = self.frame()
        k = screen._k()
        # the layout's 1334 x 750 page, in the window's middle
        page = QtGui.QTransform(k, 0, 0, -k, screen.width() / 2 - 667 * k, screen.height() / 2 + 375 * k)
        painter.fillRect(screen.rect(), QtGui.QColor(0, 0, 0, 110))
        nodes = self._nodes(PAPER_LAYOUT, frame)
        base = "Layer/Panel/center/node_popup/"
        for path, placed in nodes.items():
            if not path.startswith(base) or not placed.picture or not placed.visible or placed.kind == "Particle":
                continue
            name = placed.picture
            if path == base + "spr_bg":  # the torn paper steps every second frame
                name = f"common_window_big_{296 + 2 * min(11, int((frame - OPENING) // 2)):05d}"
            screen._draw(painter, placed, pixmap=screen.sprites.get(name) or self.common(name), screen=page)
        screen._text(painter, nodes.get(base + "node_title/txt_title"), tr("Import Design"), screen=page, fit=True)
        paper = nodes.get(base + "img_bg")
        screen._hit(paper, ("dye_share", None), screen=page)
        screen._hit(nodes.get(base + "btn_close"), ("dye_share", "close"), screen=page)

        shown = min(1.0, max(0.0, (frame - 15) / 20))  # its contents, as the Creator's other windows
        content = self._nodes(IMPORT_LAYOUT)
        base = "Layer/Panel/center/pnl_content/"
        for path in ("node_input/img_bg", "pnl_btn_text/img_bg", "pnl_btn_text/img_icon"):
            screen._draw(painter, content.get(base + path), opacity=shown, screen=page)
        screen._hit(content.get(base + "pnl_btn_text"), ("dye_share", "paste"), screen=page)
        self._paint_warning(painter, content, base, page, shown)
        host = content.get(base + "node_btn_confirm")
        if host is not None:
            from gui.widgets.ui_layout import embed

            button = {p.path: p for p in embed(host, list(self._nodes(BUTTON_LAYOUT).values()))}
            plate = button.get(host.path + "/Node/pnl_btn_common/node_1/img_bg")
            screen._draw(painter, plate, opacity=shown, screen=page)
            if shown >= 1:
                screen._text(painter, button.get(host.path + "/Node/pnl_btn_common/node_1/txt_desc"), tr("Confirm"),
                             screen=page, fit=True)
            screen._hit(plate, ("dye_share", "apply"), screen=page)
        field = content.get(base + "node_input/field_input")
        text = content.get(base + "node_input/txt_input")
        if field is not None and text is not None:
            self._place_edit(screen._box(field, page).boundingRect(), text.font * k, shown >= 1)

    def _paint_warning(self, painter, content, base, page, shown):
        node, mark = content.get(base + "txt_warning"), content.get(base + "txt_warning/node_warning/img_warning")
        if not self.warning or shown < 1 or node is None or mark is None:
            return
        from dataclasses import replace

        metrics = QtGui.QFontMetricsF(self.screen._font(node.font))
        wide = mark.size[0]
        width = min(metrics.horizontalAdvance(self.warning) + 4, 600.0 - wide)
        field = content[base + "node_input/img_bg"]
        middle = field.matrix[0, 2] + field.size[0] / 2
        left = middle - (width + wide) / 2

        def moved(placed, x, size):
            matrix = placed.matrix.copy()
            matrix[0, 2] = x
            return replace(placed, matrix=matrix, size=size)

        self.screen._draw(painter, moved(mark, left, mark.size), screen=page)
        self.screen._text(painter, replace(moved(node, left + wide, (width, node.size[1])), align=0), self.warning,
                          screen=page, fit=True)

    def _place_edit(self, box: QtCore.QRectF, font: float, ready: bool):
        edit = self.edit
        if edit.geometry() != box.toRect():
            edit.setGeometry(box.toRect())
        face = self.screen._font(font)
        if edit.font() != face:
            edit.setFont(face)
        if edit.placeholderText() != tr("Enter share code."):
            edit.setPlaceholderText(tr("Enter share code."))
        if ready and not edit.isVisible():
            edit.show()
            edit.setFocus()


__all__ = ["DyeShare", "LAYOUTS", "SHEETS"]
