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

# "Build me a website" is a request for files. It used to be routed as
# conversation: the code arrived in the chat and nothing was written, so the
# site only existed if you pressed Save on each block and wired them together
# yourself.
_BUILD_SITE = re.compile(
    r"\b(writ(e|ing)|creat(e|ing)|mak(e|ing)|generat(e|ing)|build(ing)?|"
    r"design(ing)?|cod(e|ing))\b[^.?!]{0,60}"
    r"\b(website|web ?site|site|web ?page|page|landing page|home ?page|web ?app)\b",
    re.I,
)

# "Put them into a folder." Nothing to write - the code is already in the
# conversation - so this is done on the spot, without the model. It used to
# reach the small classifier, which called it a to-do item, and the reply was
# the task manager's usage line.
_COLLECT = re.compile(
    r"\b(put|move|save|place|collect|store|organi[sz]e|gather)\b[^.?!]{0,50}"
    r"\b(in|into|to|inside|as)\b[^.?!]{0,40}\b(folder|project|directory)\b"
    r"|\bmake\b[^.?!]{0,30}\b(folder|project)\b[^.?!]{0,40}"
    r"\b(them|those|these|it|that|the files|the code)\b",
    re.I,
)

# A complaint about, or a change to, something that already exists.
_BROKEN = re.compile(
    r"\b(doe?s?n'?t|dose?n'?t|don'?t|dosent|donsent|not|isn'?t|won'?t|never|cant|can'?t|stopped)\b"
    r"[^.?!]{0,25}\b(work\w*|function\w*|load\w*|open\w*|run\w*|show\w*|"
    r"display\w*|respond\w*|do anything|click\w*|mov\w*|start\w*)\b"
    r"|\b(is|it'?s|its|still|looks?|seems?)\s+(broken|wrong|buggy|incomplete|unfinished|empty|blank)\b"
    r"|\bnothing happens\b|\bhas (a |some )?(bug|error|problem|issue)s?\b",
    re.I,
)
_MORE_WORK = re.compile(
    r"\b(needs?|requires?|could use|wants?)\b[^.?!]{0,25}"
    r"\b(work|fixing|fixes|changes?|improv\w+|polish|finishing|attention)\b",
    re.I,
)
_CHANGE = re.compile(
    r"^\s*(ok(ay)?[, ]+|now[, ]+|please[, ]+|can you[, ]+|could you[, ]+)*"
    r"(fix|repair|debug|improve|finish|complete|continue|update|change|edit|"
    r"modify|rework|redo|polish|add|remove|delete|replace|make|give|turn)\b",
    re.I,
)
# What a change has to point at before it counts as "that project".
_REFERS = re.compile(
    r"\b(it|this|that|them|those|the (site|website|page|app|game|code|files?|"
    r"project|script|style\w*|buttons?|board|display|layout|colou?rs?|background))\b",
    re.I,
)
# ...and what makes it a request for something new instead.
_NEW_THING = re.compile(
    r"\b(a|an|another|new)\s+(\w+\s+){0,3}"
    r"(website|web ?site|site|web ?page|page|app|game|calculator|script|program|file|note)\b",
    re.I,
)
_HAS_CODE = re.compile(r"```|Traceback \(most recent call last\)")


def wants_collecting(text: str) -> bool:
    return bool(_COLLECT.search(text))


def wants_revision(text: str) -> str:
    """Whether a message is about changing an existing project.

    Returns "" for no, "named" when it only counts if the message names a
    project, and "refers" when it also points at "it" or "the site" and so
    can mean the project just worked on. Pasted code or a traceback is never
    a revision: that is a question about the code in the message.
    """
    if _HAS_CODE.search(text) or _ASKING.search(text) and not _BROKEN.search(text):
        return ""
    if _NEW_THING.search(text) and not _BROKEN.search(text) and not _MORE_WORK.search(text):
        return ""
    if not (_BROKEN.search(text) or _MORE_WORK.search(text) or _CHANGE.search(text)):
        return ""
    return "refers" if _REFERS.search(text) else "named"


# What a to-do command looks like. The classifier's "todo" is only believed
# when the message has this shape; "put then into a folder" does not.
_TASK_SHAPE = re.compile(
    r"\btasks?\b|\bto-?do\b|\bon my (list|plate)\b|\bremind(er)?s?\b"
    r"|^\s*(done|complete|finish|delete|remove)\s+#?\d+\b",
    re.I,
)

# ...unless it is a question about how, which wants an explanation.
_ASKING = re.compile(
    r"^\s*(how|what|why|when|where|which|who|should|is|are|does|do i|can i|"
    r"could i|explain|tell me)\b",
    re.I,
)

# A file request that wants words rather than code.
_WANTS_PROSE = re.compile(
    r"\b(note|notes|summary|summarise|summarize|outline|essay|letter|plan|checklist|markdown|readme|documentation|docs|report)\b",
    re.I,
)

INTENTS = ("task", "memory", "search", "tool", "file", "collect", "revise", "chat")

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
    if _COLLECT.search(lower) and not _ASKING.search(lower):
        return "collect"
    if _BUILD_SITE.search(lower) and not _ASKING.search(lower):
        return "file"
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
    if fast in ("task", "memory", "tool", "collect"):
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
    if intent == "task" and not _TASK_SHAPE.search(text):
        # The 0.8B model calls anything phrased as an instruction a to-do.
        # Acted on, that is the task manager's usage line in answer to an
        # ordinary request.
        intent = "chat"
    return Decision(intent, kind, "model")
