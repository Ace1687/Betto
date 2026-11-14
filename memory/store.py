"""Things Abdulaziz asked Betto to remember.

Rows here are fed into the system prompt every turn (see
`Engine._system_with_memory`), so search precision matters more than it looks:
a bad match doesn't just print noise, it tells the model something irrelevant
is important.
"""

import json
import re
from datetime import datetime

from config import config
from db import Db

# Matching on any word longer than two characters meant "the", "what" and
# "about" scored against nearly every row, so a question like "what do you
# know about my exam" pulled back unrelated memories - and once search feeds
# the model's system prompt, that junk becomes something it tries to use.
_STOP = {
    "the", "and", "but", "not", "what", "when", "where", "which", "who",
    "whom", "whose", "how", "why", "are", "was", "were", "you", "your",
    "yours", "for", "with", "that", "this", "these", "those", "have", "has",
    "had", "can", "could", "would", "should", "does", "did", "doing", "about",
    "tell", "know", "remember", "recall", "please", "there", "they", "them",
    "from", "into", "than", "then", "some", "any", "all", "its", "his", "her",
    "him", "mine", "ours", "just", "also", "too", "very", "say", "said",
}


def keywords(query: str) -> list[str]:
    """Content words from a query, lowercased and de-duplicated.

    A word-character scan rather than `split()`, so trailing punctuation
    isn't glued to a word ("exam?" never matched "exam") and non-Latin
    scripts - Arabic included - survive.
    """
    seen: list[str] = []
    for w in re.findall(r"\w+", query.lower()):
        if len(w) > 2 and w not in _STOP and w not in seen:
            seen.append(w)
    return seen


def _stem(word: str) -> str:
    """Just enough to make "exams" find "exam". Not a real stemmer."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _matches(word: str, lowered: str) -> bool:
    """Whether a query word appears in a memory, as a whole word.

    This was `word in text`, a substring test: "art" matched "start" and
    "exam" matched "example", and every false match is a fact handed to the
    model as though it bore on the question. The word now has to stand on
    its own, give or take a plural, so "exam" and "exams" find each other
    and neither finds "example".
    """
    stem = re.escape(_stem(word))
    forms = stem + r"(?:s|es)?"
    if stem.endswith("y"):
        forms += "|" + stem[:-1] + "ies"
    return re.search(r"(?<!\w)(?:" + forms + r")(?!\w)", lowered) is not None


MIGRATIONS = [
    # 1 - the original schema, tolerant of databases that predate versioning.
    """
    CREATE TABLE IF NOT EXISTS memories (
        id       INTEGER PRIMARY KEY,
        content  TEXT NOT NULL,
        tags     TEXT DEFAULT '[]',
        created  TEXT NOT NULL
    );
    """,
    # 2 - listing the newest memories sorted the whole table every time.
    """
    CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created DESC);
    """,
]


class MemoryStore:
    def __init__(self):
        self.db = Db(config.data_dir / "memory.db")
        self.db.migrate(MIGRATIONS)

    def save(self, content: str, tags: list[str] | None = None) -> int:
        """Store a fact, or return the id it already has.

        Telling Betto the same thing twice used to store it twice, and both
        copies were then fed to the model every time the topic came up.
        """
        content = content.strip()
        existing = self.db.one(
            "SELECT id FROM memories WHERE lower(content) = lower(?)", (content,)
        )
        if existing:
            return existing["id"]
        return self.db.write(
            "INSERT INTO memories (content, tags, created) VALUES (?, ?, ?)",
            (content, json.dumps(tags or []), datetime.now().isoformat()),
        )

    def get(self, memory_id: int) -> dict | None:
        row = self.db.one(
            "SELECT id, content, created FROM memories WHERE id = ?", (memory_id,)
        )
        return dict(row) if row else None

    def search(self, query: str, limit: int = 5) -> list[dict]:
        words = keywords(query)
        if not words:
            return []
        rows = self.db.query(
            "SELECT id, content, created FROM memories ORDER BY created DESC LIMIT 200"
        )
        scored = []
        for row in rows:
            lowered = row["content"].lower()
            score = sum(1 for w in words if _matches(w, lowered))
            if score:
                scored.append({"id": row["id"], "content": row["content"], "score": score})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:limit]

    def recent(self, limit: int = 10) -> list[dict]:
        rows = self.db.query(
            "SELECT id, content, created FROM memories ORDER BY created DESC LIMIT ?",
            (limit,),
        )
        return [dict(r) for r in rows]

    def delete(self, memory_id: int) -> bool:
        """Remove a memory. False if there was no such id."""
        return self.db.change(
            "DELETE FROM memories WHERE id = ?", (memory_id,)
        ) > 0
