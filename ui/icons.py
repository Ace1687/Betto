"""Inline SVG icons, recoloured to the active palette.

Real vector icons rather than emoji: they scale, they take the theme colour,
and they don't render differently on every machine.
"""

from PyQt6.QtCore import QByteArray, QSize, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

_PATHS = {
    "send": '<path d="M3.4 20.6 21 12 3.4 3.4 3.4 10.2 15.6 12 3.4 13.8Z"/>',
    "moon": '<path d="M20.7 14.4A8.6 8.6 0 0 1 9.6 3.3a8.7 8.7 0 1 0 11.1 11.1Z"/>',
    "sun": (
        '<circle cx="12" cy="12" r="4.2"/>'
        '<path d="M12 1.6v2.8M12 19.6v2.8M4.2 4.2l2 2M17.8 17.8l2 2'
        'M1.6 12h2.8M19.6 12h2.8M4.2 19.8l2-2M17.8 6.2l2-2" '
        'stroke="currentColor" stroke-width="1.9" stroke-linecap="round" fill="none"/>'
    ),
    "check": (
        '<path d="M4.5 12.5 9.5 17.5 19.5 6.5" stroke="currentColor" stroke-width="2.4" '
        'stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
    ),
    "trash": (
        '<path d="M4 6.5h16M9.5 6.5V4.8A1.3 1.3 0 0 1 10.8 3.5h2.4a1.3 1.3 0 0 1 1.3 1.3v1.7'
        'M6.5 6.5 7.4 20a1.4 1.4 0 0 0 1.4 1.3h6.4a1.4 1.4 0 0 0 1.4-1.3l.9-13.5" '
        'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" fill="none"/>'
    ),
    "sidebar": (
        '<rect x="3" y="4.5" width="18" height="15" rx="2.4" stroke="currentColor" '
        'stroke-width="1.7" fill="none"/><path d="M9.6 4.5v15" stroke="currentColor" '
        'stroke-width="1.7"/>'
    ),
    "task": (
        '<rect x="3.5" y="3.5" width="17" height="17" rx="3.4" stroke="currentColor" '
        'stroke-width="1.7" fill="none"/>'
        '<path d="M8 12.2l2.8 2.8L16.4 9.4" stroke="currentColor" stroke-width="1.9" '
        'stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
    ),
    "memory": (
        '<path d="M12 3.2c-2 0-3.3 1.2-3.6 2.7-1.7.3-2.9 1.6-2.9 3.3 0 .7.2 1.3.6 1.9'
        '-.8.7-1.2 1.6-1.2 2.6 0 2 1.7 3.6 3.9 3.6.3 1.4 1.6 2.5 3.2 2.5s2.9-1.1 3.2-2.5'
        'c2.2 0 3.9-1.6 3.9-3.6 0-1-.4-1.9-1.2-2.6.4-.6.6-1.2.6-1.9 0-1.7-1.2-3-2.9-3.3'
        'C15.3 4.4 14 3.2 12 3.2Z" stroke="currentColor" stroke-width="1.6" fill="none"/>'
    ),
    "file": (
        '<path d="M13.5 2.8H7.2A1.7 1.7 0 0 0 5.5 4.5v15a1.7 1.7 0 0 0 1.7 1.7h9.6'
        'a1.7 1.7 0 0 0 1.7-1.7V7.4ZM13.5 2.8v4.6h4.9" '
        'stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
        'stroke-linejoin="round" fill="none"/>'
    ),
    "folder": (
        '<path d="M3.2 6.6a1.6 1.6 0 0 1 1.6-1.6h3.9l1.8 2.2h7.3a1.6 1.6 0 0 1 1.6 1.6'
        'v8.6a1.6 1.6 0 0 1-1.6 1.6H4.8a1.6 1.6 0 0 1-1.6-1.6Z" '
        'stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" fill="none"/>'
    ),
    "save": (
        '<path d="M19 20.5H5A1.5 1.5 0 0 1 3.5 19V5A1.5 1.5 0 0 1 5 3.5h11L20.5 8v11'
        'A1.5 1.5 0 0 1 19 20.5ZM7.5 3.5v5h8v-5M7.5 20.5v-6h9v6" '
        'stroke="currentColor" stroke-width="1.6" stroke-linecap="round" '
        'stroke-linejoin="round" fill="none"/>'
    ),
    "stop": '<rect x="6.5" y="6.5" width="11" height="11" rx="2.2"/>',
    "chat": (
        '<path d="M4.5 5.2h15a1.6 1.6 0 0 1 1.6 1.6v9a1.6 1.6 0 0 1-1.6 1.6h-8.2'
        'L7 20.6v-3.2H4.5a1.6 1.6 0 0 1-1.6-1.6v-9a1.6 1.6 0 0 1 1.6-1.6Z" '
        'stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" fill="none"/>'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="8.6" stroke="currentColor" stroke-width="1.6" fill="none"/>'
        '<path d="M3.4 12h17.2M12 3.4c2.6 2.4 3.9 5.3 3.9 8.6s-1.3 6.2-3.9 8.6'
        'c-2.6-2.4-3.9-5.3-3.9-8.6s1.3-6.2 3.9-8.6Z" '
        'stroke="currentColor" stroke-width="1.6" fill="none"/>'
    ),
    "plus": (
        '<path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round" fill="none"/>'
    ),
    "clear": (
        '<path d="M20 5.5 4 5.5M13.5 2.8v2.7M9 12v6M15 12v6M5.6 5.5 6.8 20.4'
        'a1.4 1.4 0 0 0 1.4 1.3h7.6a1.4 1.4 0 0 0 1.4-1.3L18.4 5.5" '
        'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" fill="none"/>'
    ),
}


def icon(name: str, color: str, size: int = 20) -> QIcon:
    """Return `name` rendered at `size` in `color`."""
    body = _PATHS.get(name, "")
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'width="{size}" height="{size}" fill="{color}" color="{color}">{body}</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    pixmap = QPixmap(QSize(size, size))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return QIcon(pixmap)
