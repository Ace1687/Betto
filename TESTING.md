# Testing Betto

Nothing extra to install - the suites use `unittest` from the standard
library. (`pytest` runs them unchanged if you ever add it.)

Every suite redirects the data directory to a temporary folder, so running
them never touches the real databases in `~/.betto`.

## Unit tests

    python -m unittest discover -s tests -t .

84 tests covering the engine (intents, history integrity, context budget),
the router, the stores (including concurrent access from two threads), the
Ollama transport, and the Markdown renderer.

## GUI smoke tests

These build the real window, drive it, and assert on what happens. They need
a Qt platform that does not open a window:

    set QT_QPA_PLATFORM=offscreen
    python tests/smoke_gui.py
    python tests/smoke_ui.py

`smoke_gui.py` covers the lifecycle: sending, stopping mid-reply, retry,
switching and deleting conversations, orphaned widgets, and closing the window
with a turn in flight.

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
