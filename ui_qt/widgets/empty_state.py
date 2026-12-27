"""A calm empty state: a glyph in a glass disc, a title, one line of help.

An empty list used to be a single muted sentence floating at the top of an
otherwise blank tab, which reads as "something failed to load". A centred
composition with a title reads as "nothing here yet, and here is what to do".
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from .. import cinema, nora_icons, theme
from .card import centered_column


class _Glyph(QWidget):
    SIZE = 64

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self._kind = kind
        self.setFixedSize(self.SIZE, self.SIZE)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        dark = cinema.is_dark(self)
        s = float(self.SIZE)
        c = QPointF(s / 2, s / 2)

        halo = QRadialGradient(c, s / 2)
        tone = theme.qcolor(theme.tokens(dark)["brand"])
        tone.setAlpha(46 if dark else 28)
        clear = QColor(tone)
        clear.setAlpha(0)
        halo.setColorAt(0.55, tone)
        halo.setColorAt(1.0, clear)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(c, s / 2, s / 2)

        disc = QRectF(s * 0.16, s * 0.16, s * 0.68, s * 0.68)
        fill = QColor(255, 255, 255, 16) if dark else QColor(255, 255, 255, 200)
        p.setBrush(fill)
        edge = QLinearGradient(disc.topLeft(), disc.bottomLeft())
        edge.setColorAt(0.0, QColor(255, 255, 255, 60 if dark else 255))
        edge.setColorAt(1.0, QColor(255, 255, 255, 12) if dark else QColor(15, 23, 42, 30))
        p.setPen(QPen(edge, 1.0))
        p.drawEllipse(disc)

        ink = QColor(238, 241, 246, 210) if dark else QColor(11, 18, 32, 190)
        pen = QPen(ink, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        r = s * 0.20
        nora_icons.draw(p, {"torrent": "magnet"}.get(self._kind, self._kind), QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), ink)
        p.end()


class EmptyState(QWidget):
    """Glyph + title + help line, centred in whatever space it is given."""

    def __init__(self, kind, title, detail="", parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 32, 24, 32)
        lay.setSpacing(0)
        lay.addStretch(3)
        self.glyph = _Glyph(kind)
        lay.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(14)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("heading")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title_label)
        lay.addSpacing(6)
        # Centred inside a capped column rather than with a layout alignment
        # flag: a word-wrapped QLabel given an alignment flag is sized to its
        # one-line hint and only ever shows its first line.
        self.detail_label = QLabel(detail)
        self.detail_label.setObjectName("muted")
        self.detail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_label.setWordWrap(True)
        holder = QWidget()
        column = centered_column(holder, 440)
        inner = QVBoxLayout(column)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(self.detail_label)
        lay.addWidget(holder)
        lay.addStretch(4)

    def setText(self, text):  # noqa: N802 -- stands in for a QLabel in old call sites
        self.detail_label.setText(text)

    def text(self):
        return self.detail_label.text()
