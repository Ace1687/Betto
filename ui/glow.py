"""The lit background: soft pools of theme colour behind the conversation.

Two constraints shaped this.

**It has to be cheap.** The machine running this is doing CPU inference at the
same time, and a window-sized radial gradient is not something to rasterise on
every repaint. So the glow is rendered once into a pixmap and redrawn from
there; it is only regenerated when the size, the palette or the intensity
actually changes. Scrolling a conversation costs one `drawPixmap`.

**It has to stay out of the way of the text.** Every pool is placed off to the
side or behind an opaque panel, at single-digit alpha, so nothing ever lands
under a line of prose and drops its contrast.
"""

from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRect, Qt
from PyQt6.QtGui import QColor, QPainter, QPixmap, QRadialGradient

from ui.theme import BRAND_A, BRAND_B, Palette

# Where the light comes from, as fractions of the window, with a radius and a
# relative strength. Deliberately asymmetric - two sources at matching heights
# read as a lighting rig rather than as light.
SOURCES = [
    (0.26, 0.04, 0.78, 1.00),   # top left, behind the header
    (0.92, 0.30, 0.70, 0.75),   # right, high
    (0.58, 1.04, 0.85, 0.60),   # below the composer, washing up
]

# Peak alpha at the centre of the brightest pool, per theme. Dark can take far
# more: the same alpha that reads as neon on #171016 looks like a smudge on
# white, and on light backgrounds it eats text contrast long before it looks
# like light.
ALPHA = {"dark": 46, "light": 20}


@dataclass(frozen=True)
class GlowKey:
    width: int
    height: int
    palette: str
    intensity: int  # rounded percent, so small changes don't re-render


class Glow:
    """Caches the rendered background for one window."""

    def __init__(self):
        self._key: GlowKey | None = None
        self._pixmap: QPixmap | None = None

    def pixmap(self, size, palette: Palette, intensity: float, ratio: float = 1.0):
        key = GlowKey(size.width(), size.height(), palette.name, int(intensity * 20))
        if key == self._key and self._pixmap is not None:
            return self._pixmap
        self._pixmap = self._render(size, palette, intensity, ratio)
        self._key = key
        return self._pixmap

    def _render(self, size, palette: Palette, intensity: float, ratio: float):
        pixmap = QPixmap(size * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(QColor(palette.bg))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)

        width, height = size.width(), size.height()
        reach = max(width, height)
        peak = ALPHA.get(palette.name, 24) * intensity

        # The logo's own two colours, pink and coral, so the room is lit
        # by the brand rather than by a UI colour that changes per theme.
        hues = (QColor(BRAND_A), QColor(BRAND_B))

        for index, (fx, fy, radius, weight) in enumerate(SOURCES):
            colour = QColor(hues[index % len(hues)])
            centre = QPointF(width * fx, height * fy)
            gradient = QRadialGradient(centre, reach * radius)
            inner = QColor(colour)
            inner.setAlpha(max(0, min(255, int(peak * weight))))
            mid = QColor(colour)
            mid.setAlpha(max(0, min(255, int(peak * weight * 0.35))))
            edge = QColor(colour)
            edge.setAlpha(0)
            gradient.setColorAt(0.0, inner)
            gradient.setColorAt(0.45, mid)
            gradient.setColorAt(1.0, edge)
            painter.setBrush(gradient)
            painter.drawRect(QRect(0, 0, width, height))

        painter.end()
        return pixmap

    def invalidate(self) -> None:
        self._key = None
        self._pixmap = None
