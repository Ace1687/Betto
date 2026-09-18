import json
from typing import Iterator

import requests

from config import config


def chat(messages: list[dict], stream: bool | None = None) -> str:
    """Return the full response text. Blocking."""
    if stream is None:
        stream = False

    if stream:
        return "".join(stream_chat(messages))

    r = requests.post(
        f"{config.ollama_url}/api/generate",
        json={"model": config.model, "prompt": build_prompt(messages), "stream": False},
        timeout=config.timeout,
    )
    r.raise_for_status()
    return r.json()["response"]


def stream_chat(messages: list[dict]) -> Iterator[str]:
    """Yield response tokens as Ollama produces them.

    Ollama streams newline-delimited JSON objects; each carries a `response`
    fragment and the last one sets `done`.
    """
    with requests.post(
        f"{config.ollama_url}/api/generate",
        json={"model": config.model, "prompt": build_prompt(messages), "stream": True},
        timeout=config.timeout,
        stream=True,
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines(decode_unicode=True):
            if not line:
                continue
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                continue
            fragment = chunk.get("response", "")
            if fragment:
                yield fragment
            if chunk.get("done"):
                break


def list_models() -> list[str]:
    """Model names available on the local Ollama instance."""
    try:
        r = requests.get(f"{config.ollama_url}/api/tags", timeout=5)
        r.raise_for_status()
        return sorted(m["name"] for m in r.json().get("models", []))
    except requests.RequestException:
        return []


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
    """Flatten chat history into a single prompt for /api/generate."""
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
