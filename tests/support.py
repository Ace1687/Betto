"""Shared test setup.

Importing this redirects every store to a throwaway directory, so running the
suite never touches the real ~/.betto databases, and disables the LLM router so
no test depends on a model being loaded.

It also makes the real Desktop unreachable, and that part is not optional.
Several tests point `files_dir` somewhere of their own and used to put it back
to `None` afterwards - which does not mean "the test folder", it means "work
out the real Desktop". Any test that ran later and wrote or cleaned without
setting the folder itself was then working in `Desktop/Betto files` and the
vault's Inbox. On 15 November 2026 that deleted a real file and left test
notes in the vault.

So there are two layers now. The folders tests restore to are the temporary
ones below, never `None`. And `files._desktop` itself is replaced, so that
even `None` resolves inside a temporary directory: a test can no longer find
the real Desktop by forgetting something.
"""

import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from config import config  # noqa: E402

config.data_dir = pathlib.Path(tempfile.mkdtemp(prefix="betto-tests-"))
config.use_llm_router = False

# What tests put `config.files_dir` and `config.notes_dir` back to.
FILES_DIR = pathlib.Path(tempfile.mkdtemp(prefix="betto-tests-out-"))
NOTES_DIR = pathlib.Path(tempfile.mkdtemp(prefix="betto-tests-notes-"))
config.files_dir = FILES_DIR
config.notes_dir = NOTES_DIR

import files  # noqa: E402

# Where "the Desktop" is, as far as any test can tell.
FAKE_DESKTOP = pathlib.Path(tempfile.mkdtemp(prefix="betto-tests-desktop-"))
(FAKE_DESKTOP / "BettoVault").mkdir()
files._desktop = lambda: FAKE_DESKTOP

TEMP = pathlib.Path(tempfile.gettempdir()).resolve()


def is_throwaway(path) -> bool:
    """Whether a path is inside the system's temporary directory."""
    resolved = pathlib.Path(path).resolve()
    return TEMP == resolved or TEMP in resolved.parents


def assert_throwaway(path) -> None:
    """Refuse to go on if `path` is somewhere real. Call before deleting."""
    if not is_throwaway(path):
        raise AssertionError(
            f"{path} is not a temporary directory - a test is about to touch "
            "real files. Stopping."
        )


class FakeStream:
    """Stands in for llm.stream_chat. Records what it was sent."""

    def __init__(self, tokens=("ok",), raises=None):
        self.tokens = tokens
        self.raises = raises
        self.messages = None
        self.calls = 0

    def __call__(self, messages, model=None, think=None, cancel=None, options=None):
        self.messages = messages
        self.calls += 1
        for t in self.tokens:
            yield t
        if self.raises:
            raise self.raises

    @property
    def system(self) -> str:
        return self.messages[0]["content"] if self.messages else ""
