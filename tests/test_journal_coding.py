"""What Betto remembers doing, and what she knows about each language."""

import tempfile
import unittest
from pathlib import Path

from tests import support  # noqa: F401 - side effects: temp data dir
from tests.support import FakeStream

import journal
from brains import coding, llm
from brains.engine import Engine
from config import config


class Recording(unittest.TestCase):
    def setUp(self):
        self.j = journal.Journal()
        self.j.clear()

    def test_an_entry_keeps_its_place(self):
        self.j.record(journal.FILE, "wrote renamer.py", "C:/Betto files/renamer.py")
        entry = self.j.recent(1)[0]
        self.assertEqual(entry.kind, journal.FILE)
        self.assertIn("renamer.py", entry.summary)
        self.assertIn("Betto files", entry.path)
        self.assertEqual(entry.ago, "just now")

    def test_newest_first(self):
        self.j.record(journal.TASK, "first")
        self.j.record(journal.TASK, "second")
        self.assertEqual([e.summary for e in self.j.recent(2)], ["second", "first"])

    def test_search_covers_summary_and_path(self):
        self.j.record(journal.FILE, "wrote servo.ino", "C:/Betto files/servo.ino")
        self.assertEqual(len(self.j.search("servo")), 1)
        self.assertEqual(len(self.j.search("Betto files")), 1)
        self.assertEqual(self.j.search("nothing like this"), [])

    def test_filtering_by_kind(self):
        self.j.record(journal.FILE, "a file")
        self.j.record(journal.TASK, "a task")
        self.assertEqual(len(self.j.recent(10, kind=journal.FILE)), 1)


class Briefing(unittest.TestCase):
    def setUp(self):
        self.j = journal.Journal()
        self.j.clear()

    def test_empty_journal_says_nothing(self):
        self.assertEqual(self.j.briefing(), "")

    def test_a_written_file_appears_with_its_path(self):
        self.j.record(journal.FILE, "wrote renamer.py", "C:/Betto files/renamer.py")
        text = self.j.briefing()
        self.assertIn("renamer.py", text)
        self.assertIn("C:/Betto files", text)

    def test_facts_are_left_out(self):
        """They are already retrieved by relevance; repeating them here would
        put every saved fact into every prompt."""
        self.j.record(journal.FACT, "remembered the exam is worth 40 percent")
        self.j.record(journal.FILE, "wrote a.py", "C:/x/a.py")
        text = self.j.briefing()
        self.assertNotIn("40 percent", text)
        self.assertIn("a.py", text)

    def test_the_briefing_stays_short(self):
        for i in range(40):
            self.j.record(journal.FILE, f"wrote file{i}.py", f"C:/x/file{i}.py")
        self.assertLessEqual(self.j.briefing().count("\n- "), journal.Journal.PROMPT_LIMIT)


class EngineRecords(unittest.TestCase):
    """Side effects have to reach the journal, or none of this works."""

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="betto-j-"))
        config.files_dir = self.work
        config.notes_dir = self.work
        self.e = Engine()
        self.e.journal.clear()
        self._real = llm.stream_chat

    def tearDown(self):
        llm.stream_chat = self._real
        config.files_dir = support.FILES_DIR
        config.notes_dir = support.NOTES_DIR

    def test_writing_a_file_is_recorded_with_where(self):
        llm.stream_chat = FakeStream(
            ("FILE: renamer.py\n```python\nimport os\nprint(1)\n```",)
        )
        list(self.e.stream_reply("file", "write a python script"))
        entry = self.e.journal.recent(1)[0]
        self.assertEqual(entry.kind, journal.FILE)
        self.assertIn("renamer.py", entry.summary)
        self.assertTrue(entry.path.endswith("renamer.py"))

    def test_a_note_is_recorded_as_a_note(self):
        llm.stream_chat = FakeStream(("# Servos\n\nThey rotate.",))
        list(self.e.stream_reply("file", "write me a note about servos"))
        self.assertEqual(self.e.journal.recent(1)[0].kind, journal.NOTE)

    def test_adding_a_task_is_recorded(self):
        self.e.handle_task("add task revise biology")
        entry = self.e.journal.recent(1)[0]
        self.assertEqual(entry.kind, journal.TASK)
        self.assertIn("revise biology", entry.summary)

    def test_saving_a_snippet_is_recorded(self):
        self.e.save_snippet("x = 1\ny = 2", "python", "conf.py")
        self.assertIn("conf.py", self.e.journal.recent(1)[0].summary)

    def test_the_model_is_told_what_she_did(self):
        fake = FakeStream()
        llm.stream_chat = fake
        self.e.journal.record(journal.FILE, "wrote renamer.py", "C:/Betto files/renamer.py")
        list(self.e.stream_chat("where did you put that script?"))
        self.assertIn("renamer.py", fake.system)
        self.assertIn("C:/Betto files", fake.system)


class LanguageDetection(unittest.TestCase):
    def test_each_language_is_recognised(self):
        cases = {
            "write a python script to rename files": "python",
            "fix this c++ compile error": "cpp",
            "an arduino sketch for a servo": "cpp",
            "add an event listener in javascript": "javascript",
            "center this div with css": "css",
            "write the html for a contact form": "html",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertIn(expected, coding.detect(text))

    def test_an_extension_is_enough(self):
        self.assertIn("python", coding.detect("what is wrong with main.py"))
        self.assertIn("cpp", coding.detect("look at sketch.ino"))

    def test_a_website_request_brings_html_and_css(self):
        found = coding.detect("build me a landing page")
        self.assertIn("html", found)
        self.assertIn("css", found)

    def test_plain_prose_detects_nothing(self):
        self.assertEqual(coding.detect("explain how a servo motor works"), [])
        self.assertEqual(coding.detect("what is on my list"), [])

    def test_guidance_is_capped(self):
        """Packs compete with the conversation for a 4096-token window."""
        text = "python c++ javascript css html all at once"
        self.assertLessEqual(coding.guidance(text).count("House rules"), 1)
        self.assertLessEqual(len(coding.detect(text)), 5)
        self.assertLess(len(coding.guidance(text)), 2600)


class Packs(unittest.TestCase):
    def test_every_language_has_a_pack(self):
        for language in ("python", "cpp", "javascript", "css", "html"):
            with self.subTest(language=language):
                self.assertTrue(coding.pack(language), language)

    def test_a_missing_pack_is_empty_not_an_error(self):
        self.assertEqual(coding.pack("cobol"), "")

    def test_guidance_reaches_the_prompt(self):
        text = coding.guidance("write a python script")
        self.assertIn("pathlib", text)
        self.assertIn("House rules", text)

    def test_the_readme_is_not_offered_as_a_language(self):
        self.assertNotIn("readme", coding.languages_available())

    def test_editing_a_pack_takes_effect_after_reload(self):
        original = coding.pack("python")
        path = coding.PACKS / "python.md"
        try:
            path.write_text(original + "\n- A rule he added.\n", encoding="utf-8")
            coding.reload()
            self.assertIn("A rule he added", coding.pack("python"))
        finally:
            path.write_text(original + "\n", encoding="utf-8")
            coding.reload()


class GuidanceInPrompt(unittest.TestCase):
    def setUp(self):
        self.e = Engine()
        self.fake = FakeStream()
        self._real = llm.stream_chat
        llm.stream_chat = self.fake

    def tearDown(self):
        llm.stream_chat = self._real

    def test_a_python_question_gets_the_python_rules(self):
        list(self.e.stream_chat("how do I read a file in python?"))
        self.assertIn("pathlib", self.fake.system)

    def test_a_css_question_gets_the_css_rules(self):
        list(self.e.stream_chat("how do I center a div with css?"))
        self.assertIn("Grid", self.fake.system)

    def test_an_ordinary_question_gets_no_rules(self):
        list(self.e.stream_chat("how does a servo motor work?"))
        self.assertNotIn("House rules", self.fake.system)


if __name__ == "__main__":
    unittest.main()


class LanguageDrivesTheModel(unittest.TestCase):
    """Naming a language should reach the coding model, not whatever is warm."""

    def setUp(self):
        self.e = Engine()
        self._models = llm.list_models
        self._loaded = llm.loaded_models
        llm.list_models = lambda refresh=False: [
            "qwen2.5-coder:7b", "qwen3.5:4b-q4_K_M", "llama3.2:1b",
        ]
        # The small chat model is warm and the coder is not - the case where
        # "prefer what's loaded" would otherwise win.
        llm.loaded_models = lambda: ["llama3.2:1b"]

    def tearDown(self):
        llm.list_models = self._models
        llm.loaded_models = self._loaded

    def test_a_bare_file_mention_still_reaches_the_coder(self):
        plan = self.e.plan("what is wrong with main.py")
        self.assertEqual(plan.kind, "code")
        self.assertTrue(plan.model.startswith("qwen2.5-coder"), plan.model)

    def test_a_css_question_reaches_the_coder(self):
        self.assertTrue(
            self.e.plan("how do I center a div with css").model.startswith(
                "qwen2.5-coder"
            )
        )

    def test_an_ordinary_question_is_left_alone(self):
        plan = self.e.plan("how does a servo motor work")
        self.assertNotEqual(plan.kind, "code")
