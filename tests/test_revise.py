"""The session of 15 November, replayed.

He asked for a chess site and a calculator site. Neither worked, and nothing
he then said to Betto about it got anywhere. Every test here is one of the
things that went wrong that evening, taken from the conversation as it is
recorded in the chat history, with the files as they were left on disk.
"""

import shutil
import unittest

from tests import support

import files
import journal
from brains import coding, llm, router, selector
from brains.engine import Engine
from config import config
from files import Candidate
from tests.support import FakeStream

# The calculator exactly as it ended up: the page asks for script.js, and
# the Save button had called the code snippet.js.
CALC_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Calculator</title>
<style>
  .display { height: 50px; }
</style>
</head>
<body>
<div class="calculator">
  <div class="display" id="display">0</div>
  <button class="button" onclick="append('7')">7</button>
  <button class="button operator" onclick="append('-')">-</button>
  <button class="button" onclick="clearDisplay()">C</button>
  <button class="button equal" onclick="calculate()">=</button>
</div>

<script src="script.js"></script>

</body>
</html>
"""
CALC_JS = """const display = document.getElementById('display');

function append(value) {
  display.innerText = display.innerText === '0' ? value : display.innerText + value;
}

function clearDisplay() {
  display.innerText = '0';
}

function calculate() {
  display.innerText = eval(display.innerText);
}
"""

# What the model actually said, headings and all.
CALC_REPLY = (
    "Sure, I can help you create a simple calculator website.\n\n"
    f"### HTML (index.html)\n```html\n{CALC_PAGE}```\n\n"
    f"### JavaScript (script.js)\n```javascript\n{CALC_JS}```\n"
)


def clean():
    root = files.workspace()
    support.assert_throwaway(root)
    for child in root.iterdir():
        shutil.rmtree(child) if child.is_dir() else child.unlink()


def broken_calculator():
    """calc-site/ as he left it: calculator.html beside snippet.js."""
    folder = files.workspace() / "calc-site"
    folder.mkdir()
    (folder / "calculator.html").write_text(CALC_PAGE, encoding="utf-8")
    (folder / "snippet.js").write_text(CALC_JS, encoding="utf-8")
    return files.load_project(folder)


class TheRightModel(unittest.TestCase):
    """The chess site was written by the chat model, because it was warm."""

    def setUp(self):
        self._installed, self._loaded = llm.list_models, llm.loaded_models
        llm.list_models = lambda refresh=False: [
            "llama3.2:1b", "qwen2.5-coder:7b", "qwen3.5:4b-q4_K_M", "qwen3.5:0.8b-q8_0",
        ]

    def tearDown(self):
        llm.list_models, llm.loaded_models = self._installed, self._loaded

    def test_code_goes_to_the_coding_model_even_when_another_is_loaded(self):
        llm.loaded_models = lambda: ["qwen3.5:4b-q4_K_M"]
        choice = selector.choose(selector.CODE, "qwen3.5:4b-q4_K_M")
        self.assertEqual(choice.model, "qwen2.5-coder:7b")
        self.assertFalse(choice.loaded)

    def test_and_says_so_when_it_is_already_loaded(self):
        llm.loaded_models = lambda: ["qwen2.5-coder:7b"]
        choice = selector.choose(selector.CODE, "qwen3.5:4b-q4_K_M")
        self.assertEqual(choice.model, "qwen2.5-coder:7b")
        self.assertTrue(choice.loaded)

    def test_a_quick_question_still_uses_what_is_warm(self):
        llm.loaded_models = lambda: ["qwen3.5:4b-q4_K_M"]
        self.assertEqual(
            selector.choose(selector.QUICK, "qwen3.5:4b-q4_K_M").model,
            "qwen3.5:4b-q4_K_M",
        )


class WhatHeSaid(unittest.TestCase):
    """His own words, and where each one should have gone."""

    def test_making_a_calculater_site_is_a_website(self):
        text = "okay try making a calculater site"
        self.assertEqual(router.classify(text).intent, "file")
        self.assertTrue(coding.is_web(text))
        self.assertEqual(coding.detect(text), ["html", "css", "javascript"])

    def test_the_chess_request_is_a_website(self):
        text = "can you make me website about chess with  some animations to explain some moves"
        decision = router.classify(text)
        self.assertEqual((decision.intent, decision.kind), ("file", "code"))

    def test_put_them_into_a_folder_is_not_a_task(self):
        for text in (
            "put then into a folder",
            "put those files into one folder called calc site",
            "save them in a folder",
        ):
            with self.subTest(text=text):
                self.assertEqual(router.classify(text).intent, "collect")

    def test_a_site_is_only_a_website_when_being_made(self):
        for text in ("which site has the exam timetable", "what page is the answer on"):
            with self.subTest(text=text):
                self.assertFalse(coding.is_web(text))
                self.assertNotEqual(router.classify(text).intent, "file")

    def test_the_classifier_cannot_call_an_ordinary_request_a_task(self):
        """The 0.8B model labels any instruction "todo"."""
        real, config.use_llm_router = llm.chat, True
        llm.chat = lambda *a, **k: '{"intent":"todo","kind":"quick"}'
        try:
            self.assertEqual(router.classify("sort that out for me").intent, "chat")
            self.assertEqual(router.classify("what is left for me to do, any tasks?").intent, "task")
        finally:
            llm.chat, config.use_llm_router = real, False

    def test_complaints_and_changes_are_recognised(self):
        for text in (
            "the calculator donsent work fully",
            "it doesn't work",
            "this needs more work",
            "the site requires additional work",
            "fix it",
            "add a plus button to the calculator",
            "nothing happens when I click",
        ):
            with self.subTest(text=text):
                self.assertTrue(router.wants_revision(text))

    def test_new_things_and_questions_are_not_revisions(self):
        for text in (
            "make me a website about cats",
            "write a new script that renames files",
            "okay try making a calculater site",
            "how do I fix a flat tyre",
            "why doesn't this work?\n```python\nprint(x)\n```",
            "explain recursion",
        ):
            with self.subTest(text=text):
                self.assertFalse(router.wants_revision(text))


class NamesFromLabels(unittest.TestCase):
    def test_the_heading_above_a_block_names_it(self):
        """`### JavaScript (script.js)` was right there and was ignored."""
        found = files.extract(CALC_REPLY)
        self.assertEqual([c.name for c in found], ["index.html", "script.js"])
        self.assertTrue(all(c.named_by_model for c in found))

    def test_other_ways_of_labelling(self):
        cases = {
            "**style.css**": ("css", "style.css"),
            "`app.js`:": ("javascript", "app.js"),
            "Save this as config.json": ("json", "config.json"),
            "File: js/main.js": ("javascript", "js/main.js"),
        }
        for label, (language, expected) in cases.items():
            with self.subTest(label=label):
                self.assertEqual(files.hinted_name([label], language), expected)

    def test_a_name_for_another_language_is_not_taken(self):
        """"Run `python hello.py`" above a shell block does not name the block."""
        self.assertEqual(files.hinted_name(["Run it with `python hello.py`:"], "bash"), "")
        self.assertEqual(files.hinted_name(["Then open index.html and add:"], "css"), "")

    def test_a_long_sentence_is_not_a_label(self):
        line = "Here is a much longer sentence that happens to mention script.js somewhere inside it, by the way."
        self.assertEqual(files.hinted_name([line], "javascript"), "")

    def test_a_lone_script_is_not_called_snippet(self):
        self.assertEqual(files.infer_name(CALC_JS, "javascript", "snippet"), "script.js")
        self.assertEqual(files.infer_name("a { }\nb { }", "css", "snippet"), "style.css")


class KnowingItNeedsWork(unittest.TestCase):
    def setUp(self):
        clean()

    def test_the_calculator_is_diagnosed_exactly(self):
        findings = " ".join(files.review_project(broken_calculator()))
        self.assertIn("links to script.js, which is not there", findings)
        self.assertIn("append(), clearDisplay(), calculate()", findings)
        self.assertIn("snippet.js is not loaded by any page", findings)

    def test_a_working_site_has_nothing_to_report(self):
        folder = files.workspace() / "good"
        folder.mkdir()
        (folder / "index.html").write_text(CALC_PAGE, encoding="utf-8")
        (folder / "script.js").write_text(CALC_JS, encoding="utf-8")
        self.assertEqual(files.review_project(files.load_project(folder)), [])

    def test_other_faults_are_found_by_reading(self):
        folder = files.workspace() / "faults"
        folder.mkdir()
        (folder / "index.html").write_text(
            '<html><head><script src="app.js"></script>'
            '<link rel="stylesheet" href="style.css"></head>'
            '<body><div id="board"></div></body></html>',
            encoding="utf-8",
        )
        (folder / "app.js").write_text(
            "const a = document.getElementById('board');\n"
            "const b = document.querySelector('#score');\n"
            "// rest of the code here\n",
            encoding="utf-8",
        )
        (folder / "style.css").write_text("/* intentionally empty */\n", encoding="utf-8")
        findings = " ".join(files.review_project(files.load_project(folder)))
        self.assertIn("#score", findings)
        self.assertNotIn("#board", findings)
        self.assertIn("without `defer`", findings)
        self.assertIn("style.css is empty", findings)
        self.assertIn("placeholder on line 3", findings)

    def test_reviewing_changes_nothing(self):
        project = broken_calculator()
        before = sorted((p.name, p.read_bytes()) for p in project.path.iterdir())
        files.review_project(project)
        self.assertEqual(before, sorted((p.name, p.read_bytes()) for p in project.path.iterdir()))


class PythonScripts(unittest.TestCase):
    """A script that parses can still die on its first real line."""

    def setUp(self):
        clean()

    def problem(self, source):
        path = files.workspace() / "script.py"
        path.write_text(source, encoding="utf-8")
        return files.check(path)

    def test_a_missing_import_is_caught(self):
        found = self.problem("def main():\n    return os.listdir('.')\n\nmain()\n")
        self.assertIn("uses `os`", found)
        self.assertIn("line 2", found)

    def test_a_helper_that_was_never_written_is_caught(self):
        found = self.problem("import sys\n\nfor name in sys.argv[1:]:\n    rename_one(name)\n")
        self.assertIn("uses `rename_one`", found)

    def test_ordinary_python_passes(self):
        source = (
            "from pathlib import Path\nimport argparse as ap\n\n"
            "TOTAL = 0\n\n"
            "class Renamer:\n    def __init__(self, folder: str):\n        self.folder = Path(folder)\n\n"
            "    def run(self) -> int:\n        global TOTAL\n"
            "        for index, path in enumerate(sorted(self.folder.iterdir()), 1):\n"
            "            try:\n                path.rename(path.with_name(f'{index:03d}{path.suffix}'))\n"
            "                TOTAL += 1\n            except OSError as problem:\n                print(problem)\n"
            "        return len([p for p in self.folder.iterdir() if p.is_file()])\n\n"
            "if __name__ == '__main__':\n    parser = ap.ArgumentParser()\n"
            "    parser.add_argument('folder')\n    args = parser.parse_args()\n"
            "    with open(__file__) as handle:\n        _ = handle.read()\n"
            "    print(Renamer(args.folder).run(), (lambda x: x + TOTAL)(1))\n"
        )
        self.assertEqual(self.problem(source), "")

    def test_a_star_import_is_given_the_benefit_of_the_doubt(self):
        self.assertEqual(self.problem("from math import *\nprint(sqrt(4), tau)\n"), "")

    def test_a_package_that_is_not_installed_is_reported(self):
        """Pillow, on a machine without it: it parsed, and would not start."""
        found = self.problem(
            "from pathlib import Path\nimport json\n"
            "import a_package_nobody_has\nfrom PIL_missing_xyz import Image\n"
            "print(Path('.'), json.dumps({}), a_package_nobody_has, Image)\n"
        )
        self.assertIn("a_package_nobody_has", found)
        self.assertIn("pip install", found)
        self.assertNotIn("pathlib", found)
        self.assertNotIn("json", found)

    def test_the_pip_name_is_given_when_it_differs(self):
        import ast

        tree = ast.parse("from PIL import Image\nimport cv2\n")
        found = files.missing_modules(tree)
        if found:  # only on machines without them, which this one is
            for package in ("Pillow", "opencv-python"):
                if package.split("-")[0].lower() in found.lower():
                    self.assertIn("imported as", found)

    def test_a_module_beside_the_script_is_not_missing(self):
        (files.workspace() / "helpers.py").write_text("VALUE = 1\n", encoding="utf-8")
        self.assertEqual(self.problem("import helpers\nprint(helpers.VALUE)\n"), "")

    def test_it_reads_and_never_runs(self):
        marker = files.workspace() / "ran.txt"
        self.problem(f"open(r'{marker}', 'w').write('x')\nundefined_thing()\n")
        self.assertFalse(marker.exists())


class WhichProject(unittest.TestCase):
    def setUp(self):
        clean()
        broken_calculator()
        chess = files.workspace() / "chess-explainer"
        chess.mkdir()
        (chess / "index.html").write_text("<title>Chess Explainer</title>", encoding="utf-8")

    def test_named_however_it_was_spelt(self):
        cases = {
            "the calculator donsent work fully": "calc-site",
            "the calculater needs a plus button": "calc-site",
            "fix the chess site": "chess-explainer",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(files.find_project(text).name, expected)

    def test_the_exact_name_beats_a_similar_one(self):
        """`calc-site` next to `calculator`: "the calc site" means the first."""
        other = files.workspace() / "calculator"
        other.mkdir()
        (other / "index.html").write_text("<title>Calculator</title>", encoding="utf-8")
        self.assertEqual(files.find_project("the calc site donsent work").name, "calc-site")
        self.assertEqual(files.find_project("fix the calculator folder").name, "calculator")

    def test_vague_words_name_nothing(self):
        self.assertIsNone(files.find_project("fix the site, it does not work"))


class Repairing(unittest.TestCase):
    def setUp(self):
        clean()

    def test_the_calculator_is_fixed_without_a_model(self):
        project = broken_calculator()
        notes = files.repair_links(project)
        self.assertEqual(
            notes, ["renamed snippet.js to script.js, which is what the page asks for"]
        )
        fixed = files.load_project(project.path)
        self.assertEqual(fixed.listing, ["calculator.html", "script.js"])
        self.assertEqual(files.review_project(fixed), [])

    def test_an_unlinked_script_is_linked_and_the_page_backed_up(self):
        folder = files.workspace() / "site"
        folder.mkdir()
        original = "<html>\n<head>\n</head>\n<body>\n<p>hi</p>\n</body>\n</html>\n"
        (folder / "index.html").write_text(original, encoding="utf-8")
        (folder / "app.js").write_text("const a = 1;\n", encoding="utf-8")
        notes = files.repair_links(files.load_project(folder))
        self.assertEqual(notes, ["linked app.js into index.html"])
        self.assertIn('<script src="app.js" defer></script>', (folder / "index.html").read_text(encoding="utf-8"))
        kept = list((files.workspace() / files.HISTORY / "site").rglob("index.html"))
        self.assertEqual(kept[0].read_text(encoding="utf-8"), original)

    def test_nothing_to_repair_touches_nothing(self):
        folder = files.workspace() / "fine"
        folder.mkdir()
        (folder / "index.html").write_text(CALC_PAGE, encoding="utf-8")
        (folder / "script.js").write_text(CALC_JS, encoding="utf-8")
        self.assertEqual(files.repair_links(files.load_project(folder)), [])
        self.assertFalse((files.workspace() / files.HISTORY).exists())


class Updating(unittest.TestCase):
    def setUp(self):
        clean()
        folder = files.workspace() / "site"
        folder.mkdir()
        (folder / "index.html").write_text(CALC_PAGE, encoding="utf-8")
        (folder / "script.js").write_text(CALC_JS, encoding="utf-8")
        self.project = files.load_project(folder)

    def c(self, name, content, language, named=True):
        return Candidate(name, content, language, named)

    def test_a_changed_file_replaces_the_old_one_which_is_kept(self):
        new = CALC_JS + "\nfunction extra() { return 1; }\n"
        update = files.update_project(self.project, [self.c("script.js", new, "javascript")])
        self.assertEqual(update.changed, ["script.js"])
        self.assertEqual((self.project.path / "script.js").read_text(encoding="utf-8"), new)
        kept = list((files.workspace() / files.HISTORY / "site").rglob("script.js"))
        self.assertEqual(kept[0].read_text(encoding="utf-8"), CALC_JS)

    def test_a_summary_is_not_written_over_the_real_file(self):
        """"// rest of the code here" would have destroyed the file."""
        stub = "function append(value) {\n  // rest of the code here\n}\n"
        update = files.update_project(self.project, [self.c("script.js", stub, "javascript")])
        self.assertEqual(update.changed, [])
        self.assertIn("placeholder", update.skipped[0])
        self.assertEqual((self.project.path / "script.js").read_text(encoding="utf-8"), CALC_JS)

    def test_a_file_a_third_the_size_is_refused(self):
        update = files.update_project(
            self.project, [self.c("index.html", "<html><body>calc</body></html>", "html")]
        )
        self.assertEqual(update.changed, [])
        self.assertIn("summary", update.skipped[0])

    def test_an_identical_file_is_left_alone(self):
        update = files.update_project(self.project, [self.c("script.js", CALC_JS, "javascript")])
        self.assertEqual((update.changed, update.unchanged), ([], ["script.js"]))
        self.assertFalse((files.workspace() / files.HISTORY).exists())

    def test_an_unnamed_block_goes_to_the_only_file_of_its_kind(self):
        new = CALC_JS + "\n// improved\nfunction more() { return 2; }\n"
        update = files.update_project(self.project, [self.c("x", new, "javascript", False)])
        self.assertEqual(update.changed, ["script.js"])

    def test_a_new_file_is_added(self):
        update = files.update_project(
            self.project, [self.c("style.css", "body { margin: 0; }\nh1 { color: red; }", "css")]
        )
        self.assertEqual(update.added, ["style.css"])

    def test_nothing_is_written_outside_the_project(self):
        update = files.update_project(
            self.project, [self.c("../../elsewhere.js", "const a = 1;\nconst b = 2;", "javascript")]
        )
        for name in update.added + update.changed:
            self.assertTrue((self.project.path / name).resolve().is_relative_to(self.project.path))
        self.assertFalse((files.workspace().parent / "elsewhere.js").exists())

    def test_history_is_not_listed_as_a_project(self):
        files.update_project(self.project, [self.c("script.js", CALC_JS + "\n// v2 of the code\nconst z = 1;\n", "javascript")])
        self.assertEqual([p.name for p in files.projects()], ["site"])
        self.assertNotIn(files.HISTORY, [r.name for r in files.recent(10)])


class TheWholeEvening(unittest.TestCase):
    """Through the engine, as the window drives it."""

    def setUp(self):
        clean()
        self.e = Engine()
        self.e.journal.clear()
        for status in ("pending", "done"):
            for row in self.e.tasks.list(status):
                self.e.tasks.delete(row["id"])
        self._stream = llm.stream_chat

    def tearDown(self):
        llm.stream_chat = self._stream

    def turn(self, text):
        plan = self.e.plan(text)
        request = plan.request or text
        if not plan.streams:
            return plan, self.e.handle_instant(plan.intent, request)
        return plan, "".join(
            self.e.stream_reply(plan.intent, request, plan.model, project=plan.project)
        )

    def test_put_them_into_a_folder_makes_the_folder(self):
        """It answered with the task manager's usage line."""
        self.e.history.append({"role": "user", "content": "okay try making a calculater site"})
        self.e.history.append({"role": "assistant", "content": CALC_REPLY})
        plan, reply = self.turn("put those files into one folder called calc site")
        self.assertEqual(plan.intent, "collect")
        project = self.e.written[0]
        self.assertEqual(project.name, "calc-site")
        self.assertEqual(project.listing, ["index.html", "script.js"])
        self.assertIn("Made **calc-site/**", reply)
        self.assertIn("can't find a fault", reply)
        self.assertEqual(files.review_project(project), [])

    def test_with_nothing_to_collect_it_says_so(self):
        _, reply = self.turn("put them into a folder")
        self.assertIn("no code in this conversation", reply)
        self.assertEqual(self.e.written, [])

    def test_do_task_does_the_task(self):
        """"do task 1" got the usage line; the task was a request she could do."""
        self.e.history.append({"role": "assistant", "content": CALC_REPLY})
        self.e.handle_task("add task put those files into one folder called calc site")
        task_id = self.e.tasks.list("pending")[0]["id"]
        plan, reply = self.turn(f"do task {task_id}")
        self.assertEqual(plan.intent, "collect")
        self.assertIn("Made **calc-site/**", reply)

    def test_do_task_explains_when_it_is_not_hers_to_do(self):
        self.e.handle_task("add task buy solder")
        task_id = self.e.tasks.list("pending")[0]["id"]
        llm.stream_chat = FakeStream(("should not be asked",))
        plan = self.e.plan(f"do task {task_id}")
        # "buy solder" is conversation, so she answers it rather than refusing.
        self.assertIn(plan.intent, ("chat", "task"))
        self.assertIn("no task 999", self.e.handle_task("do task 999"))

    def test_the_calculator_doesnt_work_is_about_the_folder_on_disk(self):
        """She printed the same code again, having looked at nothing."""
        broken_calculator()
        fake = FakeStream(("should not be needed",))
        llm.stream_chat = fake
        plan, reply = self.turn("the calculator donsent work fully")
        self.assertEqual(plan.intent, "revise")
        self.assertEqual(plan.project.name, "calc-site")
        self.assertEqual(plan.kind, selector.CODE)
        # The whole fault was a name, so no model was needed to fix it.
        self.assertEqual(fake.calls, 0)
        self.assertIn("renamed snippet.js to script.js", reply)
        fixed = files.load_project(files.workspace() / "calc-site")
        self.assertEqual(fixed.listing, ["calculator.html", "script.js"])
        self.assertEqual(files.review_project(fixed), [])
        self.assertIn("repaired the calc-site project", self.e.journal.recent(1)[0].summary)

    def test_a_change_sends_the_real_files_and_writes_the_result(self):
        broken_calculator()
        better_page = CALC_PAGE.replace(
            """  <button class="button" onclick="clearDisplay()">C</button>""",
            """  <button class="button operator" onclick="append('+')">+</button>\n"""
            """  <button class="button" onclick="clearDisplay()">C</button>""",
        )
        fake = FakeStream((
            "There was no plus button; I added one.\n\n"
            f"FILE: calculator.html\n```html\n{better_page}```\n",
        ))
        llm.stream_chat = fake
        plan, reply = self.turn("add a plus button to the calculator")
        self.assertEqual(plan.intent, "revise")
        sent = fake.messages[-1]["content"]
        # What is on disk now, after the repair - not what she remembers.
        self.assertIn("FILE: calculator.html", sent)
        self.assertIn("FILE: script.js", sent)
        self.assertIn("function calculate()", sent)
        self.assertIn("REPLACES the one on disk", fake.system)
        page = (files.workspace() / "calc-site" / "calculator.html").read_text(encoding="utf-8")
        self.assertIn("append('+')", page)
        self.assertIn("Updated **calc-site/**: rewrote calculator.html", reply)
        self.assertIn(".history/calc-site", reply)
        self.assertTrue(self.e.written and self.e.written[0].name == "calc-site")
        self.assertIn("updated the calc-site project", self.e.journal.recent(1)[0].summary)

    def test_the_faults_found_go_into_the_prompt(self):
        folder = files.workspace() / "quiz-site"
        folder.mkdir()
        (folder / "index.html").write_text(
            '<html><head><title>Quiz</title><style>p{}</style></head><body>'
            '<button onclick="start()">Go</button>'
            '<script src="script.js" defer></script></body></html>',
            encoding="utf-8",
        )
        (folder / "script.js").write_text("const score = 0;\nconst lives = 3;\n", encoding="utf-8")
        fake = FakeStream(("Nothing I can do.",))
        llm.stream_chat = fake
        self.turn("the quiz site does not work")
        self.assertIn("call start()", fake.messages[-1]["content"])

    def test_a_single_script_can_be_worked_on_too(self):
        """"This file requires additional work" - about one file, not a folder."""
        old = "import os\n\ndef rename(folder):\n    for name in os.listdir(folder):\n        print(name)\n"
        new = old + "\n\nif __name__ == '__main__':\n    rename('.')\n"
        path = files.workspace() / "rename-photos.py"
        path.write_text(old, encoding="utf-8")
        (files.workspace() / "other.py").write_text("x = 1\n", encoding="utf-8")
        fake = FakeStream((f"It never called itself.\n\nFILE: rename-photos.py\n```python\n{new}```\n",))
        llm.stream_chat = fake
        plan, reply = self.turn("the rename photos script needs more work, it does nothing when run")
        self.assertEqual(plan.intent, "revise")
        self.assertIn("FILE: rename-photos.py", fake.messages[-1]["content"])
        self.assertNotIn("other.py", fake.messages[-1]["content"])
        self.assertEqual(path.read_text(encoding="utf-8"), new)
        self.assertIn("Updated **rename-photos.py**", reply)
        kept = list((files.workspace() / files.HISTORY / "loose files").rglob("rename-photos.py"))
        self.assertEqual(kept[0].read_text(encoding="utf-8"), old)
        self.assertFalse(self.e.written[0].is_project)
        self.assertEqual((files.workspace() / "other.py").read_text(encoding="utf-8"), "x = 1\n")

    def test_a_cut_off_revision_replaces_nothing(self):
        broken_calculator()
        fake = FakeStream((
            "Rewriting.\n\nFILE: script.js\n```javascript\nconst display = document.getElementById('display');\nfunction append(v) {",
        ))
        llm.stream_chat = fake
        _, reply = self.turn("add a plus button to the calculator")
        self.assertIn("Nothing was changed", reply)
        self.assertEqual(
            (files.workspace() / "calc-site" / "script.js").read_text(encoding="utf-8"), CALC_JS
        )

    def test_it_means_the_project_just_made(self):
        self.e.history.append({"role": "assistant", "content": CALC_REPLY})
        self.turn("put them into a folder")
        made = self.e.written[0].name
        plan = self.e.plan("it needs more work")
        self.assertEqual(plan.intent, "revise")
        self.assertEqual(plan.project.name, made)

    def test_it_means_nothing_when_no_project_was_touched(self):
        plan = self.e.plan("it doesn't work")
        self.assertNotEqual(plan.intent, "revise")

    def test_a_new_site_is_reviewed_as_soon_as_it_is_written(self):
        reply = (
            "PROJECT: quiz\n\nFILE: index.html\n```html\n<html><head><title>Quiz</title>"
            '<link rel="stylesheet" href="style.css"></head><body>'
            '<button onclick="begin()">Go</button><script src="script.js" defer></script>'
            "</body></html>\n```\n\nFILE: style.css\n```css\nbody { margin: 0; }\np { color: red; }\n```\n\n"
            "FILE: script.js\n```javascript\nconst score = 0;\nconst lives = 3;\n```\n"
        )
        llm.stream_chat = FakeStream((reply,))
        _, text = self.turn("make me a website for a quiz")
        self.assertIn("This still needs work", text)
        self.assertIn("begin()", text)


if __name__ == "__main__":
    unittest.main()
