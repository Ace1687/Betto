"""The real window, through the evening of 15 November.

    python tests/smoke_revise.py

A calculator is asked for and arrives as loose code in the chat; "put them
into a folder"; "the calculator doesn't work"; "add a plus button". Each of
those failed in the window that night. Scripted model, throwaway folders.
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

config.data_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-rev-"))
config.use_llm_router = False
config.files_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-rev-out-"))
config.notes_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-rev-notes-"))

# Second layer: even if something sets those back to None, "the Desktop"
# is a temporary folder as far as this process can tell.
import files as _files

_fake_desktop = pathlib.Path(tempfile.mkdtemp(prefix="betto-smoke-desktop-"))
(_fake_desktop / "BettoVault").mkdir()
_files._desktop = lambda: _fake_desktop
config.reduced_motion = True
config.start_ollama = False

from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication

import applog
import files
from brains import llm

PAGE = (
    "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<title>Calculator</title>\n"
    "<style>\n  .display { height: 50px; }\n</style>\n</head>\n<body>\n"
    "<div id=\"display\">0</div>\n"
    "<button onclick=\"append('7')\">7</button>\n"
    "<button onclick=\"calculate()\">=</button>\n"
    "<script src=\"script.js\"></script>\n</body>\n</html>\n"
)
SCRIPT = (
    "const display = document.getElementById('display');\n\n"
    "function append(value) {\n  display.innerText += value;\n}\n\n"
    "function calculate() {\n  display.innerText = eval(display.innerText);\n}\n"
)
LOOSE = (
    "Here is a calculator.\n\n"
    f"### HTML (index.html)\n```html\n{PAGE}```\n\n"
    f"### JavaScript (script.js)\n```javascript\n{SCRIPT}```\n"
)
PLUS = PAGE.replace(
    "<button onclick=\"calculate()\">=</button>",
    "<button onclick=\"append('+')\">+</button>\n<button onclick=\"calculate()\">=</button>",
)
REVISED = f"There was no plus button, so I added one.\n\nFILE: index.html\n```html\n{PLUS}```\n"

# `pace` is seconds per word: slow for the first turn, so there is a
# moment while it is still running in which to look at the status pill.
script = {"reply": LOOSE, "calls": 0, "last": None, "pace": 0.03}


def fake_stream(messages, model=None, think=None, cancel=None, options=None):
    script["calls"] += 1
    script["last"] = (messages, model, options)
    for piece in script["reply"].split(" "):
        if cancel is not None and cancel.is_set():
            return
        time.sleep(script["pace"])
        yield piece + " "


llm.stream_chat = fake_stream
llm.is_available = lambda: True
llm.list_models = lambda refresh=False: ["qwen2.5-coder:7b", "qwen3.5:4b-q4_K_M"]
llm.loaded_models = lambda: ["qwen3.5:4b-q4_K_M"]
llm.resolve_model = lambda: "qwen3.5:4b-q4_K_M"

from ui.app import BettoWindow  # noqa: E402
from ui.widgets import FileCard, MessageRow  # noqa: E402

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


def idle(win, seconds: float = 15.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end and win.thread is not None:
        pump(0.05)
    pump(0.3)


def rows(win, kind):
    layout = win.transcript_layout
    found = [layout.itemAt(i).widget() for i in range(layout.count())]
    return [w for w in found if isinstance(w, kind) and not w.isHidden()]


def replies(win):
    return [r for r in rows(win, MessageRow) if r.role == "assistant"]


def workspace_names():
    return sorted(p.name for p in files.workspace().iterdir() if not p.name.startswith("."))


try:
    win = BettoWindow()
    win.show()
    pump(0.8)

    print("[a website goes to the coding model, though another is loaded]")
    win.on_send("okay try making a calculater site")
    pump(0.4)
    check("routed as a website", win.current_plan is not None and win.current_plan.intent == "file",
          str(getattr(win.current_plan, "intent", None)))
    check("to qwen2.5-coder, not the warm chat model",
          win.current_plan is not None and win.current_plan.model == "qwen2.5-coder:7b",
          str(getattr(win.current_plan, "model", None)))
    win._turn_started -= 75
    win._show_elapsed()
    check("the pill counts the time while she works", "1:1" in win.status.text(), win.status.text())
    script["pace"] = 0.003
    idle(win)
    check("its own larger window is asked for",
          script["last"][2] == {"temperature": config.code_temperature,
                                "num_ctx": config.code_num_ctx}, str(script["last"][2]))
    made = workspace_names()
    check("the labelled blocks became a folder", len(made) == 1, str(made))
    folder = files.workspace() / made[0]
    check("named from the headings, and linked",
          sorted(p.name for p in folder.iterdir()) == ["index.html", "script.js"],
          str(sorted(p.name for p in folder.iterdir())))
    check("and it reports nothing wrong", "can't find a fault" in replies(win)[-1].bubble.text(),
          replies(win)[-1].bubble.text()[-200:])

    print("[loose code in the chat, then 'put them into a folder']")
    win.new_chat()
    pump(0.3)
    # As it was that night: answered as conversation, nothing written.
    win.engine.history.append({"role": "user", "content": "show me a calculator"})
    win.engine.history.append({"role": "assistant", "content": LOOSE})
    row = win.add_message(LOOSE, "assistant").row
    pump(0.2)
    check("the reply offers 'Save as folder'", row._can_save_all)
    before = script["calls"]
    win.on_send("put those files into one folder called calc site")
    idle(win)
    check("no model was needed", script["calls"] == before)
    check("the folder exists, named as asked", (files.workspace() / "calc-site").is_dir(),
          str(workspace_names()))
    check("a card appears for it",
          any(c.written.name == "calc-site" for c in rows(win, FileCard)))
    check("the reply is not the task manager's usage line",
          "Try: add task" not in replies(win)[-1].bubble.text(), replies(win)[-1].bubble.text())

    print("[the Save as folder button]")
    row.folder_btn.click()
    end = time.monotonic() + 10
    while time.monotonic() < end and "calculator" not in workspace_names():
        pump(0.1)
    pump(0.4)
    check("clicking it makes a second folder, named from the page",
          "calculator" in workspace_names(), str(workspace_names()))
    check("and stops offering", not row._can_save_all)

    print("[the calculator doesn't work]")
    calc = files.workspace() / "calc-site"
    (calc / "script.js").rename(calc / "snippet.js")   # as the Save button left it
    before = script["calls"]
    win.on_send("the calc site donsent work fully")
    pump(0.4)
    check("understood as work on that project",
          win.current_plan is not None and win.current_plan.intent == "revise"
          and win.current_plan.project.name == "calc-site",
          str(getattr(win.current_plan, "intent", None)))
    idle(win)
    text = replies(win)[-1].bubble.text()
    check("she finds the cause and says it", "renamed snippet.js to script.js" in text, text[-240:])
    check("without ten minutes of the model", script["calls"] == before)
    check("the file is really renamed",
          (calc / "script.js").is_file() and not (calc / "snippet.js").exists())
    check("and the site now checks out",
          files.review_project(files.load_project(calc)) == [])

    print("[add a plus button]")
    script["reply"] = REVISED
    win.on_send("add a plus button to the calc site")
    idle(win)
    sent = script["last"][0][-1]["content"]
    check("the model is shown the files on disk",
          "FILE: index.html" in sent and "function calculate()" in sent)
    check("the page is rewritten in place", "append('+')" in (calc / "index.html").read_text(encoding="utf-8"))
    kept = list((files.workspace() / files.HISTORY / "calc-site").rglob("index.html"))
    check("the old page is kept", len(kept) == 1 and "append('+')" not in kept[0].read_text(encoding="utf-8"))
    text = replies(win)[-1].bubble.text()
    check("she says what she changed", "Updated **calc-site/**: rewrote index.html" in text, text[-240:])
    check("no new folder was made for it", "calc-site-2" not in workspace_names(), str(workspace_names()))
    names = [win.file_list.itemAt(i).widget()._name
             for i in range(win.file_list.count())
             if hasattr(win.file_list.itemAt(i).widget(), "_name")]
    check("history is not shown as a project", ".history/" not in names, str(names))

    print("[close]")
    win.close()
    pump(0.4)
    check("no uncaught errors all the way through", not errors, errors[0] if errors else "")

except Exception:
    traceback.print_exc()
    failed.append("crashed")

print()
print("ALL CLEAR" if not failed else f"{len(failed)} FAILED: {failed}")
sys.exit(1 if failed else 0)
