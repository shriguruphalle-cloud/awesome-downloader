"""A button that opened a panel or menu closes it when pressed again.

A popup shuts on any press outside itself, and Qt then hands that same press to what is underneath. Underneath is the
button that opened it, so it opened straight again: the panel flickered and could not be shut from its own button.
This watches which widget a press landed on just before a popup appeared, and for a press back on it closes the popup
without passing the press on. A press anywhere else behaves as before."""
import time

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

_WITHIN = 3.0           # a popup this soon after a press was opened by it (some ask the engine first)


class PopupToggle(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._pressed = None            # (widget, when)
        self._swallow = None            # (the button a popup was just shut on, when)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.Show) or not isinstance(obj, QWidget):
            return False
        try:
            if kind == QEvent.Type.Show:
                if obj.isWindow() and obj.windowType() == Qt.WindowType.Popup:
                    pressed = self._pressed
                    obj._opener = pressed[0] if pressed and time.monotonic() - pressed[1] < _WITHIN else None
                return False
            if self._swallow is not None:
                button, when = self._swallow
                if time.monotonic() - when > 0.25:
                    self._swallow = None
                elif obj is button or button.isAncestorOf(obj):
                    self._swallow = None
                    return True             # the press that shut the popup, handed back by Qt
            popup = QApplication.activePopupWidget()
            if popup is None:
                if event.button() == Qt.MouseButton.LeftButton or event.button() == Qt.MouseButton.RightButton:
                    self._pressed = (obj, time.monotonic())
                return False
            if obj is not popup:
                if popup.isAncestorOf(obj):
                    self._pressed = (obj, time.monotonic())     # a button inside a panel that opens a menu
                return False
            return self._pressed_in(popup, event.globalPosition().toPoint())
        except RuntimeError:            # a widget on its way out
            self._pressed = None
            return False

    def _pressed_in(self, popup, at):
        """A press the popup received: outside what it shows, on the button that opened it?"""
        opener = getattr(popup, "_opener", None)
        card = popup.rect()
        margin = getattr(popup, "MARGIN", 0)        # a panel's see-through shadow counts as outside
        if margin:
            card = card.adjusted(margin, margin, -margin, -margin)
        inside = card.contains(popup.mapFromGlobal(at))
        on_opener = (not inside and opener is not None and opener.isVisible()
                     and opener.rect().contains(opener.mapFromGlobal(at)))
        popup.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, on_opener)
        if on_opener:
            self._swallow = (opener, time.monotonic())      # Qt hands the press back whatever the popup says
        if on_opener and popup.rect().contains(popup.mapFromGlobal(at)):
            popup.close()           # in its shadow: Qt counts that as inside, and would leave it open
            return True
        return False                # outside: Qt closes it itself, and now keeps the press from the button


_installed = None


def install():
    """Once for the app."""
    global _installed
    app = QApplication.instance()
    if app is not None and _installed is None:
        _installed = PopupToggle(app)
        app.installEventFilter(_installed)
    return _installed
