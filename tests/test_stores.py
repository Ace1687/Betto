"""Memory, tasks and chats: search quality, encoding, thread safety."""

import threading
import unittest

from tests import support  # noqa: F401 - side effects: temp data dir

from memory.chats import ChatStore
from memory.store import MemoryStore, keywords
from tasks.manager import TaskManager


class Keywords(unittest.TestCase):
    def test_stopwords_are_dropped(self):
        self.assertEqual(keywords("what do you remember about my exam?"), ["exam"])

    def test_punctuation_does_not_stick_to_words(self):
        """'exam?' never matched a memory containing 'exam'."""
        self.assertIn("exam", keywords("when is my exam?"))

    def test_non_latin_survives(self):
        self.assertEqual(
            keywords("remember my name is عبدالعزيز"),
            ["name", "عبدالعزيز"],
        )

    def test_duplicates_collapse(self):
        self.assertEqual(keywords("exam exam EXAM"), ["exam"])


class MemorySearch(unittest.TestCase):
    def setUp(self):
        self.m = MemoryStore()
        for row in self.m.recent(200):
            self.m.delete(row["id"])

    def test_all_stopword_query_matches_nothing(self):
        self.m.save("my biology exam is worth 40 percent")
        self.assertEqual(self.m.search("what is that"), [])

    def test_relevant_row_is_found(self):
        self.m.save("my biology exam is worth 40 percent")
        self.m.save("I use a Bambu Lab printer")
        hits = self.m.search("how much is the biology exam worth?")
        self.assertEqual(len(hits), 1)
        self.assertIn("40 percent", hits[0]["content"])

    def test_arabic_round_trips_through_sqlite(self):
        text = "الاختبار يوم السبت"
        self.m.save(text)
        self.assertEqual(self.m.recent(1)[0]["content"], text)

    def test_em_dash_round_trips(self):
        self.m.save("exam — Saturday")
        self.assertIn("—", self.m.recent(1)[0]["content"])


class Tasks(unittest.TestCase):
    def setUp(self):
        self.t = TaskManager()
        for status in ("pending", "done"):
            for row in self.t.list(status):
                self.t.delete(row["id"])

    def test_add_returns_the_stored_title(self):
        """B23: add() stripped the title for the DB but returned the raw one,
        so the confirmation message and the sidebar disagreed."""
        added = self.t.add("  padded title  ")
        self.assertEqual(added["title"], self.t.list("pending")[0]["title"])

    def test_complete_removes_from_pending(self):
        tid = self.t.add("x")["id"]
        self.t.complete(tid)
        self.assertEqual(self.t.list("pending"), [])
        self.assertEqual(len(self.t.list("done")), 1)


class ThreadSafety(unittest.TestCase):
    """B3: one sqlite3 connection, two threads.

    check_same_thread=False removes the guard, not the hazard: the worker
    thread reads memory for the system prompt while the UI thread refreshes
    the sidebar off the same connection.
    """

    def _hammer(self, store, writer, reader):
        errors = []

        def work(fn):
            try:
                for _ in range(150):
                    fn()
            except Exception as exc:  # noqa: BLE001 - that's the point
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(writer,)),
                   threading.Thread(target=work, args=(reader,))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return errors

    def test_memory_store_survives_concurrent_use(self):
        m = MemoryStore()
        errors = self._hammer(
            m,
            lambda: m.save("fact about the exam"),
            lambda: (m.search("exam"), m.recent(5)),
        )
        self.assertEqual(errors, [])

    def test_task_manager_survives_concurrent_use(self):
        t = TaskManager()
        errors = self._hammer(t, lambda: t.add("thing"), lambda: t.list("pending"))
        self.assertEqual(errors, [])

    def test_chat_store_survives_concurrent_use(self):
        c = ChatStore()
        cid = c.create()
        errors = self._hammer(
            c,
            lambda: c.add_message(cid, "user", "hello"),
            lambda: (c.list(10), c.messages(cid), c.count_user_messages(cid)),
        )
        self.assertEqual(errors, [])


class Chats(unittest.TestCase):
    def setUp(self):
        self.c = ChatStore()

    def test_counting_user_messages_without_loading_them(self):
        """B22: persist() loaded every message on every send just to count."""
        cid = self.c.create()
        self.assertEqual(self.c.count_user_messages(cid), 0)
        self.c.add_message(cid, "user", "one")
        self.c.add_message(cid, "assistant", "reply")
        self.c.add_message(cid, "user", "two")
        self.assertEqual(self.c.count_user_messages(cid), 2)

    def test_delete_empty_leaves_the_current_chat_alone(self):
        """B6: delete_empty() wiped the chat that was open but not yet used."""
        cid = self.c.create()
        self.c.delete_empty(keep=cid)
        self.assertIn(cid, [row["id"] for row in self.c.list(50)])

    def test_delete_empty_removes_unused_chats(self):
        stale = self.c.create()
        self.c.delete_empty(keep=None)
        self.assertNotIn(stale, [row["id"] for row in self.c.list(50)])

    def test_drop_last_assistant(self):
        cid = self.c.create()
        self.c.add_message(cid, "user", "q")
        self.c.add_message(cid, "assistant", "a")
        self.c.drop_last_assistant(cid)
        self.assertEqual([m["role"] for m in self.c.messages(cid)], ["user"])


if __name__ == "__main__":
    unittest.main()
