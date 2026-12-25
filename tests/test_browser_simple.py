"""The simpler Browser toolbar: one way to the bookmarks at a time, extras only when they're of use, bookmarks
reordered and brought over from another browser, and the one Protection panel. All in the test's own folder."""
import json
import os

import _support
from _support import build_window, check, qapp, settle

app = qapp()
from app.utils import browser_data  # noqa: E402

# another browser's bookmarks, as Chrome writes them (in the test's own LOCALAPPDATA)
profile = os.path.join(os.environ["LOCALAPPDATA"], "Google", "Chrome", "User Data", "Default")
os.makedirs(profile)
with open(os.path.join(profile, "Bookmarks"), "w", encoding="utf-8") as f:
    json.dump({"roots": {"bookmark_bar": {"type": "folder", "children": [
        {"type": "url", "name": "Docs", "url": "https://docs.example.test/"},
        {"type": "folder", "children": [{"type": "url", "name": "Deep", "url": "https://deep.example.test/"}]},
        {"type": "url", "name": "A script", "url": "javascript:void(0)"}]}}}, f)

win, tabs = build_window(tabs=("browser", "download"))
bt = tabs["browser"]
win.tabs.setCurrentWidget(bt)
settle(500)

check(bt.bookmarks_bar.isHidden() and not bt.bookmarks_btn.isHidden(), "with no bookmarks there's no empty bar")
check(bt.pip_btn.isHidden() and bt.extensions_btn.isHidden(), "buttons with nothing to do are shown")

bt._import_bookmarks()
urls = [b["url"] for b in browser_data.load_bookmarks()]
check(urls == ["https://docs.example.test/", "https://deep.example.test/"], "imported %s" % urls)
bt._import_bookmarks()
check(len(browser_data.load_bookmarks()) == 2, "importing again doubled them")
check(not bt.bookmarks_bar.isHidden() and bt.bookmarks_btn.tint is not None, "the bar, and its button lit")
print("imported from Chrome; the bar shows them and its button is lit")

bt.bookmarks_bar.moved.emit("https://deep.example.test/", 0)
check(browser_data.load_bookmarks()[0]["url"] == "https://deep.example.test/", "dragging didn't reorder")
bt.bookmarks_btn.click()
check(bt.bookmarks_bar.isHidden() and bt.bookmarks_btn.tint is None, "one click didn't turn the bar off")
bt.bookmarks_btn.click()
check(not bt.bookmarks_bar.isHidden(), "and on again")
print("bookmarks reorder, and the bar turns off and on")

bt._show_adguard_panel()
settle(600)
panel = bt._panel
check(panel is not None and panel.isVisible(), "no Protection panel")
check(not panel.dns_switch.isChecked() and panel.safe_switch.isChecked(), "its switches don't match the settings")
panel.set_vpns([{"name": "Example VPN", "enabled": True, "meta": {}}])
panel.safe_switch.click()
check(browser_data.get_pref("safe_browsing", True) is False, "the dangerous-sites switch did nothing")
panel.close()
print("one Protection panel: ads, Secure DNS, VPN, dangerous sites")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from _support import keep_on_top  # noqa: E402

keep_on_top(win)


def press(button):
    """A click where the button is, delivered to whatever window takes clicks there now."""
    win.activateWindow()
    at = button.mapToGlobal(button.rect().center())
    popup = QApplication.activePopupWidget()
    top = popup if popup is not None else button.window()
    QTest.mouseClick(top.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     top.mapFromGlobal(at))
    settle(150)
    if popup is not None:
        # the button is let go after Qt has handed the press back, as with a real mouse (a simulated click
        # releases before that, and leaves Qt thinking the mouse is still down)
        handle = button.window().windowHandle()
        QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, handle.mapFromGlobal(at))
    settle(550)


for name, button in (("Protection", bt.shield_btn), ("the donate panel", win.donate_btn)):
    press(button)
    check(QApplication.activePopupWidget() is not None, "%s didn't open" % name)
    press(button)
    check(QApplication.activePopupWidget() is None, "%s opened again on the second click" % name)
    check(not button.isDown(), "%s: the button was pressed again by the click that shut it" % name)
    press(button)
    check(QApplication.activePopupWidget() is not None, "%s didn't open a third time" % name)
    QApplication.activePopupWidget().close()
    settle(400)
print("a second click on a button closes what it opened")

from PySide6.QtCore import QTimer  # noqa: E402
seen = []


def again():
    seen.append(QApplication.activePopupWidget() is not None)
    press(bt.menu_btn)
    seen.append(QApplication.activePopupWidget() is None and not bt.menu_btn.isDown())
    if QApplication.activePopupWidget() is not None:
        QApplication.activePopupWidget().close()        # never leave the test stuck in a menu


QTimer.singleShot(900, again)
press(bt.menu_btn)
settle(1500)
check(seen == [True, True], "the menu button: opened %s" % seen)
print("and the same for the menu button")

check(win.titleBar.height() + bt.chrome.height() <= 150, "the top rows take %d px" %
      (win.titleBar.height() + bt.chrome.height()))
print("top rows: %d px, with the bookmarks bar" % (win.titleBar.height() + bt.chrome.height()))

win.close()
settle(500)
print("\nBROWSER SIMPLE OK")
