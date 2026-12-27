"""Drive the real window through everything the product pass fixed or added.

    python tests/smoke_product.py

Each check names what used to happen. Runs against throwaway data and a
scripted model, so it touches neither ~/.betto nor Ollama.
"""

import os
import pathlib
import sys
import tempfile
import time
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = pathlib.Path(
    sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
)
sys.path.insert(0, str(ROOT))

from config import config

config.data_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-prod-"))
config.use_llm_router = False
config.files_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-prod-out-"))
config.notes_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-prod-notes-"))

# Second layer: even if something sets those back to None, "the Desktop"
# is a temporary folder as far as this process can tell.
import files as _files

_fake_desktop = pathlib.Path(tempfile.mkdtemp(prefix="betto-smoke-desktop-"))
(_fake_desktop / "BettoVault").mkdir()
_files._desktop = lambda: _fake_desktop
config.reduced_motion = False
config.start_ollama = False  # never launch a real server from a test

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import applog
import settings
from brains import llm

SCRIPT = (
    "A renamer.\n\nFILE: rename-photos.py\n```python\nfrom pathlib import Path\n\n"
    "def rename(folder):\n    return sorted(Path(folder).iterdir())\n```\n"
)


SITE = (
    "A small site.\n\nPROJECT: PianoFun\n\n"
    "FILE: index.html\n```html\n<!doctype html>\n<html lang=\"en\">\n<head>\n"
    "<title>PianoFun</title>\n<link rel=\"stylesheet\" href=\"style.css\">\n</head>\n"
    "<body>\n<h1>Pianos</h1>\n<script src=\"script.js\" defer></script>\n</body>\n</html>\n```\n\n"
    "FILE: style.css\n```css\nbody { margin: 0; }\nh1 { color: crimson; }\n```\n\n"
    "FILE: script.js\n```javascript\nconst heading = document.querySelector(\"h1\");\n"
    "heading.addEventListener(\"click\", () => heading.classList.toggle(\"on\"));\n```\n"
)


def fake_stream(messages, model=None, think=None, cancel=None, options=None):
    system = messages[0]["content"]
    if "build a website" in system:
        reply = SITE
    elif "produce a file" in system:
        reply = SCRIPT
    else:
        reply = "one two three four five six "
    for word in reply.split(" "):
        if cancel is not None and cancel.is_set():
            return
        time.sleep(0.01)
        yield word + " "


def silent_stream(messages, model=None, think=None, cancel=None, options=None):
    for _ in range(200):
        if cancel is not None and cancel.is_set():
            return
        time.sleep(0.02)
    yield "late"


online = {"up": True}
llm.stream_chat = fake_stream
llm.is_available = lambda: online["up"]
llm.list_models = lambda refresh=False: ["qwen3.5:4b-q4_K_M", "llama3.2:1b"]
llm.loaded_models = lambda: ["qwen3.5:4b-q4_K_M"]
llm.resolve_model = lambda: "qwen3.5:4b-q4_K_M"

from ui import app as ui_app  # noqa: E402
from ui.app import BettoWindow  # noqa: E402
from ui.widgets import ChatRow, FileCard, MessageRow  # noqa: E402

ui_app.OFFLINE_RETRY_MS = 150

errors: list[str] = []
applog.on_error(errors.append)
applog.install_hooks()

failed: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        failed.append(name)


app = QApplication([])


def pump(seconds: float = 0.3) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.005)


def idle(win, seconds: float = 8.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end and win.thread is not None:
        pump(0.05)
    pump(0.25)


def rows(win, kind):
    layout = win.transcript_layout
    found = [layout.itemAt(i).widget() for i in range(layout.count())]
    return [w for w in found if isinstance(w, kind) and not w.isHidden()]


try:
    win = BettoWindow()
    win.show()
    pump(0.8)

    print("[brand]")
    check("window carries the Betto icon", not win.windowIcon().isNull())
    sizes = sorted(s.width() for s in win.windowIcon().availableSizes())
    check("icon has taskbar and tile sizes", 16 in sizes and 256 in sizes, str(sizes))
    check("header shows the logo wordmark", win.wordmark.sizeHint().width() > 100)

    print("[send button]")
    win.composer.setPlainText("hello there")
    QTest.mouseClick(win.send_btn, Qt.MouseButton.LeftButton)
    pump(0.2)
    check("clicking Send sends (it did nothing; only Enter worked)",
          len(rows(win, MessageRow)) >= 1)
    idle(win)

    print("[hover does not move the transcript]")
    row = rows(win, MessageRow)[-1]
    resting = row.sizeHint().height()
    row.enterEvent(None) if False else [w.show() for w in row._hover_widgets]
    pump(0.05)
    check("row height is the same at rest and on hover",
          row.sizeHint().height() == resting,
          f"{resting} -> {row.sizeHint().height()}")

    print("[retry belongs to the last model reply only]")
    win.on_send("and another thing")
    idle(win)
    replies = [r for r in rows(win, MessageRow) if r.role == "assistant"]
    check("two replies on screen", len(replies) == 2, str(len(replies)))
    check("only the newest offers Retry",
          [r._can_retry for r in replies] == [False, True],
          str([r._can_retry for r in replies]))
    win.on_send("add task buy solder")
    idle(win)
    replies = [r for r in rows(win, MessageRow) if r.role == "assistant"]
    check("a built-in reply offers no Retry", not any(r._can_retry for r in replies))
    before = len(win.engine.tasks.list("pending"))
    win.regenerate()
    idle(win)
    check("Ctrl+R after 'add task' does not add it twice",
          len(win.engine.tasks.list("pending")) == before)

    print("[file cards stay with their conversation]")
    win.on_send("write a python script that renames every photo in a folder")
    idle(win)
    check("a file card appears", len(rows(win, FileCard)) == 1, str(len(rows(win, FileCard))))
    win.new_chat()
    pump(0.3)
    check("and is gone from the next conversation", len(rows(win, FileCard)) == 0)

    print("[a website becomes a project]")
    import files as files_module
    launched = []
    real_popen, real_browser = files_module.subprocess.Popen, files_module.webbrowser.open
    win.on_send("make me an interactive website about pianos")
    idle(win, 15)
    # Stubbed only now: the turn itself runs Node to check the JavaScript,
    # and that needs the real Popen.
    files_module.subprocess.Popen = lambda command, **kw: launched.append(command)
    files_module.webbrowser.open = lambda url: launched.append(["browser", url])
    cards = rows(win, FileCard)
    check("one card for the whole site", len(cards) == 1, str(len(cards)))
    if cards:
        card = cards[0]
        project = card.written
        check("it is a folder named for the site",
              project.is_project and project.name == "piano-fun", project.name)
        check("holding all three files",
              project.listing == ["index.html", "style.css", "script.js"],
              str(project.listing))
        check("the card names the folder and lists the files",
              card.name_label.text() == "piano-fun/" and "style.css" in card.meta_label.text(),
              card.meta_label.text())
        check("it offers a preview", card.preview_btn is not None)
        card.preview_btn.click()
        pump(0.1)
        check("Preview opens index.html in the browser",
              launched and launched[-1][0] == "browser"
              and launched[-1][1].endswith("piano-fun/index.html"), str(launched[-1:]))
        card.open_btn.click()
        pump(0.1)
        check("Open hands the editor the folder, not one file",
              pathlib.Path(launched[-1][-1]) == project.path, str(launched[-1:]))
        reply = [r for r in rows(win, MessageRow) if r.role == "assistant"][-1].bubble.text()
        check("the reply says what was made and that it was checked",
              "Made **piano-fun/**" in reply and "Checked" in reply, reply[-160:])
        check("the marker lines are gone from the bubble",
              "PROJECT:" not in reply and "FILE:" not in reply)
        pump(0.2)
        names = [win.file_list.itemAt(i).widget()._name
                 for i in range(win.file_list.count())
                 if hasattr(win.file_list.itemAt(i).widget(), "_name")]
        check("the sidebar lists the project", "piano-fun/" in names, str(names))
    files_module.subprocess.Popen, files_module.webbrowser.open = real_popen, real_browser
    win.new_chat()
    pump(0.3)

    print("[stop before the first word]")
    llm.stream_chat = silent_stream
    win.on_send("tell me a story")
    pump(0.3)
    win.stop_generation()
    idle(win)
    texts = [r.bubble.text() for r in rows(win, MessageRow)]
    check("no 'returned nothing' message after Stop",
          not any("returned nothing" in t or "empty response" in t for t in texts),
          str(texts))
    llm.stream_chat = fake_stream

    print("[theme toggled twice inside one fade]")
    errors.clear()
    start_theme = config.theme
    win.toggle_theme()
    pump(0.04)
    win.toggle_theme()
    pump(0.6)
    check("no errors (17 RuntimeErrors before; fatal in the real app)",
          not errors, errors[0] if errors else "")
    check("ends on the theme it started on", config.theme == start_theme)

    print("[settings survive]")
    win.toggle_theme()
    pump(0.4)
    saved = settings.path().read_text(encoding="utf-8")
    check("theme written to settings.json", '"theme": "dark"' in saved, saved)
    win.toggle_theme()
    pump(0.4)

    print("[reopened conversation]")
    cid = win.chats.create("from last week")
    for role, text, model, when in (
        ("user", "what is a servo", None, "2026-11-01T09:15:00"),
        ("assistant", "A motor with feedback.", "qwen3.5:4b-q4_K_M", "2026-11-01T09:15:30"),
    ):
        win.chats.db.write(
            "INSERT INTO messages (conversation_id, role, content, model, created) "
            "VALUES (?, ?, ?, ?, ?)", (cid, role, text, model, when))
    win.open_chat(cid)
    pump(0.3)
    stamp = rows(win, MessageRow)[0].time_label.text()
    check("shows when it was said, not when it was reopened",
          stamp == "01 Nov, 09:15", stamp)
    check("its last reply offers Retry", rows(win, MessageRow)[-1]._can_retry)

    print("[save the conversation]")
    win.save_chat()
    pump(0.3)
    cards = rows(win, FileCard)
    check("a note is written and shown", len(cards) == 1 and cards[0].written.is_note)
    if cards:
        body = cards[0].written.path.read_text(encoding="utf-8")
        check("the note holds the conversation",
              body.startswith("# from last week") and "A motor with feedback." in body)
        check("it went to the notes folder",
              cards[0].written.path.parent == config.notes_dir.resolve())

    print("[delete needs a second press]")
    win.refresh_chats(force=True)
    pump(0.2)
    target = win._chat_rows[cid]
    target.del_btn.click()
    pump(0.1)
    check("first press arms, deletes nothing",
          target.del_btn.armed and win.chats.exists(cid))
    target.del_btn.click()
    pump(0.3)
    # By title, not by id: SQLite hands a deleted row's id to the next one
    # created, and deleting the open conversation starts a fresh one.
    check("second press deletes", win.chats.title(cid) != "from last week")

    print("[keyboard]")
    other = win.chats.create("keyboard target")
    win.chats.add_message(other, "user", "reach me with Tab")
    win.refresh_chats(force=True)
    pump(0.2)
    krow = win._chat_rows[other]
    check("a conversation row can take focus",
          krow.focusPolicy() == Qt.FocusPolicy.StrongFocus)
    QTest.keyClick(krow, Qt.Key.Key_Return)
    pump(0.3)
    check("Enter opens it", win.conversation_id == other)

    print("[a full sidebar does not stretch the window]")
    for i in range(16):
        c = win.chats.create(f"conversation number {i}")
        win.chats.add_message(c, "user", "x")
        win.engine.tasks.add(f"task number {i}")
        win.engine.memory.save(f"fact number {i}")
    win.refresh_chats(force=True)
    win.refresh_sidebar()
    pump(0.3)
    check("minimum height fits a laptop screen (was 1792px)",
          win.minimumSizeHint().height() < 700, str(win.minimumSizeHint().height()))
    check("side panel keeps its designed width",
          win.sidebar.width() == ui_app.SIDEBAR_WIDTH, str(win.sidebar.width()))
    widest = max(r.width() for r in win._chat_rows.values())
    check("rows fit inside it", widest <= ui_app.SIDEBAR_WIDTH, str(widest))

    print("[sidebar buttons are journalled]")
    task = win.engine.tasks.list("pending")[0]
    win.on_task_done(task["id"])
    check("ticking a task off with the mouse is recorded",
          "completed task" in win.engine.journal.recent(1)[0].summary)

    print("[Ollama goes away and comes back]")
    online["up"] = False
    win.check_backend()
    pump(0.6)
    check("pill says offline and offers a retry",
          "offline" in win.status.text().lower() and "retry" in win.status.text().lower(),
          win.status.text())
    told = [r.bubble.text() for r in rows(win, MessageRow) if "Can't reach Ollama" in r.bubble.text()]
    pump(0.8)  # several retry ticks
    again = [r.bubble.text() for r in rows(win, MessageRow) if "Can't reach Ollama" in r.bubble.text()]
    check("said once, not once per retry", len(told) == 1 and len(again) == 1,
          f"{len(told)} then {len(again)}")
    online["up"] = True
    pump(1.0)
    check("recovers on its own, without a restart", win.status.text() == "Ready",
          win.status.text())

    print("[window state]")
    win.resize(900, 640)
    pump(0.1)
    errors.clear()
    win.close()
    pump(0.4)
    check("closed without errors", not errors, errors[0] if errors else "")
    check("size remembered", (config.window or {}).get("w") == 900, str(config.window))

except Exception:
    traceback.print_exc()
    failed.append("crashed")

print()
print("ALL CLEAR" if not failed else f"{len(failed)} FAILED: {failed}")
sys.exit(1 if failed else 0)
