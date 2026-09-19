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
from ui import icons
from ui.theme import PALETTES, SPACE, stylesheet
from ui.widgets import ChatBubble, ListRow, MessageRow, TypingIndicator

AUTO_LABEL = "Auto"

WELCOME = (
    "Betto is ready. Ask anything, or try “add task finish accounting revision”, "
    "“remember my exam is on the 14th”, or “search latest Ollama models”.\n\n"
    "The model picker is on Auto: Betto reads each message and chooses the "
    "brain itself — a coding model for code, a faster one for short replies. "
    "Pick a specific model to override it."
)


class ReplyWorker(QObject):
    """Runs one model reply on a background thread."""

    token = pyqtSignal(str)
    finished = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, engine: Engine, intent: str, text: str, model: str | None = None):
        super().__init__()
        self.engine = engine
        self.intent = intent
        self.text = text
        self.model = model
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            for tok in self.engine.stream_reply(self.intent, self.text, self.model):
                if self._cancelled:
                    break
                self.token.emit(tok)
        except Exception as exc:  # surfaced in the transcript, never swallowed
            self.failed.emit(str(exc))
            return
        self.finished.emit()


class BettoWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.engine = Engine()
        self.palette_ = PALETTES[config.theme]
        self.reduced_motion = False
        self.thread: QThread | None = None
        self.worker: ReplyWorker | None = None
        self.active_bubble: ChatBubble | None = None
        self._buffer = ""

        self.setObjectName("root")
        self.setWindowTitle("Betto")
        self.resize(1080, 740)
        self.setMinimumSize(560, 480)

        self._build()
        self._shortcuts()
        self.apply_theme(config.theme)

        self.add_message(WELCOME, "system")
        self.refresh_sidebar()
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
        self.theme_btn.setIcon(
            icons.icon("sun" if name == "dark" else "moon", p.text_muted, 19)
        )
        self.clear_btn.setIcon(icons.icon("clear", p.text_muted, 19))
        self.send_btn.setIcon(icons.icon("send", p.on_primary, 17))

        for row in (self.task_heading, self.mem_heading):
            row._glyph.setPixmap(
                icons.icon(row._icon_name, p.text_muted, 16).pixmap(16, 16)
            )

        self.typing.apply_palette(p)
        for i in range(self.transcript_layout.count()):
            item = self.transcript_layout.itemAt(i).widget()
            if isinstance(item, MessageRow):
                item.bubble.apply_palette(p)

        self.refresh_sidebar()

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
        if llm.is_available():
            requested = config.model
            models = llm.list_models()
            resolved = llm.resolve_model()
            self.model_box.blockSignals(True)
            self.model_box.clear()
            self.model_box.addItem(AUTO_LABEL)
            self.model_box.addItems(models or [config.model])
            self.model_box.setCurrentText(
                AUTO_LABEL if config.auto_model else config.model
            )
            self.model_box.blockSignals(False)
            self.set_status("Ready", "idle")
            if resolved and resolved != requested:
                self.add_message(
                    f"“{requested}” isn't installed — using {resolved} instead. "
                    "Pick another from the model menu any time.",
                    "system",
                )
        else:
            self.model_box.blockSignals(True)
            self.model_box.clear()
            self.model_box.addItem(config.model)
            self.model_box.blockSignals(False)
            self.set_status("Ollama offline", "offline")
            self.add_message(
                "Can't reach Ollama at "
                f"{config.ollama_url}. Start it with `ollama serve`, then press Ctrl+R.",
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

    def clear_chat(self) -> None:
        for i in reversed(range(self.transcript_layout.count())):
            w = self.transcript_layout.itemAt(i).widget()
            if isinstance(w, MessageRow):
                w.setParent(None)
        self.engine.clear_history()
        self.add_message("Conversation cleared.", "system")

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

    def on_send(self) -> None:
        if self.thread is not None:
            return  # a reply is already streaming
        text = self.composer.toPlainText().strip()
        if not text:
            return

        self.composer.clear()
        self.add_message(text, "user")

        # Routing can take a couple of seconds when the classifier runs, so
        # say what's happening rather than leaving the window still.
        self.set_status("Routing", "thinking")
        QApplication.processEvents()
        plan = self.engine.plan(text)

        if not plan.streams:
            reply = self.engine.handle_instant(plan.intent, text)
            self.add_message(reply, "assistant")
            self.refresh_sidebar()
            self.set_status("Ready", "idle")
            return

        if not llm.is_available():
            self.add_message(
                f"Ollama isn't reachable at {config.ollama_url}. Start it and try again.",
                "system",
            )
            self.set_status("Ollama offline", "offline")
            return

        self.start_reply(plan, text)

    def start_reply(self, plan, text: str) -> None:
        self.current_plan = plan
        self.set_status("Thinking", "thinking")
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
        self._warmup.timeout.connect(
            lambda: self.active_bubble is None
            and self.set_status(f"Loading {plan.model}", "thinking")
        )
        self._warmup.start(4000)

        self._buffer = ""
        self.active_bubble = None

        self.thread = QThread(self)
        self.worker = ReplyWorker(self.engine, plan.intent, text, plan.model)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.token.connect(self.on_token)
        self.worker.finished.connect(self.on_reply_done)
        self.worker.failed.connect(self.on_reply_failed)
        self.thread.start()

    def on_token(self, token: str) -> None:
        if self.active_bubble is None:
            if hasattr(self, "_warmup"):
                self._warmup.stop()
            self.typing.stop()
            self.typing_row.hide()
            self.set_status("Replying", "thinking")
            self.active_bubble = self.add_message("", "assistant")
            plan = getattr(self, "current_plan", None)
            if plan is not None:
                # Local until a cloud brain exists; the flag is already threaded
                # through so a fallback only has to pass local=False.
                self.active_bubble.row.set_source(
                    plan.model, local=True, detail=f"{plan.kind} · {plan.why}"
                )
        self._buffer += token
        self.active_bubble.set_text(self._buffer)
        bar = self.scroll.verticalScrollBar()
        # only auto-follow if the user hasn't scrolled up to read something
        if bar.value() > bar.maximum() - 140:
            self.scroll_to_bottom()

    def on_reply_failed(self, message: str) -> None:
        self.typing.stop()
        self.typing_row.hide()
        self.add_message(f"Something went wrong: {message}", "system")
        self.teardown_thread()
        self.set_status("Ready", "idle")

    def on_reply_done(self) -> None:
        self.typing.stop()
        self.typing_row.hide()
        if self.active_bubble is None:
            self.add_message("(empty response)", "system")
        self.teardown_thread()
        self.set_status("Ready", "idle")
        self.refresh_sidebar()

    def stop_generation(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.set_status("Stopped", "idle")

    def teardown_thread(self) -> None:
        if self.thread is not None:
            self.thread.quit()
            self.thread.wait(2000)
            self.thread.deleteLater()
        self.thread = None
        self.worker = None
        self.active_bubble = None
        self.send_btn.setEnabled(True)
        self.send_btn.setText("Send")

    # ── sidebar data ─────────────────────────────────────────────────────

    def refresh_sidebar(self) -> None:
        self._fill(self.task_list, self.engine.tasks.list("pending"), "task")
        self._fill(self.mem_list, self.engine.memory.recent(6), "memory")

    def _fill(self, layout: QVBoxLayout, items: list[dict], kind: str) -> None:
        while layout.count():
            w = layout.takeAt(0).widget()
            if w:
                w.setParent(None)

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
        if self.worker is not None:
            self.worker.cancel()
        self.teardown_thread()
        super().closeEvent(event)


def run() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("Betto")
    window = BettoWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run()
