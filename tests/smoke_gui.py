"""Drive the real window offscreen: build it, send messages, switch theme,
start a turn, stop it, retry, delete chats, close. Catches the Qt lifecycle
faults that unit tests cannot see.

Run with QT_QPA_PLATFORM=offscreen.
"""

import pathlib
import sys
import tempfile
import threading
import traceback

ROOT = pathlib.Path(
    sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
)
sys.path.insert(0, str(ROOT))

from config import config

config.data_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-gui-"))
config.use_llm_router = False
# Writing files is a real side effect: redirect it, or a smoke run
# drops scripts on the actual Desktop.
config.files_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-out-"))
config.notes_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-notes-"))

# Second layer: even if something sets those back to None, "the Desktop"
# is a temporary folder as far as this process can tell.
import files as _files

_fake_desktop = pathlib.Path(tempfile.mkdtemp(prefix="betto-smoke-desktop-"))
(_fake_desktop / "BettoVault").mkdir()
_files._desktop = lambda: _fake_desktop

import time

from PyQt6.QtCore import QCoreApplication, QEvent, QTimer
from PyQt6.QtWidgets import QApplication, QWidget

from brains import llm

# No network: a scripted stream, slow enough that a turn is still running
# when we poke at it.
_stop = threading.Event()


def fake_stream(messages, model=None, think=None, cancel=None, options=None):
    # Paced like a real CPU reply, so a turn is genuinely still in flight
    # when the test pokes at it.
    import time as _t
    for i in range(60):
        if cancel is not None and cancel.is_set():
            return
        _t.sleep(0.03)
        yield "token%d " % i


llm.stream_chat = fake_stream
llm.is_available = lambda: True
llm.list_models = lambda refresh=False: ["qwen3.5:4b-q4_K_M", "llama3.2:1b"]
llm.loaded_models = lambda: ["qwen3.5:4b-q4_K_M"]
llm.resolve_model = lambda: "qwen3.5:4b-q4_K_M"

from ui.app import BettoWindow, discard  # noqa: E402

def pump(app, seconds=0.6):
    """Spin the event loop for real time, flushing deferred deletes.

    processEvents() alone does not run DeferredDelete events, and a tight
    processEvents loop never yields to the worker thread.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.005)


def wait_idle(win, app, seconds=8.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and win.thread is not None:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.005)
    pump(app, 0.2)


problems = []


def check(label, condition, detail=""):
    if condition:
        print("  PASS  %s" % label)
    else:
        problems.append(label)
        print("  FAIL  %s  %s" % (label, detail))


def top_level_strays(win):
    """Widgets that escaped into their own window - the orphan bug."""
    return [
        w for w in QApplication.topLevelWidgets()
        if w is not win and isinstance(w, QWidget) and w.isVisible()
    ]


def main():
    app = QApplication(sys.argv)
    win = BettoWindow()
    win.show()
    app.processEvents()

    print("\n[build]")
    check("window builds", win.isVisible())
    check("welcome message present", win.transcript_layout.count() >= 3)

    print("\n[theme]")
    for name in ("dark", "light", "dark"):
        win.apply_theme(name)
        app.processEvents()
    check("theme switches without error", config.theme == "dark")
    win.apply_theme("light")

    print("\n[instant intents]")
    win.on_send("add task finish accounting revision")
    wait_idle(win, app)
    check("task was created", len(win.engine.tasks.list("pending")) == 1,
          str(win.engine.tasks.list("pending")))
    check("turn finished", win.thread is None)

    win.on_send("remember my biology exam is worth 40 percent")
    wait_idle(win, app)
    check("memory was saved", len(win.engine.memory.recent(5)) == 1)

    print("\n[streaming turn, then Stop]")
    win.on_send("tell me something long")
    pump(app, 0.15)
    check("a turn is running", win.thread is not None)
    win.stop_generation()
    wait_idle(win, app)
    check("turn tore down after Stop", win.thread is None)
    roles = [m["role"] for m in win.engine.history[1:]]
    check("history alternates after Stop",
          all(a != b for a, b in zip(roles, roles[1:])), str(roles))

    print("\n[retry]")
    win.regenerate()
    wait_idle(win, app)
    check("retry completed", win.thread is None)
    users = [m["content"] for m in win.engine.history if m["role"] == "user"]
    check("retry did not duplicate the prompt",
          len(users) == len(set(users)), str(users))

    print("\n[orphan windows]")
    win.new_chat()
    app.processEvents()
    win.on_send("one")
    wait_idle(win, app)
    before = len(QApplication.topLevelWidgets())
    for _ in range(3):
        win.new_chat()
        app.processEvents()
    win.refresh_chats()
    win.refresh_sidebar()
    pump(app, 1.0)
    strays = top_level_strays(win)
    check("no widget escaped into its own window", not strays, str(strays))
    check("top-level widget count is not growing",
          len(QApplication.topLevelWidgets()) <= before + 2,
          "%d -> %d" % (before, len(QApplication.topLevelWidgets())))

    print("\n[chat list]")
    rows = win.chats.list(20)
    check("conversations persisted", len(rows) >= 1, str(len(rows)))
    first = rows[0]["id"]
    win.open_chat(first)
    app.processEvents()
    check("opening a chat rebuilds history",
          win.engine.history[0]["role"] == "system")
    win.delete_chat(first)
    app.processEvents()
    check("deleting a chat is safe", True)

    print("\n[delete the open chat mid-turn]")
    win.on_send("another long one")
    pump(app, 0.15)
    open_id = win.conversation_id
    check("turn running", win.thread is not None)
    win.delete_chat(open_id)
    app.processEvents()
    check("refused to delete the chat being written to",
          win.chats.exists(open_id))
    win.stop_generation()
    wait_idle(win, app)

    print("\n[copy button outliving its row]")
    bubble = win.add_message("something to copy", "assistant")
    app.processEvents()
    bubble.row._copy()
    win.clear_transcript()
    wait_idle(win, app)
    check("copy timer did not touch a deleted row", True)

    print("\n[close]")
    win.on_send("one more")
    app.processEvents()
    win.close()
    pump(app, 1.0)
    check("closed with a turn in flight", True)

    QTimer.singleShot(0, app.quit)
    app.exec()

    print("\n%s" % ("ALL CLEAR" if not problems else "PROBLEMS: " + ", ".join(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
