import re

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


def route(text: str) -> str:
    lower = text.lower()
    for intent, patterns in _RULES:
        for p in patterns:
            if re.search(p, lower):
                return intent
    return "chat"
