"""The file feature, driven through the real window.

Everything is redirected to temporary folders, and the editor launch is
replaced with a recorder - this must never actually open an editor or write
to the Desktop.

    set QT_QPA_PLATFORM=offscreen
    python tests/smoke_files.py
"""

import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(
    sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent
)
sys.path.insert(0, str(ROOT))

from config import config

WORK = pathlib.Path(tempfile.mkdtemp(prefix="betto-fsmoke-"))
config.data_dir = WORK / "data"
config.files_dir = WORK / "out"
config.notes_dir = WORK / "notes"

# Second layer: even if something sets those back to None, "the Desktop"
# is a temporary folder as far as this process can tell.
import files as _files

_fake_desktop = pathlib.Path(tempfile.mkdtemp(prefix="betto-smoke-desktop-"))
(_fake_desktop / "BettoVault").mkdir()
_files._desktop = lambda: _fake_desktop
config.use_llm_router = False

from PyQt6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import files  # noqa: E402
from brains import llm  # noqa: E402

REPLY = {"text": ""}


def fake_stream(messages, model=None, think=None, cancel=None, options=None):
    for word in REPLY["text"].split(" "):
        if cancel is not None and cancel.is_set():
            return
        time.sleep(0.003)
        yield word + " "


llm.stream_chat = fake_stream
llm.is_available = lambda: True
llm.list_models = lambda refresh=False: ["qwen3.5:4b-q4_K_M"]
llm.loaded_models = lambda: ["qwen3.5:4b-q4_K_M"]
llm.resolve_model = lambda: "qwen3.5:4b-q4_K_M"

# Never launch anything. Record the call instead.
LAUNCHED: list[str] = []
files.open_file = lambda path: (LAUNCHED.append(("open", str(path))), "Opened")[1]
files.reveal = lambda path: (LAUNCHED.append(("reveal", str(path))), "Shown")[1]

from ui.app import BettoWindow  # noqa: E402
from ui.widgets import CodeBlock, FileCard, FileRow  # noqa: E402

problems = []


def check(label, condition, detail=""):
    if condition:
        print("  PASS  %s" % label)
    else:
        problems.append(label)
        print("  FAIL  %s  %s" % (label, detail))


def pump(app, seconds=0.3):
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


def cards(win):
    return win.transcript.findChildren(FileCard)


def out_files():
    return sorted(p.name for p in (WORK / "out").glob("*")) if (WORK / "out").exists() else []


def note_files():
    return sorted(p.name for p in (WORK / "notes").glob("*")) if (WORK / "notes").exists() else []


def main():
    app = QApplication(sys.argv)
    win = BettoWindow()
    win.resize(1180, 800)
    win.show()
    pump(app, 0.5)

    print("\n[a script]")
    REPLY["text"] = (
        "A renamer.\n\nFILE: renamer.py\n```python\nfrom pathlib import Path\n\n"
        "def rename_all(folder):\n    for p in Path(folder).iterdir():\n"
        "        print(p)\n```"
    )
    win.on_send("write a python script that renames every file in a folder")
    wait_idle(win, app)
    check("routed to the file intent",
          win.current_plan and win.current_plan.intent == "file",
          win.current_plan.intent if win.current_plan else "none")
    check("the file exists on disk", "renamer.py" in out_files(), str(out_files()))
    check("a file card appeared", len(cards(win)) == 1, str(len(cards(win))))
    check("it went to the files folder, not the notes folder", note_files() == [])
    bubbles = [b for b in win.transcript.findChildren(type(win.add_message("", "system")))]
    check("the FILE: marker was taken out of the bubble",
          all("FILE:" not in b.text() for b in bubbles),
          [b.text()[:40] for b in bubbles if "FILE:" in b.text()])

    print("\n[open and reveal go through files.py, never the shell]")
    LAUNCHED.clear()
    card = cards(win)[0]
    card.open_btn.click()
    pump(app, 0.2)
    check("Open asked files.open_file", LAUNCHED and LAUNCHED[0][0] == "open",
          str(LAUNCHED))
    card.folder_btn.click()
    pump(app, 0.2)
    check("Folder asked files.reveal", any(k == "reveal" for k, _ in LAUNCHED),
          str(LAUNCHED))

    print("\n[sidebar]")
    rows = win.sidebar.findChildren(FileRow)
    check("the file is listed in the sidebar", len(rows) >= 1, str(len(rows)))
    if rows:
        LAUNCHED.clear()
        rows[0].open_requested.emit(rows[0].written)
        pump(app, 0.2)
        check("clicking a sidebar row opens it", bool(LAUNCHED), str(LAUNCHED))

    print("\n[a note goes to the vault folder]")
    REPLY["text"] = (
        "Notes.\n\nFILE: servo-motors.md\n```markdown\n# Servo motors\n\n"
        "They rotate to an angle.\n```"
    )
    win.on_send("write me a note about servo motors")
    wait_idle(win, app)
    check("the note went to the notes folder",
          "servo-motors.md" in note_files(), str(note_files()))
    check("and not to the files folder",
          "servo-motors.md" not in out_files(), str(out_files()))

    print("\n[a .bat is refused, out loud]")
    before = out_files()
    REPLY["text"] = "FILE: cleanup.bat\n```\ndel *.tmp\ndel *.log\n```"
    win.on_send("write me a cleanup script file")
    wait_idle(win, app)
    check("nothing new was written", out_files() == before, str(out_files()))
    last = win.engine.history[-1]["content"]
    check("the refusal is in the reply", "Not written" in last, last[-90:])

    print("\n[Stop mid-reply writes nothing]")
    before = out_files()
    REPLY["text"] = (
        "FILE: slow.py\n```python\n"
        + "\n".join(
            "print(%d)  # padding so the stream is still running" % i
            for i in range(400)
        )
        + "\n```"
    )
    win.on_send("write a script file that counts")
    pump(app, 0.2)
    check("a turn is running", win.thread is not None)
    win.stop_generation()
    wait_idle(win, app)
    check("no file was left behind", out_files() == before, str(out_files()))

    print("\n[the Save button on any code block]")
    REPLY["text"] = "Just chatting.\n\n```python\nx = 1\ny = 2\nprint(x + y)\n```"
    win.on_send("show me an example")
    wait_idle(win, app)
    cards_before_save = len(cards(win))
    check("no file written for an ordinary reply",
          out_files() == before, str(out_files()))
    blocks = win.transcript.findChildren(CodeBlock)
    check("the block has a Save button", blocks and blocks[-1].save_btn.text() == "Save")
    if blocks:
        before = out_files()
        blocks[-1].save_btn.click()
        pump(app, 0.4)
        check("Save wrote a file", out_files() != before, str(out_files()))
        check("and showed a card for it",
              len(cards(win)) == cards_before_save + 1, str(len(cards(win))))

    print("\n[close]")
    win.close()
    pump(app, 0.4)
    check("closed cleanly", True)

    print("\nworkspace: %s" % WORK)
    print("  out:   %s" % out_files())
    print("  notes: %s" % note_files())
    print("\n%s" % ("ALL CLEAR" if not problems else "PROBLEMS: " + ", ".join(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
