"""Engine: intent handling, history integrity, context budget."""

import unittest

from tests import support  # noqa: F401 - side effects: temp data dir
from tests.support import FakeStream

import brains.engine as eng
from brains import llm
from brains.engine import Engine
from config import config


class TaskCommands(unittest.TestCase):
    def setUp(self):
        self.e = Engine()
        for t in self.e.tasks.list("pending"):
            self.e.tasks.delete(t["id"])

    def test_listing_is_not_mistaken_for_adding(self):
        """B12: 'show my new tasks' added a task called 'show my new tasks'."""
        out = self.e.handle_task("show my new tasks")
        self.assertNotIn("Added", out)
        self.assertEqual(self.e.tasks.list("pending"), [])

    def test_add_then_list_then_complete(self):
        added = self.e.handle_task("add task finish accounting revision")
        self.assertIn("finish accounting revision", added)
        pending = self.e.tasks.list("pending")
        self.assertEqual(len(pending), 1)
        tid = pending[0]["id"]
        self.assertIn("Tasks:", self.e.handle_task("list tasks"))
        self.assertIn("done", self.e.handle_task("done " + str(tid)))
        self.assertEqual(self.e.tasks.list("pending"), [])

    def test_title_keeps_its_original_case(self):
        self.e.handle_task("add task Revise L13 Biology")
        self.assertEqual(self.e.tasks.list("pending")[0]["title"], "Revise L13 Biology")

    def test_delete_needs_an_id(self):
        self.assertIn("Which task", self.e.handle_task("delete task"))


class MemoryCommands(unittest.TestCase):
    def setUp(self):
        self.e = Engine()
        for m in self.e.memory.recent(100):
            self.e.memory.delete(m["id"])

    def test_question_is_answered_not_stored(self):
        """Recall must be tested before save, or the question becomes a memory."""
        self.e.handle_memory("remember my exam is on the 14th")
        out = self.e.handle_memory("what do you remember about my exam?")
        self.assertIn("14th", out)
        self.assertEqual(len(self.e.memory.recent(100)), 1)

    def test_forget_beats_save(self):
        self.e.handle_memory("remember I use a Bambu printer")
        mid = self.e.memory.recent(1)[0]["id"]
        self.assertIn("deleted", self.e.handle_memory("forget " + str(mid)))
        self.assertEqual(self.e.memory.recent(100), [])


class SystemPromptMemory(unittest.TestCase):
    def setUp(self):
        self.e = Engine()
        for m in self.e.memory.recent(100):
            self.e.memory.delete(m["id"])
        self.fake = FakeStream()
        self._real = llm.stream_chat
        llm.stream_chat = self.fake

    def tearDown(self):
        llm.stream_chat = self._real

    def test_relevant_fact_is_injected(self):
        self.e.handle_memory("remember my biology exam is worth 40 percent")
        list(self.e.stream_chat("how much is my biology exam worth?"))
        self.assertIn("40 percent", self.fake.system)

    def test_irrelevant_turn_gets_no_facts(self):
        self.e.handle_memory("remember my biology exam is worth 40 percent")
        list(self.e.stream_chat("explain what a servo is"))
        self.assertNotIn("40 percent", self.fake.system)

    def test_base_prompt_is_never_mutated(self):
        self.e.handle_memory("remember my biology exam is worth 40 percent")
        list(self.e.stream_chat("how much is my biology exam worth?"))
        self.assertNotIn("40 percent", self.e.history[0]["content"])


class HistoryIntegrity(unittest.TestCase):
    def setUp(self):
        self.e = Engine()
        self._real = llm.stream_chat

    def tearDown(self):
        llm.stream_chat = self._real

    def roles(self):
        return [m["role"] for m in self.e.history[1:]]

    def test_normal_turn(self):
        llm.stream_chat = FakeStream(("a", "b"))
        list(self.e.stream_chat("hi"))
        self.assertEqual(self.roles(), ["user", "assistant"])

    def test_error_midstream_keeps_the_partial_reply(self):
        llm.stream_chat = FakeStream(("part",), raises=RuntimeError("dropped"))
        with self.assertRaises(RuntimeError):
            list(self.e.stream_chat("hi"))
        self.assertEqual(self.roles(), ["user", "assistant"])
        self.assertEqual(self.e.history[-1]["content"], "part")

    def test_empty_reply_drops_the_dangling_user_turn(self):
        llm.stream_chat = FakeStream(())
        list(self.e.stream_chat("hi"))
        self.assertEqual(self.roles(), [])

    def test_stop_midstream(self):
        llm.stream_chat = FakeStream(("one", "two", "three"))
        gen = self.e.stream_chat("hi")
        next(gen)
        gen.close()
        self.assertEqual(self.roles(), ["user", "assistant"])

    def test_search_turn_is_recorded(self):
        """B7: search replies never entered history, so the next turn was blind."""
        llm.stream_chat = FakeStream(("summary",))
        real_search, real_fmt = eng.search, eng.format_results
        eng.search = lambda q: [{"title": "t", "body": "b", "url": "u"}]
        eng.format_results = lambda r: "1. t"
        try:
            list(self.e.stream_reply("search", "search for the ollama changelog"))
        finally:
            eng.search, eng.format_results = real_search, real_fmt
        self.assertEqual(self.roles(), ["user", "assistant"])
        self.assertEqual(self.e.history[-1]["content"], "summary")


class ContextBudget(unittest.TestCase):
    def setUp(self):
        self.e = Engine()
        self.fake = FakeStream()
        self._real = llm.stream_chat
        llm.stream_chat = self.fake

    def tearDown(self):
        llm.stream_chat = self._real

    def _fill(self, n=30, size=2000):
        for i in range(n):
            self.e.history.append({"role": "user", "content": "q%d " % i + "x" * size})
            self.e.history.append({"role": "assistant", "content": "a%d " % i + "y" * size})

    def test_long_history_is_trimmed_to_fit_num_ctx(self):
        """B8: trimming counted messages, not size, so the window overflowed and
        llama.cpp dropped the system prompt off the front."""
        self._fill()
        list(self.e.stream_chat("and now a short question"))
        chars = sum(len(m["content"]) for m in self.fake.messages)
        self.assertLessEqual(chars, config.num_ctx * 4)

    def test_system_prompt_always_survives(self):
        self._fill(size=4000)
        list(self.e.stream_chat("short"))
        self.assertEqual(self.fake.messages[0]["role"], "system")
        self.assertIn("Betto", self.fake.system)

    def test_newest_turn_always_survives(self):
        self._fill(size=4000)
        list(self.e.stream_chat("the question that matters"))
        self.assertEqual(self.fake.messages[-1]["content"], "the question that matters")

    def test_turns_alternate_after_trimming(self):
        """A reply without its question is worse context than none."""
        self._fill(n=10, size=400)
        list(self.e.stream_chat("now"))
        roles = [m["role"] for m in self.fake.messages]
        self.assertEqual(roles[0], "system")
        body = roles[1:]
        self.assertEqual(body[0], "user")
        for a, b in zip(body, body[1:]):
            self.assertNotEqual(a, b)

    def test_short_history_is_untouched(self):
        self.e.history.append({"role": "user", "content": "earlier question"})
        self.e.history.append({"role": "assistant", "content": "earlier answer"})
        list(self.e.stream_chat("follow-up"))
        contents = [m["content"] for m in self.fake.messages]
        self.assertIn("earlier question", contents)
        self.assertIn("earlier answer", contents)


class ToolIntent(unittest.TestCase):
    def test_prose_commands_are_never_executed(self):
        e = Engine()
        out = e.handle_tool("run the command echo pwned")
        self.assertIn("/run", out)
        self.assertNotIn("pwned\n", out)

    def test_explicit_run_executes(self):
        e = Engine()
        self.assertIn("hello", e.handle_tool("/run echo hello"))


if __name__ == "__main__":
    unittest.main()


class TaskCommandShapes(unittest.TestCase):
    """The regressions that a loose keyword match caused, pinned down."""

    def setUp(self):
        self.e = Engine()
        for status in ("pending", "done"):
            for row in self.e.tasks.list(status):
                self.e.tasks.delete(row["id"])

    def test_a_title_containing_finish_is_still_a_new_task(self):
        out = self.e.handle_task("add task finish L13 revision")
        self.assertIn("Added", out)
        self.assertEqual(
            self.e.tasks.list("pending")[0]["title"], "finish L13 revision"
        )

    def test_a_title_containing_delete_is_still_a_new_task(self):
        self.e.handle_task("add task delete the old 3d prints")
        self.assertEqual(len(self.e.tasks.list("pending")), 1)

    def test_mark_task_n_done(self):
        tid = self.e.tasks.add("something")["id"]
        self.assertIn("done", self.e.handle_task("mark task %d done" % tid))
        self.assertEqual(self.e.tasks.list("pending"), [])

    def test_listing_phrasings(self):
        self.e.tasks.add("a thing")
        for phrasing in ["list tasks", "show my tasks", "my tasks",
                         "what is on my list", "show me all tasks"]:
            with self.subTest(phrasing=phrasing):
                self.assertIn("a thing", self.e.handle_task(phrasing))

    def test_done_without_an_id_asks_rather_than_guessing(self):
        self.assertIn("Which task", self.e.handle_task("mark that task done"))
