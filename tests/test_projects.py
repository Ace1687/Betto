"""Websites and other multi-file projects: one folder, named, linked, checked."""

import re
import shutil
import unittest
from pathlib import Path

from tests import support  # redirects every store, and hides the real Desktop

import files
import journal
from brains import coding, llm, router
from brains.engine import Engine
from config import config
from files import Candidate
from tests.support import FakeStream

PAGE = """<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>Piano Facts</title>
    <link rel="stylesheet" href="style.css">
</head>
<body>
    <h1>Pianos</h1>
    <button id="play">Play</button>
    <script src="script.js" defer></script>
</body>
</html>"""
CSS = ":root { --ink: #222; }\nbody { color: var(--ink); }"
JS = 'document.querySelector("#play").addEventListener("click", () => {\n    console.log("C4");\n});'

WEBSITE_REPLY = (
    "A small site about pianos.\n\n"
    "PROJECT: piano-facts\n\n"
    f"FILE: index.html\n```html\n{PAGE}\n```\n\n"
    f"FILE: style.css\n```css\n{CSS}\n```\n\n"
    f"FILE: script.js\n```javascript\n{JS}\n```\n"
)


def clean_workspace():
    """Empty the workspace - after proving it is not a real one.

    The first version of this had no such check. Earlier tests had left
    `files_dir` as None, the workspace resolved to the real Desktop, and this
    deleted a real file from `Betto files`. It now refuses outright.
    """
    root = files.workspace()
    support.assert_throwaway(root)
    for child in root.iterdir():
        shutil.rmtree(child) if child.is_dir() else child.unlink()


def c(name, content, language, named=True):
    return Candidate(name, content, language, named)


class Safety(unittest.TestCase):
    """The suite must not be able to find the real Desktop or the vault."""

    def tearDown(self):
        config.files_dir = support.FILES_DIR
        config.notes_dir = support.NOTES_DIR

    def test_the_default_folders_are_throwaway(self):
        self.assertTrue(support.is_throwaway(files.workspace()))
        self.assertTrue(support.is_throwaway(files.notes_root()))

    def test_even_unset_they_do_not_reach_the_desktop(self):
        """`None` means "work out the Desktop" - which here must be a fake."""
        config.files_dir = None
        config.notes_dir = None
        self.assertTrue(support.is_throwaway(files.workspace()))
        self.assertTrue(support.is_throwaway(files.notes_root()))
        written = files.write("probe.py", "x = 1\ny = 2\n", "python")
        note = files.write("probe.md", "# Probe\n\ntext\n", "markdown")
        self.assertTrue(support.is_throwaway(written.path))
        self.assertTrue(support.is_throwaway(note.path))

    def test_no_test_leaves_the_folders_unset(self):
        """Every reset in the suite goes back to a temporary folder."""
        unset = re.compile(r"config\.(files|notes)_dir\s*=\s*None\b")
        for path in Path(__file__).parent.glob("*.py"):
            lines = path.read_text(encoding="utf-8").splitlines()
            found = [n for n, line in enumerate(lines, 1) if unset.search(line.split("#")[0])]
            # This file holds exactly two: the test above sets both to None
            # on purpose, and its tearDown puts them back.
            allowed = 2 if path.name == "test_projects.py" else 0
            self.assertEqual(
                len(found), allowed,
                f"{path.name} sets a folder to None on lines {found}",
            )

    def test_the_cleaner_refuses_a_real_folder(self):
        with self.assertRaises(AssertionError):
            support.assert_throwaway(Path.home() / "Desktop")


class Routing(unittest.TestCase):
    def test_building_a_website_writes_files(self):
        """It was answered in the chat and nothing was saved."""
        for text in (
            "make me an interactive website about pianos",
            "build a landing page for my 3d printing shop",
            "create a web page with a contact form",
        ):
            with self.subTest(text=text):
                decision = router.classify(text)
                self.assertEqual(decision.intent, "file")
                self.assertEqual(decision.kind, "code")

    def test_asking_how_is_still_a_question(self):
        for text in ("how do I make a website?", "what makes a good landing page"):
            with self.subTest(text=text):
                self.assertNotEqual(router.classify(text).intent, "file")

    def test_a_website_gets_all_three_languages(self):
        """JavaScript's house rules were left out of a site's instructions."""
        self.assertEqual(
            coding.detect("make me a website about pianos"),
            ["html", "css", "javascript"],
        )
        guidance = coding.guidance("make me a website about pianos")
        for heading in ("# HTML", "# CSS", "# JavaScript"):
            self.assertIn(heading, guidance)

    def test_other_requests_keep_the_two_pack_ceiling(self):
        guidance = coding.guidance("python and c++ and javascript and css code")
        self.assertEqual(sum(h in guidance for h in ("# Python", "# C++", "# JavaScript", "# CSS")), 2)


class Naming(unittest.TestCase):
    def test_the_folder_is_named_for_what_was_asked(self):
        cases = {
            "make me an interactive website about pianos": "pianos-website",
            "build a landing page for my 3d printing shop": "3d-printing-shop-website",
            "build a website called Lamp Lab": "lamp-lab-website",
        }
        for request, expected in cases.items():
            with self.subTest(request=request):
                self.assertEqual(files.project_name(request, "", []), expected)

    def test_the_models_own_name_wins(self):
        self.assertEqual(
            files.project_name("make a website about pianos", "Piano Facts", []),
            "piano-facts",
        )

    def test_a_declared_name_cannot_choose_its_own_location(self):
        self.assertEqual(files.project_name("x", "../../Windows/system32", []), "system32")

    def test_the_page_title_is_the_fallback(self):
        page = c("index.html", PAGE, "html")
        self.assertEqual(files.project_name("build it", "", [page]), "piano-facts")

    def test_decorated_marker_lines_are_still_read(self):
        reply = "**PROJECT: piano-site**\n\n### FILE: `index.html`\n```html\n<p>a</p>\n<p>b</p>\n```"
        self.assertEqual(files.declared_project(reply), "piano-site")
        self.assertEqual(files.extract(reply)[0].name, "index.html")
        stripped = files.strip_file_lines(reply)
        self.assertNotIn("PROJECT", stripped)
        self.assertNotIn("FILE", stripped)


class PathsInsideAProject(unittest.TestCase):
    def test_a_subfolder_is_kept(self):
        self.assertEqual(files.safe_relative("css/style.css"), "css/style.css")
        self.assertEqual(files.safe_relative("assets\\js\\app.js"), "assets/js/app.js")

    def test_there_is_no_way_out(self):
        for raw in ("../../etc/passwd", "/abs/app.js", "C:\\Windows\\x.js", "..\\..\\x.css"):
            with self.subTest(raw=raw):
                relative = files.safe_relative(raw)
                self.assertNotIn("..", relative)
                self.assertFalse(relative.startswith("/"))
                self.assertNotIn(":", relative)

    def test_depth_is_capped(self):
        self.assertEqual(files.safe_relative("a/b/c/d/e.css"), "c/d/e.css")

    def test_an_executable_is_still_refused(self):
        with self.assertRaises(files.FileRefused):
            files.safe_relative("scripts/install.bat")


class ArrangingAWebsite(unittest.TestCase):
    def names(self, candidates):
        return [x.name for x in candidates]

    def test_unnamed_blocks_take_the_names_the_page_asks_for(self):
        page = PAGE.replace("style.css", "main.css").replace("script.js", "app.js")
        arranged, notes = files.arrange_web([
            c("x", page, "html", False), c("y", CSS, "css", False),
            c("z", JS, "javascript", False),
        ])
        self.assertEqual(self.names(arranged), ["index.html", "main.css", "app.js"])
        self.assertEqual(notes, [])

    def test_a_mismatched_name_follows_the_page(self):
        """`styles.css` on disk and `style.css` in the page is an unstyled site."""
        arranged, notes = files.arrange_web([
            c("index.html", PAGE, "html"), c("styles.css", CSS, "css"),
            c("script.js", JS, "javascript"),
        ])
        self.assertEqual(self.names(arranged), ["index.html", "style.css", "script.js"])
        self.assertIn("renamed styles.css to style.css to match the page", notes)

    def test_files_the_page_forgot_are_linked(self):
        bare = PAGE.replace('    <link rel="stylesheet" href="style.css">\n', "").replace(
            '    <script src="script.js" defer></script>\n', ""
        )
        arranged, notes = files.arrange_web([
            c("index.html", bare, "html"), c("style.css", CSS, "css"),
            c("script.js", JS, "javascript"),
        ])
        html = arranged[0].content
        self.assertIn('<link rel="stylesheet" href="style.css">', html)
        self.assertIn('<script src="script.js" defer></script>', html)
        self.assertLess(html.index("style.css"), html.index("</head>"))
        self.assertLess(html.index("script.js"), html.index("</body>"))
        self.assertEqual(len(notes), 2)

    def test_remote_links_are_left_alone(self):
        page = PAGE.replace("style.css", "https://cdn.example.com/x.css")
        arranged, _ = files.arrange_web([
            c("index.html", page, "html"), c("y", CSS, "css", False),
        ])
        self.assertEqual(arranged[1].name, "style.css")
        self.assertIn("https://cdn.example.com/x.css", arranged[0].content)
        self.assertIn('href="style.css"', arranged[0].content)

    def test_without_a_page_nothing_is_touched(self):
        blocks = [c("a.py", "x = 1\ny = 2", "python"), c("b.py", "z = 3\nw = 4", "python")]
        arranged, notes = files.arrange_web(blocks)
        self.assertEqual(self.names(arranged), ["a.py", "b.py"])
        self.assertEqual(notes, [])

    def test_the_originals_are_not_modified(self):
        original = c("x", PAGE, "html", False)
        files.arrange_web([original])
        self.assertEqual(original.name, "x")


class WritingAProject(unittest.TestCase):
    def setUp(self):
        clean_workspace()

    def test_one_folder_holding_every_file(self):
        project = files.write_project("piano-facts", [
            c("index.html", PAGE, "html"), c("css/style.css", CSS, "css"),
            c("script.js", JS, "javascript"),
        ])
        self.assertEqual(project.path, files.workspace() / "piano-facts")
        self.assertEqual(project.listing, ["index.html", "css/style.css", "script.js"])
        self.assertTrue((project.path / "css" / "style.css").is_file())
        self.assertEqual(project.entry, project.path / "index.html")

    def test_a_second_project_never_merges_into_the_first(self):
        first = files.write_project("site", [c("index.html", PAGE, "html")])
        second = files.write_project("site", [c("index.html", "<p>other</p>", "html")])
        self.assertEqual(second.path.name, "site-2")
        self.assertIn("Pianos", (first.path / "index.html").read_text(encoding="utf-8"))

    def test_a_refused_file_does_not_stop_the_rest(self):
        project = files.write_project("mixed", [
            c("index.html", PAGE, "html"), c("install.bat", "del *", "bat"),
        ])
        self.assertEqual(project.listing, ["index.html"])
        self.assertEqual(len(project.refused), 1)
        self.assertFalse(any(project.path.rglob("*.bat")))

    def test_nothing_writable_leaves_no_folder(self):
        with self.assertRaises(files.FileRefused):
            files.write_project("empty", [c("run.bat", "del *", "bat")])
        self.assertFalse((files.workspace() / "empty").exists())

    def test_two_blocks_with_one_name_are_both_kept(self):
        project = files.write_project("dupes", [
            c("a.css", "a { }\nb { }", "css"), c("a.css", "c { }\nd { }", "css"),
        ])
        self.assertEqual(project.listing, ["a.css", "a-2.css"])

    def test_reading_a_project_back_skips_what_is_not_hers(self):
        """recent() runs on the UI thread; node_modules must not be walked."""
        project = files.write_project("with-deps", [c("index.html", PAGE, "html")])
        deps = project.path / "node_modules" / "left-pad"
        deps.mkdir(parents=True)
        (deps / "index.js").write_text("x", encoding="utf-8")
        deep = project.path / "a" / "b" / "c" / "d"
        deep.mkdir(parents=True)
        (deep / "too-deep.js").write_text("x", encoding="utf-8")
        loaded = files.load_project(project.path)
        self.assertEqual(loaded.listing, ["index.html"])

    def test_projects_show_up_as_recent(self):
        """recent() only looked at files, so a new website was invisible."""
        files.write_project("recent-site", [c("index.html", PAGE, "html")])
        newest = files.recent(5)[0]
        self.assertTrue(newest.is_project)
        self.assertEqual(newest.name, "recent-site")


class Checking(unittest.TestCase):
    def setUp(self):
        clean_workspace()
        self.root = files.workspace()

    def put(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_python_that_does_not_parse_is_caught(self):
        self.assertEqual(files.check(self.put("ok.py", "x = 1\n")), "")
        problem = files.check(self.put("bad.py", "def f(:\n    pass\n"))
        self.assertIn("line 1", problem)

    def test_checking_never_runs_the_file(self):
        marker = self.root / "ran.txt"
        self.put("side.py", f"open(r'{marker}', 'w').write('x')\n")
        files.check(self.root / "side.py")
        self.assertFalse(marker.exists())

    def test_json_is_parsed(self):
        self.assertEqual(files.check(self.put("ok.json", '{"a": 1}')), "")
        self.assertNotEqual(files.check(self.put("bad.json", '{"a": }')), "")

    @unittest.skipUnless(files._node(), "Node is not installed")
    def test_javascript_is_parsed_by_node(self):
        self.assertEqual(files.check(self.put("ok.js", JS)), "")
        self.assertEqual(files.check(self.put("mod.js", "export const a = 1;\n")), "")
        problem = files.check(self.put("bad.js", "const a = ;\n"))
        self.assertIn("line 1", problem)
        self.assertIn("SyntaxError", problem)

    def test_a_page_with_a_dead_link_is_caught(self):
        page = self.put("index.html", PAGE)
        self.assertIn("style.css", files.check(page))
        self.put("style.css", CSS)
        self.put("script.js", JS)
        self.assertEqual(files.check(page), "")

    def test_a_cut_off_reply_is_recognised(self):
        self.assertFalse(files.is_truncated(WEBSITE_REPLY))
        self.assertTrue(files.is_truncated("FILE: a.js\n```javascript\nconst a = 1;\nconst b ="))


class Opening(unittest.TestCase):
    def setUp(self):
        clean_workspace()
        self.launched = []
        self._popen = files.subprocess.Popen
        self._browser = files.webbrowser.open
        files.subprocess.Popen = lambda command, **kw: self.launched.append(command)
        files.webbrowser.open = lambda url: self.launched.append(["browser", url])

    def tearDown(self):
        files.subprocess.Popen = self._popen
        files.webbrowser.open = self._browser

    def test_preview_is_for_pages_in_the_workspace_only(self):
        project = files.write_project("site", [
            c("index.html", PAGE, "html"), c("script.js", JS, "javascript"),
        ])
        files.preview(project.entry)
        self.assertEqual(self.launched[0][0], "browser")
        self.assertTrue(self.launched[0][1].startswith("file:///"))
        with self.assertRaises(files.FileRefused):
            files.preview(project.path / "script.js")
        with self.assertRaises(files.FileRefused):
            files.preview(Path.home() / "elsewhere.html")

    def test_opening_a_project_opens_the_folder_not_a_file(self):
        project = files.write_project("site", [c("index.html", PAGE, "html")])
        files.open_file(project.path)
        self.assertEqual(Path(self.launched[0][-1]), project.path)

    def test_a_script_is_never_handed_to_the_browser_or_the_shell(self):
        written = files.write("tool.py", "print('hi')\nprint('there')\n", "python")
        self.assertIsNone(written.entry)
        files.open_file(written.path)
        program = Path(self.launched[0][0]).stem.lower()
        self.assertNotIn(program, ("python", "pythonw", "cmd", "browser"))


class EndToEnd(unittest.TestCase):
    def setUp(self):
        clean_workspace()
        self.e = Engine()
        self.e.journal.clear()
        self._stream = llm.stream_chat

    def tearDown(self):
        llm.stream_chat = self._stream

    def ask(self, request, reply):
        fake = FakeStream((reply,))
        llm.stream_chat = fake
        text = "".join(self.e.stream_reply("file", request, "qwen2.5-coder:7b"))
        return text, fake

    def test_a_website_becomes_a_named_folder(self):
        text, fake = self.ask("make me an interactive website about pianos", WEBSITE_REPLY)
        project = self.e.written[0]
        self.assertTrue(project.is_project)
        self.assertEqual(project.name, "piano-facts")
        self.assertEqual(project.listing, ["index.html", "style.css", "script.js"])
        self.assertIn("Made **piano-facts/**", text)
        self.assertIn("index.html, style.css, script.js", text)
        self.assertIn("Checked", text)
        self.assertIn("build a website", fake.system)

    def test_it_is_journalled_with_the_folder(self):
        self.ask("make me an interactive website about pianos", WEBSITE_REPLY)
        entry = self.e.journal.recent(1)[0]
        self.assertIn("piano-facts", entry.summary)
        self.assertEqual(Path(entry.path), self.e.written[0].path)
        self.assertIn(str(self.e.written[0].path), self.e.journal.briefing())

    def test_a_site_written_as_one_page_still_gets_a_folder(self):
        reply = f"Here.\n\n```html\n{PAGE}\n```\n"
        self.ask("build a landing page for my shop", reply)
        project = self.e.written[0]
        self.assertTrue(project.is_project)
        self.assertEqual(project.listing, ["index.html"])

    def test_unnamed_blocks_end_up_linked_and_working(self):
        reply = (
            f"```html\n{PAGE}\n```\n\n```css\n{CSS}\n```\n\n```javascript\n{JS}\n```\n"
        )
        text, _ = self.ask("make a website about lamps", reply)
        project = self.e.written[0]
        self.assertEqual(project.name, "lamps-website")
        self.assertEqual(files.check(project.entry), "")
        self.assertNotIn("Check index.html", text)

    def test_broken_javascript_is_reported_not_hidden(self):
        if not files._node():
            self.skipTest("Node is not installed")
        reply = WEBSITE_REPLY.replace(JS, "const broken = ;")
        text, _ = self.ask("make a website about pianos", reply)
        self.assertIn("This still needs work", text)
        self.assertIn("script.js: line 1: SyntaxError", text)
        self.assertIn("fix it", text)

    def test_a_cut_off_site_says_which_file_is_incomplete(self):
        reply = WEBSITE_REPLY.rstrip().rstrip("`").rstrip()
        text, _ = self.ask("make a website about pianos", reply)
        self.assertIn("cut off", text)
        self.assertIn("script.js", text)

    def test_two_scripts_in_one_reply_share_a_folder(self):
        reply = (
            "FILE: reader.py\n```python\ndef read():\n    return 1\n```\n\n"
            "FILE: writer.py\n```python\ndef write():\n    return 2\n```\n"
        )
        self.ask("write a python script to read and one to write", reply)
        project = self.e.written[0]
        self.assertTrue(project.is_project)
        self.assertEqual(project.listing, ["reader.py", "writer.py"])

    def test_a_script_and_its_usage_example_are_not_a_project(self):
        reply = (
            "FILE: hello.py\n```python\ndef hello():\n    return 'hi'\n```\n\n"
            "Run it:\n```bash\ncd scripts\npython hello.py\n```\n"
        )
        self.ask("write a python script that says hi", reply)
        self.assertFalse(any(w.is_project for w in self.e.written))

    def test_one_script_is_still_one_file(self):
        reply = "FILE: hello.py\n```python\ndef hello():\n    return 'hi'\n```\n"
        text, _ = self.ask("write a python script that says hi", reply)
        self.assertFalse(self.e.written[0].is_project)
        self.assertEqual(self.e.written[0].path.parent, files.workspace())
        self.assertIn("Checked: the py parses.", text)

    def test_a_file_keeps_room_for_itself_in_a_long_conversation(self):
        """History used to fill the window and the file was cut off."""
        for i in range(40):
            self.e.history.append({"role": "user", "content": f"question {i} " + "x" * 300})
            self.e.history.append({"role": "assistant", "content": f"answer {i} " + "y" * 300})
        _, fake = self.ask("make a website about pianos", WEBSITE_REPLY)
        sent = sum(len(m["content"]) for m in fake.messages)
        # The coding model answered, so its own window is the one in play.
        room_left = config.code_num_ctx * self.e.CHARS_PER_TOKEN - sent
        self.assertGreaterEqual(
            room_left, self.e.FILE_RESERVE_TOKENS * self.e.CHARS_PER_TOKEN
        )
        # ...and the request itself is still the last thing in it.
        self.assertEqual(fake.messages[-1]["content"], "make a website about pianos")

    def test_code_is_asked_for_at_a_lower_temperature(self):
        seen = {}

        def fake(messages, model=None, think=None, cancel=None, options=None):
            seen["options"] = options
            yield "ok"

        llm.stream_chat = fake
        list(self.e.stream_reply("file", "write a python script that says hi"))
        self.assertEqual(seen["options"], {"temperature": config.code_temperature})
        # ...and the coding model also gets its larger window, every time.
        list(self.e.stream_reply("file", "write a python script that says hi", "qwen2.5-coder:7b"))
        self.assertEqual(seen["options"]["num_ctx"], config.code_num_ctx)
        list(self.e.stream_reply("file", "write me a note about revision"))
        self.assertIsNone(seen["options"])


if __name__ == "__main__":
    unittest.main()
