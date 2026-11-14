"""The Betto mark, drawn rather than loaded.

The logo is two hexagons - a heavy one standing on a point and a fine one
lying flat - around a serif B, in a gradient that runs from pink at the top to
coral at the bottom. It is redrawn here from its geometry instead of being
shipped as a bitmap, for three reasons:

* An app icon is needed at 16px and at 256px. A scaled-down screenshot turns
  the fine hexagon into grey fuzz; a drawing can thicken its lines and drop
  the detail that will not survive.
* It has to sit on the dark theme as well as the light one, so it needs a
  transparent ground, which a screenshot of a white page does not have.
* It stays sharp on a high-DPI display.

The measurements below were taken off the supplied artwork, in units of the
flat hexagon's radius.
"""

import math

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTransform,
)
from PyQt6.QtWidgets import QSizePolicy, QWidget

from ui.theme import BRAND_A, BRAND_B, BRAND_GROUND

# ── the artwork, in radii ────────────────────────────────────────────────

HEAVY_RADIUS = 0.98       # the hexagon standing on a point
HEAVY_TILT = -1.6         # degrees; it leans very slightly to the left
HEAVY_STROKE = 0.026
FINE_RADIUS = 1.0         # the hexagon lying flat
FINE_STROKE = 0.010
LETTER_HEIGHT = 0.62      # cap height of the B
LETTER_RISE = -0.015      # it sits a hair above centre

# Below this many pixels of radius the fine hexagon is thinner than a pixel
# however it is drawn, so it is left out rather than rendered as a smudge.
FINE_MIN_RADIUS = 11.0

# Serif faces to try for the B, most like the artwork first. Times New Roman
# ships with Windows, so the icon comes out the same on any machine.
LETTER_FACES = ["Times New Roman", "Georgia", "Playfair Display"]
WORD_FACES = ["Montserrat", "Segoe UI Variable Display", "Segoe UI", "Inter"]

# Every size Windows asks an icon for, taskbar to Alt+Tab to Explorer tiles.
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def _hexagon(centre: QPointF, radius: float, start_degrees: float) -> QPainterPath:
    path = QPainterPath()
    for corner in range(6):
        angle = math.radians(start_degrees + corner * 60)
        point = QPointF(
            centre.x() + radius * math.cos(angle),
            centre.y() + radius * math.sin(angle),
        )
        if corner == 0:
            path.moveTo(point)
        else:
            path.lineTo(point)
    path.closeSubpath()
    return path


def _letter(centre: QPointF, cap_height: float, bold: bool) -> QPainterPath:
    """The B as an outline, scaled so its height is exactly `cap_height`."""
    font = QFont()
    font.setFamilies(LETTER_FACES)
    font.setStyleHint(QFont.StyleHint.Serif)
    font.setPixelSize(200)
    font.setBold(bold)
    path = QPainterPath()
    path.addText(0, 0, font, "B")
    box = path.boundingRect()
    if box.height() <= 0:
        return QPainterPath()
    scale = cap_height / box.height()
    path.translate(-box.center().x(), -box.center().y())
    scaled = QTransform().scale(scale, scale).map(path)
    scaled.translate(centre.x(), centre.y())
    return scaled


def _brush(rect: QRectF) -> QBrush:
    """The logo's own gradient: pink at the top, coral at the bottom."""
    gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    gradient.setColorAt(0.0, QColor(BRAND_A))
    gradient.setColorAt(1.0, QColor(BRAND_B))
    return QBrush(gradient)


def paint_emblem(painter: QPainter, rect: QRectF) -> None:
    """Draw the mark to fill `rect`, adapting its detail to the size."""
    side = min(rect.width(), rect.height())
    if side <= 0:
        return
    centre = rect.center()
    # The flat hexagon is the widest thing in the mark; fit that to the box,
    # less half a stroke so the line is not clipped at the edge.
    heavy_stroke = max(HEAVY_STROKE * side / 2, 1.25)
    radius = side / 2 - heavy_stroke / 2
    small = radius < FINE_MIN_RADIUS

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    brush = _brush(QRectF(centre.x() - radius, centre.y() - radius,
                          radius * 2, radius * 2))

    pen = QPen(brush, heavy_stroke)
    pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if not small:
        fine = QPen(brush, max(FINE_STROKE * radius, 0.9))
        fine.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(fine)
        painter.drawPath(_hexagon(centre, radius * FINE_RADIUS, 0))

    painter.setPen(pen)
    # -90 puts the first corner at the top: a hexagon standing on a point.
    # At small sizes it takes the full radius, since it is all there is.
    heavy = radius * (1.0 if small else HEAVY_RADIUS)
    painter.drawPath(_hexagon(centre, heavy, -90 + (0 if small else HEAVY_TILT)))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(brush)
    letter_centre = QPointF(centre.x(), centre.y() + radius * LETTER_RISE)
    # A regular-weight serif loses its thin strokes below about 40px across,
    # and a slightly larger, bolder letter reads better in a taskbar.
    cap = radius * (0.82 if small else LETTER_HEIGHT)
    painter.drawPath(_letter(letter_centre, cap, bold=radius < 30))
    painter.restore()


def emblem_pixmap(size: int, ratio: float = 1.0) -> QPixmap:
    """The mark alone on a transparent ground, for use inside the app."""
    pixmap = QPixmap(QSize(int(size * ratio), int(size * ratio)))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    paint_emblem(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def icon_pixmap(size: int) -> QPixmap:
    """The app icon at one size: the mark on a white rounded tile.

    The tile is what makes it read on any taskbar. The mark alone is fine
    lines in a mid-tone pink, and on Windows' dark taskbar or a busy
    wallpaper those lines have nothing to stand against.
    """
    pixmap = QPixmap(QSize(size, size))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(BRAND_GROUND))
    tile = QRectF(0, 0, size, size)
    corner = size * 0.22
    painter.drawRoundedRect(tile, corner, corner)
    inset = size * (0.10 if size >= 48 else 0.06)
    paint_emblem(painter, tile.adjusted(inset, inset, -inset, -inset))
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    """The window, taskbar and Alt+Tab icon, at every size Windows uses."""
    icon = QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(icon_pixmap(size))
    return icon


def _word_font(pixel_size: int) -> QFont:
    font = QFont()
    font.setFamilies(WORD_FACES)
    font.setPixelSize(pixel_size)
    font.setWeight(QFont.Weight.Medium)
    # The artwork sets its capitals light and tracks them out wide - a
    # little under half an em between letters.
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, pixel_size * 0.42)
    return font


class Wordmark(QWidget):
    """The mark with BETTO beside it, for the header.

    Painted rather than built from a label, because the name carries the same
    gradient as the mark and a stylesheet cannot put a gradient on text.
    """

    def __init__(self, emblem: int = 38, text: int = 17, parent=None):
        super().__init__(parent)
        self._emblem = emblem
        self._font = _word_font(text)
        self._gap = 11
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Betto")

    def _text_width(self) -> float:
        return QFontMetricsF(self._font).horizontalAdvance("BETTO")

    def sizeHint(self) -> QSize:
        return QSize(int(self._emblem + self._gap + self._text_width()) + 2,
                     self._emblem)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_emblem(painter, QRectF(0, 0, self._emblem, self._emblem))

        metrics = QFontMetricsF(self._font)
        left = self._emblem + self._gap
        baseline = (self.height() + metrics.capHeight()) / 2
        path = QPainterPath()
        path.addText(left, baseline, self._font, "BETTO")
        box = path.boundingRect()
        across = QLinearGradient(box.topLeft(), box.topRight())
        across.setColorAt(0.0, QColor(BRAND_A))
        across.setColorAt(1.0, QColor(BRAND_B))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(across))
        painter.drawPath(path)
        painter.end()


class Emblem(QWidget):
    """The mark on its own at a fixed size - the first-run screen uses it."""

    def __init__(self, size: int = 72, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        painter = QPainter(self)
        paint_emblem(painter, QRectF(self.rect()))
        painter.end()


def lockup_pixmap(width: int = 1024) -> QPixmap:
    """The full logo - mark above the name - as supplied, for docs."""
    height = int(width * 0.72)
    pixmap = QPixmap(QSize(width, height))
    pixmap.fill(QColor(BRAND_GROUND))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    emblem = width * 0.33
    top = height * 0.20
    paint_emblem(painter, QRectF((width - emblem) / 2, top, emblem, emblem))

    font = _word_font(int(emblem * 0.20))
    metrics = QFontMetricsF(font)
    # Trailing letter-spacing would push the word off centre by half a gap.
    advance = metrics.horizontalAdvance("BETTO") - font.letterSpacing()
    path = QPainterPath()
    path.addText((width - advance) / 2, top + emblem * 1.30, font, "BETTO")
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(BRAND_B))
    painter.drawPath(path)
    painter.end()
    return pixmap
