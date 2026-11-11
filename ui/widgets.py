"""Custom widgets: chat bubbles, the typing indicator, and sidebar rows."""

import re

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
)
from PyQt6.QtWidgets import (
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ui import icons, markdown
from ui.theme import FONT_MONO, RADIUS, SPACE, TYPE, Palette

# Cheap pre-check: skip the Markdown renderer entirely for plain prose.
_MARKUP = re.compile(r"(```|`[^`]+`|\*\*|^\s*[-*+]\s|^\s*\d+[.)]\s|^#{1,4}\s|\[.+?\]\()", re.M)


class ChatBubble(QWidget):
    """One message. Paints its own rounded background so user bubbles can
    carry a gradient, which a plain stylesheet can't do per-instance."""

    def __init__(self, text: str, role: str, palette: Palette, parent=None):
        super().__init__(parent)
        self.role = role
        self.palette_ = palette
        self._radius = RADIUS["lg"]
        self._cap = 600  # replaced by the row's resizeEvent on first layout
        self._raw = text

        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.label.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        if role == "system":
            # A note about the app, not something anyone said — lighter and centred.
            self._radius = RADIUS["md"]
            self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout = QVBoxLayout(self)
        pad = (14, 9, 14, 10) if role == "system" else (16, 11, 16, 12)
        layout.setContentsMargins(*pad)
        layout.addWidget(self.label)
        self._render()

        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        self.apply_palette(palette)

        if role == "assistant":
            shadow = QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(18)
            shadow.setOffset(0, 3)
            shadow.setColor(QColor(0, 0, 0, palette.shadow_alpha))
            self.setGraphicsEffect(shadow)

    def apply_palette(self, p: Palette) -> None:
        self.palette_ = p
        if self.role == "user":
            fg, size = p.on_user_bubble, TYPE["body"]
        elif self.role == "system":
            fg, size = p.text_muted, TYPE["small"]
        else:
            fg, size = p.text, TYPE["body"]
        self.label.setStyleSheet(
            f"color: {fg}; background: transparent; font-size: {size}px;"
        )
        # Rendered Markdown carries palette colours inline, so it has to be
        # rebuilt when the theme changes.
        if getattr(self, "_raw", None) is not None:
            self._render()
        self.update()

    def set_text(self, text: str) -> None:
        self._raw = text
        self._render()
        self.fit(self._cap)

    def text(self) -> str:
        return self._raw

    # ── rendering ────────────────────────────────────────────────────────

    def _has_markup(self) -> bool:
        return bool(_MARKUP.search(self._raw))

    def _render(self) -> None:
        """Markdown for assistant replies; user text stays literal.

        Rendering a user's own message would mangle anything they typed with
        asterisks or backticks in it.
        """
        if self.role == "user" or not self._has_markup():
            self.label.setTextFormat(Qt.TextFormat.PlainText)
            self.label.setText(self._raw)
            return

        p = self.palette_
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setText(
            markdown.to_html(self._raw, p.text, p.surface_alt, p.border, p.primary)
        )

    def _code_lines(self) -> list[tuple[str, bool]]:
        """Every line with a flag for whether it is code, for width measuring."""
        return markdown.measure_lines(self._raw)

    # ── sizing ───────────────────────────────────────────────────────────
    #
    # A word-wrapped QLabel reports a poor width hint, so a layout hands it
    # far less room than is available and the text wraps early. Rather than
    # fight the hint, pin the label to an explicit width: short messages get
    # a narrow bubble, long ones run to the cap, and the wrapped height then
    # comes out right on its own.

    def fit(self, cap: int) -> None:
        """Size the bubble to its text, never wider than `cap`."""
        self._cap = cap
        m = self.layout().contentsMargins()
        pad_w = m.left() + m.right()

        fm = self.label.fontMetrics()
        if self.role != "user" and self._has_markup():
            # Measure code lines in the monospace face they'll actually render
            # in, otherwise long code wraps and the indentation is ruined.
            # setPixelSize, not QFont(family, size): the second argument is a
            # *point* size, so 12 became ~16px and every code bubble was
            # measured about a third wider than it renders.
            mono_font = QFont(FONT_MONO.split(",")[0].strip('"'))
            mono_font.setPixelSize(TYPE["small"])
            mono = QFontMetrics(mono_font)
            natural = max(
                (
                    (mono if is_code else fm).horizontalAdvance(line)
                    for line, is_code in self._code_lines()
                ),
                default=0,
            )
        else:
            natural = max(
                (fm.horizontalAdvance(line) for line in self._raw.split("\n")),
                default=0,
            )
        # +2px guards against the advance rounding a hair under what wrapping needs
        inner = max(1, min(natural + 2, cap - pad_w))
        self.label.setFixedWidth(inner)
        self.setFixedWidth(inner + pad_w)
        self.updateGeometry()

    def paintEvent(self, event):
        p = self.palette_
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)

        if self.role == "user":
            grad = QLinearGradient(
                QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.bottom())
            )
            grad.setColorAt(0.0, QColor(p.user_bubble_a))
            grad.setColorAt(1.0, QColor(p.user_bubble_b))
            painter.fillPath(path, grad)
        elif self.role == "system":
            painter.fillPath(path, QColor(p.surface_alt))
            painter.setPen(QColor(p.border))
            painter.drawPath(path)
        else:
            painter.fillPath(path, QColor(p.surface))
            painter.setPen(QColor(p.border))
            painter.drawPath(path)
        painter.end()


class MessageRow(QWidget):
    """Aligns a bubble left (assistant) or right (user) with a max width.

    Assistant rows carry a small attribution line naming which brain
    answered. Without it, a quality drop from a fallback model is
    indistinguishable from the app getting worse.
    """

    regenerate = pyqtSignal()

    def __init__(self, bubble: ChatBubble, role: str, parent=None):
        super().__init__(parent)
        self.bubble = bubble
        self.source_label: QLabel | None = None
        self.copy_btn: QPushButton | None = None

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        column.addWidget(bubble)

        if role == "assistant":
            footer = QHBoxLayout()
            footer.setContentsMargins(6, 0, 0, 0)
            footer.setSpacing(SPACE["sm"])

            self.source_label = QLabel("")
            self.source_label.setObjectName("attribution")
            self.source_label.hide()
            footer.addWidget(self.source_label)

            self.copy_btn = QPushButton("Copy")
            self.copy_btn.setObjectName("msgAction")
            self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.copy_btn.setToolTip("Copy this reply")
            self.copy_btn.clicked.connect(self._copy)
            footer.addWidget(self.copy_btn)

            self.regen_btn = QPushButton("Retry")
            self.regen_btn.setObjectName("msgAction")
            self.regen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.regen_btn.setToolTip("Answer again")
            self.regen_btn.clicked.connect(lambda: self.regenerate.emit())
            footer.addWidget(self.regen_btn)

            footer.addStretch(1)
            column.addLayout(footer)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        if role == "user":
            layout.addStretch(1)
            layout.addLayout(column, 0)
        elif role == "system":
            layout.addStretch(1)
            layout.addLayout(column, 0)
            layout.addStretch(1)
        else:
            layout.addLayout(column, 0)
            layout.addStretch(1)

    def set_source(self, name: str, local: bool = True, detail: str = "") -> None:
        """Name the brain that produced this reply, and why it was picked."""
        if self.source_label is None:
            return
        text = f"{'local' if local else 'cloud'} · {name}"
        self.source_label.setText(text)
        if detail:
            self.source_label.setToolTip(detail)
        self.source_label.show()

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.bubble.text())
        if self.copy_btn is None:
            return
        self.copy_btn.setText("Copied")
        # Parent the timer to the button rather than using a bare singleShot.
        # A free-floating timer outlives a deleted row and then calls setText
        # on a destroyed C++ object, which raises RuntimeError — exactly what
        # starting a new chat within 1.4s of pressing Copy would do.
        revert = QTimer(self.copy_btn)
        revert.setSingleShot(True)
        revert.timeout.connect(lambda: self.copy_btn.setText("Copy"))
        revert.start(1400)

    # Comfortable line length. Prose is easiest to read at roughly 45-75
    # characters; past that the eye loses its place returning to the next line.
    MAX_CHARS = 78
    SYSTEM_CHARS = 62

    def fit_to(self, available: int) -> None:
        """Size the bubble against the transcript's available width.

        Driven by the window rather than this row's own resizeEvent: fitting
        changes the row's width, which would re-trigger its own resize and
        settle on a stale, too-narrow cap.
        """
        bubble = self.bubble
        fm = bubble.label.fontMetrics()
        # "0" is a representative average-width glyph in most proportional faces.
        ch = fm.horizontalAdvance("0") or 8
        limit = self.SYSTEM_CHARS if bubble.role == "system" else self.MAX_CHARS
        share = 0.62 if bubble.role == "system" else 0.82
        bubble.fit(max(200, min(ch * limit, int(available * share))))


class TypingIndicator(QWidget):
    """Three pulsing dots shown between send and the first token.

    This is the 'don't leave the UI frozen' requirement — it appears instantly
    so there is never a dead moment, and is replaced the moment text streams in.
    """

    def __init__(self, palette: Palette, parent=None):
        super().__init__(parent)
        self.palette_ = palette
        self._phase = 0
        self.setFixedSize(66, 34)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._reduced_motion = False

    def set_reduced_motion(self, reduced: bool) -> None:
        self._reduced_motion = reduced

    def start(self) -> None:
        if not self._reduced_motion:
            self._timer.start(220)
        self.show()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def apply_palette(self, p: Palette) -> None:
        self.palette_ = p
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 1) % 3
        self.update()

    def paintEvent(self, event):
        p = self.palette_
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, RADIUS["lg"], RADIUS["lg"])
        painter.fillPath(path, QColor(p.surface))
        painter.setPen(QColor(p.border))
        painter.drawPath(path)

        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(3):
            active = self._reduced_motion or i == self._phase
            color = QColor(p.primary if active else p.border_strong)
            r = 4.4 if active else 3.4
            cx = 20 + i * 13
            painter.setBrush(color)
            painter.drawEllipse(QPointF(cx, self.height() / 2), r, r)
        painter.end()


class ChatRow(QWidget):
    """One saved conversation in the sidebar."""

    opened = pyqtSignal(int)
    removed = pyqtSignal(int)

    def __init__(self, chat_id: int, title: str, palette: Palette, active: bool = False):
        super().__init__()
        self.chat_id = chat_id
        self.palette_ = palette
        self.active = active
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.label = QLabel(title or "New chat")
        self.label.setWordWrap(False)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        colour = palette.primary if active else palette.text
        weight = 700 if active else 400
        self.label.setStyleSheet(
            f"color:{colour}; font-size:{TYPE['small']}px; font-weight:{weight};"
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 6, 7)
        layout.setSpacing(SPACE["sm"])
        layout.addWidget(self.label, 1)

        self.del_btn = QPushButton()
        self.del_btn.setObjectName("iconBtn")
        self.del_btn.setIcon(icons.icon("trash", palette.text_faint, 14))
        self.del_btn.setFixedSize(24, 24)
        self.del_btn.setToolTip("Delete conversation")
        self.del_btn.setAccessibleName(f"Delete conversation {chat_id}")
        self.del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.del_btn.clicked.connect(lambda: self.removed.emit(self.chat_id))
        layout.addWidget(self.del_btn, 0)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.opened.emit(self.chat_id)
        super().mousePressEvent(event)

    def paintEvent(self, event):
        p = self.palette_
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, RADIUS["sm"], RADIUS["sm"])
        painter.fillPath(path, QColor(p.surface if self.active else p.surface_alt))
        painter.setPen(QColor(p.primary if self.active else p.border))
        painter.drawPath(path)
        painter.end()

    def resizeEvent(self, event):
        # Elide long titles rather than stretching the sidebar.
        fm = self.label.fontMetrics()
        avail = max(40, self.width() - 52)
        full = self.label.toolTip() or self.label.text()
        self.label.setToolTip(full)
        self.label.setText(fm.elidedText(full, Qt.TextElideMode.ElideRight, avail))
        super().resizeEvent(event)


class ListRow(QWidget):
    """A task or memory line in the sidebar, with an inline action button."""

    actioned = pyqtSignal(int)
    removed = pyqtSignal(int)

    def __init__(
        self,
        item_id: int,
        text: str,
        palette: Palette,
        kind: str = "task",
        parent=None,
    ):
        super().__init__(parent)
        self.item_id = item_id
        self.kind = kind
        self.palette_ = palette

        self.label = QLabel(text)
        self.label.setWordWrap(True)
        self.label.setStyleSheet(f"color: {palette.text}; font-size: {TYPE['small']}px;")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 7, 7)
        layout.setSpacing(SPACE["sm"])

        if kind == "task":
            self.done_btn = QPushButton()
            self.done_btn.setObjectName("iconBtn")
            self.done_btn.setIcon(icons.icon("check", palette.success, 15))
            self.done_btn.setFixedSize(26, 26)
            self.done_btn.setToolTip("Mark done")
            self.done_btn.setAccessibleName(f"Mark task {item_id} done")
            self.done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.done_btn.clicked.connect(lambda: self.actioned.emit(self.item_id))
            layout.addWidget(self.done_btn, 0, Qt.AlignmentFlag.AlignTop)

        layout.addWidget(self.label, 1)

        self.del_btn = QPushButton()
        self.del_btn.setObjectName("iconBtn")
        self.del_btn.setIcon(icons.icon("trash", palette.text_faint, 15))
        self.del_btn.setFixedSize(26, 26)
        self.del_btn.setToolTip("Delete")
        self.del_btn.setAccessibleName(f"Delete {kind} {item_id}")
        self.del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.del_btn.clicked.connect(lambda: self.removed.emit(self.item_id))
        layout.addWidget(self.del_btn, 0, Qt.AlignmentFlag.AlignTop)

    def paintEvent(self, event):
        p = self.palette_
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, RADIUS["sm"], RADIUS["sm"])
        painter.fillPath(path, QColor(p.surface))
        painter.setPen(QColor(p.border))
        painter.drawPath(path)
        painter.end()
