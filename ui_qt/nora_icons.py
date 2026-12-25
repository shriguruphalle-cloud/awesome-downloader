"""NORA's line icons (assets/nora_icons.svg): a 24-unit grid, 1.6 strokes with round ends, and a faint fill behind
the shape. The same set the NORA app draws from, so the two look like one family."""
import os
import re

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SPRITE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "nora_icons.svg")
_symbols = None
_renderers = {}

# what this app calls an icon -> its name in the sprite
ALIASES = {"back": "prev", "forward": "next", "reload": "again", "download": "save", "sliders": "adjust",
           "external": "attach", "images": "original", "browser": "globe"}


def _load():
    global _symbols
    if _symbols is None:
        with open(_SPRITE, encoding="utf-8") as f:
            text = f.read()
        _symbols = dict(re.findall(r'<symbol id="([^"]+)"[^>]*>(.*?)</symbol>', text, re.S))
    return _symbols


def has(name):
    return ALIASES.get(name, name) in _load()


def _renderer(name, color):
    c = QColor(color)
    key = (name, c.rgba())
    r = _renderers.get(key)
    if r is None:
        body = _load()[name].replace("currentColor", c.name())
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="%s" '
               'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" opacity="%.3f">%s</svg>'
               % (c.name(), c.alphaF(), body))
        r = _renderers[key] = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    return r


def draw(p, name, rect, color):
    """Paints the icon into `rect`; False when the sprite has none of that name."""
    name = ALIASES.get(name, name)
    if name not in _load():
        return False
    side = min(rect.width(), rect.height())
    box = QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2, side, side)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _renderer(name, color).render(p, box)
    p.restore()
    return True


def pixmap(name, color, size=16, scale=2):
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    draw(p, name, QRectF(0, 0, size * scale, size * scale), color)
    p.end()
    pm.setDevicePixelRatio(scale)
    return pm


def icon(name, color, size=16, checked=None):
    """A QIcon; `checked` is its colour while the button holding it is checked."""
    result = QIcon()
    result.addPixmap(pixmap(name, color, size), QIcon.Mode.Normal, QIcon.State.Off)
    if checked is not None:
        result.addPixmap(pixmap(name, checked, size), QIcon.Mode.Normal, QIcon.State.On)
    return result
