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

# Language -> the words that can only mean it. Ordered: the first match wins
# when a request names more than one, and the extension patterns are the
# strongest signal because they are unambiguous.
SIGNALS: list[tuple[str, str]] = [
    ("python", r"\b(python|pandas|numpy|flask|django|pytest)\b|\.py\b"),
    # `\bc\+\+\b` can never match: a trailing word boundary needs a word
    # character on one side, and "++" has none. The boundary goes at the front
    # only.
    ("cpp", r"\bc\+\+|\b(cpp|arduino|esp32|esp8266|platformio)\b"
            r"|\.(cpp|hpp|ino|cc)\b"),
    ("javascript", r"\b(javascript|typescript|npm|nodejs|node\.js)\b"
                   r"|\.(js|mjs|jsx|ts)\b"),
    ("css", r"\b(css|stylesheet|tailwind|scss|flexbox)\b|\.(css|scss)\b"),
    ("html", r"\b(html|webpage|web page)\b|\.html?\b"),
]

# Words that mean a language only in the right company. Each of these is also
# an ordinary English word, and matching them outright sent everyday questions
# to the coding model with a language's house rules attached:
#   "can you sketch a plan for my week"    -> C++
#   "how should I react to this email"     -> JavaScript
#   "what is a node in a graph"            -> JavaScript
# That is not a cosmetic miss. The coding model is the largest one installed,
# so each false match cost a cold load of several gigabytes.
WEAK_SIGNALS: list[tuple[str, str]] = [
    ("python", r"\b(py|pip)\b"),
    ("cpp", r"\bsketch\b"),
    ("javascript", r"\b(js|node|react)\b"),
    ("css", r"\bgrid layout\b"),
    ("html", r"\b(markup|dom)\b"),
]

# The company that makes a weak signal count.
_CODE_CONTEXT = re.compile(
    r"\b(code|coding|script|function|class|method|variable|bug|error|"
    r"exception|traceback|debug|compile|install|import|library|package|"
    r"module|component|app|api|programming|syntax|loop|array|server|"
    r"frontend|backend|repo|upload|hook|element)\b",
    re.I,
)

# Asking for "a website" means HTML and CSS, whatever else was said.
BUNDLES = {
    "html": ["html", "css"],
}

# Not bare "site": "which site has the exam timetable" is not a request to
# build one.
_WEB = re.compile(r"\b(website|web ?page|landing page)\b", re.I)

# Two packs is the ceiling. Each one is maybe 150 tokens, and they are
# competing with the conversation for a 4096-token window.
MAX_PACKS = 2


def detect(text: str) -> list[str]:
    """Languages a request is about, most confident first."""
    found: list[str] = []
    for language, pattern in SIGNALS:
        if re.search(pattern, text, re.I) and language not in found:
            found.append(language)

    # A weak word counts once something else says this is about code: a
    # language already found, or a word like "function" or "install".
    if found or _CODE_CONTEXT.search(text):
        for language, pattern in WEAK_SIGNALS:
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
