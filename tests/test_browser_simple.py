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

check(bt.bookmarks_bar.isHidden() and not bt.bookmarks_btn.isHidden(), "with no bookmarks: the button, not the bar")
check(bt.pip_btn.isHidden() and bt.extensions_btn.isHidden(), "buttons with nothing to do are shown")

bt._import_bookmarks()
urls = [b["url"] for b in browser_data.load_bookmarks()]
check(urls == ["https://docs.example.test/", "https://deep.example.test/"], "imported %s" % urls)
bt._import_bookmarks()
check(len(browser_data.load_bookmarks()) == 2, "importing again doubled them")
check(not bt.bookmarks_bar.isHidden() and bt.bookmarks_btn.isHidden(), "with bookmarks: the bar, not both")
print("imported from Chrome; the bar shows them, and the toolbar's button steps aside")

bt.bookmarks_bar.moved.emit("https://deep.example.test/", 0)
check(browser_data.load_bookmarks()[0]["url"] == "https://deep.example.test/", "dragging didn't reorder")
bt._toggle_bookmarks_bar()
check(bt.bookmarks_bar.isHidden() and not bt.bookmarks_btn.isHidden(), "the bar turned off")
bt._toggle_bookmarks_bar()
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

win.close()
settle(500)
print("\nBROWSER SIMPLE OK")
