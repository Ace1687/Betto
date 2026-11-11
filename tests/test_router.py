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
                self.assertIn(router._regex_intent(q), (None, "chat"))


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


if __name__ == "__main__":
    unittest.main()
