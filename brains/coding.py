"""Which language is this about, and what should Betto know about it.

The honest version of "train her in coding". Weights cannot be trained on this
machine - no CUDA, 15.5GB shared, and Ollama is on the CPU - and the strongest
coding model that fits is already the default. What is left is telling the
model the house rules before it writes, which is what `coding/*.md` holds.

It is retrieval, not training, and it is the difference between a 7B model
writing `os.path.join` and writing `pathlib`.
"""

import re
from functools import lru_cache
from pathlib import Path

PACKS = Path(__file__).resolve().parent.parent / "coding"

# Language -> the words that mean it. Ordered: the first match wins when a
# request names more than one, and the extension patterns are the strongest
# signal because they are unambiguous.
SIGNALS: list[tuple[str, str]] = [
    ("python", r"\b(python|py|pandas|numpy|flask|django|pytest|pip)\b|\.py\b"),
    # `\bc\+\+\b` can never match: a trailing word boundary needs a word
    # character on one side, and "++" has none. The boundary goes at the front
    # only.
    ("cpp", r"\bc\+\+|\b(cpp|arduino|esp32|esp8266|platformio|sketch)\b"
            r"|\.(cpp|hpp|ino|cc)\b"),
    ("javascript", r"\b(javascript|js|node|react|typescript|npm)\b"
                   r"|\.(js|mjs|jsx|ts)\b"),
    ("css", r"\b(css|stylesheet|tailwind|scss|flexbox|grid layout)\b|\.(css|scss)\b"),
    ("html", r"\b(html|webpage|web page|markup|dom)\b|\.html?\b"),
]

# Asking for "a website" means HTML and CSS, whatever else was said.
BUNDLES = {
    "html": ["html", "css"],
}

_WEB = re.compile(r"\b(website|web ?page|landing page|site)\b", re.I)

# Two packs is the ceiling. Each one is maybe 150 tokens, and they are
# competing with the conversation for a 4096-token window.
MAX_PACKS = 2


def detect(text: str) -> list[str]:
    """Languages a request is about, most confident first."""
    found: list[str] = []
    for language, pattern in SIGNALS:
        if re.search(pattern, text, re.I) and language not in found:
            found.append(language)

    if _WEB.search(text):
        for language in ("html", "css"):
            if language not in found:
                found.append(language)

    expanded: list[str] = []
    for language in found:
        for item in BUNDLES.get(language, [language]):
            if item not in expanded:
                expanded.append(item)
    return expanded


@lru_cache(maxsize=16)
def pack(language: str) -> str:
    """The guidance file for one language, or "" if there isn't one."""
    path = PACKS / f"{language}.md"
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def reload() -> None:
    """Forget cached packs, so editing one takes effect without a restart."""
    pack.cache_clear()


def guidance(text: str, limit: int = MAX_PACKS) -> str:
    """House rules for whatever languages this request is about."""
    packs = [pack(language) for language in detect(text)[:limit]]
    packs = [p for p in packs if p]
    if not packs:
        return ""
    return (
        "House rules for this codebase. Follow them over your own defaults:\n\n"
        + "\n\n".join(packs)
    )


def languages_available() -> list[str]:
    try:
        return sorted(
            p.stem for p in PACKS.glob("*.md") if p.stem.lower() != "readme"
        )
    except OSError:
        return []
