"""Betto's desktop interface.

Design notes:
  · The model runs on a worker thread. The UI never blocks, so there is no
    frozen-window state while Betto thinks.
  · Replies stream token by token into the bubble rather than appearing after
    a long spinner.
  · A status pill exposes the conversation state (idle / thinking / speaking),
    which is the state machine the roadmap calls for, made visible.
  · Colour, spacing and type come from ui.theme — no raw hex in here.
"""

import logging
import sys
import threading
import time
from datetime import datetime

from PyQt6.QtCore import (
    QObject,
    QRect,
    QSize,
    Qt,
    QThread,
    QTimer,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QShortcut,
    QTextOption,
)
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import applog
import files
import settings
from brains import llm
from brains.engine import Engine
from config import VERSION, config
from memory.chats import ChatStore
from ui import brand, glow, icons, motion
from ui.theme import DURATION, PALETTES, SIDEBAR_WIDTH, SPACE, stylesheet
from ui.widgets import (
    ChatBubble,
    ChatRow,
    ExampleCard,
    FileCard,
    FileRow,
    ListRow,
    MessageRow,
    TypingIndicator,
)

log = logging.getLogger("betto.ui")

AUTO_LABEL = "Auto"

# How often to look for Ollama again while it is unreachable.
OFFLINE_RETRY_MS = 6000

# Shown on an empty conversation instead of a wall of instructions. Each one
# is a real thing Betto does, in the phrasing it actually handles, so the
# first message someone sends is one that works.
#
# Two of the three used to be the same request - a Python script that renames
# files - under different labels. There is one per capability now.
EXAMPLES = [
    (
        "Explain something",
        "explain how a servo motor works",
    ),
    (
        "Write code to a file",
        "write a python script that renames every photo in a folder",
    ),
    (
        "Make a note",
        "write me a note about how to revise for a biology exam",
    ),
    (
        "Keep track",
        "add task finish the maths revision",
    ),
]


# Threads are deliberately unparented and held here instead.
#
# A QThread parented to the window is destroyed when the window is, and
# destroying a QThread that is still running aborts the process - which is
# what closing Betto mid-reply did. Holding the reference here means
# nothing destroys a live thread: it finishes, drops out of the set, and
# Qt collects it.
_LIVE_THREADS: set = set()


def keep_alive(thread) -> None:
    _LIVE_THREADS.add(thread)
    thread.finished.connect(lambda: _LIVE_THREADS.discard(thread))


def discard(widget) -> None:
    """Remove a widget for good.

    setParent(None) does not destroy a widget - it promotes it to a
    top-level window. A visible row removed that way came back as a small
    frameless window floating over the desktop.

    So: hide it, and let Qt delete it when the current event finishes
    unwinding. Deliberately *no* setParent(None) in between - that would make
    it a top-level window for the moments before the deferred delete runs, and
    layouts ignore hidden children anyway, so the gap closes immediately.
    """
    if widget is None:
        return
    widget.hide()
    widget.deleteLater()

# The welcome paragraph this replaced asked the reader to retype three
# examples. show_first_run() makes them clickable instead.


class BackendProbe(QObject):
    """Asks Ollama what it has, off the UI thread.

    These are HTTP calls with multi-second timeouts. On the UI thread they
    froze the window for ~5s at startup, before the user had typed anything.
    """

    done = pyqtSignal(bool, list, str)  # available, models, resolved

    def __init__(self, start_server: bool = False):
        super().__init__()
        self._start_server = start_server

    def run(self) -> None:
        available = llm.is_available()
        if not available and self._start_server and llm.start_server():
            # A cold `ollama serve` takes a few seconds to answer.
            available = llm.wait_until_available(10.0)
        models = llm.list_models(refresh=True) if available else []
        resolved = llm.resolve_model() or "" if available else ""
        self.done.emit(available, models, resolved)


class Job(QObject):
    """Runs one function off the UI thread and hands back what it returned.

    For the things a button does that are not a conversation turn but still
    touch the disk - saving a reply's code as a folder runs Node over the
    result, and that is a few hundred milliseconds the window should not
    spend frozen.
    """

    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, work):
        super().__init__()
        self._work = work

    def run(self) -> None:
        try:
            self.done.emit(self._work())
        except Exception as exc:
            self.failed.emit(str(exc))


class ChatWorker(QObject):
    """Runs the whole turn — routing and reply — off the UI thread.

    Classification is itself a model call and can take several seconds. Doing
    it on the UI thread froze the window before a reply even started, which is
    most of what made the app feel sluggish.
    """

    planned = pyqtSignal(object)
    instant = pyqtSignal(str)
    token = pyqtSignal(str)
    wrote = pyqtSignal(list)
    finished = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, engine: Engine, text: str):
        super().__init__()
        self.engine = engine
        self.text = text
        # An Event rather than a bool: it reaches all the way down into
        # the HTTP read, so Stop and window-close take effect at once
        # instead of waiting for the next token (or the 600s timeout).
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:
        try:
            plan = self.engine.plan(self.text)
            self.planned.emit(plan)
            # Usually what was typed. For "do task 3" it is the task itself.
            request = plan.request or self.text

            if not plan.streams:
                self.instant.emit(self.engine.handle_instant(plan.intent, request))
                # An instant reply can make files too: "put them in a folder".
                if self.engine.written:
                    self.wrote.emit(list(self.engine.written))
                self.finished.emit()
                return

            stream = self.engine.stream_reply(
                plan.intent, request, plan.model, self._cancel, plan.project
            )
            try:
                for tok in stream:
                    if self._cancel.is_set():
                        break
                    self.token.emit(tok)
            finally:
                # Close it here rather than leaving it to the garbage
                # collector, so the engine's own `finally` - the one that
                # repairs history after a Stop - runs before this turn ends.
                stream.close()
            if self.engine.written and not self._cancel.is_set():
                self.wrote.emit(list(self.engine.written))
        except Exception as exc:  # surfaced in the transcript, never swallowed
            self.failed.emit(str(exc))
            return
        self.finished.emit()


class SidePanel(QWidget):
    """The side panel, at a width of its own choosing.

    Its lists live in a scroll area now, and a scroll area's preferred width
    is small and unrelated to its contents - so left to the layout the panel
    came out about 165px wide and cut every row off. The width is a design
    decision, so it says so.
    """

    def sizeHint(self) -> QSize:
        return QSize(SIDEBAR_WIDTH, super().sizeHint().height())


class BettoWindow(QWidget):
    # An error nobody caught, from any thread. A signal so it always arrives
    # on the UI thread, whichever one it was raised on.
    uncaught = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.engine = Engine()
        self.chats = ChatStore()
        self.palette_ = PALETTES[config.theme]
        # Read from the OS (Windows: Accessibility > Visual effects >
        # Animation effects), overridable from config. It used to be set
        # to False here and never read from anything.
        self.reduced_motion = motion.reduced_motion()
        self.thread: QThread | None = None
        self.worker: ChatWorker | None = None
        self.active_bubble: ChatBubble | None = None
        self.current_plan = None
        self.last_prompt = ""
        self._buffer = ""
        self._closing = False
        self._chat_rows: dict = {}
        self._empty_hint = None
        self._first_run = None
        self._chat_filter = ""
        self._sidebar_anim = None
        self._probe = None
        self._probe_thread = None
        self._backend_ok: bool | None = None  # None until the first probe
        self._offline_told = False
        self._retry_row = None
        self._last_error_at = 0.0
        self._examples: list = []
        self._example_grid = None
        self._example_columns = 0
        self._glow = glow.Glow()
        # Rises while she is working, settles when she stops. One
        # animation, not a loop: a continuous pulse would repaint the whole
        # window at 60fps while the CPU is busy generating.
        self._glow_level = 1.0

        # Streamed tokens are painted on a timer rather than per token.
        self._paint_timer = QTimer(self)
        self._paint_timer.setSingleShot(True)
        self._paint_timer.timeout.connect(self._flush_tokens)

        self.chats.delete_empty(keep=None)
        self.conversation_id = self.chats.create()

        self.setObjectName("root")
        self.setWindowTitle("Betto")
        self.setWindowIcon(brand.app_icon())
        self.resize(1080, 740)
        self.setMinimumSize(560, 480)

        self._offline_timer = QTimer(self)
        self._offline_timer.setInterval(OFFLINE_RETRY_MS)
        self._offline_timer.timeout.connect(self.check_backend)

        # A website takes five to ten minutes on this machine. With nothing
        # on screen counting, a window that is working looks exactly like a
        # window that has hung - and the first one was closed after thirty
        # seconds for that reason.
        self._turn_started = 0.0
        self._working_label = ""
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._show_elapsed)
        self._jobs: set = set()

        self._build()
        self._shortcuts()
        self.apply_theme(config.theme, save=False)
        self._restore_window()

        self.uncaught.connect(self._on_uncaught)
        applog.on_error(self.uncaught.emit)

        self.show_first_run()
        self.refresh_sidebar()
        self.refresh_chats()
        QTimer.singleShot(150, lambda: self.check_backend(first=True))

    # ── construction ─────────────────────────────────────────────────────

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_header())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_chat(), 1)
        body_wrap = QWidget()
        body_wrap.setLayout(body)
        self.body_wrap = body_wrap
        root.addWidget(body_wrap, 1)

        root.addWidget(self._build_composer())

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("header")
        header.setFixedHeight(68)

        lay = QHBoxLayout(header)
        lay.setContentsMargins(SPACE["xl"], SPACE["md"], SPACE["xl"], SPACE["md"])
        lay.setSpacing(SPACE["md"])

        self.sidebar_btn = QPushButton()
        self.sidebar_btn.setObjectName("iconBtn")
        self.sidebar_btn.setFixedSize(34, 34)
        self.sidebar_btn.setToolTip("Toggle panel  (Ctrl+B)")
        self.sidebar_btn.setAccessibleName("Toggle side panel")
        self.sidebar_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sidebar_btn.clicked.connect(self.toggle_sidebar)
        lay.addWidget(self.sidebar_btn)

        # The logo itself: the mark and the name, in the logo's gradient.
        self.wordmark = brand.Wordmark()
        lay.addWidget(self.wordmark)

        lay.addStretch(1)

        # A button, not a label: when Ollama is unreachable this is the
        # thing to press. It used to be a dead end that told you to restart.
        self.status = QPushButton("Ready")
        self.status.setObjectName("statusPill")
        self.status.setProperty("state", "idle")
        self.status.setAccessibleName("Assistant status")
        self.status.setToolTip("Check the connection to Ollama again")
        self.status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.status.clicked.connect(lambda: self.check_backend())
        lay.addWidget(self.status)

        self.model_box = QComboBox()
        self.model_box.setToolTip("Ollama model")
        self.model_box.setAccessibleName("Model")
        self.model_box.setCursor(Qt.CursorShape.PointingHandCursor)
        self.model_box.currentTextChanged.connect(self.on_model_changed)
        lay.addWidget(self.model_box)

        self.theme_btn = QPushButton()
        self.theme_btn.setObjectName("iconBtn")
        self.theme_btn.setFixedSize(34, 34)
        self.theme_btn.setToolTip("Light / dark  (Ctrl+D)")
        self.theme_btn.setAccessibleName("Toggle dark mode")
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.clicked.connect(self.toggle_theme)
        lay.addWidget(self.theme_btn)

        self.save_btn = QPushButton()
        self.save_btn.setObjectName("iconBtn")
        self.save_btn.setFixedSize(34, 34)
        self.save_btn.setToolTip("Save this conversation as a note  (Ctrl+S)")
        self.save_btn.setAccessibleName("Save conversation as a note")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(lambda: self.save_chat())
        lay.addWidget(self.save_btn)

        # This said "Clear conversation" and showed a bin, but nothing is
        # cleared: the conversation stays in the list and a new one starts.
        self.clear_btn = QPushButton()
        self.clear_btn.setObjectName("iconBtn")
        self.clear_btn.setFixedSize(34, 34)
        self.clear_btn.setToolTip("New conversation  (Ctrl+N)")
        self.clear_btn.setAccessibleName("New conversation")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.clicked.connect(lambda: self.new_chat())
        lay.addWidget(self.clear_btn)

        return header

    def _build_sidebar(self) -> QWidget:
        self.sidebar = SidePanel()
        self.sidebar.setObjectName("sidebar")
        # A plain QWidget paints a stylesheet background on its own; a
        # subclass needs to be told to.
        self.sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # A fixed width can't be animated to zero; a maximum width can.
        self.sidebar.setMinimumWidth(0)
        self.sidebar.setMaximumWidth(SIDEBAR_WIDTH)
        self.sidebar.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
        )

        frame = QVBoxLayout(self.sidebar)
        frame.setContentsMargins(0, SPACE["lg"], 0, SPACE["md"])
        frame.setSpacing(SPACE["md"])

        top = QVBoxLayout()
        top.setContentsMargins(SPACE["lg"], 0, SPACE["lg"], 0)
        self.new_chat_btn = QPushButton("  New chat")
        self.new_chat_btn.setObjectName("newChat")
        self.new_chat_btn.setFixedHeight(38)
        self.new_chat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_chat_btn.setToolTip("Start a new conversation  (Ctrl+N)")
        self.new_chat_btn.clicked.connect(lambda: self.new_chat())
        top.addWidget(self.new_chat_btn)
        frame.addLayout(top)

        # Everything below the button scrolls. The lists used to sit straight
        # in the panel, so its height was the sum of every row: a dozen
        # conversations and a few tasks set the *window's* minimum height
        # to nearly 1800 pixels, taller than the screen it was on.
        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setObjectName("sidebarScroll")
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        lists = QWidget()
        outer = QVBoxLayout(lists)
        outer.setContentsMargins(SPACE["lg"], 0, SPACE["lg"], SPACE["sm"])
        outer.setSpacing(SPACE["md"])
        self.sidebar_scroll.setWidget(lists)
        frame.addWidget(self.sidebar_scroll, 1)

        self.chat_heading = self._heading("CHATS", "chat")
        outer.addLayout(self.chat_heading)

        self.search = QLineEdit()
        self.search.setObjectName("searchBox")
        self.search.setPlaceholderText("Search chats")
        self.search.setAccessibleName("Search conversations")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.on_search)
        outer.addWidget(self.search)

        self.chat_list = QVBoxLayout()
        self.chat_list.setSpacing(SPACE["xs"])
        outer.addLayout(self.chat_list)

        outer.addSpacing(SPACE["sm"])

        self.task_heading = self._heading("TASKS", "task")
        outer.addLayout(self.task_heading)
        self.task_list = QVBoxLayout()
        self.task_list.setSpacing(SPACE["xs"])
        outer.addLayout(self.task_list)

        outer.addSpacing(SPACE["sm"])

        self.mem_heading = self._heading("MEMORY", "memory")
        outer.addLayout(self.mem_heading)
        self.mem_list = QVBoxLayout()
        self.mem_list.setSpacing(SPACE["xs"])
        outer.addLayout(self.mem_list)

        outer.addSpacing(SPACE["sm"])

        self.file_heading = self._heading("FILES", "file")
        outer.addLayout(self.file_heading)
        self.file_list = QVBoxLayout()
        self.file_list.setSpacing(SPACE["xs"])
        outer.addLayout(self.file_list)

        outer.addStretch(1)

        self.version_label = QLabel(f"Betto {VERSION}  \u00b7  runs on this machine")
        self.version_label.setObjectName("version")
        self.version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.version_label.setToolTip(
            f"Data: {config.data_dir}\nLog: {applog.log_path()}"
        )
        frame.addWidget(self.version_label)

        return self.sidebar

    def _heading(self, text: str, icon_name: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(SPACE["sm"])
        glyph = QLabel()
        glyph.setFixedSize(16, 16)
        glyph.setPixmap(icons.icon(icon_name, self.palette_.text_muted, 16).pixmap(16, 16))
        label = QLabel(text)
        label.setObjectName("sidebarHeading")
        row.addWidget(glyph)
        row.addWidget(label)
        row.addStretch(1)
        row._glyph = glyph          # kept so the icon can be recoloured on theme change
        row._icon_name = icon_name
        return row

    def _build_chat(self) -> QWidget:
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.transcript = QWidget()
        self.transcript_layout = QVBoxLayout(self.transcript)
        self.transcript_layout.setContentsMargins(
            SPACE["xl"], SPACE["xl"], SPACE["xl"], SPACE["xl"]
        )
        # Each row now keeps room for its hover footer, so the gap between
        # rows comes from that rather than from the layout.
        self.transcript_layout.setSpacing(SPACE["xs"])
        self.transcript_layout.addStretch(1)

        self.typing = TypingIndicator(self.palette_)
        self.typing.hide()
        typing_row = QHBoxLayout()
        typing_row.setContentsMargins(0, 0, 0, 0)
        typing_row.addWidget(self.typing)
        typing_row.addStretch(1)
        self.typing_row = QWidget()
        self.typing_row.setLayout(typing_row)
        self.typing_row.hide()
        self.transcript_layout.addWidget(self.typing_row)

        self.scroll.setWidget(self.transcript)

        # Floats over the transcript, shown only when the view is away from
        # the bottom. The #scrollDown style was already in theme.py.
        self.scroll_btn = QPushButton("Jump to latest", self.scroll)
        self.scroll_btn.setObjectName("scrollDown")
        self.scroll_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scroll_btn.setAccessibleName("Scroll to latest message")
        self.scroll_btn.clicked.connect(self.scroll_to_bottom)
        self.scroll_btn.hide()
        self.scroll.verticalScrollBar().valueChanged.connect(
            self._update_scroll_button
        )
        self.scroll.verticalScrollBar().rangeChanged.connect(
            lambda *_: self._update_scroll_button()
        )
        return self.scroll

    def _build_composer(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("composerBar")

        lay = QHBoxLayout(bar)
        lay.setContentsMargins(SPACE["xl"], SPACE["md"], SPACE["xl"], SPACE["lg"])
        lay.setSpacing(SPACE["md"])

        self.composer = QTextEdit()
        self.composer.setObjectName("composer")
        self.composer.setPlaceholderText("Message Betto…")
        self.composer.setAccessibleName("Message input")
        self.composer.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.composer.setFixedHeight(52)
        self.composer.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.composer.textChanged.connect(self._autosize_composer)
        self.composer.installEventFilter(self)
        lay.addWidget(self.composer, 1)

        self.stop_btn = QPushButton("  Stop")
        self.stop_btn.setObjectName("stop")
        self.stop_btn.setFixedHeight(52)
        self.stop_btn.setMinimumWidth(96)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setToolTip("Stop generating  (Esc)")
        self.stop_btn.setAccessibleName("Stop generating")
        self.stop_btn.clicked.connect(self.stop_generation)
        self.stop_btn.hide()
        lay.addWidget(self.stop_btn)

        self.send_btn = QPushButton("Send")
        self.send_btn.setObjectName("send")
        self.send_btn.setFixedHeight(52)
        self.send_btn.setMinimumWidth(104)
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setAccessibleName("Send message")
        self.send_btn.setToolTip("Send  (Enter)")
        # Through a lambda, deliberately. `clicked` carries a `checked`
        # argument, and connected directly it arrived as on_send(False):
        # the text became False, the empty-message check returned, and the
        # Send button did nothing at all. Only Enter worked.
        self.send_btn.clicked.connect(lambda: self.on_send())
        lay.addWidget(self.send_btn)

        return bar

    def _shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+N"), self, self.new_chat)
        QShortcut(QKeySequence("Ctrl+R"), self, self.regenerate)
        QShortcut(QKeySequence("Ctrl+L"), self, self.clear_chat)
        QShortcut(QKeySequence("Ctrl+S"), self, self.save_chat)
        QShortcut(QKeySequence("Ctrl+D"), self, self.toggle_theme)
        QShortcut(QKeySequence("Ctrl+B"), self, self.toggle_sidebar)
        QShortcut(QKeySequence("Ctrl+K"), self, lambda: self.composer.setFocus())
        QShortcut(QKeySequence("Escape"), self, self.stop_generation)

    # ── theming ──────────────────────────────────────────────────────────

    def apply_theme(self, name: str, save: bool = True) -> None:
        if name not in PALETTES:
            name = "light"
        config.theme = name
        if save:
            settings.save()
        self.palette_ = PALETTES[name]
        p = self.palette_

        self._glow.invalidate()
        self.setStyleSheet(stylesheet(p))

        self.sidebar_btn.setIcon(icons.icon("sidebar", p.text_muted, 19))
        self.new_chat_btn.setIcon(icons.icon("plus", p.on_primary, 15))
        self.theme_btn.setIcon(
            icons.icon("sun" if name == "dark" else "moon", p.text_muted, 19)
        )
        self.clear_btn.setIcon(icons.icon("plus", p.text_muted, 19))
        self.save_btn.setIcon(icons.icon("save", p.text_muted, 19))
        self.send_btn.setIcon(icons.icon("send", p.on_primary, 17))
        self.stop_btn.setIcon(icons.icon("stop", p.danger, 15))

        for row in (self.chat_heading, self.task_heading, self.mem_heading,
                    self.file_heading):
            row._glyph.setPixmap(
                icons.icon(row._icon_name, p.text_muted, 16).pixmap(16, 16)
            )

        self._neon(self.send_btn, p.accent_a, 26)
        self._neon(self.new_chat_btn, p.accent_a, 20)
        self.typing.apply_palette(p)
        for row in self._chat_rows.values():
            row.apply_palette(p)
        for card in self._examples:
            card.apply_palette(p)
        available = self._available_width()
        for i in range(self.transcript_layout.count()):
            item = self.transcript_layout.itemAt(i).widget()
            if isinstance(item, MessageRow):
                item.bubble.apply_palette(p)
                item.fit_to(available)
            elif isinstance(item, FileCard):
                item.apply_palette(p)
                item.fit_to(available)

        self.refresh_sidebar()
        self.refresh_chats(force=True)

    def _neon(self, widget, colour: str, blur: int) -> None:
        """Put a coloured halo under a button so it reads as lit.

        Only on the two brand-coloured buttons. A drop shadow forces the
        widget through an offscreen pixmap on every repaint, which is fine
        for two small buttons and would not be for a transcript.
        """
        if config.glow <= 0:
            widget.setGraphicsEffect(None)
            return
        halo = QGraphicsDropShadowEffect(widget)
        halo.setBlurRadius(blur)
        halo.setOffset(0, 2)
        tint = QColor(colour)
        tint.setAlpha(150 if self.palette_.name == "dark" else 90)
        halo.setColor(tint)
        widget.setGraphicsEffect(halo)

    def toggle_theme(self) -> None:
        name = "dark" if config.theme == "light" else "light"
        self.apply_theme(name)
        # A hard swap of every colour in the window is jarring; a short
        # fade on the body makes it read as a change of light.
        motion.fade_in(self.body_wrap, DURATION['slow'])

    def toggle_sidebar(self) -> None:
        shown = self.sidebar.maximumWidth() > 0
        self.sidebar.setVisible(True)
        target = 0 if shown else SIDEBAR_WIDTH
        config.sidebar_open = not shown
        settings.save()
        self._sidebar_anim = motion.animate(
            self.sidebar,
            b"maximumWidth",
            self.sidebar.maximumWidth(),
            target,
            DURATION["base"],
            motion.EASE_IN_OUT,
            on_done=lambda: self.sidebar.setVisible(target > 0),
        )

    # ── status ───────────────────────────────────────────────────────────

    # How much brighter the room gets while she is thinking. Subtle on
    # purpose - it should read as the machine waking up, not as a disco.
    GLOW_WORKING = 1.5

    def _show_elapsed(self) -> None:
        if self.thread is None or self._closing or not self._working_label:
            return
        seconds = int(time.monotonic() - self._turn_started)
        if seconds < 5:
            return
        label = f"{self._working_label}  \u00b7  {seconds // 60}:{seconds % 60:02d}"
        if self.active_bubble is not None:
            words = len(self._buffer.split())
            if words:
                label += f"  \u00b7  {words:,} words"
        self.status.setText(label)

    def set_status(self, text: str, state: str) -> None:
        # What the elapsed-time tick keeps showing while a turn runs.
        self._working_label = text if state == "thinking" and self.thread is not None else ""
        self.status.setText(text)
        self.status.setProperty("state", state)
        self.set_glow(self.GLOW_WORKING if state == "thinking" else 1.0)
        # Qt needs an explicit restyle when a dynamic property drives the look.
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def set_idle(self) -> None:
        """Whatever the pill should say when nothing is happening.

        One place, because "Ready" is not always true: with Ollama down the
        resting state is the offline one. Several paths used to finish by
        setting "Ready" unconditionally and so hid the fact.
        """
        if self._backend_ok is False:
            self.set_status("Ollama offline \u00b7 retry", "offline")
        else:
            self.set_status("Ready", "idle")

    def flash_status(self, text: str, state: str = "idle", ms: int = 2500) -> None:
        """Show a passing note in the pill, then go back to the resting state.

        Only goes back if nothing else has started meanwhile. The old timer
        fired regardless, so opening a file and then sending a message
        within two seconds flipped the pill to "Ready" mid-reply.
        """
        self.set_status(text, state)

        def settle():
            if not self._closing and self.thread is None and self.status.text() == text:
                self.set_idle()

        QTimer.singleShot(ms, settle)

    def check_backend(self, first: bool = False) -> None:
        """Probe Ollama on a worker thread; the UI stays live meanwhile."""
        if self._closing or self._probe_thread is not None:
            return  # closing, or one is already in flight
        self._requested_model = config.model
        if self._backend_ok is None:
            self.set_status("Connecting", "thinking")
        self._probe_thread = QThread()
        keep_alive(self._probe_thread)
        # Only the first probe may start the server. The periodic ones just
        # look, or a server that will not stay up would be relaunched every
        # few seconds for as long as the window was open.
        self._probe = BackendProbe(start_server=first and config.start_ollama)
        self._probe.moveToThread(self._probe_thread)
        self._probe_thread.started.connect(self._probe.run)
        self._probe.done.connect(self.on_backend_checked)
        self._probe_thread.start()

    def on_backend_checked(self, available: bool, models: list, resolved: str) -> None:
        if self._closing or self._probe_thread is None:
            return
        # Delete the worker as well as the thread. Leaving it attached to a
        # deleted QThread is a QObject with no event loop behind it.
        self._probe_thread.finished.connect(self._probe.deleteLater)
        self._probe_thread.finished.connect(self._probe_thread.deleteLater)
        self._probe_thread.quit()  # no wait(): that would block the UI thread
        # Drop our references now. The signal connections keep the objects
        # alive long enough to delete themselves, and leaving the
        # attributes pointing at a C++ object that is about to be freed is
        # what crashed the app on close: closeEvent called isRunning() on
        # the dangling wrapper, that raised RuntimeError, and an unhandled
        # exception inside a Qt virtual method makes PyQt abort the
        # process. Everything after it - including the empty-chat cleanup -
        # never ran.
        self._probe = None
        self._probe_thread = None

        was_ok = self._backend_ok
        self._backend_ok = available

        if available or was_ok is None:
            self.model_box.blockSignals(True)
            self.model_box.clear()
            if available:
                self.model_box.addItem(AUTO_LABEL)
                self.model_box.addItems(models or [config.model])
                self.model_box.setCurrentText(
                    AUTO_LABEL if config.auto_model else config.model
                )
            else:
                self.model_box.addItem(config.model)
            self.model_box.blockSignals(False)

        if available:
            self._offline_timer.stop()
            if self.thread is None:
                self.set_idle()
            if was_ok is False:
                self.add_message("Ollama is back. Carry on.", "system")
                self._offline_told = False
            if resolved and resolved != self._requested_model:
                self.add_message(
                    f"“{self._requested_model}” isn't installed — using {resolved} "
                    "instead. Pick another from the model menu any time.",
                    "system",
                )
            return

        # Unreachable. Say so once, then keep looking quietly: this used to
        # end with "then reopen Betto", and nothing in the window ever
        # checked again.
        if self.thread is None:
            self.set_idle()
        self._offline_timer.start()
        if not self._offline_told:
            self._offline_told = True
            self.add_message(
                f"Can't reach Ollama at {config.ollama_url}. Start it with "
                "`ollama serve` and I'll pick it up on my own - or press the "
                "status button to check now.",
                "system",
            )

    def on_model_changed(self, name: str) -> None:
        if not name:
            return
        if name == AUTO_LABEL:
            config.auto_model = True
        else:
            config.auto_model = False
            config.model = name
        settings.save()

    # ── messages ─────────────────────────────────────────────────────────

    def add_message(
        self,
        text: str,
        role: str,
        animate: bool = True,
        created: datetime | None = None,
    ) -> ChatBubble:
        if role != "system":
            self.hide_first_run()
        bubble = ChatBubble(text, role, self.palette_, created=created)
        row = MessageRow(bubble, role)
        bubble.row = row
        row.regenerate.connect(self.regenerate)
        row.save_all.connect(lambda: self.on_save_all(row))
        row.offer_save_all(role == "assistant" and self._worth_a_folder(text))
        bubble.save_requested.connect(self.on_save_block)
        # keep the stretch and the typing row at the bottom
        self.transcript_layout.insertWidget(self.transcript_layout.count() - 2, row)
        row.fit_to(self._available_width())
        if animate:
            # Fade, not slide: a slide would fight the scroll that is
            # happening at the same moment.
            motion.fade_in(row, DURATION["fast"])
            QTimer.singleShot(10, self.scroll_to_bottom)
        return bubble

    def _offer_retry(self, row) -> None:
        """Make `row` the one reply that carries Retry, or none if None."""
        previous = self._retry_row
        if previous is not None and previous is not row:
            try:
                previous.set_can_retry(False)
            except RuntimeError:
                pass  # that row has been deleted
        self._retry_row = row
        if row is not None:
            row.set_can_retry(True)

    # ── empty conversation ───────────────────────────────────────────────

    def show_first_run(self) -> None:
        """What an empty conversation shows.

        This replaced a paragraph of instructions in a system bubble. Three
        things you can click beat three things you have to read and then
        retype, and each one is phrased the way Betto actually parses it,
        so a first message lands rather than being misrouted.
        """
        if self._first_run is not None:
            return
        panel = QWidget()
        # Cap the measure. Left to itself this ran the full width of the
        # window, which put the blurb on one 140-character line.
        panel.setMaximumWidth(660)
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, SPACE["xl"], 0, SPACE["md"])
        column.setSpacing(SPACE["sm"])

        column.addWidget(brand.Emblem(64))
        column.addSpacing(SPACE["sm"])

        title = QLabel("What are we working on?")
        title.setObjectName("firstRunTitle")
        column.addWidget(title)

        blurb = QLabel(
            "Everything runs on this machine - no cloud, no API keys. "
            "Betto reads each message and picks a model for it."
        )
        blurb.setObjectName("firstRunBlurb")
        blurb.setWordWrap(True)
        column.addWidget(blurb)
        column.addSpacing(SPACE["sm"])

        self._examples = []
        self._example_grid = QGridLayout()
        self._example_grid.setSpacing(SPACE["sm"])
        self._example_columns = 0
        for label, prompt in EXAMPLES:
            card = ExampleCard(label, prompt, self.palette_)
            card.chosen.connect(self.on_send)
            self._examples.append(card)
        column.addLayout(self._example_grid)
        self._arrange_examples()

        hint = QLabel("Enter to send \u00b7 Shift+Enter for a new line")
        hint.setObjectName("emptyHint")
        column.addSpacing(SPACE["xs"])
        column.addWidget(hint)

        self._first_run = panel
        self.transcript_layout.insertWidget(0, panel)
        motion.fade_in(panel, DURATION["slow"])

    def _arrange_examples(self) -> None:
        """Two columns of suggestions when there is room, one when not."""
        if self._example_grid is None or not self._examples:
            return
        columns = 2 if self._available_width() >= 520 else 1
        if columns == self._example_columns:
            return
        self._example_columns = columns
        for card in self._examples:
            self._example_grid.removeWidget(card)
        for index, card in enumerate(self._examples):
            self._example_grid.addWidget(card, index // columns, index % columns)

    def hide_first_run(self) -> None:
        if self._first_run is None:
            return
        panel, self._first_run = self._first_run, None
        self._examples = []
        self._example_grid = None
        self.transcript_layout.removeWidget(panel)
        discard(panel)

    def _available_width(self) -> int:
        m = self.transcript_layout.contentsMargins()
        return max(240, self.scroll.viewport().width() - m.left() - m.right())

    def relayout_bubbles(self) -> None:
        """Re-fit every bubble and file card to the transcript width."""
        available = self._available_width()
        for i in range(self.transcript_layout.count()):
            row = self.transcript_layout.itemAt(i).widget()
            if isinstance(row, (MessageRow, FileCard)):
                row.fit_to(available)
        self._arrange_examples()

    # ── the lit background ───────────────────────────────────────────────

    def paintEvent(self, event):
        if config.glow <= 0:
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.drawPixmap(
            0,
            0,
            self._glow.pixmap(
                self.size(),
                self.palette_,
                config.glow * self._glow_level,
                self.devicePixelRatioF(),
            ),
        )
        painter.end()

    def _get_glow_level(self) -> float:
        return self._glow_level

    def _set_glow_level(self, value: float) -> None:
        self._glow_level = value
        self.update()

    glow_level = pyqtProperty(float, fget=_get_glow_level, fset=_set_glow_level)

    def set_glow(self, level: float) -> None:
        if abs(level - self._glow_level) < 0.01:
            return
        motion.animate(self, b"glow_level", self._glow_level, level,
                       DURATION["slow"], motion.EASE_IN_OUT)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.relayout_bubbles()
        self._place_scroll_button()
        self._update_scroll_button()

    def scroll_to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    # Far enough from the bottom that the button isn't flickering in and
    # out while a reply streams.
    AWAY_FROM_BOTTOM = 140

    def _near_bottom(self) -> bool:
        bar = self.scroll.verticalScrollBar()
        return bar.value() > bar.maximum() - self.AWAY_FROM_BOTTOM

    def _update_scroll_button(self) -> None:
        if getattr(self, "_closing", False):
            return
        bar = self.scroll.verticalScrollBar()
        show = bar.maximum() > 0 and not self._near_bottom()
        if show == self.scroll_btn.isVisible():
            return
        self.scroll_btn.setVisible(show)
        if show:
            self._place_scroll_button()
            motion.fade_in(self.scroll_btn, DURATION["fast"])

    def _place_scroll_button(self) -> None:
        self.scroll_btn.adjustSize()
        viewport = self.scroll.viewport()
        x = (viewport.width() - self.scroll_btn.width()) // 2
        y = viewport.height() - self.scroll_btn.height() - SPACE['lg']
        self.scroll_btn.move(max(0, x), max(0, y))

    def clear_transcript(self) -> None:
        self.hide_first_run()
        for i in reversed(range(self.transcript_layout.count())):
            w = self.transcript_layout.itemAt(i).widget()
            # File cards too. Only message rows were removed, so the card
            # for a script written in one conversation stayed on screen
            # at the top of the next.
            if isinstance(w, (MessageRow, FileCard)):
                discard(w)
        # The bubble being streamed into was one of those rows.
        self.active_bubble = None
        self._retry_row = None

    def clear_chat(self) -> None:
        """Start a fresh conversation, keeping the old one in history."""
        self.new_chat()

    # ── conversations ────────────────────────────────────────────────────

    def persist(self, role: str, content: str, model: str | None = None) -> None:
        self.chats.add_message(self.conversation_id, role, content, model)
        # Name the chat after its opening line, the way every chat app does.
        if role == "user":
            # A COUNT, not the whole conversation. This ran on every send,
            # on the UI thread, to learn one number.
            if self.chats.count_user_messages(self.conversation_id) == 1:
                title = content.strip().split("\n")[0][:60]
                self.chats.rename(self.conversation_id, title or "New chat")
                self.refresh_chats()

    def new_chat(self) -> None:
        if self.thread is not None:
            return
        self.chats.delete_empty(keep=self.conversation_id)
        self.conversation_id = self.chats.create()
        self.engine.clear_history()
        self.clear_transcript()
        self.show_first_run()
        self.last_prompt = ""
        self.refresh_chats()

    def open_chat(self, conversation_id: int) -> None:
        if self.thread is not None:
            return
        self.conversation_id = conversation_id
        self.clear_transcript()

        rows = self.chats.messages(conversation_id)
        last_reply = None
        for m in rows:
            try:
                created = datetime.fromisoformat(m["created"])
            except (TypeError, ValueError):
                created = None
            # No fade: a long conversation would start one animation per
            # message, all at once.
            bubble = self.add_message(
                m["content"], m["role"], animate=False, created=created
            )
            if m["role"] == "assistant":
                last_reply = None
                if m.get("model"):
                    bubble.row.set_source(m["model"], local=True)
                    last_reply = bubble.row
                else:
                    bubble.row.set_source("built-in", local=True)
            elif m["role"] == "user":
                last_reply = None
        # Retry belongs to a model's reply to the last message, and to
        # nothing else.
        self._offer_retry(last_reply)
        # Rebuild the model's own view of the conversation too. The engine
        # trims to the context window per turn, so handing it the whole
        # conversation is safe - appending it here was not.
        self.engine.load_history(rows)

        users = [m for m in rows if m["role"] == "user"]
        self.last_prompt = users[-1]["content"] if users else ""
        self.refresh_chats()
        QTimer.singleShot(30, self.scroll_to_bottom)

    def delete_chat(self, conversation_id: int) -> None:
        # Deleting the open conversation while a reply streams used to
        # leave conversation_id pointing at a row that no longer existed:
        # new_chat() bailed out because a turn was running, and the reply
        # was then written against a dangling id and vanished.
        if self.thread is not None and conversation_id == self.conversation_id:
            self.set_status("Stop the reply first", "offline")
            QTimer.singleShot(
                2000,
                lambda: self.thread is not None
                and not self._closing
                and self.set_status("Replying", "thinking"),
            )
            return
        self.chats.delete(conversation_id)
        if conversation_id == self.conversation_id:
            self.new_chat()
        else:
            self.refresh_chats()

    def regenerate(self) -> None:
        """Drop the last reply and ask again."""
        if self.thread is not None or not self.last_prompt:
            return
        if self._retry_row is None:
            # Nothing a model wrote to answer again. The last turn was a
            # built-in one - a task added, a fact stored - and repeating
            # it would do the thing twice.
            return
        self.chats.drop_last_assistant(self.conversation_id)
        # Remove the trailing assistant turn from the transcript and history.
        for i in reversed(range(self.transcript_layout.count())):
            w = self.transcript_layout.itemAt(i).widget()
            if isinstance(w, MessageRow) and w.bubble.role == "assistant":
                discard(w)
                break
        self._retry_row = None
        if self.engine.history and self.engine.history[-1]["role"] == "assistant":
            self.engine.history.pop()
        if self.engine.history and self.engine.history[-1]["role"] == "user":
            # stream_chat appends it again. Leaving it here put the same
            # message in twice, which is what made a retried answer come back
            # oddly repetitive.
            self.engine.history.pop()
        self.start_turn(self.last_prompt)

    # ── sending ──────────────────────────────────────────────────────────

    def eventFilter(self, obj, event):
        """Enter sends; Shift+Enter inserts a newline."""
        if obj is self.composer and event.type() == event.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    return False
                self.on_send()
                return True
        return super().eventFilter(obj, event)

    def _autosize_composer(self) -> None:
        doc_height = int(self.composer.document().size().height())
        wanted = doc_height + 24
        self.composer.setFixedHeight(max(52, min(150, wanted)))
        # A scrollbar only once the text is taller than the box can grow.
        # Left on "as needed" it showed a stub of one beside a single line.
        self.composer.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
            if wanted > 150
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

    def on_send(self, text: str | None = None) -> None:
        if self.thread is not None:
            return  # a turn is already running
        # Anything that is not a string is a signal's stray argument, not a
        # message - see the note where the Send button is connected.
        if not isinstance(text, str):
            text = self.composer.toPlainText()
        text = text.strip()
        if not text:
            return

        self.composer.clear()
        self.add_message(text, "user")
        self.persist("user", text)
        self.last_prompt = text
        self.start_turn(text)

    def start_turn(self, text: str) -> None:
        self.current_plan = None
        self._turn_started = time.monotonic()
        self._elapsed_timer.start()
        self.send_btn.setEnabled(False)
        self.send_btn.setText("…")
        self.stop_btn.show()
        self.typing.set_reduced_motion(self.reduced_motion)
        self.typing_row.show()
        self.typing.start()
        self.scroll_to_bottom()

        # A cold model can take 20s+ to load. Say so rather than showing dots
        # that look indistinguishable from a hang.
        self._warmup = QTimer(self)
        self._warmup.setSingleShot(True)
        self._warmup.timeout.connect(self._say_loading)
        self._warmup.start(4000)

        self._buffer = ""
        self.active_bubble = None

        self.thread = QThread()
        keep_alive(self.thread)
        self.worker = ChatWorker(self.engine, text)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.planned.connect(self.on_planned)
        self.worker.instant.connect(self.on_instant)
        self.worker.token.connect(self.on_token)
        self.worker.wrote.connect(self.on_files_written)
        self.worker.finished.connect(self.on_reply_done)
        self.worker.failed.connect(self.on_reply_failed)
        self.thread.start()
        # After the thread exists: set_status only remembers a label to
        # keep ticking when a turn is running.
        self.set_status("Routing", "thinking")

    # What the pill says while each kind of turn runs.
    WORKING = {"file": "Writing", "revise": "Fixing", "search": "Searching"}

    def _say_loading(self) -> None:
        if self.active_bubble is None:
            model = self.current_plan.model if self.current_plan else config.model
            self.set_status(f"Loading {model}", "thinking")

    def on_planned(self, plan) -> None:
        if getattr(self, "_closing", False):
            return
        self.current_plan = plan
        if plan.streams:
            self.set_status(
                "Reading the project" if plan.intent == "revise" else "Thinking",
                "thinking",
            )

    def on_instant(self, reply: str) -> None:
        if getattr(self, "_closing", False):
            return
        self.typing.stop()
        self.typing_row.hide()
        if reply:
            bubble = self.add_message(reply, "assistant")
            self.persist("assistant", reply)
            if self.current_plan:
                bubble.row.set_source(
                    "built-in", local=True, detail=f"handled by {self.current_plan.intent}"
                )
        # A built-in reply is not something to retry.
        self._offer_retry(None)
        self.refresh_sidebar()

    def on_token(self, token: str) -> None:
        if getattr(self, "_closing", False):
            return
        if self.active_bubble is None:
            if hasattr(self, "_warmup"):
                self._warmup.stop()
            self.typing.stop()
            self.typing_row.hide()
            intent = self.current_plan.intent if self.current_plan else "chat"
            self.set_status(self.WORKING.get(intent, "Replying"), "thinking")
            self.active_bubble = self.add_message("", "assistant")
            self.active_bubble.begin_streaming()
            plan = self.current_plan
            if plan is not None:
                # Local until a cloud brain exists; the flag is already threaded
                # through so a fallback only has to pass local=False.
                self.active_bubble.row.set_source(
                    plan.model, local=True, detail=f"{plan.kind} · {plan.why}"
                )
        self._buffer += token
        # Repainting on every token re-measures fonts over the whole message,
        # which is what made long replies crawl. Coalesce into frames instead.
        if not self._paint_timer.isActive():
            self._paint_timer.start(60)

    def _flush_tokens(self) -> None:
        if self.active_bubble is None:
            return
        self.active_bubble.set_text(self._buffer)
        # only auto-follow if the user hasn't scrolled up to read something
        if self._near_bottom():
            self.scroll_to_bottom()
        else:
            self._update_scroll_button()

    def on_reply_failed(self, message: str) -> None:
        if getattr(self, "_closing", False):
            return
        self._paint_timer.stop()
        self._flush_tokens()
        self.typing.stop()
        self.typing_row.hide()
        log.warning("turn failed: %s", message)
        self.add_message(self._explain_failure(message), "system")
        self.teardown_thread()
        self.set_idle()
        # A refused connection is the usual reason. Look now rather than
        # waiting for the next timer tick, so the pill tells the truth.
        self.check_backend()

    def on_reply_done(self) -> None:
        if getattr(self, "_closing", False):
            return
        self._paint_timer.stop()
        self._flush_tokens()
        # The FILE: marker is an instruction to Betto, not something to read.
        # Once the file exists the line has done its job, so it comes out of
        # the bubble - the card underneath says what was written.
        self._buffer = files.strip_file_lines(self._buffer) or self._buffer
        if self.active_bubble is not None:
            self.active_bubble.set_text(self._buffer)
            # Measurement can settle properly now the text has stopped
            # changing.
            self.active_bubble.end_streaming()
            self.active_bubble.row.fit_to(self._available_width())
        self.typing.stop()
        self.typing_row.hide()
        stopped = self.worker is not None and self.worker.cancelled
        if self._buffer:
            self.persist(
                "assistant",
                self._buffer,
                self.current_plan.model if self.current_plan else None,
            )
            if self.active_bubble is not None:
                self._offer_retry(self.active_bubble.row)
                self.active_bubble.row.offer_save_all(self._worth_a_folder(self._buffer))
        elif (
            not stopped
            and self.active_bubble is None
            and self.current_plan
            and self.current_plan.streams
        ):
            # Not after Stop: pressing it before the first word arrived
            # used to be reported as the model returning nothing.
            self.add_message(
                "The model returned nothing. Try again, or pick a different "
                "model from the menu.",
                "system",
            )
        self.teardown_thread()
        if stopped:
            self.flash_status("Stopped", "idle", 1500)
        else:
            self.set_idle()
        self.refresh_sidebar()
        # The conversation just changed, so its place in the list has too.
        self.refresh_chats()

    def stop_generation(self) -> None:
        if self.worker is not None and not self.worker.cancelled:
            self.worker.cancel()
            self.set_status("Stopping", "idle")

    @staticmethod
    def _explain_failure(message: str) -> str:
        """Turn a raw exception into something a person can act on."""
        lowered = message.lower()
        if "connection" in lowered or "refused" in lowered or "max retries" in lowered:
            return (
                "I lost the connection to Ollama. Start it with `ollama serve` "
                "and send that again."
            )
        if "404" in lowered or "not found" in lowered:
            return (
                "Ollama doesn't have that model. Pick another from the menu, "
                "or pull it with `ollama pull`."
            )
        if "timed out" in lowered or "timeout" in lowered:
            return "The model took too long to answer. Try again, or a smaller model."
        return f"Something went wrong: {message}"

    def _on_uncaught(self, summary: str) -> None:
        """An error nobody caught. Logged already; say so, once in a while."""
        if self._closing:
            return
        now = time.monotonic()
        if now - self._last_error_at < 5.0:
            return  # one line, not one per repaint
        self._last_error_at = now
        try:
            self.add_message(
                "Something went wrong inside Betto. It has been written to "
                f"the log ({applog.log_path()}).\n{summary}",
                "system",
            )
        except Exception:
            log.exception("could not report an error in the window")

    def teardown_thread(self) -> None:
        # The "Loading <model>" timer only gets cancelled by the first token,
        # and an instant reply (a task, a memory) produces none. It would then
        # fire four seconds after the pill already said Ready and drag it back
        # to Loading, for a model that was never being loaded.
        if hasattr(self, "_warmup"):
            self._warmup.stop()
        self._elapsed_timer.stop()
        self._working_label = ""
        if self.thread is not None:
            # Don't wait() here — that blocks the UI thread until the worker's
            # event loop actually exits, which is exactly the freeze we're
            # trying to remove. Let Qt clean up when it's ready.
            thread, worker = self.thread, self.worker
            thread.finished.connect(thread.deleteLater)
            if worker is not None:
                thread.finished.connect(worker.deleteLater)
            thread.quit()
        self.thread = None
        self.worker = None
        self.active_bubble = None
        self.send_btn.setEnabled(True)
        self.send_btn.setText("Send")
        self.stop_btn.hide()

    # ── sidebar data ─────────────────────────────────────────────────────

    def refresh_sidebar(self) -> None:
        self._fill(self.task_list, self.engine.tasks.list("pending"), "task")
        self._fill(self.mem_list, self.engine.memory.recent(5), "memory")
        self.refresh_files()

    def refresh_files(self) -> None:
        while self.file_list.count():
            discard(self.file_list.takeAt(0).widget())
        try:
            recent = files.recent(6)
        except OSError:
            recent = []
        if not recent:
            hint = QLabel("Nothing written yet")
            hint.setObjectName("emptyHint")
            hint.setWordWrap(True)
            self.file_list.addWidget(hint)
            return
        for written in recent:
            row = FileRow(written, self.palette_)
            row.open_requested.connect(self.open_written)
            self.file_list.addWidget(row)

    def on_search(self, text: str) -> None:
        self._chat_filter = text.strip()
        self.refresh_chats(force=True)

    def _visible_chats(self) -> list[dict]:
        if self._chat_filter:
            # Matches titles and message bodies, so you can find a chat by
            # something said in it rather than only by its first line.
            return self.chats.search(self._chat_filter, 20)
        # An empty conversation is not listed, even the open one: a row
        # saying "New chat" directly under the New chat button reads as a
        # duplicate, and it earns its place the moment it has a message.
        return [c for c in self.chats.list(12) if c["n"]]

    def refresh_chats(self, force: bool = False) -> None:
        """Reconcile the sidebar list against the database.

        This used to tear every row down and rebuild it, which threw away
        hover state and made the list blink on every single message. Rows
        are now matched by id: existing ones are updated in place, and only
        genuinely new or gone rows are created or removed.
        """
        if force:
            while self.chat_list.count():
                discard(self.chat_list.takeAt(0).widget())
            self._chat_rows = {}

        rows = self._visible_chats()
        wanted = [c["id"] for c in rows]

        for chat_id in list(self._chat_rows):
            if chat_id not in wanted:
                row = self._chat_rows.pop(chat_id)
                self.chat_list.removeWidget(row)
                discard(row)

        if self._empty_hint is not None:
            self.chat_list.removeWidget(self._empty_hint)
            discard(self._empty_hint)
            self._empty_hint = None

        if not rows:
            self._empty_hint = QLabel(
                "Nothing matches that" if self._chat_filter
                else "No conversations yet"
            )
            self._empty_hint.setObjectName("emptyHint")
            self._empty_hint.setWordWrap(True)
            self.chat_list.addWidget(self._empty_hint)
            return

        for position, c in enumerate(rows):
            row = self._chat_rows.get(c["id"])
            if row is None:
                row = ChatRow(
                    c["id"],
                    c["title"],
                    self.palette_,
                    active=c["id"] == self.conversation_id,
                )
                row.opened.connect(self.open_chat)
                row.removed.connect(self.delete_chat)
                self._chat_rows[c["id"]] = row
                self.chat_list.insertWidget(position, row)
                motion.fade_in(row, DURATION["fast"])
            else:
                row.set_title(c["title"])
                row.set_active(c["id"] == self.conversation_id)
                if self.chat_list.indexOf(row) != position:
                    self.chat_list.removeWidget(row)
                    self.chat_list.insertWidget(position, row)

    def _fill(self, layout: QVBoxLayout, items: list[dict], kind: str) -> None:
        while layout.count():
            discard(layout.takeAt(0).widget())

        if not items:
            empty = QLabel(
                "No pending tasks" if kind == "task" else "Nothing remembered yet"
            )
            empty.setObjectName("emptyHint")
            empty.setWordWrap(True)
            layout.addWidget(empty)
            return

        for item in items:
            text = item.get("title") or item.get("content", "")
            row = ListRow(item["id"], text, self.palette_, kind)
            if kind == "task":
                row.actioned.connect(self.on_task_done)
            row.removed.connect(
                self.on_task_deleted if kind == "task" else self.on_memory_deleted
            )
            layout.addWidget(row)

    # ── files ────────────────────────────────────────────────────────────

    def on_files_written(self, written: list) -> None:
        """Show a card for each file the turn produced."""
        if getattr(self, "_closing", False):
            return
        for item in written:
            card = FileCard(item, self.palette_, editor=files.editor_name())
            card.fit_to(self._available_width())
            card.open_requested.connect(self.open_written)
            card.reveal_requested.connect(self.reveal_written)
            card.preview_requested.connect(self.preview_written)
            self.transcript_layout.insertWidget(
                self.transcript_layout.count() - 2, card
            )
            motion.fade_in(card, DURATION["fast"])
        self.refresh_files()
        QTimer.singleShot(10, self.scroll_to_bottom)

    @staticmethod
    def _worth_a_folder(text: str) -> bool:
        """Whether a reply holds several files that were never written out."""
        if "Made **" in text or "Updated **" in text or "Saved **" in text:
            return False  # already on disk
        return len(files.extract(text)) >= 2

    def on_save_all(self, row) -> None:
        """Every code block in one reply, as one linked folder.

        Saving them one at a time is what produced a page asking for
        `script.js` beside a file called `snippet.js`.
        """
        if self.thread is not None:
            self.flash_status("Wait for the reply to finish", "offline", 2000)
            return
        text = row.bubble.text()
        thread = QThread()
        keep_alive(thread)
        job = Job(lambda: (self.engine.collect_project("", source=text),
                           list(self.engine.written)))
        job.moveToThread(thread)
        self._jobs.add(job)

        def finished(result) -> None:
            self._jobs.discard(job)
            thread.quit()
            if self._closing:
                return
            reply, written = result
            if written:
                row.offer_save_all(False)
                self.on_files_written(written)
            bubble = self.add_message(reply, "assistant")
            bubble.row.set_source("built-in", local=True, detail="saved as a folder")
            self.persist("assistant", reply)
            self.refresh_sidebar()

        def broke(message: str) -> None:
            self._jobs.discard(job)
            thread.quit()
            if not self._closing:
                self.add_message(f"Could not save those: {message}", "system")

        thread.started.connect(job.run)
        job.done.connect(finished)
        job.failed.connect(broke)
        thread.finished.connect(job.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self.flash_status("Saving as a folder")
        thread.start()

    def on_save_block(self, code: str, language: str) -> None:
        """The Save button on a code block, for anything Betto said earlier."""
        try:
            written = self.engine.save_snippet(code, language)
        except files.FileRefused as refusal:
            self.add_message(str(refusal), "system")
            return
        except OSError as exc:
            self.add_message(f"Could not write that: {exc}", "system")
            return
        self.on_files_written([written])

    def open_written(self, written) -> None:
        self._file_action(files.open_file, written)

    def reveal_written(self, written) -> None:
        self._file_action(files.reveal, written)

    def preview_written(self, written) -> None:
        """Show the page in the browser - the project's index.html, or the file."""
        self._file_action(files.preview, written, written.entry)

    def _file_action(self, action, written, target=None) -> None:
        try:
            message = action(target or written.path)
        except files.FileRefused as refusal:
            self.add_message(str(refusal), "system")
            # It may have been deleted outside Betto; stop listing it.
            self.refresh_files()
        except OSError as exc:
            self.add_message(f"Could not open {written.name}: {exc}", "system")
        else:
            if self.thread is None:
                self.flash_status(message)

    # Through the engine rather than straight at the stores, so a task
    # ticked off with the mouse lands in the journal the same way as one
    # ticked off in words. Before, "what did you do today" knew about one
    # and not the other.

    def on_task_done(self, task_id: int) -> None:
        self.engine.complete_task(task_id)
        self.refresh_sidebar()

    def on_task_deleted(self, task_id: int) -> None:
        self.engine.delete_task(task_id)
        self.refresh_sidebar()

    def on_memory_deleted(self, memory_id: int) -> None:
        self.engine.forget(memory_id)
        self.refresh_sidebar()

    # ── saving a conversation ────────────────────────────────────────────

    def save_chat(self) -> None:
        """Write the open conversation to the vault as a Markdown note."""
        if self.thread is not None:
            self.flash_status("Stop the reply first", "offline", 2000)
            return
        text = self.chats.export_markdown(self.conversation_id)
        if not text:
            self.flash_status("Nothing to save yet")
            return
        title = self.chats.title(self.conversation_id) or "conversation"
        try:
            written = self.engine.save_snippet(
                text, "markdown", files.slugify(title, "conversation") + ".md"
            )
        except files.FileRefused as refusal:
            self.add_message(str(refusal), "system")
            return
        except OSError as exc:
            self.add_message(f"Could not save the conversation: {exc}", "system")
            return
        self.on_files_written([written])

    # ── window state ─────────────────────────────────────────────────────

    def _restore_window(self) -> None:
        """Put the window back where it was, if that is still on a screen."""
        if not config.sidebar_open:
            self.sidebar.setMaximumWidth(0)
            self.sidebar.setVisible(False)
        saved = config.window
        if not isinstance(saved, dict):
            return
        width = max(self.minimumWidth(), int(saved.get("w", 1080)))
        height = max(self.minimumHeight(), int(saved.get("h", 740)))
        self.resize(width, height)
        x, y = saved.get("x"), saved.get("y")
        if isinstance(x, int) and isinstance(y, int):
            # A position saved on a monitor that is no longer plugged in
            # would open the window somewhere it cannot be reached.
            target = QRect(x, y, width, height)
            visible = any(
                screen.availableGeometry().intersects(target)
                for screen in QGuiApplication.screens()
            )
            if visible:
                self.move(x, y)
        if saved.get("maximized"):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def _remember_window(self) -> None:
        normal = self.normalGeometry() if self.isMaximized() else self.geometry()
        config.window = {
            "w": normal.width(),
            "h": normal.height(),
            "x": normal.x(),
            "y": normal.y(),
            "maximized": self.isMaximized(),
        }
        settings.save()

    def closeEvent(self, event):
        self._closing = True
        self._offline_timer.stop()
        self._remember_window()
        self._paint_timer.stop()
        if hasattr(self, "_warmup"):
            self._warmup.stop()

        if self.worker is not None:
            # Cut the signals before cancelling. Otherwise a token or a
            # finished already in the queue is delivered to a window that
            # is half torn down, and the slot touches widgets Qt has
            # started destroying.
            for signal in (self.worker.planned, self.worker.instant,
                           self.worker.token, self.worker.wrote,
                           self.worker.finished, self.worker.failed):
                try:
                    signal.disconnect()
                except TypeError:
                    pass  # nothing connected
            self.worker.cancel()  # closes the HTTP read, so the thread unblocks

        for thread in (getattr(self, "thread", None), getattr(self, "_probe_thread", None)):
            if thread is None:
                continue
            try:
                if not thread.isRunning():
                    continue
            except RuntimeError:
                continue  # already destroyed; nothing to wait for
            thread.quit()
            # No terminate() here, whatever the temptation: killing a
            # thread mid-Python aborts the interpreter. If it somehow
            # outlives the wait, keep_alive still holds it, so nothing
            # destroys it underneath Qt.
            thread.wait(3000)
        self.chats.delete_empty(keep=None)
        super().closeEvent(event)


def _claim_taskbar_identity() -> None:
    """Tell Windows this is Betto, not "Python".

    Without an identity of its own the window is grouped under the Python
    interpreter on the taskbar and wears Python's icon, whatever icon the
    window itself has been given. Has to happen before any window exists.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "Betto.Assistant"
        )
    except Exception:
        log.info("could not set the taskbar identity", exc_info=True)


def run() -> None:
    applog.setup()
    applog.install_hooks()
    settings.load()
    _claim_taskbar_identity()

    app = QApplication(sys.argv)
    app.setApplicationName("Betto")
    app.setApplicationDisplayName("Betto")
    app.setApplicationVersion(VERSION)
    app.setWindowIcon(brand.app_icon())
    log.info("Betto %s starting", VERSION)
    window = BettoWindow()
    window.show()
    code = app.exec()
    log.info("Betto closed (%s)", code)
    sys.exit(code)


if __name__ == "__main__":
    run()
