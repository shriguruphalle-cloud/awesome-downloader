"""The home page's playable backgrounds: each plays itself behind the page, an arrow key hands it over, Esc gives
the page back, best scores are kept, and nothing runs while the window isn't in use. And the search bar's switch."""
import base64
import json
import os
import sys
import time

import _support
from _support import build_window, check, qapp, settle

app = qapp()
from ui_qt import webview2  # noqa: E402
from app.utils import browser_data  # noqa: E402

SHOTS = os.environ.get("AWD_SHOTS")
win, tabs = build_window(tabs=("video", "browser", "download"), size=(1440, 900))
bt = tabs["browser"]
win.tabs.setCurrentWidget(bt)
win.show()
bt.home.set_window_active = lambda on: None      # said by the test itself, below


def cdp(method, params=None, seconds=6):
    out = {}
    webview2.then(bt.home.view.core.CallDevToolsProtocolMethodAsync(method, json.dumps(params or {})),
                  lambda raw: out.update(v=json.loads(raw)))
    end = time.monotonic() + seconds
    while "v" not in out and time.monotonic() < end:
        settle(20)
    return out.get("v") or {}


def js(code):
    return cdp("Runtime.evaluate", {"expression": code, "returnByValue": True}).get("result", {}).get("value")


def probe():
    return js("window.AWDGames ? window.AWDGames.probe() : {}") or {}


def until(pred, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if pred():
            return True
        settle(60)
    return bool(pred())


KEYS = {"ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40, "Escape": 27, "Enter": 13, " ": 32}


def key(name, up=True):
    base = {"key": name, "code": "Space" if name == " " else name, "windowsVirtualKeyCode": KEYS[name]}
    cdp("Input.dispatchKeyEvent", {"type": "rawKeyDown", **base})
    if up:
        cdp("Input.dispatchKeyEvent", {"type": "keyUp", **base})


def shot(name):
    if SHOTS:
        data = cdp("Page.captureScreenshot", {"format": "png"}).get("data")
        with open(os.path.join(SHOTS, name + ".png"), "wb") as f:
            f.write(base64.b64decode(data))


def active(on=True):
    """The window in use or not, whatever this PC's focus is doing."""
    js("window.__home.message({type: 'active', on: %s})" % ("true" if on else "false"))


check(until(lambda: bt.home.view is not None and bt.home._loaded, 25), "the home page never loaded")
check(until(lambda: probe().get("name") == "quartz"), "Quartz isn't the starting background: %r" % probe())
active()
check(until(lambda: probe().get("running")), "the background isn't moving")
a = probe()
check(until(lambda: probe().get("piece") != a.get("piece"), 4), "the piece behind the page never moved")
check(not a["playing"] and js("getComputedStyle(document.querySelector('#stage')).visibility") == "visible",
      "a game started by itself")
settle(3500)
shot("quartz-home")
print("Quartz is the starting background and plays itself")

# ---- the search bar goes and comes back, and that is kept -----------------------------------
shown = "getComputedStyle(document.querySelector('#search')).display !== 'none'"
check(js(shown), "no search bar")
js("document.querySelector('#search-toggle').click()")
check(until(lambda: js(shown) is False), "its button didn't hide the search bar")
check(browser_data.get_pref("home_search", True) is False, "hiding it wasn't kept")
settle(300)
shot("no-search")
js("document.querySelector('#search-toggle').click()")
check(until(lambda: js(shown) is True), "it didn't come back")
print("the search bar hides and comes back from its button")

# ---- typing stays typing ----------------------------------------------------------------------
js("document.querySelector('#q').focus()")
key("ArrowLeft")
settle(150)
check(not probe()["playing"], "an arrow key in the search box started a game")
js("document.querySelector('#q').blur()")

# ---- Quartz ----------------------------------------------------------------------------------------
key("ArrowUp")
check(until(lambda: probe()["playing"]), "an arrow key didn't start it")
check(until(lambda: js("getComputedStyle(document.querySelector('#stage')).visibility") == "hidden", 3), "the page is still over the game")
check(bt.home.playing, "the app doesn't know a game is on")
x = probe()["piece"]["x"]
key("ArrowRight")
key("ArrowRight")
check(probe()["piece"]["x"] == x + 2, "the arrows don't move the piece: %r from %d" % (probe()["piece"], x))
x = probe()["piece"]["x"]
key("ArrowLeft", up=False)
settle(420)
cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": "ArrowLeft", "code": "ArrowLeft", "windowsVirtualKeyCode": 37})
now = probe()["piece"]["x"]
check(now <= x - 4 or now == 0, "a held arrow is slow: %d -> %d in under half a second" % (x, now))
settle(200)
check(probe()["piece"]["x"] == now, "it slid on after the key was let go")
js("window.AWDGames.set(['#'])")          # an open field and a fresh piece, high up
settle(260)
key("ArrowDown", up=False)
seen = []
for _ in range(12):
    q = probe()
    if not q["piece"] or (seen and q["piece"]["y"] < seen[-1]):
        break
    seen.append(q["piece"]["y"])
    settle(25)
cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": "ArrowDown", "code": "ArrowDown", "windowsVirtualKeyCode": 40})
check(len(set(seen)) >= 4 and seen[-1] - seen[0] >= 3, "Down should fall faster, row by row, not snap or crawl: %r" % seen)
key("Enter")
check(until(lambda: probe()["score"] > 0, 2), "dropping scored nothing")
settle(500)
shot("quartz-play")
before = probe()["score"]
cols = probe()["cols"]


def quartz(*rows):
    js("window.AWDGames.set(%s)" % json.dumps([r.ljust(cols, ".") for r in rows]))


quartz("#" * cols)
settle(150)
shot("quartz-break")
check(until(lambda: probe()["filled"] == 0 and probe()["score"] >= before + 100, 3), "a full bottom line didn't break: %r" % probe())
quartz("##", "#" * cols)
check(until(lambda: probe()["filled"] == 2, 3), "what stood on a broken line went with it: %r" % probe())
quartz("###", "." * 3 + "#" * (cols - 3), "#" * cols)
check(until(lambda: probe()["filled"] == cols, 3), "the rows above didn't come down whole: %r" % probe())
settle(600)
check(probe()["filled"] == cols, "more broke than the finished line: %r" % probe())
quartz("#" * cols)
win.resize(1300, 860)
check(until(lambda: probe()["size"][0] < 1310 and probe().get("piece"), 4), "resizing while a line broke left no next piece: %r" % probe())
win.resize(1440, 900)
check(until(lambda: probe()["cols"] == cols and probe().get("piece"), 4), "it didn't come back to its size")
quartz("###", "###", "###")
settle(900)
check(probe()["filled"] == 9, "a square broke though no line was full")
quartz("#" * (cols - 1))
settle(900)
check(probe()["filled"] == cols - 1, "a line with a gap broke")
key(" ")
check(until(lambda: probe()["paused"] and not probe()["running"], 2), "Space didn't pause it, or it still runs")
shot("paused")
key(" ")
check(until(lambda: not probe()["paused"], 2), "Space didn't carry on")
active(False)
check(until(lambda: probe()["paused"], 2), "leaving the window didn't pause it")
active()
key("Escape")
check(until(lambda: not probe()["playing"], 2), "Esc didn't end it")
check(until(lambda: js("getComputedStyle(document.querySelector('#stage')).visibility") == "visible", 2) and until(lambda: not bt.home.playing, 2),
      "the page didn't come back")
print("Quartz: moves, drops, breaks full lines and only those, pauses, Esc")

# ---- the snake, from its name on the page -----------------------------------------------------------------
js("document.querySelectorAll('#games button')[1].click()")
check(until(lambda: probe().get("name") == "comet" and probe()["playing"]), "its name didn't start the snake")
check(browser_data.get_pref("home_wallpaper") == "comet", "it isn't the background now")
key("ArrowDown")
check(until(lambda: probe()["dir"] == [0, 1], 2), "the arrows don't steer: %r" % probe()["dir"])
key("ArrowUp")
settle(300)
check(probe()["dir"] == [0, 1] and not probe()["over"], "it turned back on itself")
settle(900)
shot("comet-play")
# a long one, round corners and over the page's edge
cells, at = [], [26, 8]
for steps, dx, dy in ((8, -1, 0), (5, 0, 1), (9, 1, 0), (4, 0, 1), (17, -1, 0), (7, 0, -1), (6, -1, 0), (5, 0, 1), (14, -1, 0)):
    for _ in range(steps):
        cells.append(list(at))
        at = [at[0] + dx, at[1] + dy]
wide = probe()["cols"]
js("window.AWDGames.set(%s, [1, 0])" % json.dumps([[i % wide, j] for i, j in cells]))
settle(330)
check(not probe()["over"] and probe()["length"] >= len(cells), "a long snake over the edge broke: %r" % probe())
shot("snake-long")
js("window.AWDGames.set([[5,5],[6,5],[6,6],[5,6],[4,6],[4,5],[4,4]], [0, 1])")
check(until(lambda: probe()["over"], 2), "running into its tail didn't end the run")
settle(200)
shot("comet-over")
settle(700)
key("Enter")
check(until(lambda: not probe()["over"] and probe()["score"] == 0, 2), "Enter didn't start again")
key("Escape")
settle(2500)
shot("comet-home")
print("Frost Snake: steers, can't turn back, ends on its tail, plays again")

# ---- Raincatcher -------------------------------------------------------------------------------------------
js("document.querySelectorAll('#games button')[2].click()")
check(until(lambda: probe().get("name") == "raincatcher" and probe()["playing"]), "Raincatcher didn't start")
t0 = probe()["tray"]
key("ArrowRight", up=False)
settle(350)
cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": "ArrowRight", "code": "ArrowRight", "windowsVirtualKeyCode": 39})
settle(250)
t1 = probe()["tray"]
check(t1 > t0 + 60, "holding an arrow doesn't move the tray: %r -> %r" % (t0, t1))
settle(200)
check(abs(probe()["tray"] - t1) < 12, "it went on after the key was let go")
settle(2600)
shot("raincatcher-play")
s0, lives = probe()["score"], probe()["lives"]
js("(() => { const p = AWDGames.probe(); AWDGames.set([{x: p.tray + 60, y: p.size[1] - 260, kind: 'down'}]); })()")
check(until(lambda: probe()["score"] > s0, 3), "a file on the tray wasn't caught")
js("(() => { const p = AWDGames.probe(); AWDGames.set([{x: p.tray + 60, y: p.size[1] - 260, kind: 'bad'}]); })()")
check(until(lambda: probe()["lives"] == lives - 1, 3), "a broken one cost nothing")
js("(() => { const p = AWDGames.probe(); AWDGames.set([1, 2, 3].map(k => ({x: p.tray + 20 * k, y: p.size[1] - 260 - 90 * k, kind: 'bad'}))); })()")
check(until(lambda: probe()["over"], 4), "it went on with no lives left")
check(until(lambda: (browser_data.get_pref("home_scores", {}) or {}).get("raincatcher", 0) >= 10, 3), "the best score wasn't kept")
key("Escape")
settle(2500)
shot("raincatcher-home")
print("Raincatcher: moves while held, catches, three lives, keeps the best score")

# ---- another home tab gets the page, not the game --------------------------------------------------------------
key("ArrowLeft")
check(until(lambda: probe()["playing"], 3), "it didn't start")
bt._create_tab(activate=True)
check(until(lambda: not probe()["playing"], 4), "a new tab opened on a game in progress")

# ---- and at rest it costs nothing -------------------------------------------------------------------------------
active(False)
check(until(lambda: not probe()["running"], 3), "it runs while the window isn't in use")
active()
bt.home._on_message({"type": "set", "key": "home_animate", "value": False})
check(until(lambda: not probe()["running"], 3), "it moves with animation switched off")
bt.home._on_message({"type": "set", "key": "home_animate", "value": True})
js("document.querySelector('#customize').click()")
check(until(lambda: js("document.querySelectorAll('#play-walls .wp canvas').length") == 3, 4), "the games aren't in Customize")
settle(500)
shot("customize")
js("document.querySelector('#sheet-close').click()")
bt.home._on_message({"type": "set", "key": "home_games", "value": False})
check(until(lambda: js("document.querySelector('#games').hidden"), 3), "the games' row can't be hidden")
bt.home._on_message({"type": "set", "key": "home_games", "value": True})
bt.home._on_message({"type": "set", "key": "home_wallpaper", "value": "silk"})
check(until(lambda: not probe().get("name") and js("!document.querySelector('#game')"), 4), "the game stayed under Silk")
print("stops when not in use; in Customize; gone when another wallpaper is chosen")

if SHOTS:
    bt.home._on_message({"type": "set", "key": "home_wallpaper", "value": "quartz"})
    for size in ((1100, 720), (820, 640)):
        win.resize(*size)
        settle(2500)
        shot("quartz-home-%dx%d" % size)
win.close()
settle(300)
print("\nHOME GAMES OK")
sys.stdout.flush()
