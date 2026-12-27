"""Custom widgets: chat bubbles, code blocks, the typing indicator, sidebar rows."""

import re
from datetime import datetime

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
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

# Panels sit just off opaque so the lit background tints them. Kept high
# enough that no text/background pair moves far enough to matter.
SURFACE_ALPHA = 238


def _mono_metrics() -> QFontMetrics:
    """Metrics for the face code actually renders in.

    setPixelSize, not QFont(family, size): that second argument is a *point*
    size, so 12 became roughly 16px and every code bubble was measured about a
    third wider than it draws.
    """
    font = QFont(FONT_MONO.split(",")[0].strip('"'))
    font.setPixelSize(TYPE["small"])
    return QFontMetrics(font)


def retain_when_hidden(widget) -> None:
    """Keep a widget's space in the layout while it is hidden."""
    policy = widget.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    widget.setSizePolicy(policy)


class ConfirmButton(QPushButton):
    """A delete button that has to be pressed twice.

    Deleting a conversation or a memory cannot be undone, and the button for
    it sits a few pixels from the thing you were trying to click. The first
    press turns it into a red "Delete"; a second press within three seconds
    does it. Anything else - waiting, moving on - puts it back.
    """

    confirmed = pyqtSignal()
    ARMED_MS = 3000

    def __init__(self, size: int = 24, parent=None):
        super().__init__(parent)
        self._size = size
        self._icon = None
        self._armed = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.disarm)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._pressed)
        self.disarm()

    def set_idle_icon(self, icon) -> None:
        self._icon = icon
        if not self._armed:
            self.setIcon(icon)

    @property
    def armed(self) -> bool:
        return self._armed

    def _pressed(self) -> None:
        if self._armed:
            self.disarm()
            self.confirmed.emit()
            return
        self._armed = True
        self.setObjectName("confirm")
        self.setIcon(QIcon())
        self.setText("Delete")
        self.setFixedSize(54, self._size)
        self._restyle()
        self._timer.start(self.ARMED_MS)

    def disarm(self) -> None:
        self._timer.stop()
        self._armed = False
        self.setObjectName("iconBtn")
        self.setText("")
        if self._icon is not None:
            self.setIcon(self._icon)
        self.setFixedSize(self._size, self._size)
        self._restyle()

    def _restyle(self) -> None:
        # The object name drives the look, and Qt only re-reads it on polish.
        self.style().unpolish(self)
        self.style().polish(self)


class CodeBlock(QWidget):
    """A fenced code block: language, a copy button, and selectable text.

    Rendered as a widget rather than baked into the bubble's HTML so the code
    can be copied on its own. Copying a whole reply to get at six lines of
    Python is the single most annoying thing about a chat UI that doesn't do
    this.
    """

    # Emitted with (code, language) when Save is pressed. The window does
    # the writing; this widget knows nothing about the filesystem.
    save_requested = pyqtSignal(str, str)

    def __init__(self, code: str, language: str, palette: Palette, parent=None):
        super().__init__(parent)
        self.setObjectName("codeBlock")
        # Without this a QWidget subclass ignores background and border
        # from the stylesheet entirely, so the block was invisible -
        # just mono text floating in the bubble.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._code = code
        self._language = language

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QHBoxLayout()
        header.setContentsMargins(11, 6, 7, 2)
        header.setSpacing(SPACE["sm"])
        self.lang_label = QLabel((language or "code").lower())
        self.lang_label.setObjectName("codeLang")
        header.addWidget(self.lang_label)
        header.addStretch(1)
        self.save_btn = QPushButton("Save")
        self.save_btn.setObjectName("codeCopy")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setToolTip("Write this block to a file")
        self.save_btn.setAccessibleName("Save code block to a file")
        self.save_btn.clicked.connect(
            lambda: self.save_requested.emit(self._code, self._language)
        )
        header.addWidget(self.save_btn)

        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setObjectName("codeCopy")
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_btn.setToolTip("Copy this block")
        self.copy_btn.setAccessibleName("Copy code block")
        self.copy_btn.clicked.connect(self._copy)
        header.addWidget(self.copy_btn)
        outer.addLayout(header)

        self.body = QLabel()
        self.body.setObjectName("codeBody")
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.body.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self.body.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        body_wrap = QHBoxLayout()
        body_wrap.setContentsMargins(11, 0, 11, 10)
        body_wrap.addWidget(self.body)
        outer.addLayout(body_wrap)

        self.set_code(code, language)

    def set_code(self, code: str, language: str) -> None:
        self._code = code
        self._language = language
        self.lang_label.setText((language or "code").lower())
        self.body.setText(code)

    def code(self) -> str:
        return self._code

    def natural_width(self) -> int:
        fm = _mono_metrics()
        longest = max(
            (fm.horizontalAdvance(line) for line in self._code.split("\n")), default=0
        )
        header = (
            self.lang_label.fontMetrics().horizontalAdvance(self.lang_label.text())
            + 130  # language label, Save and Copy
        )
        return max(longest, header) + 24  # body margins

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self._code)
        self.copy_btn.setText("Copied")
        revert = QTimer(self.copy_btn)
        revert.setSingleShot(True)
        revert.timeout.connect(lambda: self.copy_btn.setText("Copy"))
        revert.start(1400)


class ChatBubble(QWidget):
    """One message. Paints its own rounded background so user bubbles can
    carry a gradient, which a plain stylesheet can't do per-instance.

    The content is a stack of segments - prose labels and CodeBlock widgets -
    rebuilt only when the *shape* of the reply changes. While a reply streams,
    that happens a handful of times (each time a fence opens or closes), not on
    every repaint.
    """

    # Re-emitted from whichever code block was saved.
    save_requested = pyqtSignal(str, str)

    def __init__(
        self,
        text: str,
        role: str,
        palette: Palette,
        parent=None,
        created: datetime | None = None,
    ):
        super().__init__(parent)
        self.role = role
        self.palette_ = palette
        self._radius = RADIUS["lg"]
        self._cap = 600  # replaced by the row's first layout pass
        self._raw = text
        self._signature: list[tuple[str, str]] = []
        self._segment_widgets: list[QWidget] = []
        self._last_inner = 0
        self._grow_only = False
        # When it was said, not when this widget was built. Reopening last
        # week's conversation used to stamp every message with the time
        # you reopened it.
        self.created = created or datetime.now()

        if role == "system":
            # A note about the app, not something anyone said.
            self._radius = RADIUS["md"]

        self._stack = QVBoxLayout(self)
        pad = (14, 9, 14, 10) if role == "system" else (16, 11, 16, 12)
        self._stack.setContentsMargins(*pad)
        self._stack.setSpacing(SPACE["xs"])

        self._render()
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
        self.apply_palette(palette)

        if role == "assistant":
            shadow = QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(18)
            shadow.setOffset(0, 3)
            shadow.setColor(QColor(0, 0, 0, palette.shadow_alpha))
            self.setGraphicsEffect(shadow)

    # ── content ──────────────────────────────────────────────────────────

    def _segments(self) -> list[tuple[str, str, str]]:
        if self.role != "assistant":
            # A user's own text stays literal: rendering it would mangle
            # anything they typed with asterisks or backticks in it.
            return [("text", "", self._raw)]
        return markdown.segments(self._raw) or [("text", "", self._raw)]

    def _new_prose_label(self) -> QLabel:
        label = QLabel()
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        if self.role == "system":
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setOpenExternalLinks(True)
        return label

    def _style_prose(self, label: QLabel) -> None:
        p = self.palette_
        if self.role == "user":
            fg, size = p.on_user_bubble, TYPE["body"]
        elif self.role == "system":
            fg, size = p.text_muted, TYPE["small"]
        else:
            fg, size = p.text, TYPE["body"]
        label.setStyleSheet(
            f"color: {fg}; background: transparent; font-size: {size}px;"
        )

    def _fill_prose(self, label: QLabel, content: str) -> None:
        p = self.palette_
        if self.role == "user" or not _has_markup(content):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(content)
            return
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setText(
            markdown.prose_to_html(content, p.text, p.surface_alt, p.primary)
        )

    def _render(self) -> None:
        segments = self._segments()
        signature = [(kind, lang) for kind, lang, _ in segments]

        if signature == self._signature and len(self._segment_widgets) == len(segments):
            # Same shape - just push the new text into the existing widgets.
            for widget, (kind, lang, content) in zip(self._segment_widgets, segments):
                if kind == "code":
                    widget.set_code(content, lang)
                else:
                    self._fill_prose(widget, content)
            return

        for widget in self._segment_widgets:
            widget.hide()
            widget.deleteLater()
        self._segment_widgets = []

        for kind, lang, content in segments:
            if kind == "code":
                widget = CodeBlock(content, lang, self.palette_, self)
                widget.save_requested.connect(self.save_requested)
            else:
                widget = self._new_prose_label()
                self._style_prose(widget)
                self._fill_prose(widget, content)
            self._stack.addWidget(widget)
            self._segment_widgets.append(widget)

        self._signature = signature

    def apply_palette(self, p: Palette) -> None:
        self.palette_ = p
        # Rendered Markdown carries palette colours inline, so segments have to
        # be rebuilt when the theme changes.
        self._signature = []
        self._render()
        self.update()

    def set_text(self, text: str) -> None:
        self._raw = text
        self._render()
        self.fit(self._cap)

    def text(self) -> str:
        return self._raw

    def code_blocks(self) -> list[str]:
        return [w.code() for w in self._segment_widgets if isinstance(w, CodeBlock)]

    def base_metrics(self) -> QFontMetrics:
        for widget in self._segment_widgets:
            if isinstance(widget, QLabel):
                return widget.fontMetrics()
        return self.fontMetrics()

    # ── sizing ───────────────────────────────────────────────────────────
    #
    # A word-wrapped QLabel reports a poor width hint, so a layout hands it
    # far less room than is available and the text wraps early. Rather than
    # fight the hint, pin the content to an explicit width: short messages get
    # a narrow bubble, long ones run to the cap, and the wrapped height then
    # comes out right on its own.

    def begin_streaming(self) -> None:
        """While tokens arrive, the bubble may grow but never shrink.

        Re-measuring from scratch each frame made the bubble twitch narrower
        and wider as words landed, which read as the whole window being
        unstable.
        """
        self._grow_only = True

    def end_streaming(self) -> None:
        self._grow_only = False

    def _natural_width(self) -> int:
        fm = self.base_metrics()
        widest = 0
        for widget, (kind, _lang, content) in zip(
            self._segment_widgets, self._segments()
        ):
            if isinstance(widget, CodeBlock):
                widest = max(widest, widget.natural_width())
            else:
                widest = max(
                    widest,
                    max(
                        (fm.horizontalAdvance(line) for line in content.split("\n")),
                        default=0,
                    ),
                )
        return widest

    def fit(self, cap: int) -> None:
        """Size the bubble to its content, never wider than `cap`."""
        self._cap = cap
        m = self._stack.contentsMargins()
        pad_w = m.left() + m.right()

        # +2px guards against the advance rounding a hair under what wrapping needs
        inner = max(1, min(self._natural_width() + 2, cap - pad_w))
        if self._grow_only:
            inner = min(max(inner, self._last_inner), max(1, cap - pad_w))
        self._last_inner = inner

        for widget in self._segment_widgets:
            widget.setFixedWidth(inner)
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
            fill = QColor(p.surface)
            fill.setAlpha(SURFACE_ALPHA)
            painter.fillPath(path, fill)
            painter.setPen(QColor(p.border))
            painter.drawPath(path)
        painter.end()


# Cheap pre-check: skip the Markdown renderer entirely for plain prose.
_MARKUP = re.compile(
    r"(```|`[^`]+`|\*\*|^\s*[-*+]\s|^\s*\d+[.)]\s|^#{1,4}\s|\[.+?\]\()", re.M
)


def _has_markup(text: str) -> bool:
    return bool(_MARKUP.search(text))


class MessageRow(QWidget):
    """Aligns a bubble left (assistant) or right (user) with a max width.

    Assistant rows carry a small attribution line naming which brain
    answered. Without it, a quality drop from a fallback model is
    indistinguishable from the app getting worse.

    The footer - attribution, Copy, Retry, timestamp - only appears on hover,
    so a long transcript reads as messages rather than as rows of controls.
    """

    regenerate = pyqtSignal()
    save_all = pyqtSignal()

    def __init__(self, bubble: ChatBubble, role: str, parent=None):
        super().__init__(parent)
        self.bubble = bubble
        self.role = role
        self.source_label: QLabel | None = None
        self.copy_btn: QPushButton | None = None
        self.regen_btn: QPushButton | None = None
        self.folder_btn: QPushButton | None = None
        self._can_save_all = False
        self.time_label: QLabel | None = None
        self._hover_widgets: list[QWidget] = []
        self._can_retry = False

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        column.addWidget(bubble)

        if role in ("assistant", "user"):
            footer = QHBoxLayout()
            footer.setContentsMargins(6, 0, 6, 0)
            footer.setSpacing(SPACE["sm"])

            if role == "user":
                footer.addStretch(1)

            if role == "assistant":
                self.source_label = QLabel("")
                self.source_label.setObjectName("attribution")
                retain_when_hidden(self.source_label)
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
                self.regen_btn.hide()
                footer.addWidget(self.regen_btn)

                self.folder_btn = QPushButton("Save as folder")
                self.folder_btn.setObjectName("msgAction")
                self.folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                self.folder_btn.setToolTip(
                    "Put every code block in this reply into one folder, linked together"
                )
                self.folder_btn.clicked.connect(lambda: self.save_all.emit())
                self.folder_btn.hide()
                footer.addWidget(self.folder_btn)
                # Retry joins the hover set only on the one row it can act
                # on - see set_can_retry.
                self._hover_widgets += [self.copy_btn]

            self.time_label = QLabel(self._stamp(bubble.created))
            self.time_label.setObjectName("timestamp")
            self.time_label.setToolTip(bubble.created.strftime("%A %d %B, %H:%M:%S"))
            footer.addWidget(self.time_label)
            self._hover_widgets.append(self.time_label)

            if role == "assistant":
                footer.addStretch(1)

            # The footer keeps its height while hidden. Without that every
            # row grew sixteen pixels as the pointer crossed it and shrank
            # again as it left, so moving the mouse down a conversation
            # made the whole transcript shuffle.
            for widget in self._hover_widgets:
                retain_when_hidden(widget)
                widget.hide()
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

    # ── hover ────────────────────────────────────────────────────────────

    def enterEvent(self, event: QEvent) -> None:
        for widget in self._hover_widgets:
            widget.show()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        for widget in self._hover_widgets:
            widget.hide()
        super().leaveEvent(event)

    @staticmethod
    def _stamp(when: datetime) -> str:
        """A time for today's messages, a date as well for older ones."""
        if when.date() == datetime.now().date():
            return when.strftime("%H:%M")
        return when.strftime("%d %b, %H:%M")

    def set_can_retry(self, allowed: bool) -> None:
        """Offer Retry on this row, or take it away.

        Every reply used to carry a Retry, but there is only one thing it
        can do: answer the *last* message again. On any earlier row it
        silently regenerated something else, and on a built-in reply ("Added
        task 4") it ran the command a second time.
        """
        if self.regen_btn is None or allowed == self._can_retry:
            return
        self._can_retry = allowed
        if allowed:
            self._hover_widgets.append(self.regen_btn)
            self.regen_btn.setVisible(self.underMouse())
        else:
            if self.regen_btn in self._hover_widgets:
                self._hover_widgets.remove(self.regen_btn)
            self.regen_btn.hide()

    def offer_save_all(self, offered: bool) -> None:
        """Show "Save as folder" on a reply that holds several files."""
        if self.folder_btn is None or offered == self._can_save_all:
            return
        self._can_save_all = offered
        if offered:
            retain_when_hidden(self.folder_btn)
            self._hover_widgets.append(self.folder_btn)
            self.folder_btn.setVisible(self.underMouse())
        else:
            if self.folder_btn in self._hover_widgets:
                self._hover_widgets.remove(self.folder_btn)
            self.folder_btn.hide()

    def set_source(self, name: str, local: bool = True, detail: str = "") -> None:
        """Name the brain that produced this reply, and why it was picked."""
        if self.source_label is None:
            return
        self.source_label.setText(f"{'local' if local else 'cloud'} · {name}")
        if detail:
            self.source_label.setToolTip(detail)
        if self.underMouse():
            self.source_label.show()
        if self.source_label not in self._hover_widgets:
            self._hover_widgets.insert(0, self.source_label)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.bubble.text())
        if self.copy_btn is None:
            return
        self.copy_btn.setText("Copied")
        # Parent the timer to the button rather than using a bare singleShot.
        # A free-floating timer outlives a deleted row and then calls setText
        # on a destroyed C++ object, which raises RuntimeError - exactly what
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
        fm = bubble.base_metrics()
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


class HoverCard(QWidget):
    """Shared hover/active painting for the sidebar rows."""

    def __init__(self, palette: Palette, parent=None):
        super().__init__(parent)
        self.palette_ = palette
        self.active = False
        self._hover = False

    # ── keyboard ─────────────────────────────────────────────────────────
    #
    # The clickable cards - a conversation, a suggestion, a file - only
    # answered the mouse. They could not be reached with Tab or pressed with
    # Enter, so the sidebar was unusable from the keyboard.

    def make_pressable(self) -> None:
        """Let this card take focus and be activated with Enter or Space."""
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def press(self) -> None:
        """What a click, Enter or Space does. Overridden by pressable cards."""

    def keyPressEvent(self, event):
        if self.focusPolicy() != Qt.FocusPolicy.NoFocus and event.key() in (
            Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space,
        ):
            self.press()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if (
            self.focusPolicy() != Qt.FocusPolicy.NoFocus
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.press()
        super().mousePressEvent(event)

    def focusInEvent(self, event):
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.update()
        super().focusOutEvent(event)

    def enterEvent(self, event: QEvent) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def _colours(self):
        p = self.palette_
        if self.active:
            return p.surface, p.primary
        if self._hover:
            return p.surface, p.border_strong
        return p.surface_alt, p.border

    def paintEvent(self, event):
        fill, line = self._colours()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, RADIUS["sm"], RADIUS["sm"])
        tinted = QColor(fill)
        tinted.setAlpha(SURFACE_ALPHA)
        painter.fillPath(path, tinted)
        if self.hasFocus():
            # Keyboard focus must always be visible.
            painter.setPen(QPen(QColor(self.palette_.focus), 2))
        else:
            painter.setPen(QColor(line))
        painter.drawPath(path)
        painter.end()


class ChatRow(HoverCard):
    """One saved conversation in the sidebar."""

    opened = pyqtSignal(int)
    removed = pyqtSignal(int)

    def __init__(self, chat_id: int, title: str, palette: Palette, active: bool = False):
        super().__init__(palette)
        self.chat_id = chat_id
        self.active = active
        self._title = title or "New chat"
        self.make_pressable()
        self.setAccessibleName(f"Open conversation: {self._title}")

        self.label = QLabel(self._title)
        self.label.setWordWrap(False)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setToolTip(self._title)
        # The text is elided to fit, so its natural width must not count:
        # otherwise a long title sets the row's minimum width and the row
        # pushes out past the edge of the panel.
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.label.setMinimumWidth(0)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 6, 7)
        layout.setSpacing(SPACE["sm"])
        layout.addWidget(self.label, 1)

        self.del_btn = ConfirmButton(24)
        self.del_btn.setToolTip("Delete conversation")
        self.del_btn.setAccessibleName(f"Delete conversation: {self._title}")
        self.del_btn.confirmed.connect(lambda: self.removed.emit(self.chat_id))
        layout.addWidget(self.del_btn, 0)

        self.apply_palette(palette)

    def press(self) -> None:
        self.opened.emit(self.chat_id)

    def apply_palette(self, p: Palette) -> None:
        self.palette_ = p
        colour = p.primary if self.active else p.text
        weight = 700 if self.active else 400
        self.label.setStyleSheet(
            f"color:{colour}; font-size:{TYPE['small']}px; font-weight:{weight};"
        )
        self.del_btn.set_idle_icon(icons.icon("trash", p.text_faint, 14))
        self.update()

    def set_active(self, active: bool) -> None:
        if active == self.active:
            return
        self.active = active
        self.apply_palette(self.palette_)

    def set_title(self, title: str) -> None:
        title = title or "New chat"
        if title == self._title:
            return
        self._title = title
        self.label.setToolTip(title)
        self.setAccessibleName(f"Open conversation: {title}")
        self._elide()

    def _elide(self) -> None:
        # Elide long titles rather than stretching the sidebar. Measured from
        # the stored title, never from the label's own (already elided) text.
        fm = self.label.fontMetrics()
        avail = max(40, self.width() - self.del_btn.width() - 28)
        self.label.setText(
            fm.elidedText(self._title, Qt.TextElideMode.ElideRight, avail)
        )

    def resizeEvent(self, event):
        self._elide()
        super().resizeEvent(event)


class ListRow(HoverCard):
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
        super().__init__(palette, parent)
        self.item_id = item_id
        self.kind = kind

        self.label = QLabel(text)
        self.label.setWordWrap(True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 7, 7)
        layout.setSpacing(SPACE["sm"])

        self.done_btn: QPushButton | None = None
        if kind == "task":
            self.done_btn = QPushButton()
            self.done_btn.setObjectName("iconBtn")
            self.done_btn.setFixedSize(26, 26)
            self.done_btn.setToolTip("Mark done")
            self.done_btn.setAccessibleName(f"Mark task {item_id} done")
            self.done_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.done_btn.clicked.connect(lambda: self.actioned.emit(self.item_id))
            layout.addWidget(self.done_btn, 0, Qt.AlignmentFlag.AlignTop)

        layout.addWidget(self.label, 1)

        self.del_btn = ConfirmButton(26)
        self.del_btn.setToolTip("Delete")
        self.del_btn.setAccessibleName(f"Delete {kind} {item_id}")
        self.del_btn.confirmed.connect(lambda: self.removed.emit(self.item_id))
        layout.addWidget(self.del_btn, 0, Qt.AlignmentFlag.AlignTop)

        self.apply_palette(palette)

    def apply_palette(self, p: Palette) -> None:
        self.palette_ = p
        self.label.setStyleSheet(f"color: {p.text}; font-size: {TYPE['small']}px;")
        if self.done_btn is not None:
            self.done_btn.setIcon(icons.icon("check", p.success, 15))
        self.del_btn.set_idle_icon(icons.icon("trash", p.text_faint, 15))
        self.update()

    def _colours(self):
        # Tasks and memories sit on the surface colour, not the sidebar fill.
        p = self.palette_
        if self._hover:
            return p.surface, p.primary_soft
        return p.surface, p.border


class ExampleCard(HoverCard):
    """A clickable suggestion on the empty-conversation screen.

    Built from the same HoverCard as the sidebar rows so the hover treatment
    is identical everywhere, rather than a button that happens to look similar.
    """

    chosen = pyqtSignal(str)

    def __init__(self, label: str, prompt: str, palette: Palette, parent=None):
        super().__init__(palette, parent)
        self.prompt = prompt
        self.make_pressable()
        self.setAccessibleName(f"{label}: {prompt}")

        column = QVBoxLayout(self)
        column.setContentsMargins(15, 12, 15, 13)
        column.setSpacing(3)
        self.label = QLabel(label)
        self.prompt_label = QLabel(prompt)
        self.prompt_label.setWordWrap(True)
        column.addWidget(self.label)
        column.addWidget(self.prompt_label)
        # Cards in a row share a height; keep the text together at the top
        # rather than letting the taller neighbour spread it out.
        column.addStretch(1)

        self.apply_palette(palette)

    def apply_palette(self, p: Palette) -> None:
        self.palette_ = p
        self.label.setStyleSheet(
            f"color:{p.primary}; font-size:{TYPE['tiny']}px; font-weight:700;"
            "letter-spacing:0.7px;"
        )
        self.prompt_label.setStyleSheet(
            f"color:{p.text}; font-size:{TYPE['small']}px;"
        )
        self.update()

    def _colours(self):
        p = self.palette_
        if self._hover:
            return p.surface_alt, p.primary
        return p.surface, p.border_strong

    def press(self) -> None:
        self.chosen.emit(self.prompt)


class FileCard(HoverCard):
    """A file Betto just wrote, shown in the transcript.

    The point of the feature is that a file exists now; saying so in prose
    and leaving you to go find it would waste most of the value. Open goes
    to an editor, never to the shell - see files.open_file.
    """

    open_requested = pyqtSignal(object)
    reveal_requested = pyqtSignal(object)
    preview_requested = pyqtSignal(object)

    def __init__(self, written, palette: Palette, parent=None, editor: str = "your editor"):
        super().__init__(palette, parent)
        self.written = written
        self._project = bool(getattr(written, "is_project", False))

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 10, 10)
        row.setSpacing(SPACE["sm"])

        self.glyph = QLabel()
        self.glyph.setFixedSize(20, 20)
        row.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignTop)

        column = QVBoxLayout()
        column.setSpacing(1)
        self.name_label = QLabel(written.name + ("/" if self._project else ""))
        self.name_label.setObjectName("fileName")
        self.meta_label = QLabel(self._meta())
        self.meta_label.setObjectName("fileMeta")
        self.meta_label.setWordWrap(True)
        column.addWidget(self.name_label)
        column.addWidget(self.meta_label)
        row.addLayout(column, 1)

        # A page can be looked at, which is the first thing anyone wants to
        # do with a website they just asked for.
        self.preview_btn: QPushButton | None = None
        if getattr(written, "entry", None) is not None:
            self.preview_btn = QPushButton("Preview")
            self.preview_btn.setObjectName("fileAction")
            self.preview_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.preview_btn.setToolTip("Open the page in your browser")
            self.preview_btn.clicked.connect(
                lambda: self.preview_requested.emit(self.written)
            )
            row.addWidget(self.preview_btn, 0, Qt.AlignmentFlag.AlignTop)

        self.open_btn = QPushButton("Open")
        self.open_btn.setObjectName("fileAction")
        self.open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_btn.setToolTip(
            f"Open the whole folder in {editor}" if self._project
            else f"Open in {editor}"
        )
        self.open_btn.clicked.connect(lambda: self.open_requested.emit(self.written))
        row.addWidget(self.open_btn, 0, Qt.AlignmentFlag.AlignTop)

        self.folder_btn = QPushButton("Folder")
        self.folder_btn.setObjectName("fileAction")
        self.folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder_btn.setToolTip("Show it in Explorer")
        self.folder_btn.clicked.connect(lambda: self.reveal_requested.emit(self.written))
        row.addWidget(self.folder_btn, 0, Qt.AlignmentFlag.AlignTop)

        self.setToolTip(str(written.path))
        self.apply_palette(palette)

    def _meta(self) -> str:
        size = self.written.size
        shown = f"{size:,} bytes" if size < 10_000 else f"{size / 1024:.0f} KB"
        where = "vault Inbox" if self.written.is_note else "Betto files"
        if self._project:
            return f"{', '.join(self.written.listing)} \u00b7 {shown} \u00b7 {where}"
        return f"{shown} \u00b7 {where}"

    def apply_palette(self, p: Palette) -> None:
        self.palette_ = p
        glyph = "folder" if self._project else "file"
        self.glyph.setPixmap(icons.icon(glyph, p.primary, 20).pixmap(20, 20))
        self.update()

    def refresh(self) -> None:
        self.meta_label.setText(self._meta())

    def fit_to(self, available: int) -> None:
        """Match the message column rather than the whole window.

        Left to itself the card stretched the full width of the
        transcript, which made one small file look like a banner.
        """
        self.setMaximumWidth(max(320, int(available * 0.82)))

    def _colours(self):
        p = self.palette_
        if self._hover:
            return p.surface, p.primary
        return p.surface, p.border_strong


class FileRow(HoverCard):
    """A recent file in the sidebar."""

    open_requested = pyqtSignal(object)

    def __init__(self, written, palette: Palette, parent=None):
        super().__init__(palette, parent)
        self.written = written
        self._project = bool(getattr(written, "is_project", False))
        self.make_pressable()
        self.setAccessibleName(
            f"Open {'project' if self._project else 'file'} {written.name}"
        )
        self._name = written.name + ("/" if self._project else "")

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 7, 6)
        row.setSpacing(SPACE["sm"])
        self.glyph = QLabel()
        self.glyph.setFixedSize(14, 14)
        row.addWidget(self.glyph, 0)
        self.label = QLabel(self._name)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setToolTip(str(written.path))
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.label.setMinimumWidth(0)
        row.addWidget(self.label, 1)

        self.apply_palette(palette)

    def apply_palette(self, p: Palette) -> None:
        self.palette_ = p
        glyph = "folder" if self._project else "file"
        self.glyph.setPixmap(icons.icon(glyph, p.text_faint, 14).pixmap(14, 14))
        self.label.setStyleSheet(f"color:{p.text}; font-size:{TYPE['small']}px;")
        self.update()

    def _colours(self):
        p = self.palette_
        if self._hover:
            return p.surface, p.primary_soft
        return p.surface, p.border

    def press(self) -> None:
        self.open_requested.emit(self.written)

    def resizeEvent(self, event):
        fm = self.label.fontMetrics()
        self.label.setText(
            fm.elidedText(self._name, Qt.TextElideMode.ElideMiddle,
                          max(40, self.width() - 46))
        )
        super().resizeEvent(event)
