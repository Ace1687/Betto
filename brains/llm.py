import json
import time
from typing import Iterator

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
        # Role-tagged turns, not a flattened string. Ollama applies the
        # model's own chat template to these, which is what small Qwen models
        # are tuned for — a hand-rolled "User: ... Assistant: ..." transcript
        # bypasses it and the system prompt is the first thing they stop
        # honouring.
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
    """Return the full response text. Blocking."""
    if stream:
        return "".join(stream_chat(messages, model=model, think=think))

    r = requests.post(
        f"{config.ollama_url}/api/chat",
        json=_payload(messages, False, model, keep_alive, options, think),
        timeout=timeout or config.timeout,
    )
    r.raise_for_status()
    return r.json().get("message", {}).get("content", "")


def stream_chat(
    messages: list[dict],
    model: str | None = None,
    think: bool | None = None,
) -> Iterator[str]:
    """Yield reply tokens as Ollama produces them.

    Ollama streams newline-delimited JSON objects; each carries a
    `message.content` fragment and the last one sets `done`. Any reasoning the
    model does arrives separately in `message.thinking`, which is deliberately
    not yielded — it isn't the answer.
    """
    with requests.post(
        f"{config.ollama_url}/api/chat",
        json=_payload(messages, True, model, think=think),
        timeout=config.timeout,
        stream=True,
    ) as r:
        r.raise_for_status()
        # Decode explicitly as UTF-8. requests guesses ISO-8859-1 for responses
        # without a charset, which mangles em-dashes, curly quotes and any
        # non-Latin text (Arabic, for one) into replacement characters.
        for raw in r.iter_lines():
            if not raw:
                continue
            try:
                chunk = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            fragment = chunk.get("message", {}).get("content", "")
            if fragment:
                yield fragment
            if chunk.get("done"):
                break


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
    except requests.RequestException:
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


def resolve_model() -> str | None:
    """Point config.model at a model that is actually installed.

    The configured name can drift from what Ollama holds (e.g. "llama3.2" when
    only "llama3.2:1b" is pulled), which otherwise fails on the first request.
    Prefers an exact match, then a tag variant of the same family, then the
    smallest-sounding installed model. Returns the chosen name, or None if
    Ollama is unreachable or has nothing pulled.
    """
    installed = list_models()
    if not installed:
        return None

    want = config.model
    if want in installed:
        return want

    family = want.split(":")[0]
    variants = [m for m in installed if m.split(":")[0] == family]
    config.model = variants[0] if variants else installed[0]
    return config.model


def is_available() -> bool:
    """Whether Ollama is reachable, so the UI can say so instead of hanging."""
    try:
        requests.get(f"{config.ollama_url}/api/tags", timeout=2).raise_for_status()
        return True
    except requests.RequestException:
        return False


def build_prompt(messages: list[dict]) -> str:
    """Flatten chat history into a single /api/generate prompt.

    Unused: everything goes through /api/chat now, which applies the model's
    own chat template. Kept only for the raw-completion endpoint, should
    anything ever need it.
    """
    parts = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        if role == "system":
            parts.append(content)
        elif role == "user":
            parts.append(f"User: {content}")
        else:
            parts.append(f"Assistant: {content}")
    parts.append("Assistant: ")
    return "\n".join(parts)
