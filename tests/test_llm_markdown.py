"""The transport layer and the Markdown renderer, with no network and no Qt."""

import unittest

from tests import support  # noqa: F401 - side effects

from brains import llm
from config import config
from ui import markdown


class Payload(unittest.TestCase):
    def test_request_carries_role_tagged_messages(self):
        body = llm._payload([{"role": "user", "content": "hi"}], False)
        self.assertIn("messages", body)
        self.assertNotIn("prompt", body)
        self.assertEqual(body["messages"][0]["role"], "user")

    def test_runtime_tuning_is_applied(self):
        body = llm._payload([], False)
        self.assertEqual(body["options"]["num_ctx"], config.num_ctx)
        self.assertEqual(body["options"]["num_thread"], config.num_thread)

    def test_caller_options_win(self):
        body = llm._payload([], False, options={"num_ctx": 1024, "temperature": 0})
        self.assertEqual(body["options"]["num_ctx"], 1024)
        self.assertEqual(body["options"]["temperature"], 0)

    def test_keep_alive_minus_one_stays_an_integer(self):
        """Ollama rejects the string "-1" with 'missing unit in duration'."""
        body = llm._payload([], False, keep_alive=-1)
        self.assertIsInstance(body["keep_alive"], int)

    def test_think_is_omitted_unless_asked(self):
        self.assertNotIn("think", llm._payload([], False))
        self.assertIs(llm._payload([], False, think=False)["think"], False)


class ModelResolution(unittest.TestCase):
    def setUp(self):
        self._real = llm.list_models
        self._model = config.model

    def tearDown(self):
        llm.list_models = self._real
        config.model = self._model

    def test_exact_match_wins(self):
        llm.list_models = lambda refresh=False: ["gemma2:9b", "qwen3.5:4b-q4_K_M"]
        config.model = "qwen3.5:4b-q4_K_M"
        self.assertEqual(llm.resolve_model(), "qwen3.5:4b-q4_K_M")

    def test_tag_variant_of_the_same_family_wins(self):
        llm.list_models = lambda refresh=False: ["gemma2:9b", "llama3.2:1b"]
        config.model = "llama3.2"
        self.assertEqual(llm.resolve_model(), "llama3.2:1b")

    def test_last_resort_picks_the_smallest_not_the_alphabetical_first(self):
        """B13: installed[0] on this machine is gemma2:9b - the slowest model
        there is - so a typo in config.model silently chose the worst option."""
        llm.list_models = lambda refresh=False: [
            "gemma2:9b", "llama3.2:1b", "mistral:7b", "qwen3.5:4b-q4_K_M",
        ]
        config.model = "nothing-like-this:1t"
        self.assertEqual(llm.resolve_model(), "llama3.2:1b")

    def test_no_models_installed_returns_none(self):
        llm.list_models = lambda refresh=False: []
        self.assertIsNone(llm.resolve_model())


class ModelSizes(unittest.TestCase):
    def test_parameter_sizes_are_read_from_the_tag(self):
        self.assertEqual(llm._params("llama3.2:1b"), 1.0)
        self.assertEqual(llm._params("qwen3.5:4b-q4_K_M"), 4.0)
        self.assertEqual(llm._params("gemma2:9b"), 9.0)
        self.assertEqual(llm._params("qwen3.5:0.8b-q8_0"), 0.8)

    def test_an_unreadable_tag_sorts_last_rather_than_first(self):
        self.assertGreater(llm._params("phi3:latest"), 9.0)


class StreamParsing(unittest.TestCase):
    def test_content_fragments_are_yielded_and_thinking_is_not(self):
        chunks = [
            b'{"message":{"role":"assistant","thinking":"hmm"}}',
            b'{"message":{"role":"assistant","content":"Hel"}}',
            b"",
            b'{"message":{"role":"assistant","content":"lo"}}',
            b'{"message":{"role":"assistant","content":""},"done":true}',
        ]
        self.assertEqual(list(llm._fragments(chunks)), ["Hel", "lo"])

    def test_malformed_lines_are_skipped_not_fatal(self):
        chunks = [b"not json", b'{"message":{"content":"a"}}', b"\xff\xfe bad utf8"]
        self.assertEqual(list(llm._fragments(chunks)), ["a"])

    def test_utf8_is_decoded_explicitly(self):
        """requests guesses ISO-8859-1 when no charset is sent, which mangles
        em-dashes and Arabic."""
        line = '{"message":{"content":"café — مرحبا"}}'.encode("utf-8")
        self.assertEqual(
            list(llm._fragments([line])),
            ["café — مرحبا"],
        )

    def test_stops_at_done(self):
        chunks = [
            b'{"message":{"content":"a"},"done":true}',
            b'{"message":{"content":"never"}}',
        ]
        self.assertEqual(list(llm._fragments(chunks)), ["a"])

    def test_cancellation_stops_the_stream(self):
        import threading
        cancel = threading.Event()

        def lines():
            yield b'{"message":{"content":"a"}}'
            cancel.set()
            yield b'{"message":{"content":"b"}}'

        self.assertEqual(list(llm._fragments(lines(), cancel)), ["a"])


class Markdown(unittest.TestCase):
    COLOURS = ("#000000", "#eeeeee", "#cccccc", "#0000ff")

    def html(self, raw):
        return markdown.to_html(raw, *self.COLOURS)

    def test_language_tag_is_stripped(self):
        out = self.html("```python\nprint(1)\n```")
        self.assertNotIn("python", out)
        self.assertIn("print(1)", out)

    def test_a_one_word_first_line_of_code_is_not_eaten(self):
        """B20: any single word on the fence line was assumed to be a language
        name, so 'main()' disappeared from the reply."""
        self.assertIn("main()", self.html("```main()\nprint(1)\n```"))
        self.assertIn("main()", [l for l, _ in markdown.measure_lines("```main()\nx\n```")])

    def test_html_in_a_reply_is_escaped_not_executed(self):
        out = self.html("here is `<script>alert(1)</script>`")
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)

    def test_code_block_content_is_escaped(self):
        out = self.html("```html\n<div class='x'>hi</div>\n```")
        self.assertNotIn("<div class", out)
        self.assertIn("&lt;div", out)

    def test_bold_italic_and_links(self):
        out = self.html("**bold** and *italic* and [a link](https://example.com)")
        self.assertIn("<b>bold</b>", out)
        self.assertIn("<i>italic</i>", out)
        self.assertIn('href="https://example.com"', out)

    def test_lists_are_closed(self):
        out = self.html("- one\n- two\n\nafter")
        self.assertEqual(out.count("<ul"), 1)
        self.assertEqual(out.count("</ul>"), 1)

    def test_unclosed_fence_while_streaming_still_renders(self):
        out = self.html("here:\n```python\nprint(")
        self.assertIn("print(", out)

    def test_non_latin_passes_through(self):
        self.assertIn("مرحبا", self.html("مرحبا **bold**"))


if __name__ == "__main__":
    unittest.main()


class Segments(unittest.TestCase):
    """What the chat bubble builds its widgets from."""

    def test_plain_prose_is_one_text_segment(self):
        self.assertEqual(
            markdown.segments("just a sentence"), [("text", "", "just a sentence")]
        )

    def test_code_is_separated_with_its_language(self):
        out = markdown.segments("before\n```python\nx = 1\n```\nafter")
        self.assertEqual([k for k, _, _ in out], ["text", "code", "text"])
        self.assertEqual(out[1], ("code", "python", "x = 1"))

    def test_fence_without_a_language(self):
        out = markdown.segments("```\nx = 1\n```")
        self.assertEqual(out[0], ("code", "", "x = 1"))

    def test_a_block_still_being_typed_is_already_a_block(self):
        """Streaming: the fence opens long before it closes. If the half-typed
        block rendered as prose it would re-flow the moment it finished."""
        out = markdown.segments("here:\n```python\nx = ")
        self.assertEqual([k for k, _, _ in out], ["text", "code"])
        self.assertEqual(out[1][1], "python")

    def test_two_blocks(self):
        out = markdown.segments("```py\na\n```\nmid\n```sh\nb\n```")
        self.assertEqual([k for k, _, _ in out], ["code", "text", "code"])

    def test_blank_prose_between_blocks_is_dropped(self):
        out = markdown.segments("```py\na\n```\n\n```sh\nb\n```")
        self.assertEqual([k for k, _, _ in out], ["code", "code"])

    def test_a_one_word_first_line_is_code_not_a_language(self):
        out = markdown.segments("```main()\nprint(1)\n```")
        self.assertEqual(out[0][1], "")
        self.assertIn("main()", out[0][2])


class ReducedMotion(unittest.TestCase):
    def setUp(self):
        self._saved = getattr(config, "reduced_motion", None)

    def tearDown(self):
        config.reduced_motion = self._saved

    def test_config_overrides_the_system_setting(self):
        from ui import motion

        config.reduced_motion = True
        self.assertTrue(motion.reduced_motion())
        config.reduced_motion = False
        self.assertFalse(motion.reduced_motion())

    def test_following_the_system_returns_a_bool(self):
        from ui import motion

        config.reduced_motion = None
        self.assertIsInstance(motion.reduced_motion(), bool)
