"""Intent and task routing.

Two layers, cheapest first:

  1. Regex fast path. "add task X" or "remember Y" are unambiguous — spending
     a model call on them is pure latency.
  2. A small resident model (0.8B) for everything the regex can't place, which
     is most real conversation. It returns strict JSON and nothing else.

The model can always fail — bad JSON, unknown label, Ollama down. Every one of
those paths falls back to the regex result rather than erroring, so routing
degrades to the old behaviour instead of breaking the app.

A note on precision. `task`, `memory` and `tool` are returned *directly* from
the regex, so a false positive there is something the user sees every time: the
patterns have to be commands, not topics. `search` is not returned directly —
it only survives as a fallback when the classifier is unreachable — but it is
held to the same standard, because the fallback path is exactly when things are
already going badly.
"""

import json
import re

from brains import llm
from config import config

# ── layer 1: regex fast path ─────────────────────────────────────────────────

# Keyword patterns per intent — order matters: first match wins.
#
# Each of these has to read as an instruction about Betto's own to-do list,
# memory or shell. Earlier versions matched on topic, which meant:
#   "add a TODO comment to this function"      -> created a to-do item
#   "do you remember what we discussed"        -> stored a garbled memory
#   "forget it, let's move on"                 -> "Which memory ID?"
#   "what is a servo motor?"                   -> a web search
_RULES: list[tuple[str, list[str]]] = [
    # Files first: 'save this as notes.md' would otherwise be caught by
    # memory's 'save this'.
    ("file", [
        r"\b(write|create|make|generate|build|save)\b[^.?!]{0,40}\b(file|script|program)\b",
        r"\bsave\b[^.?!]{0,30}\b(as|to|into)\b[^.?!]{0,30}\.[a-z0-9]{1,5}\b",
        r"\b(write|put|save)\b[^.?!]{0,20}\b(it|this|that|the code)\b[^.?!]{0,20}\b(to|in|into)\b[^.?!]{0,15}\bfile\b",
        r"\b(write|create|make)\b[^.?!]{0,20}\bnotes?\b[^.?!]{0,10}\b(about|on|for|summar\w+)\b",
        r"\bnote file\b", r"\bmarkdown note\b",
        r"^/write\b",
    ]),
    ("task", [
        r"\badd (a |an |the )?(new )?task\b",
        r"\bnew task\b", r"\bcreate (a |an )?task\b",
        r"\blist (my |all )?tasks?\b", r"\bshow (me )?(my |all )?tasks?\b",
        r"\bmy tasks?\b", r"\bwhat'?s? (is )?on my (list|plate)\b",
        r"\bcomplete task\b", r"\bdone with task\b", r"\bfinish task\b",
        r"\b(mark )?task #?\d+ (as )?(done|complete)\b",
        r"^done #?\d+\b", r"^complete #?\d+\b",
        r"\bdelete task\b", r"\bremove task\b",
        # The to-do list itself, not the word "todo" wherever it appears.
        r"\b(my|the) to-?do list\b", r"\badd .{1,60} to my to-?do\b",
    ]),
    ("memory", [
        # recall
        r"\brecall\b", r"\bwhat do you (know|remember)\b",
        r"\bwhat have you (saved|stored|remembered)\b",
        # save — imperative only
        r"^remember\b", r"\bremember (that|my|mine|i|we|to|this)\b",
        r"\bsave this\b", r"\bstore this\b", r"\bmake a note (that|of)\b",
        # forget — needs an id, because that is all the handler can act on
        r"\bforget (memory )?#?\d+\b",
    ]),
    ("search", [
        r"^search\b", r"\bsearch (for|online|the web|google)\b", r"\bweb search\b",
        r"\blook (it |this |that )?up\b", r"\bfind online\b", r"\bgoogle\b",
        r"\blatest news\b", r"\bnews (about|on|for)\b",
        r"\b(latest|newest|current)\b.{0,40}\b(version|release|price|news|score)\b",
        r"\bwhat'?s new in\b",
    ]),
    ("tool", [
        r"^/run\b", r"^(please )?run (the |this )?command\b",
        r"\bexecute (the |this )?(shell )?command\b",
    ]),
]

# "do you remember ...?" is conversation about the conversation, not an
# instruction to store something. Without this, the save branch stripped the
# word "remember" out of the question and stored the remains.
_NOT_A_MEMORY_COMMAND = re.compile(
    r"\b(do|did|can|could|would|will) you (still |ever )?remember\b", re.I
)

# "Program" is software in "write a program" and a schedule in "make me a
# revision program". The file rule and the code shortcut both keyed on the
# bare word, so a request for a study plan was answered by the coding model
# with a script saved to the Desktop. These are taken out of the text before
# either rule looks at it.
_NOT_SOFTWARE = re.compile(
    r"\b(training|workout|exercise|fitness|gym|study|revision|diet|meal|"
    r"reading|tv|radio|degree|university|school|loyalty|rehab|mentoring|"
    r"running|weekly|daily)\s+program(me)?s?\b",
    re.I,
)

# A file request that wants words rather than code.
_WANTS_PROSE = re.compile(
    r"\b(note|notes|summary|summarise|summarize|outline|essay|letter|plan|checklist|markdown|readme|documentation|docs|report)\b",
    re.I,
)

INTENTS = ("task", "memory", "search", "tool", "file", "chat")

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


def wants_prose(text: str) -> bool:
    """Whether a file request is asking for words rather than code."""
    return bool(_WANTS_PROSE.search(text))


def route(text: str) -> str:
    """Intent only — kept for callers that don't need the task kind."""
    return classify(text).intent


def _regex_intent(text: str) -> str | None:
    lower = _NOT_SOFTWARE.sub(" ", text.lower())
    for intent, patterns in _RULES:
        if intent == "memory" and _NOT_A_MEMORY_COMMAND.search(lower):
            # Unless it's the recall question, which is a command.
            if not re.search(r"\bwhat do you (know|remember)\b", lower):
                continue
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
"add a TODO comment to this function" -> {"intent":"answer","kind":"code"}
"my todo for this code is to refactor it" -> {"intent":"answer","kind":"code"}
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
#
# "memory" deliberately maps to chat. The 0.8B classifier labels all sorts of
# ordinary questions "memory" — anything with a possessive in it — and
# handle_memory can only answer those with its usage line. A real memory
# command is a fixed phrase, so the regex above is the only thing allowed to
# recognise one; the model gets no vote.
_LABEL_MAP = {"todo": "task", "answer": "chat", "memory": "chat", "search": "search"}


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
    if not isinstance(data, dict):
        return None
    intent = str(data.get("intent", "")).strip().lower()
    kind = str(data.get("kind", "")).strip().lower()
    if intent not in _LABEL_MAP:
        return None
    intent = _LABEL_MAP[intent]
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
    if fast == "file":
        # Writing a file still needs a model to produce the content. A note
        # is prose, though, and handing it to a coding model gets you a
        # coding model's idea of prose.
        kind = "reason" if _WANTS_PROSE.search(text) else "code"
        return Decision("file", kind, "regex")

    stripped = text.strip()
    if _GREETING.match(stripped):
        return Decision("chat", "quick", "regex")
    software = _NOT_SOFTWARE.sub(" ", stripped)
    if _STRONG_CODE.search(software) and not _NEEDS_WEB.search(stripped):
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
