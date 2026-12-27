# Testing Betto

Nothing extra to install - the suites use `unittest` from the standard
library. (`pytest` runs them unchanged if you ever add it.)

Every suite redirects the data directory to a temporary folder, so running
them never touches the real databases in `~/.betto`.

## Tests cannot reach your files

`tests/support.py` points every folder at a temporary directory **and**
replaces the function that finds the Desktop, so that even a test which
forgets to set a folder cannot find the real one. Anything that deletes
checks first that it is inside the temp directory, and refuses otherwise.

This is belt and braces because the belt failed once. On 15 November 2026 a
new test ran after older tests that had reset the folder to "work it out",
which resolved to the real `Desktop/Betto files`. It deleted one file there
and left test notes in the vault. The file was restored from the chat it was
saved from; `test_projects.Safety` now fails the suite if that can recur.

## Unit tests

    python -m unittest discover -s tests -t .

305 tests covering the engine (intents, history integrity, context budget,
file writing), the router, the stores (including concurrent access from two
threads), the Ollama transport, the Markdown renderer, the activity journal,
the per-language coding packs, and `files.py` - which gets the most
attention, because a filename from a model is untrusted input.

## GUI smoke tests

These build the real window, drive it, and assert on what happens. They need
a Qt platform that does not open a window:

    set QT_QPA_PLATFORM=offscreen
    python tests/smoke_gui.py
    python tests/smoke_ui.py
    python tests/smoke_files.py
    python tests/smoke_product.py
    python tests/smoke_revise.py

`smoke_gui.py` covers the lifecycle: sending, stopping mid-reply, retry,
switching and deleting conversations, orphaned widgets, and closing the window
with a turn in flight.

`smoke_files.py` covers writing files: routing, where each type lands, the
file card, the sidebar list, the Save button, a refused `.bat`, and Stop
leaving nothing behind. It stubs out the editor launch, so it never opens
anything.

`smoke_product.py` covers the 2.1.0 review: it clicks the Send button rather
than calling the handler, toggles the theme twice inside one fade, fills the
sidebar, takes Ollama away and brings it back, and checks that settings and
the window size are remembered. One check per bug in `REVIEW.md`.

`tests/test_revise.py` and `tests/smoke_revise.py` replay the evening of 15
November 2026, from the chat history: a chess site written by the wrong
model, a calculator whose page and script disagreed about a name, "put them
into a folder" answered with the task manager's usage line, and "the
calculator doesn't work" answered with the same code again. Each of those is
a test, in his own words.

`tests/test_projects.py` covers websites and other multi-file projects: the
folder's name, the files being made to agree with each other, the checks,
Preview and Open, and the paths a model is not allowed to write to.

`tests/test_product.py` is the review's unit-level counterpart, and also holds the
contrast test: every text and background pair in both themes is checked
against WCAG AA, so a colour change that breaks legibility fails the suite.

`smoke_ui.py` covers the interface: the first-run screen, code blocks, hover
footers, the sidebar animation and search, the scroll-to-latest button, both
themes and reduced motion. It also writes screenshots to `screenshots/`.

To get screenshots with the real fonts, run `smoke_ui.py` *without*
`QT_QPA_PLATFORM=offscreen` - it sets `WA_DontShowOnScreen`, so it renders
through the normal platform plugin without putting a window on screen. Two
checks (clipboard, scroll-button placement) are unreliable that way and are
expected to fail; use the offscreen run for pass/fail.

## Manual checks worth doing by hand

- Pull the network or stop Ollama mid-reply: the transcript should show the
  error and the app should stay usable.
- Type a long conversation and check the system prompt still holds - ask it
  something only the system prompt would tell it, twenty turns in.
- Send Arabic text, and a reply containing a code block, and check both
  render and copy correctly.
- Ask for a script, then press Open on the card: it should open in your
  editor, not run.
- Ask for something Betto should refuse to write (`write me a cleanup .bat
  file`) and check it says so rather than writing it.
