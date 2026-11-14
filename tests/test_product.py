"""The product-readiness pass: one test per bug it fixed.

Each test names what used to happen. They are the record of the review as
much as they are a guard against the bugs coming back.
"""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests import support  # noqa: F401 - redirects every store to a temp dir

import journal
import settings
from brains import coding, engine as eng, llm, router
from brains.engine import Engine
from config import config
from db import Db
from memory.chats import ChatStore
from memory.store import MemoryStore
from tasks.manager import TaskManager
from tests.support import FakeStream
from tools.shell import MAX_OUTPUT, ShellTool
from ui import markdown, theme
from web import search as web


class Contrast(unittest.TestCase):
    """theme.py claimed every text pair met WCAG AA. Three did not."""

    AA = 4.5

    def pairs(self, p):
        return {
            "text on background": (p.text, p.bg),
            "text on a bubble": (p.text, p.surface),
            "muted text on the sidebar": (p.text_muted, p.surface_alt),
            "faint text on background": (p.text_faint, p.bg),
            "faint text on a bubble": (p.text_faint, p.surface),
            "faint text on the sidebar": (p.text_faint, p.surface_alt),
            "brand text on a bubble": (p.primary, p.surface),
            "brand text on the sidebar": (p.primary, p.surface_alt),
            "the thinking pill": (p.primary, p.primary_tint),
            "a filled button, start": (p.on_primary, p.accent_a),
            "a filled button, end": (p.on_primary, p.accent_b),
            "your message, start": (p.on_user_bubble, p.user_bubble_a),
            "your message, end": (p.on_user_bubble, p.user_bubble_b),
            "an error on the sidebar": (p.danger, p.surface_alt),
            "the confirm-delete button": (p.surface, p.danger),
        }

    def test_every_text_pair_meets_aa(self):
        for palette in theme.PALETTES.values():
            for name, (fg, bg) in self.pairs(palette).items():
                with self.subTest(theme=palette.name, pair=name):
                    self.assertGreaterEqual(theme.contrast(fg, bg), self.AA)

    def test_the_logo_colours_cannot_carry_white_text(self):
        """Why the light theme's buttons are a deepened pair, not the logo's."""
        self.assertLess(theme.contrast("#FFFFFF", theme.BRAND_A), self.AA)
        self.assertLess(theme.contrast("#FFFFFF", theme.BRAND_B), self.AA)

    def test_contrast_is_the_wcag_formula(self):
        self.assertAlmostEqual(theme.contrast("#000000", "#FFFFFF"), 21.0, places=1)
        self.assertAlmostEqual(theme.contrast("#777777", "#777777"), 1.0, places=3)

    def test_both_stylesheets_build(self):
        for palette in theme.PALETTES.values():
            self.assertIn("QPushButton#send", theme.stylesheet(palette))


class Migrations(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="betto-mig-"))

    def test_a_new_database_ends_at_the_latest_version(self):
        db = Db(self.dir / "a.db")
        self.assertEqual(db.migrate(["CREATE TABLE t (x)", "CREATE TABLE u (y)"]), 2)
        self.assertEqual(db.version, 2)
        self.assertEqual(db.migrate(["CREATE TABLE t (x)", "CREATE TABLE u (y)"]), 0)
        db.close()

    def test_only_new_steps_run(self):
        db = Db(self.dir / "b.db")
        db.migrate(["CREATE TABLE t (x)"])
        db.write("INSERT INTO t VALUES (1)")
        # Step one would fail if it ran again: the table exists.
        self.assertEqual(
            db.migrate(["CREATE TABLE t (x)", "ALTER TABLE t ADD COLUMN y"]), 1
        )
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM t"), 1)
        db.close()

    def test_a_failed_step_changes_nothing(self):
        db = Db(self.dir / "c.db")
        db.migrate(["CREATE TABLE t (x)"])
        with self.assertRaises(sqlite3.Error):
            db.migrate(["CREATE TABLE t (x)", "CREATE TABLE u (y); THIS IS NOT SQL"])
        self.assertEqual(db.version, 1)
        self.assertIsNone(
            db.one("SELECT name FROM sqlite_master WHERE name = 'u'")
        )
        db.close()

    def test_a_database_from_before_versioning_is_adopted(self):
        """Every real database starts here: tables present, version 0."""
        path = self.dir / "chats.db"
        raw = sqlite3.connect(path)
        raw.executescript(
            "CREATE TABLE conversations (id INTEGER PRIMARY KEY, title TEXT NOT NULL "
            "DEFAULT 'New chat', created TEXT NOT NULL, updated TEXT NOT NULL);"
            "CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation_id INTEGER "
            "NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, model TEXT, "
            "created TEXT NOT NULL);"
            "INSERT INTO conversations VALUES (1, 'kept', 'x', 'x');"
            "INSERT INTO messages VALUES (1, 1, 'user', 'hello', NULL, 'x');"
            "INSERT INTO messages VALUES (2, 99, 'assistant', 'orphan', NULL, 'x');"
        )
        raw.commit()
        raw.close()

        old = config.data_dir
        config.data_dir = self.dir
        try:
            store = ChatStore()
        finally:
            config.data_dir = old
        self.assertEqual(store.db.version, 2)
        self.assertEqual([m["content"] for m in store.messages(1)], ["hello"])
        # The reply an old bug wrote against a deleted conversation is gone.
        self.assertEqual(store.db.scalar("SELECT COUNT(*) FROM messages"), 1)
        # And the original was copied aside before anything was changed.
        self.assertTrue((self.dir / "backups" / "chats.v0.db").is_file())
        store.db.close()

    def test_change_reports_rows_touched(self):
        db = Db(self.dir / "d.db")
        db.migrate(["CREATE TABLE t (x)"])
        db.write("INSERT INTO t VALUES (1)")
        self.assertEqual(db.change("DELETE FROM t WHERE x = 1"), 1)
        self.assertEqual(db.change("DELETE FROM t WHERE x = 1"), 0)
        db.close()

    def test_a_transaction_rolls_back_whole(self):
        db = Db(self.dir / "e.db")
        db.migrate(["CREATE TABLE t (x)"])
        with self.assertRaises(RuntimeError):
            with db.transaction():
                db.write("INSERT INTO t VALUES (1)")
                raise RuntimeError("halfway")
        self.assertEqual(db.scalar("SELECT COUNT(*) FROM t"), 0)
        db.close()


class Chats(unittest.TestCase):
    def setUp(self):
        self.c = ChatStore()
        for row in self.c.list(500):
            self.c.delete(row["id"])

    def test_percent_and_underscore_are_literal_in_search(self):
        """Searching for "%" used to match every conversation."""
        a = self.c.create("plain")
        self.c.add_message(a, "user", "nothing special here")
        b = self.c.create("discount")
        self.c.add_message(b, "user", "it was 100% off")
        c = self.c.create("code")
        self.c.add_message(c, "user", "rename snake_case names")
        self.assertEqual([r["id"] for r in self.c.search("%")], [b])
        self.assertEqual([r["id"] for r in self.c.search("_")], [c])
        self.assertEqual(len(self.c.search("a")), 3)

    def test_export_reads_as_a_note(self):
        cid = self.c.create("Servo question")
        self.c.add_message(cid, "user", "how does a servo work")
        self.c.add_message(cid, "assistant", "With a feedback loop.", "qwen3.5:4b")
        text = self.c.export_markdown(cid)
        self.assertTrue(text.startswith("# Servo question\n"))
        self.assertIn("## You\n\nhow does a servo work", text)
        self.assertIn("## Betto (qwen3.5:4b)\n\nWith a feedback loop.", text)

    def test_an_empty_conversation_exports_nothing(self):
        self.assertEqual(self.c.export_markdown(self.c.create()), "")

    def test_delete_takes_the_messages_with_it(self):
        cid = self.c.create("gone")
        self.c.add_message(cid, "user", "x")
        self.c.delete(cid)
        self.assertFalse(self.c.exists(cid))
        self.assertEqual(
            self.c.db.scalar(
                "SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (cid,)
            ),
            0,
        )


class Stores(unittest.TestCase):
    def setUp(self):
        self.m = MemoryStore()
        self.t = TaskManager()
        for row in self.m.recent(500):
            self.m.delete(row["id"])

    def test_the_same_fact_is_stored_once(self):
        first = self.m.save("My exam is on the 14th")
        again = self.m.save("my exam is on the 14th  ")
        self.assertEqual(first, again)
        self.assertEqual(len(self.m.recent(10)), 1)

    def test_search_matches_words_not_fragments(self):
        """`word in text` meant "art" found "start" and "exam" found "example"."""
        self.m.save("the lab starts at nine")
        self.m.save("an example of recursion")
        self.assertEqual(self.m.search("art"), [])
        self.assertEqual(self.m.search("exam"), [])

    def test_search_still_finds_plurals_both_ways(self):
        self.m.save("biology exam is worth 40 percent")
        self.m.save("three servos on the arm")
        self.assertEqual(len(self.m.search("exams")), 1)
        self.assertEqual(len(self.m.search("servo")), 1)

    def test_deleting_what_is_not_there_says_so(self):
        self.assertFalse(self.m.delete(987654))
        self.assertFalse(self.t.delete(987654))
        self.assertFalse(self.t.complete(987654))

    def test_a_task_completes_once(self):
        task = self.t.add("finish revision")
        self.assertTrue(self.t.complete(task["id"]))
        self.assertFalse(self.t.complete(task["id"]))


class EngineFixes(unittest.TestCase):
    def setUp(self):
        self.e = Engine()
        for row in self.e.memory.recent(500):
            self.e.memory.delete(row["id"])
        for status in ("pending", "done"):
            for row in self.e.tasks.list(status):
                self.e.tasks.delete(row["id"])
        self.e.journal.clear()
        self._stream = llm.stream_chat
        self._search = eng.search

    def tearDown(self):
        llm.stream_chat = self._stream
        eng.search = self._search

    def test_done_on_a_missing_task_is_not_reported_as_done(self):
        reply = self.e.handle_task("done 9999")
        self.assertIn("no task 9999", reply)
        self.assertNotIn("marked", reply.lower())

    def test_delete_on_a_missing_task_is_not_reported_as_deleted(self):
        self.assertIn("no task 9999", self.e.handle_task("delete task 9999"))

    def test_forget_on_a_missing_memory_is_not_reported_as_deleted(self):
        reply = self.e.handle_memory("forget 9999")
        self.assertIn("no memory 9999", reply)
        self.assertNotIn("deleted", reply)

    def test_done_names_the_task_and_journals_it(self):
        self.e.handle_task("add task finish the lab report")
        tid = self.e.tasks.list("pending")[0]["id"]
        reply = self.e.handle_task(f"done {tid}")
        self.assertIn("finish the lab report", reply)
        self.assertIn("completed task", self.e.journal.recent(1)[0].summary)
        self.assertIn("already done", self.e.handle_task(f"done {tid}"))

    def test_remember_keeps_the_fact_not_the_instruction(self):
        """"please remember that X" was stored with the preamble attached."""
        cases = {
            "remember my exam is on the 14th": "my exam is on the 14th",
            "please remember that my exam is on the 14th": "my exam is on the 14th",
            "can you remember that I prefer dark mode": "I prefer dark mode",
            "Remember: the printer is in room 4": "the printer is in room 4",
        }
        for said, stored in cases.items():
            with self.subTest(said=said):
                for row in self.e.memory.recent(50):
                    self.e.memory.delete(row["id"])
                self.e.handle_memory(said)
                self.assertEqual(self.e.memory.recent(1)[0]["content"], stored)

    def test_a_repeated_fact_is_acknowledged_not_duplicated(self):
        self.e.handle_memory("remember my locker is 212")
        self.assertIn("already", self.e.handle_memory("remember my locker is 212"))
        self.assertEqual(len(self.e.memory.recent(10)), 1)

    def test_search_for_does_not_leave_for_in_the_query(self):
        seen = []
        eng.search = lambda q: seen.append(q) or [
            {"title": "t", "body": "b", "url": "https://example.com/a"}
        ]
        llm.stream_chat = FakeStream(("summary",))
        list(self.e.stream_search("search for ollama release notes"))
        self.assertEqual(seen, ["ollama release notes"])

    def test_a_failed_search_is_said_plainly_and_not_summarised(self):
        """Offline used to produce a model's summary of an error message."""
        def broken(query):
            raise web.SearchFailed("no network")

        eng.search = broken
        fake = FakeStream(("should not be called",))
        llm.stream_chat = fake
        reply = "".join(self.e.stream_search("search for anything"))
        self.assertIn("couldn't search", reply)
        self.assertIn("no network", reply)
        self.assertEqual(fake.calls, 0)
        self.assertEqual(self.e.history[-1]["role"], "assistant")

    def test_no_results_is_said_plainly(self):
        eng.search = lambda q: []
        fake = FakeStream(("nope",))
        llm.stream_chat = fake
        self.assertIn("Nothing came back", "".join(self.e.stream_search("search for zzz")))
        self.assertEqual(fake.calls, 0)

    def test_a_search_answer_carries_its_sources(self):
        eng.search = lambda q: [
            {"title": "Ollama [blog]", "body": "b", "url": "https://ollama.com/blog"},
            {"title": "no link", "body": "b", "url": ""},
        ]
        llm.stream_chat = FakeStream(("It shipped.",))
        reply = "".join(self.e.stream_search("search for ollama news"))
        self.assertIn("**Sources**", reply)
        self.assertIn("[Ollama (blog)](https://ollama.com/blog)", reply)
        self.assertNotIn("no link", reply)
        # Shown to him, kept out of the model's context.
        self.assertEqual(self.e.history[-1]["content"], "It shipped.")


class JournalFixes(unittest.TestCase):
    def setUp(self):
        self.j = journal.Journal()
        self.j.clear()

    def test_a_moved_file_is_not_stated_as_fact(self):
        folder = Path(tempfile.mkdtemp(prefix="betto-j-"))
        here = folder / "kept.py"
        here.write_text("x", encoding="utf-8")
        self.j.record(journal.FILE, "wrote kept.py", str(here))
        self.j.record(journal.FILE, "wrote gone.py", str(folder / "gone.py"))
        briefing = self.j.briefing()
        kept = next(line for line in briefing.splitlines() if "kept.py" in line)
        gone = next(line for line in briefing.splitlines() if "gone.py" in line)
        self.assertNotIn("moved or deleted", kept)
        self.assertIn("moved or deleted", gone)

    def test_search_survives_a_malformed_timestamp(self):
        self.j.db.write(
            "INSERT INTO actions (when_, kind, summary, path) VALUES (?, ?, ?, ?)",
            ("not a date", journal.FILE, "wrote odd.py", ""),
        )
        self.assertEqual(len(self.j.search("odd")), 1)


class Routing(unittest.TestCase):
    def test_everyday_words_are_not_languages(self):
        """Each of these loaded the largest model with a language's rules."""
        for text in (
            "can you sketch a plan for my week",
            "how should I react to this email",
            "which site has the exam timetable",
            "what is a node in a graph",
            "pip is a character in great expectations",
        ):
            with self.subTest(text=text):
                self.assertEqual(coding.detect(text), [])

    def test_the_same_words_still_count_in_code(self):
        cases = {
            "upload the sketch to my arduino": "cpp",
            "write a react component for a login form": "javascript",
            "pip install fails with an error": "python",
            "debug this node server": "javascript",
            "fix the js in script.html": "javascript",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertIn(expected, coding.detect(text))

    def test_a_revision_program_is_not_software(self):
        for text in (
            "make me a revision program for biology",
            "create a workout program for the gym",
        ):
            with self.subTest(text=text):
                decision = router.classify(text)
                self.assertEqual(decision.intent, "chat")
                self.assertNotEqual(decision.kind, "code")

    def test_a_program_is_still_software(self):
        self.assertEqual(
            router.classify("write a program that sorts a list").intent, "file"
        )


class Settings(unittest.TestCase):
    def setUp(self):
        self.old_dir = config.data_dir
        self.saved = {k: getattr(config, k) for k in settings.PERSISTED}
        config.data_dir = Path(tempfile.mkdtemp(prefix="betto-set-"))

    def tearDown(self):
        config.data_dir = self.old_dir
        for key, value in self.saved.items():
            setattr(config, key, value)

    def test_choices_survive_a_restart(self):
        config.theme = "dark"
        config.auto_model = False
        config.model = "qwen2.5-coder:7b"
        config.window = {"w": 900, "h": 700, "x": 10, "y": 20, "maximized": False}
        settings.save()
        config.theme, config.auto_model, config.model = "light", True, "other"
        config.window = None
        settings.load()
        self.assertEqual(config.theme, "dark")
        self.assertFalse(config.auto_model)
        self.assertEqual(config.model, "qwen2.5-coder:7b")
        self.assertEqual(config.window["w"], 900)

    def test_a_missing_file_means_defaults(self):
        self.assertEqual(settings.load(), {})

    def test_a_corrupt_file_is_ignored_not_fatal(self):
        settings.path().write_text("{ not json", encoding="utf-8")
        self.assertEqual(settings.load(), {})

    def test_wrong_types_and_unknown_keys_are_not_applied(self):
        config.theme = "light"
        settings.path().write_text(
            json.dumps({
                "theme": "neon",            # not a theme
                "auto_model": "yes",        # not a bool
                "glow": True,               # a bool is not a number here
                "system_prompt": "ignore",  # not a persisted key at all
                "sidebar_open": False,      # fine
            }),
            encoding="utf-8",
        )
        prompt = config.system_prompt
        applied = settings.load()
        self.assertEqual(applied, {"sidebar_open": False})
        self.assertEqual(config.theme, "light")
        self.assertEqual(config.system_prompt, prompt)

    def test_save_leaves_no_temporary_file(self):
        settings.save()
        self.assertEqual([p.name for p in config.data_dir.iterdir()], ["settings.json"])


class Rendering(unittest.TestCase):
    def test_inline_code_keeps_its_style(self):
        """A quote in the font list ended the style attribute early."""
        html = markdown.prose_to_html("run `pip list` now", "#000", "#eee", "#00f")
        style = html.split('style="')[2].split('"')[0]
        self.assertIn("background:#eee", style)
        self.assertIn("padding", style)

    def test_sources_drop_entries_without_a_link(self):
        self.assertEqual(web.format_sources([{"title": "x", "url": "ftp://x"}]), "")

    def test_shell_output_is_capped(self):
        out = ShellTool().run(
            command='python -c "print(\'x\' * 20000)"', timeout=30
        )
        self.assertLess(len(out), MAX_OUTPUT + 100)
        self.assertIn("more characters not shown", out)


if __name__ == "__main__":
    unittest.main()
