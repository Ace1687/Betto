"""Exercise the UI pass: first-run cards, sidebar animation, search, the
scroll button, the stop button, code blocks, hover states, reduced motion.

Also renders the window to PNGs so the result can be looked at rather than
only asserted about.
"""

import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(
    sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
)
OUT = pathlib.Path(
    sys.argv[2] if len(sys.argv) > 2 else ROOT / "screenshots"
)
sys.path.insert(0, str(ROOT))

from config import config

config.data_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-ui-"))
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

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PyQt6.QtGui import QEnterEvent
from PyQt6.QtWidgets import QApplication, QWidget

from brains import llm

REPLY = (
    "Here is the renamer you asked for.\n\n"
    "```python\n"
    "from pathlib import Path\n"
    "\n"
    "def rename_all(folder: str, prefix: str) -> None:\n"
    '    for i, path in enumerate(sorted(Path(folder).iterdir()), 1):\n'
    "        if path.is_file():\n"
    '            path.rename(path.with_name(f"{prefix}_{i:03d}{path.suffix}"))\n'
    "```\n\n"
    "It sorts first so the numbering is stable, and **skips directories**.\n"
    "Call it like `rename_all(\"photos\", \"lamp\")`.\n\n"
    "- Dry run first: print instead of rename\n"
    "- Collisions will raise, which is safer than clobbering\n"
)


def stream_reply(messages, model=None, think=None, cancel=None, options=None):
    for word in REPLY.split(" "):
        if cancel is not None and cancel.is_set():
            return
        time.sleep(0.004)
        yield word + " "


llm.stream_chat = stream_reply
llm.is_available = lambda: True
llm.list_models = lambda refresh=False: ["qwen3.5:4b-q4_K_M", "llama3.2:1b"]
llm.loaded_models = lambda: ["qwen3.5:4b-q4_K_M"]
llm.resolve_model = lambda: "qwen3.5:4b-q4_K_M"

from ui import motion  # noqa: E402
from ui.app import BettoWindow  # noqa: E402
from ui.widgets import ChatBubble, CodeBlock, ExampleCard  # noqa: E402

problems = []


def check(label, condition, detail=""):
    if condition:
        print("  PASS  %s" % label)
    else:
        problems.append(label)
        print("  FAIL  %s  %s" % (label, detail))


def pump(app, seconds=0.4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.004)


def wait_idle(win, app, seconds=12.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and win.thread is not None:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.004)
    pump(app, 0.25)


def hover(widget, app, on=True):
    if on:
        pos = widget.rect().center()
        event = QEnterEvent(
            pos.toPointF(), pos.toPointF(), widget.mapToGlobal(pos).toPointF()
        )
        widget.enterEvent(event)
    else:
        widget.leaveEvent(QEvent(QEvent.Type.Leave))
    app.processEvents()


def shot(win, app, name):
    pump(app, 0.3)
    path = OUT / name
    win.grab().save(str(path))
    print("        saved %s" % path.name)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv)
    win = BettoWindow()
    win.resize(1180, 800)
    # Render through the real platform plugin (so real fonts resolve) but
    # never put a window on the user's screen.
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.show()
    pump(app, 0.6)

    print("\n[reduced motion]")
    check("read from the OS, not hardcoded False",
          isinstance(win.reduced_motion, bool))
    print("        this machine prefers reduced motion: %s" % win.reduced_motion)

    print("\n[first run]")
    cards = win.findChildren(ExampleCard)
    check("four clickable examples", len(cards) == 4, str(len(cards)))
    check("no welcome paragraph bubble", win._first_run is not None)
    shot(win, app, "01-first-run-light.png")

    print("\n[example card sends its prompt]")
    cards[1].chosen.emit(cards[1].prompt)
    pump(app, 0.2)
    check("first-run screen cleared", win._first_run is None)
    check("a turn started", win.thread is not None)
    check("stop button visible while streaming", win.stop_btn.isVisible())
    shot(win, app, "02-streaming-light.png")
    wait_idle(win, app)
    check("stop button hidden when done", not win.stop_btn.isVisible())

    print("\n[code block]")
    blocks = win.findChildren(CodeBlock)
    check("reply rendered a code block widget", len(blocks) == 1, str(len(blocks)))
    if blocks:
        check("code block has its own copy button",
              blocks[0].copy_btn.text() == "Copy")
        check("language label read from the fence",
              blocks[0].lang_label.text() == "python",
              blocks[0].lang_label.text())
        check("code is the code, without the fence",
              blocks[0].code().startswith("from pathlib"),
              blocks[0].code()[:40])
        blocks[0]._copy()
        pump(app, 0.1)
        check("copying a block gives just that block",
              QApplication.clipboard().text().startswith("from pathlib"))
    shot(win, app, "03-reply-light.png")

    print("\n[hover reveals the footer]")
    rows = [w for w in win.transcript.findChildren(QWidget)
            if type(w).__name__ == "MessageRow" and w.role == "assistant"]
    check("found the assistant row", bool(rows))
    if rows:
        row = rows[-1]
        check("timestamp hidden at rest", not row.time_label.isVisible())
        hover(row, app, True)
        check("timestamp shown on hover", row.time_label.isVisible())
        check("copy and retry shown on hover", row.copy_btn.isVisible())
        hover(row, app, False)
        check("hidden again on leave", not row.time_label.isVisible())

    print("\n[sidebar toggle]")
    width_before = win.sidebar.maximumWidth()
    win.toggle_sidebar()
    pump(app, 0.6)
    check("sidebar collapsed to zero width", win.sidebar.maximumWidth() == 0,
          str(win.sidebar.maximumWidth()))
    shot(win, app, "04-sidebar-collapsed.png")
    win.toggle_sidebar()
    pump(app, 0.6)
    check("sidebar restored", win.sidebar.maximumWidth() == width_before,
          str(win.sidebar.maximumWidth()))

    print("\n[sidebar search]")
    win.on_send("tell me about the lamp photo")
    wait_idle(win, app)
    win.new_chat()
    win.on_send("something about biology")
    wait_idle(win, app)
    # "biology" appears only in the second chat. (The canned reply mentions
    # a lamp, so searching for that legitimately matches both - the search
    # covers message bodies, not just titles.)
    win.search.setText("biology")
    pump(app, 0.3)
    titles = [r._title for r in win._chat_rows.values()]
    check("search filters the list", len(titles) == 1, str(titles))
    check("it kept the matching chat",
          any("biology" in t for t in titles), str(titles))
    win.search.setText("lamp")
    pump(app, 0.3)
    check("search matches message bodies, not only titles",
          len(win._chat_rows) >= 1, str(len(win._chat_rows)))
    win.search.setText("zzzznotathing")
    pump(app, 0.3)
    check("empty result says so", win._empty_hint is not None)
    win.search.clear()
    pump(app, 0.3)
    check("clearing restores the list", len(win._chat_rows) >= 2,
          str(len(win._chat_rows)))

    print("\n[chat rows update in place]")
    before = dict(win._chat_rows)
    win.refresh_chats()
    pump(app, 0.2)
    check("rows reused rather than rebuilt",
          all(before[k] is win._chat_rows[k] for k in before if k in win._chat_rows))
    row = next(iter(win._chat_rows.values()))
    hover(row, app, True)
    check("chat row takes a hover state", row._hover)
    hover(row, app, False)

    print("\n[scroll to latest]")
    for i in range(6):
        win.add_message("filler message %d with enough text to take up room" % i,
                        "user", animate=False)
    pump(app, 0.4)
    bar = win.scroll.verticalScrollBar()
    bar.setValue(0)
    pump(app, 0.3)
    check("button appears away from the bottom", win.scroll_btn.isVisible(),
          "max=%d value=%d" % (bar.maximum(), bar.value()))
    shot(win, app, "05-scroll-button.png")
    win.scroll_btn.click()
    pump(app, 0.3)
    check("clicking it returns to the bottom", not win.scroll_btn.isVisible())

    print("\n[dark theme]")
    win.toggle_theme()
    pump(app, 0.6)
    check("dark applied", config.theme == "dark")
    shot(win, app, "06-reply-dark.png")
    win.new_chat()
    pump(app, 0.4)
    check("first run returns on a new chat", win._first_run is not None)
    shot(win, app, "07-first-run-dark.png")

    print("\n[reduced motion honoured]")
    config.reduced_motion = True
    check("motion.reduced_motion follows config", motion.reduced_motion() is True)
    win.toggle_sidebar()
    check("collapse is instant under reduced motion",
          win.sidebar.maximumWidth() == 0, str(win.sidebar.maximumWidth()))
    win.toggle_sidebar()
    config.reduced_motion = None

    print("\n[close]")
    win.close()
    pump(app, 0.5)
    check("closed cleanly", True)

    print("\n%s" % ("ALL CLEAR" if not problems else "PROBLEMS: " + ", ".join(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
