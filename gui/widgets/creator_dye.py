"""
The Creator's mythic outfit dye: bakes the picked colours into the worn outfit's texture on a thread of its own
(core.npk.outfit_dye does the maths). The colours are picked on the game's tailor screen (creator_tailor).
"""

from __future__ import annotations

from PySide6 import QtCore


class DyeBaker(QtCore.QObject):
    """Runs a bake on a thread of its own; done (on the window's thread) when it is over. A newer bake wins."""

    done = QtCore.Signal()
    _finished = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._number = 0
        self._finished.connect(self._over)

    def start(self, work) -> None:
        import threading

        from core.logger import get_logger

        self._number += 1
        number = self._number

        def run():
            try:
                work()
            except Exception:
                get_logger().debug("Could not bake the outfit dye", exc_info=True)
            try:
                self._finished.emit(number)
            except RuntimeError:  # the window closed meanwhile
                pass

        threading.Thread(target=run, daemon=True).start()

    def _over(self, number: int) -> None:
        if number == self._number:
            self.done.emit()
