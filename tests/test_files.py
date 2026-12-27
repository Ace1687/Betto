"""Writing files from model output.

The model's suggested filename is untrusted input, so most of this is about
what happens when it is hostile or merely wrong.
"""

import tempfile
import unittest
from pathlib import Path

from tests import support  # noqa: F401 - side effects: temp data dir

import files
from config import config


class Naming(unittest.TestCase):
    def test_a_plain_name_survives(self):
        self.assertEqual(files.safe_name("rename_photos.py"), "rename-photos.py")

    def test_directories_are_dropped_not_followed(self):
        for raw in (
            "../../secrets.txt",
            "..\\..\\secrets.txt",
            "/etc/passwd.txt",
            "C:\\Windows\\System32\\drivers\\etc\\hosts.txt",
            "\\\\server\\share\\thing.txt",
            "subdir/nested/thing.py",
        ):
            with self.subTest(raw=raw):
                name = files.safe_name(raw)
                self.assertNotIn("/", name)
                self.assertNotIn("\\", name)
                self.assertNotIn("..", name)

    def test_illegal_characters_are_stripped(self):
        self.assertEqual(files.safe_name('we:ir"d<>|?*.txt'), "weird.txt")

    def test_windows_device_names_are_defused(self):
        for raw in ("CON.txt", "nul.py", "LPT1.md", "com9.json"):
            with self.subTest(raw=raw):
                stem = Path(files.safe_name(raw)).stem
                self.assertNotIn(stem.lower(), files._RESERVED)

    def test_trailing_dots_and_spaces_go(self):
        name = files.safe_name("report.  ")
        self.assertFalse(name.endswith(" "))
        self.assertTrue(name.endswith(".txt"))

    def test_executables_are_refused_out_loud(self):
        for raw in ("cleanup.bat", "setup.exe", "go.ps1", "x.vbs", "a.cmd"):
            with self.subTest(raw=raw):
                with self.assertRaises(files.FileRefused) as caught:
                    files.safe_name(raw)
                self.assertIn("double-click", str(caught.exception))

    def test_an_unknown_extension_falls_back(self):
        self.assertTrue(files.safe_name("thing.wibble").endswith(".txt"))
        self.assertTrue(files.safe_name("thing.wibble", ".py").endswith(".py"))

    def test_no_extension_takes_the_language_default(self):
        self.assertEqual(files.safe_name("renamer", ".py"), "renamer.py")

    def test_empty_input_still_produces_a_name(self):
        self.assertTrue(files.safe_name("").endswith(".txt"))
        self.assertTrue(len(files.safe_name("")) > 4)

    def test_absurdly_long_names_are_cut(self):
        name = files.safe_name("x" * 500 + ".py")
        self.assertLessEqual(len(name), files.MAX_NAME + 4)


class Writing(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="betto-work-"))
        self.notes = Path(tempfile.mkdtemp(prefix="betto-notes-"))
        config.files_dir = self.work
        config.notes_dir = self.notes

    def tearDown(self):
        config.files_dir = support.FILES_DIR
        config.notes_dir = support.NOTES_DIR

    def test_code_lands_in_the_workspace(self):
        written = files.write("hello.py", "print('hi')", "python")
        self.assertEqual(written.path.parent, self.work.resolve())
        self.assertEqual(written.path.read_text(encoding="utf-8"), "print('hi')\n")

    def test_markdown_lands_in_the_notes_folder(self):
        written = files.write("servos.md", "# Servos\n\nNotes.", "markdown")
        self.assertEqual(written.path.parent, self.notes.resolve())
        self.assertTrue(written.is_note)

    def test_nothing_is_ever_overwritten(self):
        first = files.write("notes.txt", "one")
        second = files.write("notes.txt", "two")
        self.assertNotEqual(first.path, second.path)
        self.assertEqual(first.path.read_text(encoding="utf-8"), "one\n")
        self.assertEqual(second.path.name, "notes-2.txt")

    def test_a_traversal_attempt_stays_in_the_workspace(self):
        written = files.write("../../../escaped.txt", "nope")
        self.assertEqual(written.path.parent, self.work.resolve())

    def test_oversized_content_is_refused(self):
        with self.assertRaises(files.FileRefused):
            files.write("big.txt", "x" * (files.MAX_BYTES + 1))

    def test_utf8_round_trips(self):
        body = "caf\u00e9 \u2014 \u0645\u0631\u062d\u0628\u0627"
        written = files.write("unicode.txt", body)
        self.assertEqual(written.path.read_text(encoding="utf-8").strip(), body)

    def test_a_trailing_newline_is_added_once(self):
        a = files.write("a.txt", "no newline")
        b = files.write("b.txt", "has one\n")
        self.assertTrue(a.path.read_text(encoding="utf-8").endswith("newline\n"))
        self.assertFalse(b.path.read_text(encoding="utf-8").endswith("\n\n"))


class Opening(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="betto-open-"))
        config.files_dir = self.work
        config.notes_dir = self.work

    def tearDown(self):
        config.files_dir = support.FILES_DIR
        config.notes_dir = support.NOTES_DIR

    def test_a_file_outside_the_workspace_is_refused(self):
        outside = Path(tempfile.mkdtemp()) / "elsewhere.txt"
        outside.write_text("hi", encoding="utf-8")
        self.assertFalse(files.is_ours(outside))
        with self.assertRaises(files.FileRefused):
            files.open_file(outside)
        with self.assertRaises(files.FileRefused):
            files.reveal(outside)

    def test_our_own_file_is_recognised(self):
        written = files.write("mine.txt", "hi")
        self.assertTrue(files.is_ours(written.path))

    def test_a_missing_file_says_so(self):
        written = files.write("gone.txt", "hi")
        written.path.unlink()
        with self.assertRaises(files.FileRefused):
            files.open_file(written.path)

    def test_recent_lists_newest_first(self):
        files.write("one.txt", "1")
        files.write("two.txt", "2")
        names = [f.name for f in files.recent()]
        self.assertIn("one.txt", names)
        self.assertIn("two.txt", names)


class Extraction(unittest.TestCase):
    def test_the_file_line_names_the_file(self):
        reply = "Here you go.\n\nFILE: rename.py\n```python\nimport os\nprint(1)\n```"
        found = files.extract(reply, "write a script")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].name, "rename.py")
        self.assertTrue(found[0].named_by_model)
        self.assertIn("import os", found[0].content)
        self.assertNotIn("```", found[0].content)

    def test_a_name_on_the_fence_also_works(self):
        reply = "```python rename.py\nimport os\nprint(1)\n```"
        found = files.extract(reply, "")
        self.assertEqual(found[0].name, "rename.py")

    def test_an_unnamed_block_is_named_from_its_code(self):
        reply = "```python\ndef rename_all(folder):\n    pass\n```"
        self.assertEqual(files.extract(reply, "")[0].name, "rename-all.py")

    def test_a_class_name_wins_over_the_request(self):
        reply = "```python\nclass PhotoRenamer:\n    pass\n```"
        self.assertEqual(files.extract(reply, "do a thing")[0].name, "photo-renamer.py")

    def test_markdown_is_named_from_its_heading(self):
        reply = "```markdown\n# Servo motors\n\nThey rotate.\n```"
        self.assertEqual(files.extract(reply, "")[0].name, "servo-motors.md")

    def test_html_is_named_from_its_title(self):
        reply = (
            "```html\n<html>\n<head><title>My Page</title></head>\n"
            "<body>hi</body>\n</html>\n```"
        )
        self.assertEqual(files.extract(reply, "")[0].name, "my-page.html")

    def test_the_request_is_the_last_resort(self):
        reply = "```python\nx = 1\ny = 2\n```"
        name = files.extract(reply, "make me a quick config script")[0].name
        self.assertTrue(name.endswith(".py"))
        self.assertIn("make", name)

    def test_a_one_line_snippet_is_not_a_file(self):
        """Otherwise every inline example in a chatty reply lands on the Desktop."""
        self.assertEqual(files.extract("Try `x`:\n```python\nx = 1\n```", ""), [])

    def test_a_one_liner_the_model_named_is_a_file(self):
        reply = "FILE: one.py\n```python\nx = 1\n```"
        self.assertEqual(len(files.extract(reply, "")), 1)

    def test_two_blocks_give_two_files(self):
        reply = (
            "FILE: a.py\n```python\nimport os\nprint(1)\n```\n"
            "and\nFILE: b.md\n```markdown\n# Title\n\ntext\n```"
        )
        found = files.extract(reply, "")
        self.assertEqual([c.name for c in found], ["a.py", "b.md"])

    def test_prose_with_no_fence_yields_nothing(self):
        self.assertEqual(files.extract("Just talking, no code here.", ""), [])

    def test_an_unclosed_fence_is_still_captured(self):
        """A reply cut short by Stop shouldn't silently lose its content."""
        reply = "FILE: partial.py\n```python\nimport os\nprint(1)"
        found = files.extract(reply, "")
        self.assertEqual(len(found), 1)
        self.assertIn("print(1)", found[0].content)

    def test_file_markers_can_be_stripped_for_display(self):
        reply = "Here.\n\nFILE: x.py\n```python\na\nb\n```"
        self.assertNotIn("FILE:", files.strip_file_lines(reply))


if __name__ == "__main__":
    unittest.main()
