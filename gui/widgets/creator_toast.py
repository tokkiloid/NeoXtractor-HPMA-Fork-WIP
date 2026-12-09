"""The game's notice band (its "使用搭配成功！" line): a dark band with one line of gold text, fading out."""

from PySide6 import QtCore, QtGui, QtWidgets

from gui.widgets.face_makeup_widgets import GOLD

TOAST_TIME = 4000  # milliseconds a notice stays (long enough to read a folder; the book's own line stays 1800)
TOAST_FADE = 600  # of which the last ones fade it out (as the book's line)
TOAST_Y = 300  # the band's middle, in game units above the window's centre (as the book's "Look applied!")
TOAST_WIDTH = 720  # the band's narrowest, in game units (the book's)
TOAST_LINE = 44  # the band's height, in game units (the book's)
TOAST_TEXT = 22  # the text's size, in game units (the book's)
TOAST_MIDDLE = 0.55  # how much of the band the text may take: its ends fade to nothing


def one_line(text: str) -> str:
    """The lines of a notice as one ("… at" and its folder): Chinese ones end in "：" and need no space."""
    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    joined = ""
    for line in lines:
        joined += ("" if not joined or joined.endswith("：") else " ") + line
    return joined


class Toast(QtWidgets.QWidget):
    """
    A notice over the Creator, as the game shows "Look applied!": one line, the band darkest in the middle and fading
    to nothing at its ends, as wide as the line needs (a too long folder is elided in its middle). Clicks go through.
    While an export runs it shows its progress instead and stays (show_progress, until end_progress).
    """

    def __init__(self, parent, scale, fonts=None):
        super().__init__(parent)
        self.scale, self.fonts = scale, fonts or (lambda: {})  # scale(): pixels per game unit
        self.text = ""
        self.progress: "ToastProgress | None" = None
        self.clock = QtCore.QElapsedTimer()
        self.timer = QtCore.QTimer(self, interval=33)
        self.timer.timeout.connect(self._tick)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.hide()

    @property
    def lines(self) -> list[str]:
        return [self.text] if self.text else []

    def show_text(self, text: str):
        text = one_line(text)
        if not text:
            return
        self.text = text
        self.clock.restart()
        self._show()

    def show_progress(self, text: str):
        """An export's step and how far it is, until end_progress (no fading meanwhile)."""
        self.text = one_line(text)
        self.clock.restart()
        self._show()

    def end_progress(self):
        if self.progress is not None:
            self.progress = None
        self.text = ""
        self.timer.stop()
        self.hide()

    def _show(self):
        self._place()
        self.show()
        self.raise_()
        self.timer.start()
        self.update()

    def _font(self) -> QtGui.QFont:
        font = QtGui.QFont(self.font())
        family = self.fonts().get("body")
        if family:
            font.setFamily(family)
        font.setPixelSize(max(8, int(TOAST_TEXT * self.scale())))
        return font

    def _place(self):
        parent = self.parentWidget()
        if parent is None:
            return
        scale = self.scale()
        needed = QtGui.QFontMetrics(self._font()).horizontalAdvance(self.text) / TOAST_MIDDLE
        width = round(min(parent.width() * 0.96, max(TOAST_WIDTH * scale, needed)))
        height = round(TOAST_LINE * scale)
        middle = parent.height() / 2 - TOAST_Y * scale
        self.setGeometry((parent.width() - width) // 2, round(middle - height / 2), width, height)

    def _tick(self):
        if self.progress is None and self.clock.elapsed() >= TOAST_TIME:
            self.timer.stop()
            self.hide()
            return
        self._place()  # the window may have been resized
        self.update()

    def opacity(self) -> float:
        if self.progress is not None:
            return 1.0
        left = TOAST_TIME - self.clock.elapsed()
        return max(0.0, min(1.0, left / TOAST_FADE))

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.TextAntialiasing)
        painter.setOpacity(self.opacity())
        band = QtCore.QRectF(self.rect())
        gradient = QtGui.QLinearGradient(band.topLeft(), band.topRight())
        for stop, alpha in ((0.0, 0), (0.25, 190), (0.75, 190), (1.0, 0)):
            gradient.setColorAt(stop, QtGui.QColor(28, 22, 16, alpha))
        painter.fillRect(band, gradient)
        painter.setPen(QtGui.QColor(GOLD))
        font = self._font()
        painter.setFont(font)
        room = round(band.width() * TOAST_MIDDLE)
        text = QtGui.QFontMetrics(font).elidedText(self.text, QtCore.Qt.TextElideMode.ElideMiddle, room)
        painter.drawText(band, int(QtCore.Qt.AlignmentFlag.AlignCenter), text)
        painter.end()


class ToastProgress(QtCore.QObject):
    """
    What character_exports.start_export uses in place of its progress window inside the Creator: the export's step
    and percentage in the toast band. Esc in the Creator cancels it (cancel()).
    """

    canceled = QtCore.Signal()

    def __init__(self, toast: Toast, text: str):
        super().__init__(toast)
        self.toast, self.label, self.total, self.value = toast, text, 0, 0
        toast.progress = self
        self._update()

    def setLabelText(self, text):  # noqa: N802 - QProgressDialog's names
        self.label = text
        self._update()

    def setRange(self, _low, high):  # noqa: N802
        self.total = high

    def setValue(self, value):  # noqa: N802
        self.value = value
        self._update()

    def _update(self):
        if self.toast.progress is not self:
            return
        from core.language import tr  # pylint: disable=import-outside-toplevel

        text = tr(self.label)
        if self.total > 1:
            text += f"  {round(100 * min(self.value, self.total) / self.total)}%"
        self.toast.show_progress(text)

    def cancel(self):
        self.canceled.emit()

    def show(self):  # QProgressDialog's: it shows from the start
        self._update()

    def hide(self):
        if self.toast.progress is self:
            self.toast.end_progress()
