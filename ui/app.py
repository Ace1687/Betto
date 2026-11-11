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

import sys
import threading

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut, QTextOption
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from brains import llm
from brains.engine import Engine
from config import config
from memory.chats import ChatStore
from ui import icons
from ui.theme import PALETTES, SPACE, stylesheet
from ui.widgets import ChatBubble, ChatRow, ListRow, MessageRow, TypingIndicator

AUTO_LABEL = "Auto"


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

WELCOME = (
    "Betto is ready. Ask anything, or try “add task finish accounting revision”, "
    "“remember my exam is on the 14th”, or “search latest Ollama models”.\n\n"
    "The model picker is on Auto: Betto reads each message and chooses the "
    "brain itself — a coding model for code, a faster one for short replies. "
    "Pick a specific model to override it."
)


class BackendProbe(QObject):
    """Asks Ollama what it has, off the UI thread.

    These are HTTP calls with multi-second timeouts. On the UI thread they
    froze the window for ~5s at startup, before the user had typed anything.
    """

    done = pyqtSignal(bool, list, str)  # available, models, resolved

    def run(self) -> None:
        available = llm.is_available()
        models = llm.list_models(refresh=True) if available else []
        resolved = llm.resolve_model() or "" if available else ""
        self.done.emit(available, models, resolved)


class ChatWorker(QObject):
    """Runs the whole turn — routing and reply — off the UI thread.

    Classification is itself a model call and can take several seconds. Doing
    it on the UI thread froze the window before a reply even started, which is
    most of what made the app feel sluggish.
    """

    planned = pyqtSignal(object)
    instant = pyqtSignal(str)
    token = pyqtSignal(str)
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

            if not plan.streams:
                self.instant.emit(self.engine.handle_instant(plan.intent, self.text))
                self.finished.emit()
                return

            stream = self.engine.stream_reply(
                plan.intent, self.text, plan.model, self._cancel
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
        except Exception as exc:  # surfaced in the transcript, never swallowed
            self.failed.emit(str(exc))
            return
        self.finished.emit()


class BettoWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.engine = Engine()
        self.chats = ChatStore()
        self.palette_ = PALETTES[config.theme]
        self.reduced_motion = False
        self.thread: QThread | None = None
        self.worker: ChatWorker | None = None
        self.active_bubble: ChatBubble | None = None
        self.current_plan = None
        self.last_prompt = ""
        self._buffer = ""
        self._closing = False

        # Streamed tokens are painted on a timer rather than per token.
        self._paint_timer = QTimer(self)
        self._paint_timer.setSingleShot(True)
        self._paint_timer.timeout.connect(self._flush_tokens)

        self.chats.delete_empty(keep=None)
        self.conversation_id = self.chats.create()

        self.setObjectName("root")
        self.setWindowTitle("Betto")
        self.resize(1080, 740)
        self.setMinimumSize(560, 480)

        self._build()
        self._shortcuts()
        self.apply_theme(config.theme)

        self.add_message(WELCOME, "system")
        self.refresh_sidebar()
        self.refresh_chats()
        QTimer.singleShot(150, self.check_backend)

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
        root.addWidget(body_wrap, 1)

        root.addWidget(self._build_composer())

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("header")
        header.setFixedHeight(76)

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

        brand = QVBoxLayout()
        brand.setSpacing(0)
        self.wordmark = QLabel("Betto")
        self.wordmark.setObjectName("wordmark")
        self.tagline = QLabel("local assistant")
        self.tagline.setObjectName("tagline")
        brand.addWidget(self.wordmark)
        brand.addWidget(self.tagline)
        lay.addLayout(brand)

        lay.addStretch(1)

        self.status = QLabel("Ready")
        self.status.setObjectName("statusPill")
        self.status.setProperty("state", "idle")
        self.status.setAccessibleName("Assistant status")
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

        self.clear_btn = QPushButton()
        self.clear_btn.setObjectName("iconBtn")
        self.clear_btn.setFixedSize(34, 34)
        self.clear_btn.setToolTip("Clear conversation  (Ctrl+L)")
        self.clear_btn.setAccessibleName("Clear conversation")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.clicked.connect(self.clear_chat)
        lay.addWidget(self.clear_btn)

        return header

    def _build_sidebar(self) -> QWidget:
        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(272)

        outer = QVBoxLayout(self.sidebar)
        outer.setContentsMargins(SPACE["lg"], SPACE["lg"], SPACE["lg"], SPACE["lg"])
        outer.setSpacing(SPACE["md"])

        self.new_chat_btn = QPushButton("  New chat")
        self.new_chat_btn.setObjectName("newChat")
        self.new_chat_btn.setFixedHeight(38)
        self.new_chat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_chat_btn.setToolTip("Start a new conversation  (Ctrl+N)")
        self.new_chat_btn.clicked.connect(self.new_chat)
        outer.addWidget(self.new_chat_btn)

        self.chat_heading = self._heading("CHATS", "memory")
        outer.addLayout(self.chat_heading)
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

        outer.addStretch(1)

        self.hint = QLabel("Enter to send · Shift+Enter for a new line")
        self.hint.setObjectName("emptyHint")
        self.hint.setWordWrap(True)
        outer.addWidget(self.hint)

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
        self.transcript_layout.setSpacing(SPACE["md"])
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
        self.composer.textChanged.connect(self._autosize_composer)
        self.composer.installEventFilter(self)
        lay.addWidget(self.composer, 1)

        self.send_btn = QPushButton("Send")
        self.send_btn.setObjectName("send")
        self.send_btn.setFixedHeight(52)
        self.send_btn.setMinimumWidth(104)
        self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_btn.setAccessibleName("Send message")
        self.send_btn.clicked.connect(self.on_send)
        lay.addWidget(self.send_btn)

        return bar

    def _shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+N"), self, self.new_chat)
        QShortcut(QKeySequence("Ctrl+R"), self, self.regenerate)
        QShortcut(QKeySequence("Ctrl+L"), self, self.clear_chat)
        QShortcut(QKeySequence("Ctrl+D"), self, self.toggle_theme)
        QShortcut(QKeySequence("Ctrl+B"), self, self.toggle_sidebar)
        QShortcut(QKeySequence("Ctrl+K"), self, lambda: self.composer.setFocus())
        QShortcut(QKeySequence("Escape"), self, self.stop_generation)

    # ── theming ──────────────────────────────────────────────────────────

    def apply_theme(self, name: str) -> None:
        config.theme = name
        self.palette_ = PALETTES[name]
        p = self.palette_

        self.setStyleSheet(stylesheet(p))

        self.sidebar_btn.setIcon(icons.icon("sidebar", p.text_muted, 19))
        self.new_chat_btn.setIcon(icons.icon("send", p.on_primary, 14))
        self.theme_btn.setIcon(
            icons.icon("sun" if name == "dark" else "moon", p.text_muted, 19)
        )
        self.clear_btn.setIcon(icons.icon("clear", p.text_muted, 19))
        self.send_btn.setIcon(icons.icon("send", p.on_primary, 17))

        for row in (self.chat_heading, self.task_heading, self.mem_heading):
            row._glyph.setPixmap(
                icons.icon(row._icon_name, p.text_muted, 16).pixmap(16, 16)
            )

        self.typing.apply_palette(p)
        available = self._available_width()
        for i in range(self.transcript_layout.count()):
            item = self.transcript_layout.itemAt(i).widget()
            if isinstance(item, MessageRow):
                item.bubble.apply_palette(p)
                item.fit_to(available)

        self.refresh_sidebar()
        self.refresh_chats()

    def toggle_theme(self) -> None:
        self.apply_theme("dark" if config.theme == "light" else "light")

    def toggle_sidebar(self) -> None:
        self.sidebar.setVisible(not self.sidebar.isVisible())

    # ── status ───────────────────────────────────────────────────────────

    def set_status(self, text: str, state: str) -> None:
        self.status.setText(text)
        self.status.setProperty("state", state)
        # Qt needs an explicit restyle when a dynamic property drives the look.
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def check_backend(self) -> None:
        """Probe Ollama on a worker thread; the UI stays live meanwhile."""
        self._requested_model = config.model
        self.set_status("Connecting", "thinking")
        self._probe_thread = QThread()
        keep_alive(self._probe_thread)
        self._probe = BackendProbe()
        self._probe.moveToThread(self._probe_thread)
        self._probe_thread.started.connect(self._probe.run)
        self._probe.done.connect(self.on_backend_checked)
        self._probe_thread.start()

    def on_backend_checked(self, available: bool, models: list, resolved: str) -> None:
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
            self.set_status("Ready", "idle")
            if resolved and resolved != self._requested_model:
                self.add_message(
                    f"“{self._requested_model}” isn't installed — using {resolved} "
                    "instead. Pick another from the model menu any time.",
                    "system",
                )
        else:
            self.set_status("Ollama offline", "offline")
            self.add_message(
                f"Can't reach Ollama at {config.ollama_url}. "
                "Start it with `ollama serve`, then reopen Betto.",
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

    # ── messages ─────────────────────────────────────────────────────────

    def add_message(self, text: str, role: str) -> ChatBubble:
        bubble = ChatBubble(text, role, self.palette_)
        row = MessageRow(bubble, role)
        bubble.row = row
        row.regenerate.connect(self.regenerate)
        # keep the stretch and the typing row at the bottom
        self.transcript_layout.insertWidget(self.transcript_layout.count() - 2, row)
        row.fit_to(self._available_width())
        QTimer.singleShot(10, self.scroll_to_bottom)
        return bubble

    def _available_width(self) -> int:
        m = self.transcript_layout.contentsMargins()
        return max(240, self.scroll.viewport().width() - m.left() - m.right())

    def relayout_bubbles(self) -> None:
        """Re-fit every bubble to the current transcript width."""
        available = self._available_width()
        for i in range(self.transcript_layout.count()):
            row = self.transcript_layout.itemAt(i).widget()
            if isinstance(row, MessageRow):
                row.fit_to(available)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.relayout_bubbles()

    def scroll_to_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear_transcript(self) -> None:
        for i in reversed(range(self.transcript_layout.count())):
            w = self.transcript_layout.itemAt(i).widget()
            if isinstance(w, MessageRow):
                discard(w)
        # The bubble being streamed into was one of those rows.
        self.active_bubble = None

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
        self.add_message(WELCOME, "system")
        self.last_prompt = ""
        self.refresh_chats()

    def open_chat(self, conversation_id: int) -> None:
        if self.thread is not None:
            return
        self.conversation_id = conversation_id
        self.clear_transcript()

        rows = self.chats.messages(conversation_id)
        for m in rows:
            bubble = self.add_message(m["content"], m["role"])
            if m["role"] == "assistant" and m.get("model"):
                bubble.row.set_source(m["model"], local=True)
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
            self.set_status("Finish first", "offline")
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
        self.chats.drop_last_assistant(self.conversation_id)
        # Remove the trailing assistant turn from the transcript and history.
        for i in reversed(range(self.transcript_layout.count())):
            w = self.transcript_layout.itemAt(i).widget()
            if isinstance(w, MessageRow) and w.bubble.role == "assistant":
                discard(w)
                break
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
        self.composer.setFixedHeight(max(52, min(150, doc_height + 24)))

    def on_send(self, text: str | None = None) -> None:
        if self.thread is not None:
            return  # a turn is already running
        text = text if text is not None else self.composer.toPlainText().strip()
        if not text:
            return

        self.composer.clear()
        self.add_message(text, "user")
        self.persist("user", text)
        self.last_prompt = text
        self.start_turn(text)

    def start_turn(self, text: str) -> None:
        self.current_plan = None
        self.set_status("Routing", "thinking")
        self.send_btn.setEnabled(False)
        self.send_btn.setText("…")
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
        self.worker.finished.connect(self.on_reply_done)
        self.worker.failed.connect(self.on_reply_failed)
        self.thread.start()

    def _say_loading(self) -> None:
        if self.active_bubble is None:
            model = self.current_plan.model if self.current_plan else config.model
            self.set_status(f"Loading {model}", "thinking")

    def on_planned(self, plan) -> None:
        if getattr(self, "_closing", False):
            return
        self.current_plan = plan
        if plan.streams:
            self.set_status("Thinking", "thinking")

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
        self.refresh_sidebar()

    def on_token(self, token: str) -> None:
        if getattr(self, "_closing", False):
            return
        if self.active_bubble is None:
            if hasattr(self, "_warmup"):
                self._warmup.stop()
            self.typing.stop()
            self.typing_row.hide()
            self.set_status("Replying", "thinking")
            self.active_bubble = self.add_message("", "assistant")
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
        bar = self.scroll.verticalScrollBar()
        # only auto-follow if the user hasn't scrolled up to read something
        if bar.value() > bar.maximum() - 140:
            self.scroll_to_bottom()

    def on_reply_failed(self, message: str) -> None:
        if getattr(self, "_closing", False):
            return
        self._paint_timer.stop()
        self._flush_tokens()
        self.typing.stop()
        self.typing_row.hide()
        self.add_message(f"Something went wrong: {message}", "system")
        self.teardown_thread()
        self.set_status("Ready", "idle")

    def on_reply_done(self) -> None:
        if getattr(self, "_closing", False):
            return
        self._paint_timer.stop()
        self._flush_tokens()
        self.typing.stop()
        self.typing_row.hide()
        if self._buffer:
            self.persist(
                "assistant",
                self._buffer,
                self.current_plan.model if self.current_plan else None,
            )
        elif self.active_bubble is None and self.current_plan and self.current_plan.streams:
            self.add_message("(empty response)", "system")
        self.teardown_thread()
        self.set_status("Ready", "idle")
        self.refresh_sidebar()

    def stop_generation(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.set_status("Stopped", "idle")

    def teardown_thread(self) -> None:
        # The "Loading <model>" timer only gets cancelled by the first token,
        # and an instant reply (a task, a memory) produces none. It would then
        # fire four seconds after the pill already said Ready and drag it back
        # to Loading, for a model that was never being loaded.
        if hasattr(self, "_warmup"):
            self._warmup.stop()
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

    # ── sidebar data ─────────────────────────────────────────────────────

    def refresh_sidebar(self) -> None:
        self._fill(self.task_list, self.engine.tasks.list("pending"), "task")
        self._fill(self.mem_list, self.engine.memory.recent(5), "memory")

    def refresh_chats(self) -> None:
        while self.chat_list.count():
            discard(self.chat_list.takeAt(0).widget())

        rows = [c for c in self.chats.list(12) if c["n"] or c["id"] == self.conversation_id]
        if not rows:
            empty = QLabel("No conversations yet")
            empty.setObjectName("emptyHint")
            self.chat_list.addWidget(empty)
            return

        for c in rows:
            row = ChatRow(
                c["id"],
                c["title"],
                self.palette_,
                active=c["id"] == self.conversation_id,
            )
            row.opened.connect(self.open_chat)
            row.removed.connect(self.delete_chat)
            self.chat_list.addWidget(row)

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

    def on_task_done(self, task_id: int) -> None:
        self.engine.tasks.complete(task_id)
        self.refresh_sidebar()

    def on_task_deleted(self, task_id: int) -> None:
        self.engine.tasks.delete(task_id)
        self.refresh_sidebar()

    def on_memory_deleted(self, memory_id: int) -> None:
        self.engine.memory.delete(memory_id)
        self.refresh_sidebar()

    def closeEvent(self, event):
        self._closing = True
        self._paint_timer.stop()
        if hasattr(self, "_warmup"):
            self._warmup.stop()

        if self.worker is not None:
            # Cut the signals before cancelling. Otherwise a token or a
            # finished already in the queue is delivered to a window that
            # is half torn down, and the slot touches widgets Qt has
            # started destroying.
            for signal in (self.worker.planned, self.worker.instant,
                           self.worker.token, self.worker.finished,
                           self.worker.failed):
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


def run() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Betto")
    window = BettoWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run()
