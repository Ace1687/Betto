"""Routing: the regex fast path must not hijack ordinary questions."""

import unittest

from tests import support  # noqa: F401 — side effects
from brains import router


class RegexFastPath(unittest.TestCase):
    def test_plain_questions_are_not_web_searches(self):
        r"""B10: "\bwhat is\b.*\?" sent every definition question to DuckDuckGo."""
        for q in [
            "what is a servo motor?",
            "what is a closure in python?",
            "who is calling this function",
            "how do I reverse a list in python?",
            "how many arguments does this take?",
        ]:
            with self.subTest(q=q):
                self.assertNotEqual(router._regex_intent(q), "search")

    def test_explicit_searches_still_route_to_search(self):
        for q in [
            "search for the ollama changelog",
            "look up the price of an ESP32",
            "what is the latest version of ollama?",
            "latest news on PyQt",
        ]:
            with self.subTest(q=q):
                self.assertEqual(router._regex_intent(q), "search")

    def test_task_and_memory_commands_still_caught(self):
        self.assertEqual(router._regex_intent("add task buy milk"), "task")
        self.assertEqual(router._regex_intent("list tasks"), "task")
        self.assertEqual(router._regex_intent("remember my exam is on the 14th"), "memory")
        self.assertEqual(router._regex_intent("what do you remember about my exam"), "memory")

    def test_code_requests_are_not_tasks_or_searches(self):
        for q in ["write a function to reverse a list",
                  "build me a website",
                  "fix this traceback"]:
            with self.subTest(q=q):
                # "file" joined the list in 2.2: building a website writes
                # one. The point of this test is unchanged - never a task,
                # never a search.
                self.assertIn(router._regex_intent(q), (None, "chat", "file"))


class ModelLabels(unittest.TestCase):
    def test_model_cannot_route_to_memory(self):
        """B11: only the regex recognises a real memory command.

        The 0.8B classifier labels ordinary questions "memory", and
        handle_memory then answers with its usage line instead of the answer.
        """
        self.assertEqual(router._LABEL_MAP["memory"], "chat")
        parsed = router._parse('{"intent":"memory","kind":"quick"}')
        self.assertEqual(parsed, ("chat", "quick"))

    def test_other_labels_map_as_before(self):
        self.assertEqual(router._parse('{"intent":"todo","kind":"quick"}'), ("task", "quick"))
        self.assertEqual(router._parse('{"intent":"answer","kind":"code"}'), ("chat", "code"))
        self.assertEqual(router._parse('{"intent":"search","kind":"quick"}'), ("search", "quick"))

    def test_garbage_is_rejected_not_guessed(self):
        self.assertIsNone(router._parse("no json here"))
        self.assertIsNone(router._parse('{"intent":"nonsense","kind":"quick"}'))
        self.assertIsNone(router._parse("{broken"))

    def test_unknown_kind_falls_back_to_general(self):
        self.assertEqual(router._parse('{"intent":"answer","kind":"wat"}'), ("chat", "general"))


class FileRequests(unittest.TestCase):
    """The file intent is regex-only, like task and memory: the 0.8B
    classifier gets no vote on something that writes to disk."""

    def test_asking_for_a_file_routes_to_file(self):
        for q in [
            "write a python script that renames every file in a folder",
            "make me a script to resize photos",
            "save this as notes.md",
            "save it to a file",
            "put that in a file",
            "create a file with the servo wiring",
            "write me a note about servo motors",
            "make a markdown note",
        ]:
            with self.subTest(q=q):
                self.assertEqual(router._regex_intent(q), "file")

    def test_a_memory_command_is_still_a_memory(self):
        """'make a note that X' is a fact to remember; 'a note about X' is a
        document. The difference is 'that' versus 'about'."""
        self.assertEqual(
            router._regex_intent("make a note that I prefer dark mode"), "memory"
        )
        self.assertEqual(
            router._regex_intent("remember my exam is on the 14th"), "memory"
        )

    def test_ordinary_code_questions_are_not_file_requests(self):
        for q in [
            "write a function to reverse a list",
            "how do I open a file in python?",
            "what is a file descriptor?",
            "explain how a servo motor works",
        ]:
            with self.subTest(q=q):
                self.assertNotEqual(router._regex_intent(q), "file")

    def test_task_commands_still_win(self):
        self.assertEqual(router._regex_intent("add task write the report"), "task")

    def test_classify_returns_file_directly_with_a_code_kind(self):
        decision = router.classify("write a python script that renames files")
        self.assertEqual(decision.intent, "file")
        self.assertEqual(decision.kind, "code")
        self.assertEqual(decision.source, "regex")

    def test_the_model_cannot_invent_a_file_intent(self):
        self.assertIsNone(router._parse('{"intent":"file","kind":"code"}'))


if __name__ == "__main__":
    unittest.main()
