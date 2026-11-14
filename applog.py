"""A log file, and a place for errors nobody caught to end up.

Two problems this solves.

**There was no record.** Betto is launched without a console, so anything that
went wrong printed to nowhere. "It closed on me yesterday" could not be
investigated.

**An uncaught error killed the app.** PyQt aborts the whole process when a
Python exception escapes into Qt with the default hook in place - not a
traceback, an abort, taking the unsaved turn with it. Installing a hook of our
own is what turns that into a logged error and a line in the window.

The log is `~/.betto/logs/betto.log`, capped at about 3MB across rotations.
"""

import logging
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

from config import config

log = logging.getLogger("betto")

_configured = False
_listeners: list = []


def log_path() -> Path:
    return Path(config.data_dir) / "logs" / "betto.log"


def setup() -> None:
    """Start writing to the log file. Safe to call more than once."""
    global _configured
    if _configured:
        return
    _configured = True
    log.setLevel(logging.INFO)
    try:
        target = log_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            target, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(name)s  %(message)s")
        )
        log.addHandler(handler)
    except OSError:
        # No log is better than no app.
        log.addHandler(logging.NullHandler())


def on_error(listener) -> None:
    """Be told, as a short string, about any error nobody caught."""
    _listeners.append(listener)


def _report(kind, value, trace) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, value, trace)
        return
    text = "".join(traceback.format_exception(kind, value, trace))
    log.error("uncaught %s\n%s", kind.__name__, text)
    # Still to stderr, for anyone running from a terminal.
    try:
        sys.stderr.write(text)
    except Exception:
        pass
    summary = f"{kind.__name__}: {value}"
    for listener in list(_listeners):
        try:
            listener(summary)
        except Exception:
            # A listener that fails must not take the hook down with it.
            log.exception("error listener failed")


def install_hooks() -> None:
    """Route uncaught exceptions here, from the main thread and from workers."""
    sys.excepthook = _report
    threading.excepthook = lambda args: _report(
        args.exc_type, args.exc_value, args.exc_traceback
    )
