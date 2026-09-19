"""Intent and task routing.

Two layers, cheapest first:

  1. Regex fast path. "add task X" or "remember Y" are unambiguous — spending
     a model call on them is pure latency.
  2. A small resident model (0.8B) for everything the regex can't place, which
     is most real conversation. It returns strict JSON and nothing else.

The model can always fail — bad JSON, unknown label, Ollama down. Every one of
those paths falls back to the regex result rather than erroring, so routing
degrades to the old behaviour instead of breaking the app.
"""

import json
import re

from brains import llm
from config import config

# ── layer 1: regex fast path ─────────────────────────────────────────────────

# Keyword patterns per intent — order matters: first match wins
_RULES: list[tuple[str, list[str]]] = [
    ("task", [
        r"\badd task\b", r"\bnew task\b", r"\bcreate task\b",
        r"\blist tasks?\b", r"\bshow tasks?\b", r"\bmy tasks?\b",
        r"\bcomplete task\b", r"\bdone with task\b", r"\bfinish task\b",
        r"\bdelete task\b", r"\bremove task\b",
        r"\btodo\b",
    ]),
    ("memory", [
        r"\bremember\b", r"\brecall\b", r"\bforget\b",
        r"\bsave this\b", r"\bstore this\b", r"\bwhat do you (know|remember)\b",
    ]),
    ("search", [
        r"\bsearch\b", r"\blook up\b", r"\bfind online\b",
        r"\blatest news\b", r"\bcurrent\b.*\?",
        r"\bwho is\b", r"\bwhat is\b.*\?",
        r"\bhow (much|many|do)\b.*\?",
    ]),
    ("tool", [
        r"^/run\b", r"\brun command\b", r"\bexecute\b.*\bshell\b",
    ]),
]

INTENTS = ("task", "memory", "search", "tool", "chat")

# Signals that a request is about code, used when the model is unavailable.
_CODE_HINTS = re.compile(
    r"\b(code|script|function|class|bug|error|traceback|debug|refactor|"
    r"html|css|javascript|python|sql|api|regex|compile|website|app)\b",
    re.I,
)
_REASON_HINTS = re.compile(
    r"\b(why|explain|compare|difference|how does|how do|analyse|analyze|"
    r"design|approach|trade-?off|should i|pros and cons)\b",
    re.I,
)


def route(text: str) -> str:
    """Intent only — kept for callers that don't need the task kind."""
    return classify(text).intent


def _regex_intent(text: str) -> str | None:
    lower = text.lower()
    for intent, patterns in _RULES:
        for p in patterns:
            if re.search(p, lower):
                return intent
    return None


def _heuristic_kind(text: str) -> str:
    if _CODE_HINTS.search(text):
        return "code"
    if _REASON_HINTS.search(text) or len(text.split()) > 30:
        return "reason"
    if len(text.split()) <= 6:
        return "quick"
    return "general"


# ── layer 2: small-model classifier ──────────────────────────────────────────

# The label "task" was being read as "a thing to do" rather than "to-do list
# entry", so requests like "write a function" were routed to the todo manager.
# The model sees "todo" instead; `_LABEL_MAP` translates it back.
_PROMPT = """You label messages for an assistant. Reply with one JSON object and nothing else.

Fields:

"intent" — which part of the app should handle it:
  "todo"    ONLY for managing a to-do list: adding, listing, completing or deleting reminders
  "memory"  ONLY for storing or looking up a personal fact about the user
  "search"  needs up-to-date information from the internet (news, current versions, prices)
  "answer"  everything else — questions, explanations, and ALL requests to write code or build things

"kind" — how demanding the reply is:
  "code"     writing, debugging or explaining code; building a website or app
  "reason"   explaining, comparing, analysing, or multi-step thinking
  "quick"    a greeting, a thank-you, or a one-line answer
  "general"  ordinary conversation

"todo" is only about the user's own saved reminders. A message that merely
contains the words "list", "add" or "task" is not a todo command unless the
user is managing their own reminders.

Examples:
"add milk to my todo list" -> {"intent":"todo","kind":"quick"}
"what's on my list" -> {"intent":"todo","kind":"quick"}
"mark task 3 done" -> {"intent":"todo","kind":"quick"}
"list three benefits of version control" -> {"intent":"answer","kind":"reason"}
"list the steps to set up a virtualenv" -> {"intent":"answer","kind":"reason"}
"add a dark mode toggle to my page" -> {"intent":"answer","kind":"code"}
"remember my exam is on the 14th" -> {"intent":"memory","kind":"quick"}
"can you make me a website?" -> {"intent":"answer","kind":"code"}
"write a function to reverse a list" -> {"intent":"answer","kind":"code"}
"why does my script throw a KeyError" -> {"intent":"answer","kind":"code"}
"compare SQLite and Postgres" -> {"intent":"answer","kind":"reason"}
"explain how a servo motor works" -> {"intent":"answer","kind":"reason"}
"what is the latest version of Ollama" -> {"intent":"search","kind":"quick"}
"hey" -> {"intent":"answer","kind":"quick"}

Message: {message}

JSON:"""

# What the model is asked to emit, mapped to the app's internal intent names.
_LABEL_MAP = {"todo": "task", "answer": "chat", "memory": "memory", "search": "search"}


class Decision:
    __slots__ = ("intent", "kind", "source")

    def __init__(self, intent: str, kind: str, source: str):
        self.intent = intent
        self.kind = kind
        self.source = source

    def __repr__(self):
        return f"Decision(intent={self.intent!r}, kind={self.kind!r}, source={self.source!r})"


def _parse(raw: str) -> tuple[str, str] | None:
    """Pull the first JSON object out of a model reply, tolerating stray text."""
    match = re.search(r"\{.*?\}", raw, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    intent = str(data.get("intent", "")).strip().lower()
    kind = str(data.get("kind", "")).strip().lower()
    intent = _LABEL_MAP.get(intent, intent)
    if intent not in INTENTS:
        return None
    if kind not in ("code", "reason", "quick", "general"):
        kind = "general"
    return intent, kind


# High-precision shortcuts. Each one avoids ~4s of classification latency on
# CPU, which is the difference between routing feeling free and feeling slow.
_GREETING = re.compile(
    r"^(hi|hey|hello|yo|thanks|thank you|ok|okay|cool|nice|got it|sure|yep|"
    r"yes|no|bye|goodnight|good morning)[\s!.?]*$",
    re.I,
)
_STRONG_CODE = re.compile(
    r"\b(write|build|make|create|fix|debug|refactor|implement)\b.{0,40}"
    r"\b(code|script|function|class|website|site|page|app|program|css|html|"
    r"javascript|python|query|regex)\b",
    re.I,
)
_NEEDS_WEB = re.compile(r"\b(latest|current|today|right now|news|release[ds]?)\b", re.I)


def classify(text: str) -> Decision:
    """Intent + task kind for a message."""
    fast = _regex_intent(text)
    if fast in ("task", "memory", "tool"):
        # Unambiguous and cheap to act on — no model call needed.
        return Decision(fast, "quick", "regex")

    stripped = text.strip()
    if _GREETING.match(stripped):
        return Decision("chat", "quick", "regex")
    if _STRONG_CODE.search(stripped) and not _NEEDS_WEB.search(stripped):
        return Decision("chat", "code", "regex")

    if not config.use_llm_router:
        return Decision(fast or "chat", _heuristic_kind(text), "heuristic")

    try:
        raw = llm.chat(
            [{"role": "user", "content": _PROMPT.replace("{message}", text)}],
            model=config.router_model,
            keep_alive=config.router_keep_alive,
            options={"temperature": 0, "num_predict": 60, "num_ctx": 1024},
            timeout=config.router_timeout,
            think=False,  # otherwise the reply budget is spent reasoning
        )
    except Exception:
        return Decision(fast or "chat", _heuristic_kind(text), "fallback:unreachable")

    parsed = _parse(raw)
    if parsed is None:
        return Decision(fast or "chat", _heuristic_kind(text), "fallback:bad-json")

    intent, kind = parsed
    return Decision(intent, kind, "model")
