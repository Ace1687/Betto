"""Talking to Ollama.

Everything goes through /api/chat with a role-tagged `messages` list, so the
model's own chat template is applied. A flattened "User: ... Assistant: ..."
prompt bypasses it, and the system prompt is the first thing small models stop
honouring when it does.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Iterable, Iterator

import requests

from config import config


def _payload(
    messages: list[dict],
    stream: bool,
    model: str | None = None,
    keep_alive: str | int | None = None,
    options: dict | None = None,
    think: bool | None = None,
) -> dict:
    """Request body for /api/chat with this machine's runtime tuning applied.

    keep_alive must be a duration string ("5m") or the integer -1 for "keep
    resident". The *string* "-1" is rejected by Ollama with
    `time: missing unit in duration`.
    """
    opts = {"num_ctx": config.num_ctx, "num_thread": config.num_thread}
    if options:
        opts.update(options)
    body = {
        "model": model or config.model,
        # Role-tagged turns, not a flattened string.
        "messages": messages,
        "stream": stream,
        "keep_alive": config.keep_alive if keep_alive is None else keep_alive,
        "options": opts,
    }
    # qwen3.5 reasons before answering and puts that in a separate `thinking`
    # field. For a classifier that is wasted latency, and a small num_predict
    # gets spent entirely on thinking, returning an empty response.
    if think is not None:
        body["think"] = think
    return body


def chat(
    messages: list[dict],
    stream: bool | None = None,
    model: str | None = None,
    keep_alive: str | int | None = None,
    options: dict | None = None,
    timeout: int | None = None,
    think: bool | None = None,
) -> str:
    """Return the full reply text. Blocking."""
    if stream:
        return "".join(stream_chat(messages, model=model, think=think))

    r = requests.post(
        f"{config.ollama_url}/api/chat",
        json=_payload(messages, False, model, keep_alive, options, think),
        timeout=timeout or config.timeout,
    )
    r.raise_for_status()
    return r.json().get("message", {}).get("content", "")


def _fragments(
    lines: Iterable[bytes], cancel: threading.Event | None = None
) -> Iterator[str]:
    """Pull reply text out of Ollama's newline-delimited JSON stream.

    Split out from `stream_chat` so the parsing can be tested without a
    network call — the decoding and the skip-bad-lines behaviour are exactly
    the parts that used to be wrong.

    Each object carries a `message.content` fragment and the last sets `done`.
    Reasoning arrives separately in `message.thinking` and is not yielded: it
    isn't the answer, and showing it would be worse than hiding it.
    """
    for raw in lines:
        if cancel is not None and cancel.is_set():
            return
        if not raw:
            continue
        try:
            # Decode explicitly as UTF-8. requests guesses ISO-8859-1 for
            # responses without a charset, which mangles em-dashes, curly
            # quotes and any non-Latin text (Arabic, for one).
            chunk = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(chunk, dict):
            continue
        fragment = chunk.get("message", {}).get("content", "")
        if fragment:
            yield fragment
        if chunk.get("done"):
            return


def stream_chat(
    messages: list[dict],
    model: str | None = None,
    think: bool | None = None,
    cancel: threading.Event | None = None,
    options: dict | None = None,
) -> Iterator[str]:
    """Yield reply tokens as Ollama produces them.

    `cancel` lets a caller abort without waiting out the timeout: the response
    is closed in the `finally`, which unblocks the socket read. Without it,
    closing the window mid-reply left a thread blocked for up to `timeout`
    seconds and Qt destroyed the QThread underneath it.
    """
    response = None
    try:
        response = requests.post(
            f"{config.ollama_url}/api/chat",
            json=_payload(messages, True, model, options=options, think=think),
            timeout=config.timeout,
            stream=True,
        )
        response.raise_for_status()
        yield from _fragments(response.iter_lines(), cancel)
    finally:
        if response is not None:
            response.close()


_MODELS_CACHE: tuple[float, list[str]] | None = None
_MODELS_TTL = 60.0  # seconds; pulling a model is rare, asking every message is not


def list_models(refresh: bool = False) -> list[str]:
    """Model names available on the local Ollama instance.

    Cached briefly: the selector asks on every message, and while Ollama is
    busy loading a model this request can block for seconds.
    """
    global _MODELS_CACHE
    now = time.monotonic()
    if not refresh and _MODELS_CACHE and now - _MODELS_CACHE[0] < _MODELS_TTL:
        return _MODELS_CACHE[1]
    try:
        r = requests.get(f"{config.ollama_url}/api/tags", timeout=5)
        r.raise_for_status()
        names = sorted(m["name"] for m in r.json().get("models", []))
    except (requests.RequestException, KeyError, ValueError):
        return _MODELS_CACHE[1] if _MODELS_CACHE else []
    _MODELS_CACHE = (now, names)
    return names


_LOADED_CACHE: tuple[float, list[str]] | None = None
_LOADED_TTL = 5.0


def loaded_models() -> list[str]:
    """Models currently resident in memory, so a caller can avoid a cold load.

    Short-lived cache with a tight timeout: while Ollama is busy loading a
    model this endpoint blocks for seconds, and routing must not wait on it.
    """
    global _LOADED_CACHE
    now = time.monotonic()
    if _LOADED_CACHE and now - _LOADED_CACHE[0] < _LOADED_TTL:
        return _LOADED_CACHE[1]
    try:
        r = requests.get(f"{config.ollama_url}/api/ps", timeout=1.5)
        r.raise_for_status()
        names = [m["name"] for m in r.json().get("models", [])]
    except (requests.RequestException, KeyError, ValueError):
        # Unknown rather than empty: treat as "nothing known to be loaded".
        return _LOADED_CACHE[1] if _LOADED_CACHE else []
    _LOADED_CACHE = (now, names)
    return names


_SIZE = re.compile(r"[:\-](\d+(?:\.\d+)?)b\b", re.I)


def _params(name: str) -> float:
    """Billions of parameters, read off the tag.

    Unreadable tags sort *last*, not first: an unknown model is more likely to
    be large than tiny, and this is used to pick a safe fallback.
    """
    match = _SIZE.search(name)
    return float(match.group(1)) if match else 999.0


def resolve_model() -> str | None:
    """Point config.model at a model that is actually installed.

    The configured name can drift from what Ollama holds (e.g. "llama3.2" when
    only "llama3.2:1b" is pulled), which otherwise fails on the first request.
    Prefers an exact match, then a tag variant of the same family, then the
    smallest installed model. Returns the chosen name, or None if Ollama is
    unreachable or has nothing pulled.
    """
    installed = list_models()
    if not installed:
        return None

    want = config.model
    if want in installed:
        return want

    family = want.split(":")[0]
    variants = sorted(
        (m for m in installed if m.split(":")[0] == family), key=_params
    )
    if variants:
        config.model = variants[0]
    else:
        # Last resort. This used to be `installed[0]` — alphabetical — which on
        # this machine is gemma2:9b, the slowest model there is. A typo in the
        # config silently picked the worst option and the app just felt broken.
        config.model = min(installed, key=_params)
    return config.model


def _server_executable() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidate = Path(local) / "Programs" / "Ollama" / "ollama.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def start_server() -> bool:
    """Launch `ollama serve` in the background. True if something was started.

    What Betto.bat has always done before opening the window, moved in here
    so it also happens when Betto is opened from a shortcut. Harmless if a
    server is already running: the second one fails to bind the port and
    exits.
    """
    executable = _server_executable()
    if executable is None:
        return False
    flags = 0
    if sys.platform == "win32":
        # No console window, and not tied to ours: closing Betto should not
        # take the server down mid-download for something else.
        flags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
    try:
        subprocess.Popen(
            [executable, "serve"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
    except OSError:
        return False
    return True


def wait_until_available(seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if is_available():
            return True
        time.sleep(0.4)
    return False


def is_available() -> bool:
    """Whether Ollama is reachable, so the UI can say so instead of hanging."""
    try:
        requests.get(f"{config.ollama_url}/api/tags", timeout=2).raise_for_status()
        return True
    except requests.RequestException:
        return False
