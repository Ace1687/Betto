"""Shared test setup.

Importing this redirects every store to a throwaway directory, so running the
suite never touches the real ~/.betto databases, and disables the LLM router so
no test depends on a model being loaded.
"""

import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from config import config  # noqa: E402

config.data_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-tests-"))
config.use_llm_router = False
# Same reason as the smoke tests: nothing may reach the real Desktop or
# the vault, even if a test forgets to set these itself.
config.files_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-tests-out-"))
config.notes_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-tests-notes-"))


class FakeStream:
    """Stands in for llm.stream_chat. Records what it was sent."""

    def __init__(self, tokens=("ok",), raises=None):
        self.tokens = tokens
        self.raises = raises
        self.messages = None
        self.calls = 0

    def __call__(self, messages, model=None, think=None, cancel=None):
        self.messages = messages
        self.calls += 1
        for t in self.tokens:
            yield t
        if self.raises:
            raise self.raises

    @property
    def system(self) -> str:
        return self.messages[0]["content"] if self.messages else ""
