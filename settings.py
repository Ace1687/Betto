"""The handful of choices that should survive closing the window.

`config.py` is defaults, in code. This is what you changed while using the
app - the theme, the model, whether the side panel is open, where the window
was - kept in `~/.betto/settings.json` so it can be read, edited or deleted
by hand.

Before this, none of it was saved. Pick the dark theme and a model, close the
window, and both were gone the next time it opened.

Only the keys listed here are ever read back. A settings file is input like
any other: a key that is not expected, or a value of the wrong type, is
ignored rather than assigned onto the config.
"""

import json
import logging
import os
from pathlib import Path

from config import config

log = logging.getLogger("betto.settings")

# Key -> the type it must have. Anything else in the file is left alone.
PERSISTED: dict[str, type | tuple[type, ...]] = {
    "theme": str,
    "model": str,
    "auto_model": bool,
    "glow": (int, float),
    "sidebar_open": bool,
    "window": dict,
}

_VALID = {
    "theme": lambda v: v in ("light", "dark"),
    "model": lambda v: 0 < len(v) < 200,
    "glow": lambda v: 0 <= v <= 3,
    "window": lambda v: all(
        isinstance(v.get(k), int) for k in ("w", "h")
    ),
}


def path() -> Path:
    return Path(config.data_dir) / "settings.json"


def load() -> dict:
    """Read saved settings onto the config. Returns what was applied.

    Never raises: a missing, unreadable or half-written file means "use the
    defaults", not "refuse to start".
    """
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("ignoring unreadable settings file: %s", exc)
        return {}
    if not isinstance(raw, dict):
        return {}

    applied = {}
    for key, kind in PERSISTED.items():
        if key not in raw:
            continue
        value = raw[key]
        # bool is a subclass of int, so `True` would pass as a number.
        if isinstance(value, bool) and kind is not bool:
            continue
        if not isinstance(value, kind):
            continue
        check = _VALID.get(key)
        if check is not None and not check(value):
            continue
        setattr(config, key, value)
        applied[key] = value
    return applied


def save() -> None:
    """Write the current choices out, replacing the file in one step.

    Written to a temporary file and then renamed over the real one, so a
    crash or a full disk mid-write leaves the old settings intact instead of
    a truncated file that fails to parse on the next start.
    """
    data = {key: getattr(config, key, None) for key in PERSISTED}
    data = {key: value for key, value in data.items() if value is not None}
    target = path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(temporary, target)
    except OSError as exc:
        log.warning("could not save settings: %s", exc)
